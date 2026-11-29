"""Process-owned shared/exclusive locks on dedicated lock files."""
import errno
import os
from pathlib import Path
import tempfile


def obs_port_lock_path(port):
    if os.name == "nt":
        # The Windows temporary directory is private to this user by default.
        # Include the profile for shared or administrator-specified TEMP paths.
        import hashlib
        user = hashlib.sha256(os.path.normcase(str(Path.home())).encode()).hexdigest()[:16]
        directory = tempfile.gettempdir()
    else:
        user = os.getuid()
        directory = os.environ.get("TMPDIR", "/tmp")
    return Path(directory) / f"splatreplay-{user}-{port}.lock"


if os.name == "nt":
    import ctypes
    from ctypes import wintypes
    import msvcrt

    _kernel = ctypes.WinDLL("kernel32", use_last_error=True)

    class _Overlapped(ctypes.Structure):
        _fields_ = [("Internal", ctypes.c_size_t), ("InternalHigh", ctypes.c_size_t),
                    ("Offset", wintypes.DWORD), ("OffsetHigh", wintypes.DWORD), ("hEvent", wintypes.HANDLE)]

    _lock = _kernel.LockFileEx
    _lock.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                      ctypes.POINTER(_Overlapped)]
    _unlock = _kernel.UnlockFileEx
    _unlock.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                        ctypes.POINTER(_Overlapped)]
    _create = _kernel.CreateFileW
    _create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID, wintypes.DWORD,
                        wintypes.DWORD, wintypes.HANDLE]
    _create.restype = wintypes.HANDLE

    def open_lock(path):
        # OPEN_ALWAYS, OPEN_REPARSE_POINT; never follow a link into unrelated data.
        handle = _create(str(path), 0xC0000000, 0x3, None, 4, 0x00200000, None)
        if handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        try:
            fd = msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY)
        except BaseException:
            _kernel.CloseHandle(wintypes.HANDLE(handle))
            raise
        try:
            if os.fstat(fd).st_file_attributes & 0x400:  # FILE_ATTRIBUTE_REPARSE_POINT
                raise OSError(errno.ELOOP, "Lock path is a reparse point", str(path))
            return os.fdopen(fd, "r+b")
        except BaseException:
            os.close(fd)
            raise

    def lock_file(stream, *, exclusive=True, blocking=True):
        flags = (2 if exclusive else 0) | (0 if blocking else 1)
        if not _lock(msvcrt.get_osfhandle(stream.fileno()), flags, 0, 1, 0, ctypes.byref(_Overlapped())):
            error = ctypes.get_last_error()
            if not blocking and error == 33:  # ERROR_LOCK_VIOLATION
                raise BlockingIOError(errno.EWOULDBLOCK, "Lock is held")
            raise ctypes.WinError(error)

    def unlock_file(stream):
        if not _unlock(msvcrt.get_osfhandle(stream.fileno()), 0, 1, 0, ctypes.byref(_Overlapped())):
            raise ctypes.WinError(ctypes.get_last_error())

else:
    import fcntl

    def open_lock(path):
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        return os.fdopen(fd, "r+b")

    def lock_file(stream, *, exclusive=True, blocking=True):
        operation = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
        fcntl.flock(stream, operation if blocking else operation | fcntl.LOCK_NB)

    def unlock_file(stream):
        fcntl.flock(stream, fcntl.LOCK_UN)
