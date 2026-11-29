"""Small password control; Keychain prompts never block the Qt event loop."""
from __future__ import annotations

import hashlib
from collections.abc import Callable

from PySide6.QtCore import QThread, Qt, Signal
from PySide6.QtWidgets import QCheckBox, QLabel, QLineEdit, QVBoxLayout, QWidget

from .platform_labels import CREDENTIAL_STORE
from .credentials import CredentialError, PasswordStore, endpoint_account


def _digest(value: str) -> bytes:
    # In-memory comparison only: no password or digest is written to settings.
    return hashlib.sha256(value.encode("utf-8", errors="surrogatepass")).digest()


class _CredentialTask(QThread):
    def __init__(self, store, operation, host, port, password=None, parent=None):
        super().__init__(parent)
        self.store, self.operation = store, operation
        self.host, self.port = host, port
        self._password = password
        self.result = None
        self.error = ""

    def run(self):
        try:
            if self.operation == "get":
                self.result = self.store.get(self.host, self.port)
            elif self.operation == "save":
                self.store.save(self.host, self.port, self._password)
            else:
                self.store.delete(self.host, self.port)
        except CredentialError as exc:
            # PasswordStore's errors are fixed Chinese messages, never OS data.
            self.error = str(exc)
        except Exception:
            self.error = "密码操作未完成，请稍后重试；也可取消保存，仅在本次使用密码。"
        finally:
            self._password = None


class PasswordPanel(QWidget):
    busy_changed = Signal(bool)

    def __init__(self, remember: bool = False, store=None, parent=None):
        super().__init__(parent)
        self.store = store if store is not None else PasswordStore()
        self._task: _CredentialTask | None = None
        self._saved: tuple[str, bytes] | None = None
        self._autofilled_digest: bytes | None = None
        self._endpoint: str | None = None
        self._generation = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(5)
        self.password = QLineEdit()
        self.password.setMinimumWidth(0)
        self.password.setAccessibleName("OBS 连接密码")
        self.password.setEchoMode(QLineEdit.EchoMode.Password)
        self.password.setPlaceholderText("输入 OBS 的连接密码")
        self.password.setToolTip("未勾选保存时，密码仅在本次使用；留空仍可使用已设置的密码环境变量。")
        self.remember = QCheckBox(f"保存密码（{CREDENTIAL_STORE}）")
        self.remember.setChecked(remember)
        self.message = QLabel()
        self.message.setWordWrap(True)
        self.message.setMinimumWidth(0)
        self.message.setProperty("role", "hint")
        layout.addWidget(self.password)
        layout.addWidget(self.remember)
        layout.addWidget(self.message)
        self.remember.toggled.connect(self._preference_changed)
        self._preference_changed(remember)

    @property
    def busy(self) -> bool:
        return self._task is not None

    def _preference_changed(self, remember):
        self.message.setText("点“保存设置”或连接时保存密码，下次自动填写。" if remember else
                             "仅本次使用。取消勾选并保存，可忘记回放助手保存的密码。")

    def _invalid(self, message, on_failure=None):
        self.message.setText(message)
        if on_failure is not None:
            on_failure(message)
        return False

    def _begin(self, operation, host, port, *, password=None, on_success=None, on_failure=None):
        if self.busy:
            return self._invalid("正在处理密码，请稍候。", on_failure)
        try:
            account = endpoint_account(host, port)
        except CredentialError as exc:
            return self._invalid(str(exc), on_failure)
        self._endpoint = account
        generation = self._generation
        saved_digest = _digest(password) if password is not None else None
        task = _CredentialTask(self.store, operation, host, port, password, self)
        self._task = task
        self.setEnabled(False)
        self.message.setText({"get": "正在读取已保存的密码…", "save": "正在保存密码…",
                              "delete": "正在移除已保存的密码…"}[operation])
        self.busy_changed.emit(True)

        def finished():
            result, error = task.result, task.error
            task.result = None
            task.error = ""
            self._task = None
            task.deleteLater()
            self.setEnabled(True)
            stale = generation != self._generation or account != self._endpoint
            if error:
                self.message.setText(error)
            elif operation == "get":
                if not stale:
                    if isinstance(result, str) and result:
                        self.password.setText(result)
                        self._autofilled_digest = _digest(result)
                        self._saved = (account, self._autofilled_digest)
                        self.message.setText("已自动填写保存的密码。")
                    else:
                        self._saved = None
                        self.message.setText("该连接还没有保存密码，请输入后保存。")
            elif operation == "save":
                if not stale:
                    self._saved = (account, saved_digest)
                    self.message.setText("密码已保存，下次自动填写。")
            elif not stale:
                self._saved = None
                self._autofilled_digest = None
                self.message.setText("已移除保存的密码；当前输入仍可在本次使用。")
            # Only the GUI password field retains a successfully loaded secret.
            result = None
            self.busy_changed.emit(False)
            if error:
                if on_failure is not None:
                    on_failure(error)
            elif on_success is not None:
                on_success()

        task.finished.connect(finished, Qt.ConnectionType.QueuedConnection)
        task.start()
        return True

    def load_saved(self, host: str, port: int) -> bool:
        """Call once at startup only when the user previously opted in."""
        if not self.remember.isChecked():
            return False
        if not self.busy:
            self.endpoint_changed(host, port)
        return self._begin("get", host, port)

    def persist(self, host: str, port: int, previously_remembered: bool,
                on_success: Callable[[], None], on_failure: Callable[[str], None], *,
                remember: bool | None = None, password: str | None = None) -> bool:
        """Save/remove on an explicit settings or connection action.

        A true result means accepted; callbacks run synchronously for an inert
        operation, or on the GUI thread after the Keychain worker has finished.
        """
        if self.busy:
            return self._invalid("正在处理密码，请稍候。", on_failure)
        if remember is None:
            remember = self.remember.isChecked()
        if not remember:
            # A successful Keychain save can precede a failed config write.
            # Remember this session's saved record even if config stayed false.
            try:
                known_saved = self._saved is not None and self._saved[0] == endpoint_account(host, port)
            except CredentialError:
                known_saved = False
            if previously_remembered or known_saved:
                return self._begin("delete", host, port, on_success=on_success, on_failure=on_failure)
            self.message.setText("密码仅在本次使用。")
            on_success()
            return True
        if password is None:
            password = self.password.text()
        if not password:
            return self._invalid("请先输入要保存的密码；也可取消勾选，仅在本次连接中使用。", on_failure)
        try:
            account = endpoint_account(host, port)
        except CredentialError as exc:
            return self._invalid(str(exc), on_failure)
        if self._saved == (account, _digest(password)):
            self.message.setText("密码已保存，下次自动填写。")
            on_success()
            return True
        return self._begin("save", host, port, password=password,
                           on_success=on_success, on_failure=on_failure)

    def endpoint_changed(self, host: str, port: int) -> None:
        """Forget an auto-filled value if its connection target has changed."""
        try:
            account = endpoint_account(host, port)
        except CredentialError:
            account = None
        if account == self._endpoint:
            return
        if self._autofilled_digest is not None and _digest(self.password.text()) == self._autofilled_digest:
            self.password.clear()
        self._generation += 1
        self._endpoint, self._saved, self._autofilled_digest = account, None, None
        self.message.setText("连接地址或端口已更改，请填写此连接的密码。")

    def clear_secret(self) -> None:
        """Clear in-memory content on shutdown, without touching Keychain."""
        self._generation += 1
        self.password.clear()
        self._saved = self._autofilled_digest = None

    def closeEvent(self, event):
        if self.busy:
            self.message.setText("正在完成密码操作；请处理系统提示后再关闭。")
            event.ignore()
        else:
            self.clear_secret()
            event.accept()
