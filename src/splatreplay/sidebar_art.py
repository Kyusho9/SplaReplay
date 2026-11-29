"""The navigation rail's artwork follows confirmed player loadouts."""
import numpy as np
from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
from PySide6.QtGui import QImage, QLinearGradient, QPainter, QPixmap
from PySide6.QtWidgets import QSizePolicy, QWidget

def sidebar_weapon(history, groups, selected_id, live):
    """Prefer the browsed match, then the most recent confirmed self weapon by wall time."""
    known = dict(getattr(history, "self_weapons", {}))
    dates = {group.match_id: group.created_at for group in groups}
    for mid, report in getattr(history, "analyses", {}).items():
        if mid in known:
            continue
        player = next((p for p in report.get("players", ()) if isinstance(p, dict)
                       and p.get("self") and isinstance(p.get("main_weapon"), str)), None)
        if player:
            known[mid] = (dates.get(mid) or 0, player["main_weapon"])
    if live and live.get("match_id") and live.get("name"):
        known[live["match_id"]] = (live.get("recorded_at") or 0, live["name"])
    if selected_id in known:
        return known[selected_id][1]
    return max(known.values(), default=(0, ""))[1]


class SidebarArtwork(QWidget):
    def __init__(self, parent, slot):
        super().__init__(parent)
        self.slot = slot
        slot.installEventFilter(self)
        parent.installEventFilter(self)
        self.lower()
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        self._source = None
        self.pixmap = QPixmap()
        self.is_weapon = False
        self._detail = QRectF()
        self._fade_key = None
        self._faded_artwork = QPixmap()

    def set_artwork(self, path, *, weapon=False):
        source = path, weapon
        if self._source == source:
            return
        self._source = source
        sprite = QPixmap(str(path)) if path else QPixmap()
        self.is_weapon = weapon and not sprite.isNull()
        self.pixmap = sprite
        if self.is_weapon:
            alpha = sprite.toImage().convertToFormat(QImage.Format.Format_Alpha8)
            pixels = np.frombuffer(alpha.constBits(), np.uint8).reshape(alpha.height(), alpha.bytesPerLine())
            y, x = np.nonzero(pixels[:, :alpha.width()] > 96)
            if x.size:
                # Center on the mass of the kit: long barrels and transparent padding must not pull
                # a charger's receiver or a roller's head out of the detail crop.
                width = max(1., min(np.ptp(x) * .70, max(np.ptp(x), np.ptp(y)) * .53))
                self._detail = QRectF(0, 0, width, width)
                self._detail.moveCenter(QPointF(float(x.mean()), float(y.mean())))
            else:
                self._detail = QRectF(sprite.rect())
        self.update()

    def _artwork_for_slot(self, target, slot):
        # Apply the mask to the artwork itself so both sidebar themes show through.
        scale = self.pixmap.height() / target.height()
        top = (slot.y() - target.y()) * scale
        bottom = top + slot.height() * scale
        fade_out = min(84. / slot.height(), .2)
        key = (self.pixmap.cacheKey(), top, bottom, fade_out)
        if key != self._fade_key:
            mask = QLinearGradient(0, top, 0, bottom)
            mask.setColorAt(0, Qt.GlobalColor.transparent if self.is_weapon else Qt.GlobalColor.black)
            if self.is_weapon:
                mask.setColorAt(min(60. / slot.height(), .12), Qt.GlobalColor.black)
            mask.setColorAt(1 - fade_out, Qt.GlobalColor.black)
            mask.setColorAt(1, Qt.GlobalColor.transparent)
            self._faded_artwork = self.pixmap.copy()
            painter = QPainter(self._faded_artwork)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_DestinationIn)
            painter.fillRect(self._faded_artwork.rect(), mask)
            painter.end()
            self._fade_key = key
        return self._faded_artwork

    def eventFilter(self, watched, event):
        if event.type() in (QEvent.Type.Resize, QEvent.Type.Move, QEvent.Type.Show):
            self.setGeometry(self.parentWidget().rect())
            self.update()
        return False

    def paintEvent(self, event):
        slot = self.slot.geometry()
        if self.pixmap.isNull() or slot.width() < 2 or slot.height() < 64:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setOpacity(.36)
        source = QRectF(self.pixmap.rect())
        if self.is_weapon:
            # Zoom around the core of the weapon, painting the full sprite underneath the rail mask.
            zoom = slot.width() / self._detail.width()
            center = self._detail.center()
            target = QRectF(self.width() * .5 - center.x() * zoom,
                            slot.y() + slot.height() * .76 - center.y() * zoom,
                            source.width() * zoom, source.height() * zoom)
        else:
            width = self.width() * 2.35
            height = width * source.height() / source.width()
            target = QRectF(self.width() * .53 - width * .58,
                            slot.y() + max(0., slot.height() - height) * .82, width, height)
        painter.drawPixmap(target, self._artwork_for_slot(target, slot), source)
        painter.end()
