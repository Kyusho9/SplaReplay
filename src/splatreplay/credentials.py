"""Optional OBS passwords stored in the host's per-user credential store.

No credential reaches a shell command, a configuration file, or an error
message. Construction is inert; callers can run each operation on a worker
thread because the system may ask the user for access. No permission retry is
performed by this module.
"""
from __future__ import annotations

from contextlib import contextmanager
import ctypes as C
from dataclasses import dataclass
import sys
import threading

from .platform_labels import CREDENTIAL_STORE


# Keep the original namespace so renamed OBS labels do not orphan saved passwords.
SERVICE = "com.splatreplay.livehime-websocket"
SUCCESS = 0
NOT_FOUND = -25300
DUPLICATE = -25299
MAX_PASSWORD_BYTES = 65536


class CredentialError(RuntimeError):
    """A user-readable failure which must never contain a credential."""


def endpoint_account(host: str, port: int) -> str:
    """Loopback aliases share a password, different ports remain independent."""
    if (not isinstance(host, str) or host.strip().lower() not in
            {"localhost", "127.0.0.1", "::1", "[::1]"}
            or type(port) is not int or not 1 <= port <= 65535):
        raise CredentialError("保存密码需要有效的本机地址和端口。")
    return f"localhost:{port}"


class PasswordStore:
    """Small injectable API. A backend is optional and used by tests only."""

    def __init__(self, backend=None):
        self._backend = backend
        self._lock = threading.RLock()

    def _native(self):
        if self._backend is None:
            if sys.platform == "win32":
                self._backend = _WindowsCredentials()
            elif sys.platform == "darwin":
                self._backend = _MacKeychain()
            else:
                raise CredentialError("此平台仅支持在本次使用密码。")
        return self._backend

    @staticmethod
    def _error(operation: str, status: int | None = None) -> CredentialError:
        if status in {-128, -25293, -25308, 5}:
            return CredentialError(f"未获得{CREDENTIAL_STORE}访问许可，请重新输入密码或稍后重试。")
        return CredentialError({
            "get": "无法读取已保存密码，请重新输入密码或稍后重试。",
            "save": f"密码未能保存到{CREDENTIAL_STORE}，请稍后重试。",
            "delete": f"未能从{CREDENTIAL_STORE}删除密码，请稍后重试。",
        }[operation])

    def get(self, host: str, port: int) -> str | None:
        account = endpoint_account(host, port)
        with self._lock:
            try:
                status, data = self._native().read(SERVICE, account)
                if status == NOT_FOUND:
                    return None
                if status != SUCCESS:
                    raise self._error("get", status)
                if not isinstance(data, bytes) or not data or len(data) > MAX_PASSWORD_BYTES:
                    raise self._error("get")
                return data.decode("utf-8")
            except CredentialError:
                raise
            except Exception:
                # Backend exceptions may carry sensitive arguments. Never expose
                # their message or a chained traceback in the UI or diagnostics.
                raise self._error("get") from None

    def save(self, host: str, port: int, password: str) -> None:
        account = endpoint_account(host, port)
        if not isinstance(password, str) or not password:
            raise CredentialError("请先输入要保存的密码。")
        try:
            value = password.encode("utf-8")
        except UnicodeError:
            raise CredentialError("密码包含无法保存的字符，请重新输入。") from None
        if len(value) > MAX_PASSWORD_BYTES:
            raise CredentialError("密码过长，无法保存。")
        with self._lock:
            try:
                native = self._native()
                status = native.update(SERVICE, account, value)
                if status == NOT_FOUND:
                    status = native.add(SERVICE, account, value)
                    if status == DUPLICATE:
                        # Another window may have saved between update and add.
                        # Retry only this collision, never an access refusal.
                        status = native.update(SERVICE, account, value)
                if status != SUCCESS:
                    raise self._error("save", status)
            except CredentialError:
                raise
            except Exception:
                raise self._error("save") from None

    def delete(self, host: str, port: int) -> None:
        account = endpoint_account(host, port)
        with self._lock:
            try:
                status = self._native().delete(SERVICE, account)
                if status not in {SUCCESS, NOT_FOUND}:
                    raise self._error("delete", status)
            except CredentialError:
                raise
            except Exception:
                raise self._error("delete") from None


@dataclass(frozen=True)
class _Symbol:
    name: str


class _KeyCallbacks(C.Structure):
    _fields_ = [("version", C.c_long), ("retain", C.c_void_p), ("release", C.c_void_p),
                ("description", C.c_void_p), ("equal", C.c_void_p), ("hash", C.c_void_p)]


class _ValueCallbacks(C.Structure):
    _fields_ = [("version", C.c_long), ("retain", C.c_void_p), ("release", C.c_void_p),
                ("description", C.c_void_p), ("equal", C.c_void_p)]


class _MacKeychain:
    """Security.framework SecItem bridge; signatures checked against macOS SDK.

    Uses the ordinary local Keychain, without a shell helper or data-protection
    keychain entitlements. Returned CoreFoundation objects obey Create/Copy
    ownership and are released on every result path.
    """

    UTF8 = 0x08000100

    def __init__(self):
        if sys.platform != "darwin":
            raise CredentialError("保存密码功能需要 macOS 钥匙串。")
        self._cf = C.CDLL("/System/Library/Frameworks/CoreFoundation.framework/CoreFoundation")
        self._sec = C.CDLL("/System/Library/Frameworks/Security.framework/Security")
        p, index, byte = C.c_void_p, C.c_long, C.c_ubyte

        def bind(lib, name, result, *args):
            fn = getattr(lib, name)
            fn.restype, fn.argtypes = result, list(args)
            return fn

        self._string_create = bind(self._cf, "CFStringCreateWithBytes", p,
                                   p, p, index, C.c_uint32, byte)
        self._data_create = bind(self._cf, "CFDataCreate", p, p, p, index)
        self._dictionary_create = bind(self._cf, "CFDictionaryCreate", p,
                                       p, C.POINTER(p), C.POINTER(p), index, p, p)
        self._release = bind(self._cf, "CFRelease", None, p)
        self._type_id = bind(self._cf, "CFGetTypeID", C.c_ulong, p)
        self._data_type_id = bind(self._cf, "CFDataGetTypeID", C.c_ulong)
        self._data_length = bind(self._cf, "CFDataGetLength", index, p)
        self._data_bytes = bind(self._cf, "CFDataGetBytePtr", p, p)
        self._copy_matching = bind(self._sec, "SecItemCopyMatching", C.c_int32, p, C.POINTER(p))
        self._add = bind(self._sec, "SecItemAdd", C.c_int32, p, C.POINTER(p))
        self._update = bind(self._sec, "SecItemUpdate", C.c_int32, p, p)
        self._delete = bind(self._sec, "SecItemDelete", C.c_int32, p)
        self._key_callbacks = _KeyCallbacks.in_dll(self._cf, "kCFTypeDictionaryKeyCallBacks")
        self._value_callbacks = _ValueCallbacks.in_dll(self._cf, "kCFTypeDictionaryValueCallBacks")

    def _constant(self, name):
        return C.c_void_p.in_dll(self._cf if name.startswith("kCF") else self._sec, name).value

    def _string(self, text):
        value = text.encode("utf-8")
        return self._string_create(None, value, len(value), self.UTF8, False)

    def _data(self, value):
        return self._data_create(None, value, len(value))

    @contextmanager
    def _dictionary(self, fields):
        owned, keys, values = [], [], []
        try:
            for key, value in fields.items():
                keys.append(self._constant(key))
                if isinstance(value, _Symbol):
                    ref = self._constant(value.name)
                elif isinstance(value, bool):
                    ref = self._constant("kCFBooleanTrue" if value else "kCFBooleanFalse")
                else:
                    ref = self._data(value) if isinstance(value, bytes) else self._string(value)
                    if ref:
                        owned.append(ref)
                if not ref:
                    raise RuntimeError("CoreFoundation allocation failed")
                values.append(ref)
            array = C.c_void_p * len(keys)
            result = self._dictionary_create(None, array(*keys), array(*values), len(keys),
                                             C.byref(self._key_callbacks), C.byref(self._value_callbacks))
            if not result:
                raise RuntimeError("CoreFoundation allocation failed")
            owned.append(result)
            yield result
        finally:
            for ref in reversed(owned):
                self._release(ref)

    @staticmethod
    def _identity(service, account):
        return {"kSecClass": _Symbol("kSecClassGenericPassword"),
                "kSecAttrService": service, "kSecAttrAccount": account}

    def read(self, service, account):
        fields = {**self._identity(service, account), "kSecReturnData": True,
                  "kSecMatchLimit": _Symbol("kSecMatchLimitOne")}
        with self._dictionary(fields) as query:
            result = C.c_void_p()
            try:
                status = self._copy_matching(query, C.byref(result))
                if status != SUCCESS:
                    return status, None
                if not result.value or self._type_id(result) != self._data_type_id():
                    raise RuntimeError("Unexpected Keychain result type")
                size = self._data_length(result)
                if not 0 < size <= MAX_PASSWORD_BYTES:
                    raise RuntimeError("Unexpected Keychain result length")
                return status, C.string_at(self._data_bytes(result), size)
            finally:
                if result.value:
                    self._release(result)

    def update(self, service, account, value):
        with self._dictionary(self._identity(service, account)) as query:
            with self._dictionary({"kSecValueData": value}) as attributes:
                return self._update(query, attributes)

    def add(self, service, account, value):
        fields = {**self._identity(service, account), "kSecValueData": value,
                  "kSecAttrLabel": "SplaReplay · OBS WebSocket"}
        with self._dictionary(fields) as attributes:
            return self._add(attributes, None)

    def delete(self, service, account):
        with self._dictionary(self._identity(service, account)) as query:
            return self._delete(query)


class _CredentialW(C.Structure):
    # Windows DWORDs are always 32 bits, including on 64-bit hosts.
    _fields_ = [
        ("Flags", C.c_uint32), ("Type", C.c_uint32), ("TargetName", C.c_wchar_p),
        ("Comment", C.c_wchar_p), ("LastWritten", C.c_uint32 * 2),
        ("CredentialBlobSize", C.c_uint32), ("CredentialBlob", C.c_void_p),
        ("Persist", C.c_uint32), ("AttributeCount", C.c_uint32), ("Attributes", C.c_void_p),
        ("TargetAlias", C.c_wchar_p), ("UserName", C.c_wchar_p),
    ]


class _WindowsCredentials:
    """Generic Windows credentials persisted only for this user on this machine."""
    MAX_BLOB = 5 * 512  # CRED_MAX_CREDENTIAL_BLOB_SIZE

    def __init__(self):
        dll = C.WinDLL("advapi32", use_last_error=True)
        pointer = C.POINTER(_CredentialW)
        self._read = dll.CredReadW
        self._read.argtypes = (C.c_wchar_p, C.c_uint32, C.c_uint32, C.POINTER(pointer))
        self._write = dll.CredWriteW
        self._write.argtypes = (pointer, C.c_uint32)
        self._delete = dll.CredDeleteW
        self._delete.argtypes = (C.c_wchar_p, C.c_uint32, C.c_uint32)
        self._free = dll.CredFree
        self._free.argtypes = (C.c_void_p,)
        self._free.restype = None
        self._last_error = C.get_last_error

    def _status(self):
        error = self._last_error()
        return NOT_FOUND if error == 1168 else error  # ERROR_NOT_FOUND

    def read(self, service, account):
        record = C.POINTER(_CredentialW)()
        if not self._read(f"{service}/{account}", 1, 0, C.byref(record)):
            return self._status(), None
        try:
            size = record.contents.CredentialBlobSize
            blob = record.contents.CredentialBlob
            if not blob or not 0 < size <= self.MAX_BLOB:
                raise CredentialError("已保存的凭据无法读取，请重新输入密码。")
            return SUCCESS, C.string_at(blob, size).decode("utf-16-le").encode("utf-8")
        finally:
            self._free(record)

    def update(self, service, account, value):
        data = value.decode("utf-8").encode("utf-16-le")
        if len(data) > self.MAX_BLOB:
            raise CredentialError("密码过长，超出 Windows 凭据管理器限制。")
        blob = C.create_string_buffer(data, len(data))
        record = _CredentialW(Type=1, TargetName=f"{service}/{account}", UserName=account,
                              CredentialBlobSize=len(data), CredentialBlob=C.addressof(blob), Persist=2)
        try:
            return SUCCESS if self._write(C.byref(record), 0) else self._status()
        finally:
            C.memset(blob, 0, len(data))

    # CredWriteW creates or replaces the scoped record in a single operation.
    add = update

    def delete(self, service, account):
        return SUCCESS if self._delete(f"{service}/{account}", 1, 0) else self._status()
