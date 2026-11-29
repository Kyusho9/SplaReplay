"""Names used by the host desktop for its password store and file operations."""
import sys

CREDENTIAL_STORE = {"win32": "Windows 凭据管理器", "darwin": "macOS 钥匙串"}.get(sys.platform, "系统凭据存储")
FILE_MANAGER = {"win32": "文件资源管理器", "darwin": "Finder"}.get(sys.platform, "文件管理器")
TRASH = "回收站" if sys.platform == "win32" else "废纸篓"
PRIMARY_MODIFIER = "⌘" if sys.platform == "darwin" else "Ctrl"
