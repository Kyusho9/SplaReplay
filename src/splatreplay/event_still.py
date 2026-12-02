"""Resolve a real event photograph without playing a second video in the inspector."""
from PySide6.QtCore import QBuffer, QIODevice, QObject, QRunnable, QSaveFile, QThreadPool, Qt, QUrl, Signal
from PySide6.QtGui import QGuiApplication, QImage, QImageReader
from PySide6.QtWidgets import QFileDialog


def local_image(uri):
    url = QUrl(uri or "")
    if not url.isLocalFile():
        return QImage()
    reader = QImageReader(url.toLocalFile())
    reader.setAutoTransform(True)
    return reader.read()


class _FrameSignals(QObject):
    done = Signal(object, QImage, str)


class _Decode(QRunnable):
    def __init__(self, key):
        super().__init__()
        self.key = key
        self.signals = _FrameSignals()

    def run(self):
        import cv2
        path, ms = self.key
        image, url = QImage(), ""
        capture = cv2.VideoCapture()
        try:
            if capture.open(path) and (not ms or capture.set(cv2.CAP_PROP_POS_MSEC, ms)):
                ok, frame = capture.read()
                if ok:
                    h, w = frame.shape[:2]
                    image = QImage(frame.data, w, h, frame.strides[0], QImage.Format.Format_BGR888).copy()
                    # The UI gets a display copy. Export and clipboard use the original resolution.
                    view = image.scaledToWidth(1920, Qt.TransformationMode.SmoothTransformation) if w > 1920 else image
                    buffer = QBuffer()
                    if buffer.open(QIODevice.OpenModeFlag.WriteOnly) and view.save(buffer, "JPEG", 90):
                        url = "data:image/jpeg;base64," + bytes(buffer.data().toBase64()).decode("ascii")
        except (cv2.error, ValueError, OSError):
            pass
        finally:
            capture.release()
            self.signals.done.emit(self.key, image, url)


class EventStill(QObject):
    picture = Signal(str, str, int, str)

    def __init__(self, parent):
        super().__init__(parent)
        self.task = None
        self.wanted = None
        self.cache_key = None
        self.image = QImage()
        self.url = ""

    @staticmethod
    def key(event):
        url = QUrl(event.get("video") or "")
        if url.isLocalFile():
            return url.toLocalFile(), max(0, int(event.get("mediaOffsetMs", 0)))
        return None

    def request(self, mid, generation, index, event):
        key = self.key(event)
        if not key:
            return
        self.wanted = (mid, generation, index, key)
        if key == self.cache_key:
            self.picture.emit(mid, generation, index, self.url)
        elif self.task is None:
            self._start(key)

    def _start(self, key):
        self.task = _Decode(key)
        self.task.signals.done.connect(self._finished)
        QThreadPool.globalInstance().start(self.task)

    def _finished(self, key, image, url):
        self.task = None
        if not self.wanted:
            return
        mid, generation, index, latest = self.wanted
        if key != latest:
            self._start(latest)
            return
        self.cache_key, self.image, self.url = key, image, url
        self.picture.emit(mid, generation, index, url)

    def reset(self):
        self.wanted = self.cache_key = None
        self.image, self.url = QImage(), ""

    def image_for(self, event, kind):
        if kind not in ("frame", "cover"):
            return QImage()
        image = local_image(event.get(kind))
        if image.isNull() and kind == "frame" and self.cache_key is not None and self.key(event) == self.cache_key:
            image = self.image
        return image

    def action(self, event, mid, action, kind, parent):
        if kind not in ("frame", "cover") or action not in ("save", "copy"):
            return "图片操作无效。"
        image = self.image_for(event, kind)
        if image.isNull():
            return "这张图片已不可用，请重新选择事件。"
        if action == "copy":
            QGuiApplication.clipboard().setImage(image)
            return ""
        stamp = round(event["at"] * 1000)
        name = f"{mid[:6]}-{stamp//60000:02d}m{stamp//1000%60:02d}s{stamp%1000:03d}-{'封面' if kind == 'cover' else '关键帧'}.png"
        path, _ = QFileDialog.getSaveFileName(parent, "图片另存为", name, "PNG 图片 (*.png)")
        if not path:
            return "已取消保存。"
        # Write to the exact name confirmed by the native overwrite dialog.
        file = QSaveFile(path)
        if file.open(QIODevice.OpenModeFlag.WriteOnly) and image.save(file, "PNG") and file.commit():
            return ""
        return "图片保存失败，请检查位置和可用空间。"
