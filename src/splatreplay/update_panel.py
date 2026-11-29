"""Present release checks and explicit installs without blocking the Qt event loop."""
import json
import tempfile
from pathlib import Path
from queue import Empty, SimpleQueue
from threading import Event

from PySide6.QtCore import QObject, QRunnable, QThreadPool, QTimer, QUrl, Slot, Qt
from PySide6.QtGui import QDesktopServices

from . import updates
from .ui_surfaces import set_surface_role


class _UpdateJob(QRunnable):
    def __init__(self, action, messages):
        super().__init__()
        self.action = action
        self.messages = messages

    def run(self):
        def progress(percent):
            self.messages.put(("progress", percent, ""))

        try:
            result = self.action(progress)
        except Exception as error:
            self.messages.put(("result", None, str(error) or "操作失败，请重试。"))
        else:
            self.messages.put(("result", result, ""))


class UpdatePanel(QObject):
    def __init__(self, window):
        super().__init__(window)
        self.window = window
        self.pages = window.settings_pages
        self.release = None
        self.job = None
        self.stage = "idle"
        self.directory = None
        self.closing = Event()
        self.poll_timer = QTimer(self)
        self.poll_timer.setInterval(40)
        self.poll_timer.timeout.connect(self._poll)
        self.pages.update_action.clicked.connect(self.activate)
        self.pages.github_project.clicked.connect(lambda: self._open_url(updates.PROJECT_URL))
        self.pages.update_detail.setTextFormat(Qt.TextFormat.PlainText)
        self._state("版本待检查 ↻", "")
        previous = updates.consume_deferred_result()
        if previous:
            success, message = previous
            self.pages.previous_update.setText(f"上次安装{'成功' if success else '失败'} · {message}")
            self.pages.previous_update.show()

    @property
    def installing(self):
        return self.stage in {"download", "install"}

    def _state(self, badge, detail, style="info"):
        action = self.pages.update_action
        action.setText(badge)
        tip = "下载并安装新版" if self.release else "从 GitHub 检查更新"
        action.setToolTip(tip if self.stage == "idle" else badge)
        action.setAccessibleDescription(action.toolTip())
        action.setEnabled(self.job is None and self.stage != "installed")
        set_surface_role(action, "primary" if self.release and not self.job else "quiet", state=style)
        self.pages.update_detail.setText(detail)
        self.pages.update_detail.setVisible(bool(detail))
        self.pages.update_progress.setVisible(self.installing)

    def _open_url(self, url):
        if not QDesktopServices.openUrl(QUrl(url)):
            self.pages.update_detail.setText(f"请在浏览器打开 {url}")
            self.pages.update_detail.show()

    @Slot()
    def activate(self):
        if self.stage == "source":
            self._open_url(self.release.page_url)
        elif self.release:
            self.install()
        else:
            self.check()

    def enable_repository_stars(self):
        # Fetch optional project metadata only when the user visits About.
        self.pages.tabs.currentChanged.connect(self._load_stars)

    def _load_stars(self, index):
        if index != self.pages.about_index:
            return
        self.pages.tabs.currentChanged.disconnect(self._load_stars)
        from PySide6.QtNetwork import QNetworkAccessManager, QNetworkReply, QNetworkRequest
        self.network = QNetworkAccessManager(self)
        request = QNetworkRequest(QUrl("https://api.github.com/repos/Kyusho9/SplaReplay"))
        request.setTransferTimeout(4500)
        reply = self.network.get(request)

        def finished():
            try:
                if reply.error() != QNetworkReply.NetworkError.NoError:
                    return
                payload = json.loads(bytes(reply.readAll()))
                stars = payload.get("stargazers_count") if isinstance(payload, dict) else None
                if type(stars) is int and stars >= 0:
                    self.pages.github_project.setText(f"☆ {stars:,}")
                    self.pages.github_project.setToolTip(f"GitHub · {stars:,} 个 Star")
            except (UnicodeError, ValueError):
                pass
            finally:
                reply.deleteLater()

        reply.finished.connect(finished)

    def _run(self, stage, action):
        self.stage = stage
        self.job = SimpleQueue()
        QThreadPool.globalInstance().start(_UpdateJob(action, self.job))
        self.poll_timer.start()

    @Slot()
    def _poll(self):
        # A closing window can dispose of its timer without touching a running
        # worker. All widget access and transitions between stages stay on the UI thread.
        while self.job is not None:
            try:
                kind, value, error = self.job.get_nowait()
            except Empty:
                return
            if kind == "progress":
                self.pages.update_progress.setValue(value)
            else:
                self.poll_timer.stop()
                self._complete(value, error)
                return

    @Slot()
    def check(self):
        if self.job or self.closing.is_set() or self.stage == "installed":
            return
        self._run("check", lambda _progress: updates.check_for_update())
        self._state("正在检查", "正在读取 GitHub 发布版本…")

    def _operation_in_progress(self):
        w = self.window
        return (w.worker is not None and w.worker.isRunning()
                or w.password_panel.busy or w.storage_panel.busy or w.replay_panel.trash_busy
                or bool(w.replay_panel.export_clip_ids)
                or w.setup_wizard is not None and (w.setup_wizard.busy or w.setup_wizard.background_active))

    @Slot()
    def install(self):
        if not self.release or self.job or self.closing.is_set() or self.stage == "installed":
            return
        if self._operation_in_progress():
            self._state("等待空闲 · 重试安装", "请先结束当前识别、录制或文件操作，再安装更新。")
            return
        release = self.release
        try:
            if release.kind == "wheel":
                updates.ensure_install_supported()
                self.directory = tempfile.TemporaryDirectory(prefix="SplaReplay-update-")
        except updates.UpdateError as error:
            self.stage = "source"
            self._state("打开新版下载页 ↗", str(error), "warning")
            return
        except OSError as error:
            self._state("下载失败", str(error), "warning")
            return
        destination = (Path(self.directory.name) if self.directory else
                       self.window.cfg.path(self.window.cfg.data_dir) / "cache" / "updates")
        cancelled = self.closing

        def download(progress):
            last = -1

            def report(done, total):
                nonlocal last
                if cancelled.is_set():
                    raise updates.UpdateCancelled("已取消下载。")
                percent = min(100, done * 100 // max(1, total))
                if percent != last:
                    last = percent
                    progress(last)

            return updates.download_update(release, destination, progress=report)

        self.pages.update_progress.setRange(0, 100)
        self.pages.update_progress.setValue(0)
        self._run("download", download)
        detail = "优先下载适用于当前版本的增量包。" if release.delta_name else "下载完成后会验证 SHA-256。"
        self._state("正在下载", f"正在下载 {release.tag}。{detail}")

    def _cleanup(self):
        if self.directory is not None:
            self.directory.cleanup()
            self.directory = None

    @Slot(object, str)
    def _complete(self, result, error):
        stage = self.stage
        self.job = None
        self.stage = "idle"
        if self.closing.is_set():
            self._cleanup()
            if stage in {"download", "install"}:
                QTimer.singleShot(0, self.window.close)
            return
        if error:
            self._cleanup()
            self._state({"check": "检查失败 · 重试", "download": "重新下载", "install": "重试安装"}[stage], error, "warning")
        elif stage == "check":
            self.release = result
            self.window.set_available_update(result.tag if result else None)
            if result:
                notes = result.notes.strip()
                if len(notes) > 480:
                    notes = notes[:480].rstrip() + "…"
                self._state(f"更新至 {result.tag}", notes or "已找到适用于当前平台的更新。", "ok")
            else:
                self._state("已是最新 · 重新检查", "", "ok")
        elif stage == "download":
            if self.release.kind == "installer":
                self._cleanup()
                self._state("完整安装包已下载", "退出 SplaReplay 后，打开下载目录中的安装包。", "ok")
                QDesktopServices.openUrl(QUrl.fromLocalFile(str(result.parent)))
                return
            if self._operation_in_progress():
                self._cleanup()
                self._state("等待空闲 · 重试安装", "当前任务正在使用应用，请在任务结束后重新安装。")
                return
            release = self.release
            self.pages.update_progress.setRange(0, 0)
            self._run("install", lambda _progress: updates.install_update(release, result))
            self._state("正在安装", f"正在安装 {release.tag}…")
        elif stage == "install":
            self._cleanup()
            version = self.release.tag
            self.release = None
            self.stage = "installed"
            self.window.set_available_update(None)
            if result == "after_exit":
                self._state("待退出安装", f"已准备 {version}。关闭此环境中的所有 SplaReplay 窗口，安装器将在退出后安装并提示结果。", "ok")
            else:
                self._state("安装完成", f"{version} 已安装。退出并重新打开 SplaReplay 即可使用新版。", "ok")

    def request_close(self):
        self.closing.set()
        return self.installing
