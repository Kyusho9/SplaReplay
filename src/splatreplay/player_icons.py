"""Small original vector-style player icons, rendered at multiple resolutions."""
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF


def icon(name, color=None, size=24, *, selected_color=None, disabled_color=None):
    if color is None:
        from .ui_theme import theme_colors
        color = theme_colors()["text"]
    return _render_icon(name, color, size, selected_color, disabled_color)


def _heart_path():
    path = QPainterPath()
    path.moveTo(12.0, 20.2)
    path.cubicTo(6.4, 16.2, 3.2, 13.2, 3.2, 9.6)
    path.cubicTo(3.2, 5.2, 8.6, 3.6, 12.0, 7.2)
    path.cubicTo(15.4, 3.6, 20.8, 5.2, 20.8, 9.6)
    path.cubicTo(20.8, 13.2, 17.6, 16.2, 12.0, 20.2)
    path.closeSubpath()
    return path


def _render_pixmap(name, color, size, scale):
    image = QPixmap(size * scale, size * scale)
    image.fill(Qt.GlobalColor.transparent)
    p = QPainter(image)
    p.setRenderHint(QPainter.RenderHint.Antialiasing)
    p.scale(size * scale / 24, size * scale / 24)
    ink = QColor(color)
    p.setPen(QPen(ink, 1.8, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    p.setBrush(ink)

    def polygon(points):
        p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in points]))

    if name == "play":
        polygon([(7, 4), (20, 12), (7, 20)])
    elif name == "pause":
        p.drawRoundedRect(QRectF(6, 4, 4, 16), .8, .8)
        p.drawRoundedRect(QRectF(14, 4, 4, 16), .8, .8)
    elif name in {"previous", "next"}:
        if name == "previous":
            p.translate(24, 0)
            p.scale(-1, 1)
        polygon([(3, 5), (13, 12), (3, 19)])
        polygon([(12, 5), (21, 12), (12, 19)])
    elif name in {"volume", "muted"}:
        polygon([(3, 9), (7, 9), (12, 5), (12, 19), (7, 15), (3, 15)])
        p.setBrush(Qt.BrushStyle.NoBrush)
        if name == "volume":
            p.drawArc(QRectF(10, 6, 10, 12), -60 * 16, 120 * 16)
            p.drawArc(QRectF(9, 2, 14, 20), -60 * 16, 120 * 16)
        else:
            p.drawLine(16, 9, 22, 15)
            p.drawLine(16, 15, 22, 9)
    elif name.startswith("loop"):
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(4, 4, 16, 16), 30 * 16, 145 * 16)
        p.drawArc(QRectF(4, 4, 16, 16), 210 * 16, 145 * 16)
        polygon([(18, 2), (21, 7), (16, 7)])
        polygon([(6, 22), (3, 17), (8, 17)])
        if name == "loop_clip":
            p.drawRoundedRect(QRectF(9, 9, 6, 6), 1, 1)
        elif name == "loop_range":
            p.drawLine(9, 9, 9, 15)
            p.drawLine(15, 9, 15, 15)
            p.drawLine(9, 12, 15, 12)
    elif name == "refresh":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(4, 4, 16, 16), 17 * 16, 310 * 16)
        p.drawLine(QPointF(20., 4.5), QPointF(20., 10.))
        p.drawLine(QPointF(20., 10.), QPointF(14.5, 10.))
    elif name == "keyboard":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(3, 6, 18, 12), 2.2, 2.2)
        p.drawLine(QPointF(8, 14), QPointF(16, 14))
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ink)
        for key_x in (7.0, 10.5, 14.0, 17.0):
            p.drawEllipse(QPointF(key_x, 10.0), 0.95, 0.95)
    elif name == "speed":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(3, 4, 18, 18), 0, 180 * 16)
        p.drawLine(4, 19, 20, 19)
        p.drawLine(12, 15, 17, 8)
        p.setBrush(ink)
        p.drawEllipse(QPointF(12, 15), 1.5, 1.5)
    elif name == "fit":
        p.setBrush(Qt.BrushStyle.NoBrush)
        for x, y, sx, sy in ((3, 4, 1, 1), (21, 4, -1, 1), (3, 20, 1, -1), (21, 20, -1, -1)):
            p.drawLine(x, y, x + sx * 5, y)
            p.drawLine(x, y, x, y + sy * 4)
    elif name == "trash":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(6, 7, 12, 14), 1, 1)
        p.drawLine(4, 6, 20, 6)
        p.drawLine(9, 3, 15, 3)
        p.drawLine(10, 10, 10, 18)
        p.drawLine(14, 10, 14, 18)
    elif name == "folder":
        p.setBrush(Qt.BrushStyle.NoBrush)
        polygon([(3, 7), (3, 4), (10, 4), (12, 7), (21, 7), (21, 20), (3, 20)])
    elif name == "locate":
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QRectF(6, 6, 12, 12))
        for a, b, c, d in ((12, 2, 12, 7), (12, 17, 12, 22), (2, 12, 7, 12), (17, 12, 22, 12)):
            p.drawLine(a, b, c, d)
    elif name in {"heart_outline", "heart"}:
        p.setPen(QPen(ink, 2.0, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawPath(_heart_path())
    elif name == "heart_filled":
        p.setPen(QPen(ink, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(ink)
        p.drawPath(_heart_path())
    elif name in {"busy", "pending"}:
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(ink)
        for cx in (6.0, 12.0, 18.0):
            p.drawEllipse(QPointF(cx, 12.0), 1.9, 1.9)
    elif name == "close":
        p.setPen(QPen(ink, 2.2, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawLine(QPointF(6.5, 6.5), QPointF(17.5, 17.5))
        p.drawLine(QPointF(17.5, 6.5), QPointF(6.5, 17.5))
    else:
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawRoundedRect(QRectF(4, 4, 16, 16), 2, 2)
        p.drawLine(8, 9, 16, 9)
        p.drawLine(8, 15, 16, 15)
    p.end()
    image.setDevicePixelRatio(scale)
    return image


@lru_cache(maxsize=256)
def _render_icon(name, color, size, selected_color, disabled_color):
    result = QIcon()
    for scale in (1, 2):
        result.addPixmap(_render_pixmap(name, color, size, scale), QIcon.Mode.Normal, QIcon.State.Off)
        if selected_color is not None:
            result.addPixmap(_render_pixmap(name, selected_color, size, scale), QIcon.Mode.Selected, QIcon.State.Off)
        if disabled_color is not None:
            result.addPixmap(_render_pixmap(name, disabled_color, size, scale), QIcon.Mode.Disabled, QIcon.State.Off)
    return result
