import base64
import csv
from dataclasses import replace
import hashlib
import io
import json
import os
import shutil
import subprocess
import sys
import time
import zipfile
from contextlib import closing
from pathlib import Path

import packaging
import pytest

from splatreplay import updates
from splatreplay.update_delta import BASE_WHEEL, write_delta


def test_about_shows_installed_notes_and_expandable_history(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QLabel
    from splatreplay import __version__
    from splatreplay.settings_design import Disclosure, _release_history_card

    app = QApplication.instance() or QApplication([])
    card = _release_history_card()
    card.show()
    try:
        app.processEvents()
        current = card.layout().itemAt(0).widget()
        notes = card.layout().itemAt(1).widget()
        assert isinstance(current, QLabel) and current.text() == f"当前版本 · {__version__}"
        assert notes.isVisible() and notes.text().strip()
        history = card.findChildren(Disclosure)
        titles = [row.title for row in history]
        assert titles.index("历史版本 · 0.1.0b2") < titles.index("历史版本 · 0.1.0b1")
        previous = next(row for row in history if "0.1.0b2" in row.title)
        assert not previous.content.isVisible()
        previous.button.click()
        assert previous.content.isVisible() and "比分" in previous.content.text()
        assert notes.isVisible()
    finally:
        card.close()


def make_wheel(directory, version, *, package_version=None, python=">=3.12", unchanged=b""):
    """Small installable wheels, with the real updater running from the test venv."""
    info = f"splatreplay-{version}.dist-info"
    files = {
        "splatreplay/__init__.py": f"__version__ = '{version}'\n".encode(),
        **{f"splatreplay/{name}.py": Path(updates.__file__).with_name(f"{name}.py").read_bytes()
           for name in ("updates", "update_delta", "file_locks", "windows_update")},
        f"{info}/METADATA": (
            "Metadata-Version: 2.1\nName: splatreplay\n"
            f"Version: {package_version or version}\nRequires-Python: {python}\n"
        ).encode(),
        f"{info}/WHEEL": b"Wheel-Version: 1.0\nRoot-Is-Purelib: true\nTag: py3-none-any\n",
    }
    if unchanged:
        files["splatreplay/unchanged.dat"] = unchanged
    record = io.StringIO()
    writer = csv.writer(record)
    for name, contents in files.items():
        digest = base64.urlsafe_b64encode(hashlib.sha256(contents).digest()).rstrip(b"=").decode()
        writer.writerow([name, f"sha256={digest}", len(contents)])
    writer.writerow([f"{info}/RECORD", "", ""])
    files[f"{info}/RECORD"] = record.getvalue().encode()
    path = directory / f"splatreplay-{version}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as wheel:
        for name, contents in files.items():
            wheel.writestr(name, contents)
    return path


def descriptor(path, version, tag):
    return updates.Release(version, tag, "该版本说明", path.name, path.stat().st_size,
                           hashlib.sha256(path.read_bytes()).hexdigest())


def release_row(release):
    return {"draft": False, "prerelease": False, "tag_name": release.tag, "body": release.notes,
            "assets": [{"name": release.filename, "state": "uploaded", "size": release.size,
                        "digest": f"sha256:{release.sha256}", "browser_download_url": release.download_url}]}


def test_check_orders_channels_correctly_without_older_unverified_release_blocking(tmp_path, monkeypatch):
    beta = descriptor(make_wheel(tmp_path, "0.1.0b2"), "0.1.0b2", "v0.1.0-beta.2")
    stable = descriptor(make_wheel(tmp_path, "0.1.0"), "0.1.0", "v0.1.0")
    newer = descriptor(make_wheel(tmp_path, "0.2.0b1"), "0.2.0b1", "v0.2.0-beta.1")
    old = release_row(beta)
    old["assets"][0].pop("digest")
    rows = [old, release_row(stable), release_row(newer), {**release_row(newer), "draft": True}]
    monkeypatch.setattr(updates, "_open", lambda *args: closing(io.BytesIO(json.dumps(rows).encode())))
    assert updates.check_for_update("0.1.0b1") == newer
    assert updates.check_for_update("0.1.0b1", include_prereleases=False) == stable
    assert updates.check_for_update("0.2.0b1") is None
    rows[:] = [old]
    with pytest.raises(updates.UpdateError, match="SHA-256"):
        updates.check_for_update("0.1.0b1")
    rows[:] = [release_row(newer)]
    rows[0]["assets"][0]["browser_download_url"] = "https://example.invalid/" + newer.filename
    with pytest.raises(updates.UpdateError, match="来源"):
        updates.check_for_update("0.1.0b1")


def test_download_validates_hash_and_wheel_identity_before_exposing_cache(tmp_path, monkeypatch):
    target = tmp_path / "cache"
    wheel = make_wheel(tmp_path, "0.1.0b2")
    release = descriptor(wheel, "0.1.0b2", "v0.1.0-beta.2")
    content = wheel.read_bytes()
    payload = content[:-1] + bytes([content[-1] ^ 4])
    monkeypatch.setattr(updates, "_open", lambda *args: closing(io.BytesIO(payload)))
    with pytest.raises(updates.UpdateError, match="SHA-256"):
        updates.download_update(release, target)
    assert not list(target.iterdir())
    payload = content[:-6]
    with pytest.raises(updates.UpdateError, match="长度"):
        updates.download_update(release, target)
    payload = content
    got = []
    assert updates.download_update(release, target, lambda done, total: got.append((done, total))).read_bytes() == content
    assert got[-1] == (len(content), len(content))
    # A valid cached file works offline. A matching digest does not excuse invalid wheel metadata.
    monkeypatch.setattr(updates, "_open", lambda *args: pytest.fail("download repeated"))
    assert updates.download_update(release, target).is_file()
    for kwargs, reason in [({"package_version": "0.1.0b1"}, "与发布记录不匹配"), ({"python": ">=4"}, "需要 Python")]:
        altered = make_wheel(tmp_path, "0.1.0b2", **kwargs)
        with pytest.raises(updates.UpdateError, match=reason):
            updates._verify_wheel(altered, descriptor(altered, release.version, release.tag))


def test_small_update_reuses_seed_wheel_and_falls_back_when_the_base_differs(tmp_path, monkeypatch):
    unchanged = os.urandom(256 * 1024)
    base = make_wheel(tmp_path, "0.1.0b1", unchanged=unchanged)
    target = make_wheel(tmp_path, "0.1.0b2", unchanged=unchanged)
    patch = tmp_path / f"{target.stem}.from-0.1.0b1.delta.zip"
    write_delta(base, target, patch)
    release = descriptor(target, "0.1.0b2", "v0.1.0-beta.2")
    release = replace(release, delta_name=patch.name, delta_size=patch.stat().st_size,
                      delta_sha256=hashlib.sha256(patch.read_bytes()).hexdigest())
    assert release.delta_size < release.size / 10
    shutil.copyfile(base, tmp_path / BASE_WHEEL)
    monkeypatch.setattr(updates.sys, "prefix", str(tmp_path))
    row = release_row(release)
    row["assets"].append({"name": patch.name, "state": "uploaded", "size": release.delta_size,
                          "digest": "sha256:" + release.delta_sha256,
                          "browser_download_url": release.asset_url(patch.name)})
    monkeypatch.setattr(updates, "_open", lambda *args: closing(io.BytesIO(json.dumps([row]).encode())))
    assert updates.check_for_update("0.1.0b1") == release
    requests = []

    def fetch(url, _accept):
        requests.append(url.rsplit("/", 1)[-1])
        return closing(io.BytesIO((patch if url.endswith(patch.name) else target).read_bytes()))

    monkeypatch.setattr(updates, "_open", fetch)
    assert updates.download_update(release, tmp_path / "delta").read_bytes() == target.read_bytes()
    assert requests == [patch.name]
    (tmp_path / BASE_WHEEL).write_bytes(b"unexpected previous build")
    requests.clear()
    assert updates.download_update(release, tmp_path / "fallback").read_bytes() == target.read_bytes()
    assert requests == [patch.name, target.name]


def test_release_with_runtime_changes_uses_platform_installer(tmp_path, monkeypatch):
    monkeypatch.setattr(updates.sys, "platform", "darwin")
    monkeypatch.setattr(updates.platform, "machine", lambda: "arm64")
    installer = tmp_path / "SplaReplay-0.1.0-beta.2-macOS-arm64.dmg"
    installer.write_bytes(b"installer fixture")
    release = replace(descriptor(installer, "0.1.0b2", "v0.1.0-beta.2"), kind="installer")
    monkeypatch.setattr(updates, "_open", lambda *args: closing(io.BytesIO(json.dumps([release_row(release)]).encode())))
    assert updates.check_for_update("0.1.0b1") == release
    monkeypatch.setattr(updates, "_open", lambda *args: closing(io.BytesIO(installer.read_bytes())))
    assert updates.download_update(release, tmp_path / "cache").read_bytes() == installer.read_bytes()


@pytest.mark.parametrize("with_pip", [True, False], ids=["pip", "uv-without-pip"])
def test_update_installs_a_real_wheel_in_the_running_isolated_venv(tmp_path, with_pip):
    uv = shutil.which("uv")
    if not with_pip and not uv:
        pytest.skip("uv is needed to exercise its pip-free environment")
    environment = tmp_path / "isolated"
    args = [sys.executable, "-Im", "venv"]
    if not with_pip:
        args.append("--without-pip")
    subprocess.run([*args, str(environment)], check=True, timeout=60, capture_output=True)
    python = str(environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python"))
    purelib = Path(subprocess.check_output([python, "-Ic", "import sysconfig;print(sysconfig.get_path('purelib'))"],
                                           text=True).strip())
    shutil.copytree(Path(packaging.__file__).parent, purelib / "packaging")
    before = make_wheel(tmp_path, "0.1.0b1")
    after = make_wheel(tmp_path, "0.1.0b2")
    installer = ([python, "-Im", "pip", "install"] if with_pip else
                 [uv, "--no-config", "pip", "install", "--python", python])
    env = {**os.environ, "UV_CACHE_DIR": str(tmp_path / "uv-cache"), "UV_OFFLINE": "1",
           "PIP_NO_INDEX": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1"}
    subprocess.run([*installer, "--no-index", "--no-deps", str(before)], check=True,
                   timeout=60, env=env, capture_output=True)
    release = descriptor(after, "0.1.0b2", "v0.1.0-beta.2")
    action = """
import json, os, sys
from pathlib import Path
from importlib.metadata import version
from importlib.util import find_spec
from splatreplay.updates import install_update, Release
assert bool(find_spec('pip')) == (sys.argv[3] == 'True')
wheel = Path(sys.argv[2])
result = install_update(Release(**json.loads(sys.argv[1])), wheel)
if os.name == "nt":
    assert result == "after_exit" and version("splatreplay") == "0.1.0b1"
    wheel.unlink()  # Simulate the UI cleaning up its download before it exits.
"""
    subprocess.run([python, "-Ic", action, json.dumps(vars(release)), str(after), str(with_pip)],
                   check=True, timeout=60, env=env, capture_output=True)
    if os.name == "nt":
        deadline = time.monotonic() + 90
        status = environment / ".splatreplay-update-result.json"
        while not status.is_file() and time.monotonic() < deadline:
            time.sleep(.1)
        assert status.is_file(), "The deferred updater did not finish after the app exited."
        result = json.loads(status.read_text(encoding="utf-8"))
        assert result["success"], result["message"]
    code = "from splatreplay import __version__; from importlib.metadata import version; print(__version__,version('splatreplay'))"
    assert subprocess.check_output([python, "-Ic", code], env=env, text=True).strip() == "0.1.0b2 0.1.0b2"
