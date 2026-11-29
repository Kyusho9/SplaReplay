"""Wait for Windows to release the running application before invoking the wheel installer."""
import ctypes
import json
import shutil
import sys
import sysconfig
import tempfile
import time
from pathlib import Path

from .file_locks import lock_file, open_lock


def _wait_for_images():
    """Restart Manager also sees the pip launcher, which can outlive its Python child."""
    from ctypes import wintypes
    manager = ctypes.WinDLL("rstrtmgr")
    session = wintypes.DWORD()
    key = ctypes.create_unicode_buffer(33)  # CCH_RM_SESSION_KEY + 1

    def checked(code):
        if code:
            raise ctypes.WinError(code)

    checked(manager.RmStartSession(ctypes.byref(session), 0, key))
    try:
        lib = Path(sysconfig.get_path("platlib"))
        launcher = Path(sysconfig.get_path("scripts")) / "splatreplay.exe"
        files = [path for path in (launcher, lib / "PySide6" / "Qt6Core.dll",
                                   *lib.glob("cv2/*.pyd")) if path.is_file()]
        if not files:
            return
        names = (wintypes.LPCWSTR * len(files))(*map(str, files))
        checked(manager.RmRegisterResources(session, len(files), names, 0, None, 0, None))
        deadline = time.monotonic() + 300
        while True:
            needed, count, reboot = wintypes.UINT(), wintypes.UINT(), wintypes.DWORD()
            code = manager.RmGetList(session, ctypes.byref(needed), ctypes.byref(count), None, ctypes.byref(reboot))
            if code == 0 and needed.value == 0:
                return
            if code != 234:  # ERROR_MORE_DATA: applications still hold these files.
                checked(code)
            if time.monotonic() >= deadline:
                from .updates import UpdateError
                raise UpdateError("其他程序仍在使用 SplaReplay 的文件。请关闭同环境中的实例后重试。")
            time.sleep(.5)
    finally:
        manager.RmEndSession(session)


def store_result(success, message):
    # Record the outcome before notification, including on unattended machines.
    path = Path(sys.prefix) / ".splatreplay-update-result.json"
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as stream:
        json.dump({"success": success, "message": message}, stream)
    Path(stream.name).replace(path)


def _notify(message, success):
    from ctypes import wintypes
    text = ctypes.create_unicode_buffer(message)
    title = ctypes.create_unicode_buffer("SplaReplay 更新")
    response = wintypes.DWORD()
    # Post to this user's Windows session and allow the helper to exit immediately.
    ctypes.windll.wtsapi32.WTSSendMessageW(None, 0xffffffff, title, ctypes.sizeof(title) - 2,
                                           text, ctypes.sizeof(text) - 2, 64 if success else 48,
                                           60, ctypes.byref(response), False)


def main(folder):
    from .updates import Release, UpdateError, _install_now
    success = False
    try:
        release = Release(**json.loads((folder / "release.json").read_text(encoding="utf-8")))
        with open_lock(folder / "parent.lock") as lock:
            lock_file(lock)
            _wait_for_images()
            _install_now(release, folder / release.filename)
        success = True
        message = f"{release.tag} 已安装，可重新打开 SplaReplay。"
    except UpdateError as exc:
        message = f"安装失败。{exc}"
    except Exception:
        message = "安装失败，请在关于页重试或从发布页重新安装。"
    finally:
        shutil.rmtree(folder, ignore_errors=True)
    try:
        store_result(success, message)
    finally:
        _notify(message, success)
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))
