"""Build a per-user, offline Windows x64 NSIS installer from locked artifacts."""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import tomllib
from hashlib import file_digest
from pathlib import Path

from packaging.utils import parse_wheel_filename
from PySide6.QtWidgets import QApplication

from splatreplay.branding import brand_pixmap

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
QT = tomllib.loads((HERE.parent / "qt-runtime.toml").read_text(encoding="utf-8"))


def run(*args, **kwargs):
    return subprocess.run(args, check=True, cwd=ROOT, **kwargs)


def prune_qt(pyside, objdump):
    plugins = pyside / "plugins"
    for folder in plugins.iterdir():
        if folder.is_dir() and folder.name not in QT["plugins"]:
            shutil.rmtree(folder)
    bindings = {path.stem: path for path in pyside.glob("Qt*.pyd")}
    qt_libraries = {path.name.lower(): path for path in pyside.glob("Qt6*.dll")}
    pending = [bindings[module] for module in QT["modules"]]
    pending += list(plugins.rglob("*.dll")) + [pyside / "QtWebEngineProcess.exe", pyside / "pyside6.abi3.dll"]
    required = set()
    while pending:
        binary = pending.pop()
        output = run(objdump, "-p", binary, capture_output=True, text=True).stdout
        for name in re.findall(r"DLL Name:\s+(Qt6\S+\.dll)", output, re.IGNORECASE):
            name = name.lower()
            if name not in required:
                required.add(name)
                pending.append(qt_libraries[name])
    for name, path in qt_libraries.items():
        if name not in required:
            path.unlink()
    for name, path in bindings.items():
        if name not in QT["modules"]:
            path.unlink()
    for binary in pyside.glob("*.exe"):
        if binary.name != "QtWebEngineProcess.exe":
            binary.unlink()
    for folder in ("doc", "glue", "include", "metatypes", "qml", "typesystems"):
        target = pyside / folder
        if target.is_dir():
            shutil.rmtree(target)
    assert (plugins / "platforms" / "qwindows.dll").is_file()
    assert (pyside / "resources" / "qtwebengine_resources.pak").is_file()
    assert (pyside / "translations" / "qtwebengine_locales" / "en-US.pak").is_file()


def build(args, work):
    name, version, _, _ = parse_wheel_filename(args.wheel.name)
    if name != "splatreplay":
        raise ValueError("Expected a SplaReplay wheel")
    with args.python_archive.open("rb") as stream:
        if file_digest(stream, "sha256").hexdigest() != args.python_sha256.removeprefix("sha256:").lower():
            raise ValueError("Windows Python archive SHA-256 mismatch")
    payload = work / "payload"
    payload.mkdir()
    with tarfile.open(args.python_archive) as archive:
        archive.extractall(payload, filter="data")
    python = payload / "python"
    for binary in ("python.exe", "pythonw.exe", "python312.dll"):
        with (python / binary).open("rb") as stream:
            stream.seek(60)
            stream.seek(int.from_bytes(stream.read(4), "little"))
            if stream.read(6) != b"PE\0\0\x64\x86":
                raise ValueError("Expected an x64 CPython 3.12 archive")

    requirements = work / "requirements.txt"
    with requirements.open("wb") as stream:
        run("uv", "export", "--offline", "--frozen", "--no-dev", "--no-emit-project", stdout=stream)
    site = python / "Lib/site-packages"
    dependencies = work / "dependencies"
    run("uv", "pip", "install", "--offline", "--link-mode", "copy", "--no-deps", "--require-hashes",
        "--python-platform", "x86_64-pc-windows-msvc", "--python-version", "3.12",
        "--target", dependencies, "-r", requirements)
    for artifact in dependencies.iterdir():
        if artifact.name.startswith(".") or artifact.suffix == ".whl" or artifact.name == "bin":
            continue
        artifact.rename(site / artifact.name)
    pyside = site / "PySide6"
    prune_qt(pyside, args.objdump)
    # Native extensions such as OpenCV also load the VC++ runtime before Qt is imported.
    for library in ("msvcp140*.dll", "concrt140.dll"):
        for binary in pyside.glob(library):
            shutil.copy2(binary, python / binary.name)

    shutil.copy2(args.wheel, payload)
    shutil.copy2(HERE / "launch.py", payload)
    notice = "安装许可说明.txt"
    (payload / notice).write_text((HERE / notice).read_text(encoding="utf-8"), encoding="utf-8-sig")
    for notice in ("README.md", "LICENSE", "THIRD-PARTY-NOTICES.md"):
        shutil.copy2(ROOT / notice, payload)
    shutil.copytree(HERE.parent / "licenses", payload / "OpenSourceLicenses")
    with args.wheel.open("rb") as stream:
        seed = f"{version}-{file_digest(stream, 'sha256').hexdigest()[:12]}"
    (payload / "bundle.json").write_text(
        json.dumps({"runtime": seed, "wheel": args.wheel.name, "version": str(version)}), encoding="utf-8",
    )
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    app = QApplication([])
    if not brand_pixmap(128, dark=True, ratio=1).save(str(payload / "SplaReplay.ico")):
        raise RuntimeError("Could not render the Windows icon")
    app.quit()
    target = work / "installer.exe"
    run(args.makensis, "-V2", "-INPUTCHARSET", "UTF8", f"-DPAYLOAD={payload}",
        f"-DOUTPUT={target}", f"-DAPP_VERSION={version}", f"-DAPP_SEED={seed}", HERE / "installer.nsi")
    os.replace(target, args.output)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("wheel", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--python-archive", type=Path, required=True)
    parser.add_argument("--python-sha256", required=True)
    parser.add_argument("--makensis", default="makensis")
    parser.add_argument("--objdump", default="llvm-objdump")
    args = parser.parse_args()
    args.output = args.output.resolve()
    args.output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(
        prefix=".windows-build-", dir=args.output.parent, ignore_cleanup_errors=True,
    ) as directory:
        build(args, Path(directory))


if __name__ == "__main__":
    main()
