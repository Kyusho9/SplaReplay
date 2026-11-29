"""Discover GitHub releases and install a verified wheel in this app's virtual environment."""
from __future__ import annotations

import hashlib
import http.client
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import zipfile
import zlib
from dataclasses import dataclass
from email.parser import BytesParser
from importlib import metadata, util
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.tags import sys_tags
from packaging.utils import InvalidWheelFilename, canonicalize_name, parse_wheel_filename
from packaging.version import InvalidVersion, Version

from .file_locks import lock_file, open_lock
from .update_delta import BASE_WHEEL, apply_delta

from . import __version__

PROJECT_URL = "https://github.com/Kyusho9/SplaReplay"
_API = "https://api.github.com/repos/Kyusho9/SplaReplay/releases"
_GITHUB_HOSTS = {"api.github.com", "github.com", "release-assets.githubusercontent.com",
                 "objects.githubusercontent.com", "github-releases.githubusercontent.com"}


class UpdateError(Exception):
    """User-facing explanation of a failed update operation."""


class UpdateCancelled(UpdateError):
    pass


@dataclass(frozen=True)
class Release:
    version: str
    tag: str
    notes: str
    filename: str
    size: int
    sha256: str
    kind: str = "wheel"
    delta_name: str = ""
    delta_size: int = 0
    delta_sha256: str = ""

    @property
    def page_url(self):
        return f"{PROJECT_URL}/releases/tag/{quote(self.tag, safe='')}"

    @property
    def download_url(self):
        return self.asset_url(self.filename)

    def asset_url(self, filename):
        return f"{PROJECT_URL}/releases/download/{quote(self.tag, safe='')}/{quote(filename, safe='')}"


class _GitHubRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        dest = urlsplit(newurl)
        if dest.scheme != "https" or dest.netloc.lower() not in _GITHUB_HOSTS:
            raise UpdateError("GitHub 返回了无法验证来源的下载地址，请稍后重试。")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _open(url, accept):
    request = Request(url, headers={"User-Agent": f"SplaReplay/{__version__}",
                                    "Accept": accept, "X-GitHub-Api-Version": "2022-11-28"})
    return build_opener(_GitHubRedirect()).open(request, timeout=30)


def _wheel_matches(filename, version, supported):
    if not isinstance(filename, str) or Path(filename).name != filename:
        return False
    try:
        name, wheel_version, _, tags = parse_wheel_filename(filename)
    except InvalidWheelFilename:
        return False
    return name == "splatreplay" and wheel_version == version and not supported.isdisjoint(tags)


def _release_version(row):
    tag = row.get("tag_name")
    if row.get("draft") or not isinstance(tag, str) or not re.fullmatch(r"v?[0-9][a-zA-Z0-9.\-]*", tag):
        return None
    try:
        return Version(tag)
    except InvalidVersion:
        return None


def _asset_details(asset, tag):
    name, digest, size = asset.get("name"), asset.get("digest"), asset.get("size")
    if (not isinstance(digest, str) or not re.fullmatch(r"sha256:[a-fA-F0-9]{64}", digest)
            or type(size) is not int or size <= 0):
        raise UpdateError(f"{tag} 的安装包缺少有效的 SHA-256 或大小信息，请稍后重试。")
    url = f"{PROJECT_URL}/releases/download/{quote(tag, safe='')}/{quote(name, safe='')}"
    if asset.get("browser_download_url") != url:
        raise UpdateError(f"{tag} 的安装包来源与此仓库不匹配。")
    return size, digest[7:].lower()


def _installer_matches(filename, tag):
    arch = platform.machine().lower()
    if sys.platform == "darwin" and arch == "arm64":
        suffix = "-macOS-arm64.dmg"
    elif sys.platform == "win32" and arch in {"amd64", "x86_64"}:
        suffix = "-Windows-x64-Setup.exe"
    else:
        return False
    return filename in {f"SplaReplay-{label}{suffix}" for label in (str(Version(tag)), tag.removeprefix("v"))}


def _candidate(row, version, supported, installed):
    tag = row["tag_name"]
    assets = [asset for asset in row.get("assets") or ()
              if isinstance(asset, dict) and asset.get("state") == "uploaded"]
    for asset in assets:
        name = asset.get("name")
        if not _wheel_matches(name, version, supported):
            continue
        size, digest = _asset_details(asset, tag)
        delta_name = f"{Path(name).stem}.from-{installed}.delta.zip"
        delta = next((item for item in assets if item.get("name") == delta_name), None)
        if delta is not None:
            try:
                delta_size, delta_digest = _asset_details(delta, tag)
                if delta_size < size:
                    return Release(str(version), tag, row.get("body") or "", name, size, digest,
                                   delta_name=delta_name, delta_size=delta_size, delta_sha256=delta_digest)
            except UpdateError:
                pass  # A broken optional patch must not hide the full verified wheel.
        return Release(str(version), tag, row.get("body") or "", name, size, digest)
    for asset in assets:
        name = asset.get("name")
        if _installer_matches(name, tag):
            size, digest = _asset_details(asset, tag)
            return Release(str(version), tag, row.get("body") or "", name, size, digest, kind="installer")
    return None


def check_for_update(current: str = __version__, *, include_prereleases=True) -> Release | None:
    """Return the newest compatible published build, comparing prereleases by PEP 440."""
    installed = Version(current)
    supported = set(sys_tags())
    candidates = []
    page = 1
    try:
        while True:
            with _open(f"{_API}?per_page=100&page={page}", "application/vnd.github+json") as response:
                rows = json.load(response)
            if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                raise UpdateError("GitHub 返回的版本列表无法读取。")
            for row in rows:
                version = _release_version(row)
                if version is not None and version > installed and (
                    include_prereleases or not (row.get("prerelease") or version.is_prerelease)
                ):
                    candidates.append((version, row))
            if len(rows) < 100:
                break
            page += 1
        for version, row in sorted(candidates, key=lambda item: item[0], reverse=True):
            if release := _candidate(row, version, supported, installed):
                return release
        return None
    except HTTPError as exc:
        if exc.code in (403, 429):
            raise UpdateError("GitHub 暂时限制了版本查询，请稍后再试。") from exc
        raise UpdateError(f"无法读取 GitHub 发布列表（HTTP {exc.code}）。") from exc
    except (OSError, http.client.HTTPException, ValueError) as exc:
        raise UpdateError("无法读取 GitHub 发布列表，请检查网络后重试。") from exc


def _verify_wheel(path, release):
    version = Version(release.version)
    if (path.name != release.filename or not _wheel_matches(path.name, version, set(sys_tags()))
            or Version(release.tag) != version):
        raise UpdateError("安装包文件名、版本或平台不匹配。")
    _verify_bytes(path, release.size, release.sha256)
    try:
        with zipfile.ZipFile(path) as wheel:
            infos = [n for n in wheel.namelist() if re.fullmatch(r"[^/]+\.dist-info/METADATA", n)]
            if len(infos) != 1:
                raise UpdateError("安装包缺少可验证的版本信息。")
            record = BytesParser().parsebytes(wheel.read(infos[0]), headersonly=True)
            if canonicalize_name(record.get("Name", "")) != "splatreplay" or Version(record.get("Version", "")) != version:
                raise UpdateError("安装包内的项目名或版本与发布记录不匹配。")
            python = ".".join(map(str, sys.version_info[:3]))
            if python not in SpecifierSet(record.get("Requires-Python", "")):
                raise UpdateError(f"该版本需要 Python {record['Requires-Python']}，当前为 {python}。")
    except (zipfile.BadZipFile, InvalidVersion, InvalidSpecifier, KeyError) as exc:
        raise UpdateError("安装包格式不完整或版本信息无效，请重新下载。") from exc


def _verify_bytes(path, size, sha256):
    if path.stat().st_size != size:
        raise UpdateError("安装包长度不匹配，请重新下载。")
    with path.open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != sha256:
            raise UpdateError("安装包 SHA-256 校验失败，请重新下载。")


def _download_file(url, target, size, digest, progress):
    downloaded = 0
    with _open(url, "application/octet-stream") as response, target.open("xb") as output:
        while block := response.read(1024 * 1024):
            downloaded += len(block)
            if downloaded > size:
                raise UpdateError("下载内容超过发布记录的大小，已停止。")
            output.write(block)
            if progress:
                progress(downloaded, size)
    _verify_bytes(target, size, digest)


def download_update(release: Release, directory: Path, progress=None) -> Path:
    """Stream to a private temporary file, exposing the cached wheel only after verification."""
    directory = Path(directory)
    is_wheel = release.kind == "wheel"
    matches = (_wheel_matches(release.filename, Version(release.version), set(sys_tags())) if is_wheel else
               release.kind == "installer" and _installer_matches(release.filename, release.tag))
    if not matches:
        raise UpdateError("安装包文件名或平台不匹配。")

    def verify(path):
        if is_wheel:
            _verify_wheel(path, release)
        else:
            _verify_bytes(path, release.size, release.sha256)

    target = directory / release.filename
    try:
        directory.mkdir(parents=True, exist_ok=True)
        if target.is_file():
            try:
                verify(target)
            except UpdateError:
                pass
            else:
                if progress:
                    progress(release.size, release.size)
                return target
        with tempfile.TemporaryDirectory(dir=directory) as staging:
            staged = Path(staging) / release.filename
            base = Path(sys.prefix) / BASE_WHEEL
            if (is_wheel and base.is_file() and 0 < release.delta_size < release.size
                    and Path(release.delta_name).name == release.delta_name and release.delta_name.endswith(".delta.zip")):
                patch = Path(staging) / release.delta_name
                try:
                    _download_file(release.asset_url(release.delta_name), patch,
                                   release.delta_size, release.delta_sha256, progress)
                    apply_delta(base, patch, staged, target_size=release.size, target_sha256=release.sha256)
                    verify(staged)
                except UpdateCancelled:
                    raise
                except (UpdateError, OSError, http.client.HTTPException, ValueError, RuntimeError,
                        zipfile.BadZipFile, zlib.error):
                    staged.unlink(missing_ok=True)
            if not staged.is_file():
                _download_file(release.download_url, staged, release.size, release.sha256, progress)
                verify(staged)
            os.replace(staged, target)
        return target
    except HTTPError as exc:
        raise UpdateError(f"无法下载 GitHub 安装包（HTTP {exc.code}）。") from exc
    except (OSError, http.client.HTTPException) as exc:
        raise UpdateError("下载未完成，请检查网络连接和可用磁盘空间后重试。") from exc


def ensure_install_supported() -> None:
    package = Path(__file__).resolve()
    purelib = Path(sysconfig.get_path("purelib")).resolve()
    if sys.prefix == sys.base_prefix or not package.is_relative_to(purelib):
        raise UpdateError("应用内安装适用于独立虚拟环境中的 wheel。源码版请从发布页更新。")
    try:
        dist = metadata.distribution("splatreplay")
        origin = json.loads(dist.read_text("direct_url.json") or "{}")
    except (OSError, ValueError, metadata.PackageNotFoundError) as exc:
        raise UpdateError("无法识别当前安装，请从发布页安装独立虚拟环境版。") from exc
    if origin.get("dir_info", {}).get("editable"):
        raise UpdateError("当前是可编辑源码安装，请从发布页更新。")


def _run_installer(args):
    completed = subprocess.run(args, capture_output=True, text=True, errors="replace")
    if completed.returncode:
        # Package managers sometimes echo credentials from private index URLs.
        # Report status only; never pass their environment-specific output to the UI.
        raise UpdateError(f"安装工具返回错误（退出码 {completed.returncode}），请检查网络和磁盘空间后重试。")


def _install_now(release: Release, wheel: Path) -> None:
    """Update only a non-editable SplaReplay wheel inside the running app's venv."""
    wheel = Path(wheel)
    try:
        ensure_install_supported()
        if wheel.name != release.filename or not _wheel_matches(wheel.name, Version(release.version), set(sys_tags())):
            raise UpdateError("请选择该版本的原始安装包。")
        # Hold an OS-owned lock across package resolution and installation. A crashed
        # client releases it, and a second app cannot install an older checked release.
        with open_lock(Path(sys.prefix) / ".splatreplay-update.lock") as lock:
            try:
                lock_file(lock, blocking=False)
            except BlockingIOError as exc:
                raise UpdateError("另一个 SplaReplay 窗口正在安装更新。") from exc
            if Version(release.version) <= Version(metadata.version("splatreplay")):
                raise UpdateError("此版本已安装，或已被更新的版本取代。请重启应用。")
            with tempfile.TemporaryDirectory() as folder:
                # Install exactly the verified bytes even if another session replaces the cache.
                staged = Path(folder) / wheel.name
                shutil.copyfile(wheel, staged)
                _verify_wheel(staged, release)
                if util.find_spec("pip") is not None:
                    command = [sys.executable, "-Im", "pip", "--isolated", "--disable-pip-version-check", "install"]
                elif uv := shutil.which("uv"):
                    command = [uv, "--no-config", "pip", "install", "--python", sys.executable]
                else:
                    _run_installer([sys.executable, "-Im", "ensurepip", "--default-pip"])
                    command = [sys.executable, "-Im", "pip", "--isolated", "--disable-pip-version-check", "install"]
                _run_installer([*command, str(staged)])
                if Version(metadata.version("splatreplay")) != Version(release.version):
                    raise UpdateError("安装工具已退出，但未检测到目标版本。请检查当前虚拟环境。")
                # Installers seed the first base. Keep the verified wheel for the next small update.
                try:
                    with tempfile.TemporaryDirectory(dir=sys.prefix) as base_stage:
                        next_base = Path(base_stage) / BASE_WHEEL
                        shutil.copyfile(staged, next_base)
                        os.replace(next_base, Path(sys.prefix) / BASE_WHEEL)
                except OSError:
                    pass  # A future update can still download a complete verified wheel.
    except (OSError, metadata.PackageNotFoundError, ValueError) as exc:
        raise UpdateError("无法读取或写入应用的虚拟环境，请从发布页重新安装。") from exc

# An open lock stays owned by this process until Windows has terminated it;
# the detached installer never relies on polling a potentially reused PID.
_pending_exit_lock = None


def install_update(release: Release, wheel: Path):
    global _pending_exit_lock
    if os.name != "nt":
        return _install_now(release, wheel)
    ensure_install_supported()
    if _pending_exit_lock is not None:
        raise UpdateError("此窗口已安排退出后更新。")
    wheel = Path(wheel)
    if wheel.name != release.filename or not _wheel_matches(wheel.name, Version(release.version), set(sys_tags())):
        raise UpdateError("请选择该版本的原始安装包。")
    if Version(release.version) <= Version(metadata.version("splatreplay")):
        raise UpdateError("此版本已安装或已被更新的版本取代。")
    directory = Path(tempfile.mkdtemp(prefix="SplaReplay-install-"))
    gate = None
    try:
        staged = directory / wheel.name
        shutil.copyfile(wheel, staged)
        _verify_wheel(staged, release)
        (directory / "release.json").write_text(json.dumps(vars(release)), encoding="utf-8")
        gate = open_lock(directory / "parent.lock")
        lock_file(gate)
        subprocess.Popen([sys.executable, "-Im", "splatreplay.windows_update", str(directory)],
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True, cwd=directory.parent, creationflags=subprocess.CREATE_NO_WINDOW)
        _pending_exit_lock = gate
        return "after_exit"
    except BaseException as exc:
        if gate is not None:
            gate.close()
        shutil.rmtree(directory, ignore_errors=True)
        if isinstance(exc, OSError):
            raise UpdateError("无法启动退出后安装程序，请从发布页更新。") from exc
        raise


def consume_deferred_result():
    """A Windows helper may finish while the app is closed. Return (success, message) once."""
    if os.name == "nt":
        path = Path(sys.prefix) / ".splatreplay-update-result.json"
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            success, message = data["success"], data["message"]
            if isinstance(success, bool) and isinstance(message, str):
                path.unlink(missing_ok=True)
                return success, message
        except (OSError, ValueError, TypeError, KeyError):
            pass
    return None
