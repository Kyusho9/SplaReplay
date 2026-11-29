from __future__ import annotations

import math

from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import (
    QColor,
    QFont,
    QFontMetrics,
    QKeyEvent,
    QMouseEvent,
    QPainter,
    QPalette,
    QPen,
    QPolygonF,
)
from PySide6.QtWidgets import QSizePolicy, QWidget

_KIND_TEXT = {
    "kill": "击杀",
    "death": "阵亡",
    "wipe_ally": "我方团灭",
    "wipe_enemy": "敌方团灭",
}
_TICK_STEPS = (5, 10, 15, 20, 30, 60, 120, 300)


def _fmt_time(seconds: float) -> str:
    total = max(0, int(round(seconds)))
    return f"{total // 60}:{total % 60:02d}"


def _dist_seg(px: float, py: float, x1: float, y1: float, x2: float, y2: float) -> float:
    dx, dy = x2 - x1, y2 - y1
    if dx == 0.0 and dy == 0.0:
        return math.hypot(px - x1, py - y1)
    t = max(0.0, min(1.0, ((px - x1) * dx + (py - y1) * dy) / (dx * dx + dy * dy)))
    return math.hypot(px - (x1 + t * dx), py - (y1 + t * dy))


class BattleChart(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._duration = 0.0
        self._lanes: list[dict] = []
        self._events: list[dict] = []
        self._rivals: dict[str, dict] = {}
        self._rival_tags = []
        self._self_idx = 0
        self._unknown_deaths = 0
        self._hover_idx: int | None = None
        self._selected_idx: int | None = None
        self._using_keyboard = False
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setAccessibleName("对局亮点时间线")

    def sizeHint(self) -> QSize:
        rows = max(5, len(self._lanes))
        return QSize(560, 110 + rows * 38)

    def minimumSizeHint(self) -> QSize:
        return QSize(360, self.sizeHint().height())

    def set_story(self, story: dict | None) -> None:
        self._lanes, self._events, self._rivals, self._rival_tags = [], [], {}, []
        self._duration, self._self_idx, self._unknown_deaths = 0.0, 0, 0
        self._hover_idx = self._selected_idx = None
        if isinstance(story, dict):
            self._load_story(story)
        self.updateGeometry()
        self.update()

    def _load_story(self, story: dict) -> None:
        raw_rivals = [r for r in (story.get("rivals") or []) if isinstance(r, dict)]
        self._rival_tags = raw_rivals
        self._rivals = {str(r["id"]): r for r in raw_rivals if r.get("id") is not None}
        for raw in story.get("lanes") or []:
            if not isinstance(raw, dict):
                continue
            lid = str(raw.get("id", len(self._lanes)))
            rival = self._rivals.get(lid, {})
            label = str(raw.get("label") or rival.get("label") or rival.get("name") or lid)
            self._lanes.append({"id": lid, "label": label, "weapon": str(raw.get("weapon") or "")})
        idx_map = {lane["id"]: i for i, lane in enumerate(self._lanes)}
        self._self_idx = idx_map.get("self", 0)
        self._unknown_deaths = max(0, int(story.get("unknown_deaths") or 0))
        events: list[dict] = []
        max_at = 0.0
        for raw in story.get("events") or []:
            if not isinstance(raw, dict):
                continue
            at = max(0.0, float(raw.get("at") or 0.0))
            max_at = max(max_at, at)
            kind = str(raw.get("kind") or "")
            src = idx_map.get(str(raw["from"])) if raw.get("from") is not None else None
            dst = idx_map.get(str(raw["to"])) if raw.get("to") is not None else None
            opp = idx_map.get(str(raw["opponent"])) if raw.get("opponent") is not None else None
            unknown = False
            if kind == "kill":
                src = self._self_idx if src is None else src
                dst = opp if dst is None else dst
            elif kind == "death":
                src = opp if src is None else src
                dst = self._self_idx if dst is None else dst
                unknown = src is None and not raw.get("environment")
            tags = [str(t) for t in (raw.get("tags") or []) if str(t).strip()]
            events.append({
                "at": at, "kind": kind, "src": src, "dst": dst, "unknown": unknown,
                "label": str(raw.get("label") or ""), "tags": tags,
            })
        events.sort(key=lambda e: e["at"])
        self._events = events
        self._duration = max(float(story.get("duration") or 0.0), max_at, 1.0)

    def _layout(self) -> tuple[QRectF, QRectF, QRectF, float, float]:
        w, h, pad = float(self.width()), float(self.height()), 10.0
        inner_w = max(1.0, w - 2.0 * pad)
        label_w = min(136.0, max(98.0, inner_w * 0.27))
        legend = QRectF(pad, 6.0, inner_w, 22.0)
        plot_l = pad + label_w + 8.0
        plot_r = max(plot_l + 40.0, w - pad - 6.0)
        detail_h, axis_h, plot_t = 40.0, 20.0, 34.0
        plot_b = max(plot_t + 60.0, h - pad - detail_h - axis_h - 4.0)
        plot = QRectF(plot_l, plot_t, plot_r - plot_l, plot_b - plot_t)
        detail = QRectF(pad, plot_b + axis_h + 4.0, inner_w, detail_h)
        lane_h = plot.height() / max(1, len(self._lanes))
        return legend, plot, detail, label_w, lane_h

    def _event_geom(self, ev: dict, plot: QRectF, lane_h: float) -> tuple[str, float, float, float]:
        ratio = max(0.0, min(self._duration, ev["at"])) / self._duration
        x = plot.left() + ratio * plot.width()
        def lane_y(i):
            return plot.top() + (i + 0.5) * lane_h
        if ev["kind"] in ("wipe_ally", "wipe_enemy"):
            return "wipe", x, plot.top(), plot.bottom()
        if ev["unknown"]:
            y = lane_y(self._self_idx)
            return "unknown", x, y, y
        if ev["src"] is not None and ev["dst"] is not None and ev["src"] != ev["dst"]:
            return "directed", x, lane_y(ev["src"]), lane_y(ev["dst"])
        row = ev["dst"] if ev["dst"] is not None else (ev["src"] if ev["src"] is not None else self._self_idx)
        y = lane_y(row)
        return "point", x, y, y

    def _hit_test(self, pos: QPointF) -> int | None:
        if not self._lanes or not self._events:
            return None
        _, plot, _, _, lane_h = self._layout()
        best_idx, best_score = None, 15.0
        for idx, ev in enumerate(self._events):
            shape, x, y1, y2 = self._event_geom(ev, plot, lane_h)
            dist = _dist_seg(pos.x(), pos.y(), x, y1, x, y2)
            score = dist + (3.0 if shape == "wipe" else 0.0)
            if dist <= 14.0 and score < best_score:
                best_idx, best_score = idx, score
        return best_idx

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        hit = self._hit_test(event.position())
        _, plot, _, _, lane_height = self._layout()
        pos = event.position()
        lane = int((pos.y()-plot.top())//lane_height) if lane_height else -1
        tip = ""
        if pos.x() < plot.left() and plot.top() <= pos.y() < plot.bottom() and 0 <= lane < len(self._lanes):
            row = self._lanes[lane]
            tip = " · ".join(t for t in (row["label"], row["weapon"]) if t)
        elif hit is not None:
            row = self._events[hit]
            tip = " · ".join([_fmt_time(row["at"]), row["label"], *row["tags"]])
        if tip != self.toolTip():
            self.setToolTip(tip)
        if hit != self._hover_idx:
            self._hover_idx = hit
            self.update()
        super().mouseMoveEvent(event)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._using_keyboard = False
            self._selected_idx = self._hit_test(event.position())
            self.setFocus(Qt.FocusReason.MouseFocusReason)
            self.update()
        super().mousePressEvent(event)

    def leaveEvent(self, event) -> None:
        if self._hover_idx is not None:
            self._hover_idx = None
            self.update()
        super().leaveEvent(event)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if not self._events:
            return super().keyPressEvent(event)
        key, count = event.key(), len(self._events)
        cur = self._selected_idx
        if key in (Qt.Key.Key_Right, Qt.Key.Key_Down):
            self._selected_idx = 0 if cur is None else (cur + 1) % count
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Up):
            self._selected_idx = count - 1 if cur is None else (cur - 1) % count
        elif key == Qt.Key.Key_Home:
            self._selected_idx = 0
        elif key == Qt.Key.Key_End:
            self._selected_idx = count - 1
        elif key == Qt.Key.Key_Escape:
            self._selected_idx = None
        else:
            return super().keyPressEvent(event)
        self._using_keyboard = True
        self.update()

    def _theme(self) -> dict[str, QColor]:
        pal = self.palette()
        bg = pal.color(QPalette.ColorRole.Base)
        text = pal.color(QPalette.ColorRole.Text)
        dark = bg.lightness() < 128
        muted = QColor(text)
        muted.setAlpha(165)
        grid = QColor(text)
        grid.setAlpha(34 if dark else 28)
        band = bg.lighter(114) if dark else bg.darker(104)
        panel = bg.lighter(120) if dark else bg.darker(106)
        return {
            "bg": bg, "text": text, "muted": muted, "grid": grid, "band": band, "panel": panel,
            "focus": pal.color(QPalette.ColorRole.Highlight),
            "kill": QColor("#34d399" if dark else "#059669"),
            "death": QColor("#f87171" if dark else "#dc2626"),
            "unknown": QColor("#fbbf24" if dark else "#b45309"),
            "wipe_enemy": QColor("#38bdf8" if dark else "#0284c7"),
            "wipe_ally": QColor("#fb7185" if dark else "#be123c"),
        }

    def paintEvent(self, _event) -> None:
        p = QPainter(self)
        p.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        c = self._theme()
        p.fillRect(self.rect(), c["bg"])
        if not self._lanes:
            p.setPen(c["muted"])
            p.drawText(self.rect(), Qt.AlignmentFlag.AlignCenter, "暂无对局亮点数据")
            return
        legend, plot, detail, label_w, lane_h = self._layout()
        active = self._hover_idx if self._hover_idx is not None else self._selected_idx
        self._draw_legend(p, legend, c)
        self._draw_grid_and_lanes(p, plot, label_w, lane_h, c)
        self._draw_events(p, plot, lane_h, active, c)
        self._draw_detail(p, detail, active, c)
        if self.hasFocus() and self._using_keyboard:
            p.setPen(QPen(c["focus"], 1.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawRoundedRect(QRectF(self.rect()).adjusted(1.0, 1.0, -1.0, -1.0), 4.0, 4.0)

    def _draw_legend(self, p: QPainter, rect: QRectF, c: dict[str, QColor]) -> None:
        small = QFont(self.font())
        small.setPointSizeF(max(8.0, self.font().pointSizeF() - 1.0))
        p.setFont(small)
        fm = QFontMetrics(small)
        items = [
            ("kill", "击杀", c["kill"]), ("death", "阵亡", c["death"]),
            ("unknown", "未知阵亡", c["unknown"]),
            ("wipe_enemy", "敌方团灭", c["wipe_enemy"]), ("wipe_ally", "我方团灭", c["wipe_ally"]),
        ]
        x, cy = rect.left(), rect.center().y()
        for kind, label, col in items:
            w_text = fm.horizontalAdvance(label)
            if x + 16 + w_text > rect.right():
                break
            p.setPen(QPen(col, 1.8))
            if kind == "unknown":
                p.setBrush(c["bg"])
                p.drawEllipse(QPointF(x + 5, cy), 4.5, 4.5)
            elif kind.startswith("wipe"):
                p.setBrush(col)
                dy = 4.0 if kind == "wipe_enemy" else -4.0
                p.drawPolygon(QPolygonF([QPointF(x + 5, cy + dy), QPointF(x + 1, cy - dy), QPointF(x + 9, cy - dy)]))
            else:
                p.drawLine(QPointF(x + 1, cy), QPointF(x + 9, cy))
                p.setBrush(col)
                p.drawEllipse(QPointF(x + 8.5, cy), 2.2, 2.2)
            p.setPen(c["muted"])
            p.drawText(QRectF(x + 14, rect.top(), w_text + 2, rect.height()), Qt.AlignmentFlag.AlignVCenter, label)
            x += 14 + w_text + 10

    def _draw_grid_and_lanes(
        self, p: QPainter, plot: QRectF, label_w: float, lane_h: float, c: dict[str, QColor]
    ) -> None:
        base_f = self.font()
        bold_f = QFont(base_f)
        bold_f.setBold(True)
        sub_f = QFont(base_f)
        sub_f.setPointSizeF(max(7.5, base_f.pointSizeF() - 1.5))
        fm_main, fm_sub = QFontMetrics(base_f), QFontMetrics(sub_f)
        for i, lane in enumerate(self._lanes):
            top = plot.top() + i * lane_h
            if i == self._self_idx or i % 2 == 1:
                band = QColor(c["band"])
                band.setAlpha(190 if i == self._self_idx else 110)
                p.fillRect(QRectF(10.0, top + 1.0, plot.right() - 10.0, lane_h - 2.0), band)
            cy = top + lane_h * 0.5
            p.setPen(QPen(c["grid"], 1.0))
            p.drawLine(QPointF(plot.left(), cy), QPointF(plot.right(), cy))
            avail = int(label_w - 6)
            p.setFont(bold_f if i == self._self_idx else base_f)
            p.setPen(c["text"])
            title = "本人 · " + lane["label"] if i == self._self_idx and lane["label"] != "本人" else lane["label"]
            elide = Qt.TextElideMode.ElideMiddle if i != self._self_idx else Qt.TextElideMode.ElideRight
            name = fm_main.elidedText(title, elide, avail)
            p.drawText(QRectF(12.0, top + 2.0, avail, lane_h * 0.52), Qt.AlignmentFlag.AlignVCenter, name)
            rival = self._rivals.get(lane["id"])
            if rival:
                sub = lane["weapon"] or rival["label"]
            elif i == self._self_idx and self._unknown_deaths:
                sub = f"{lane['weapon']} · 未知{self._unknown_deaths}" if lane["weapon"] else f"未知阵亡 {self._unknown_deaths}"
            else:
                sub = lane["weapon"]
            if sub:
                p.setFont(sub_f)
                p.setPen(c["muted"])
                sub_text = fm_sub.elidedText(sub, Qt.TextElideMode.ElideRight, avail)
                p.drawText(QRectF(12.0, top + lane_h * 0.48, avail, lane_h * 0.48), Qt.AlignmentFlag.AlignVCenter, sub_text)
        step = next((s for s in _TICK_STEPS if (s / self._duration) * plot.width() >= 54.0), _TICK_STEPS[-1])
        ticks = [t for t in range(0, int(self._duration) + 1, step)]
        end = int(round(self._duration))
        if ticks[-1] != end:
            if len(ticks) > 1 and (end-ticks[-1])*plot.width()/self._duration < 46:
                ticks.pop()
            ticks.append(end)
        p.setFont(sub_f)
        for sec in ticks:
            x = plot.left() + (min(self._duration, float(sec)) / self._duration) * plot.width()
            p.setPen(QPen(c["grid"], 1.0, Qt.PenStyle.DotLine))
            p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            p.setPen(c["muted"])
            lbl = _fmt_time(sec)
            tw = fm_sub.horizontalAdvance(lbl)
            lx = max(plot.left(), min(plot.right() - tw, x - tw * 0.5))
            p.drawText(QRectF(lx, plot.bottom() + 2.0, tw + 2, 16.0), Qt.AlignmentFlag.AlignCenter, lbl)

    def _draw_events(
        self, p: QPainter, plot: QRectF, lane_h: float, active: int | None, c: dict[str, QColor]
    ) -> None:
        q_font = QFont(self.font())
        q_font.setPointSizeF(max(7.5, self.font().pointSizeF() - 1.5))
        q_font.setBold(True)
        for idx, ev in enumerate(self._events):
            is_act = idx == active
            shape, x, y1, y2 = self._event_geom(ev, plot, lane_h)
            col = c["unknown"] if ev["unknown"] else c.get(ev["kind"], c["text"])
            if is_act:
                guide = QColor(col)
                guide.setAlpha(80)
                p.setPen(QPen(guide, 1.2, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(x, plot.top()), QPointF(x, plot.bottom()))
            if shape == "wipe":
                p.setPen(QPen(col, 2.2 if is_act else 1.4, Qt.PenStyle.DashLine))
                p.drawLine(QPointF(x, y1 + 5), QPointF(x, y2 - 5))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(col)
                if ev["kind"] == "wipe_enemy":
                    p.drawPolygon(QPolygonF([QPointF(x, y1 + 8), QPointF(x - 5, y1 + 1), QPointF(x + 5, y1 + 1)]))
                else:
                    p.drawPolygon(QPolygonF([QPointF(x, y2 - 8), QPointF(x - 5, y2 - 1), QPointF(x + 5, y2 - 1)]))
            elif shape == "unknown":
                r = 7.5 if is_act else 6.2
                p.setPen(QPen(col, 2.2 if is_act else 1.7))
                p.setBrush(c["bg"])
                p.drawEllipse(QPointF(x, y1), r, r)
                p.setFont(q_font)
                p.setPen(col)
                p.drawText(QRectF(x - r, y1 - r, 2 * r, 2 * r), Qt.AlignmentFlag.AlignCenter, "?")
            elif shape == "directed":
                d = 1.0 if y2 > y1 else -1.0
                tip = y2 - d * 4.0
                p.setPen(QPen(col, 2.5 if is_act else 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                p.drawLine(QPointF(x, y1 + d * 3.0), QPointF(x, tip - d * 5.0))
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(col)
                p.drawEllipse(QPointF(x, y1), 3.4 if is_act else 2.6, 3.4 if is_act else 2.6)
                p.drawPolygon(QPolygonF([QPointF(x, tip), QPointF(x - 4.2, tip - d * 6.8), QPointF(x + 4.2, tip - d * 6.8)]))
            else:
                p.setPen(Qt.PenStyle.NoPen)
                p.setBrush(col)
                r = 5.0 if is_act else 3.8
                p.drawEllipse(QPointF(x, y1), r, r)

    def _draw_detail(self, p: QPainter, rect: QRectF, active: int | None, c: dict[str, QColor]) -> None:
        p.setPen(QPen(c["grid"], 1.0))
        p.setBrush(c["panel"])
        p.drawRoundedRect(rect, 6.0, 6.0)
        sub_f = QFont(self.font())
        sub_f.setPointSizeF(max(8.0, self.font().pointSizeF() - 1.0))
        fm_m, fm_s = QFontMetrics(self.font()), QFontMetrics(sub_f)
        avail = int(rect.width() - 16)
        if active is not None and 0 <= active < len(self._events):
            ev = self._events[active]
            kind = "未知阵亡" if ev["unknown"] else _KIND_TEXT.get(ev["kind"], ev["kind"])
            parts = [_fmt_time(ev["at"]), kind]
            if ev["src"] is not None and ev["dst"] is not None and ev["src"] != ev["dst"]:
                parts.append(f"{self._lanes[ev['src']]['label']} → {self._lanes[ev['dst']]['label']}")
            if ev["label"]:
                parts.append(ev["label"])
            line1 = " · ".join(parts)
            line2 = " / ".join(ev["tags"]) if ev["tags"] else "使用 ←/→ 方向键切换事件，Esc 取消选中"
        else:
            kills = sum(1 for e in self._events if e["kind"] == "kill")
            deaths = sum(1 for e in self._events if e["kind"] == "death")
            parts = [f"时长 {_fmt_time(self._duration)}", f"击杀 {kills}", f"阵亡 {deaths}"]
            if self._unknown_deaths:
                parts.append(f"未知阵亡 {self._unknown_deaths}")
            line1 = " · ".join(parts)
            rivals = [f"{r['label']} · {r['name']}" for r in self._rival_tags]
            line2 = ("对手：" + "，".join(rivals)) if rivals else "悬停或按 ←/→ 查看事件详情"
        p.setFont(self.font())
        p.setPen(c["text"])
        p.drawText(QRectF(rect.left() + 8, rect.top() + 2, avail, 19), Qt.AlignmentFlag.AlignVCenter, fm_m.elidedText(line1, Qt.TextElideMode.ElideRight, avail))
        p.setFont(sub_f)
        p.setPen(c["muted"])
        p.drawText(QRectF(rect.left() + 8, rect.top() + 20, avail, 18), Qt.AlignmentFlag.AlignVCenter, fm_s.elidedText(line2, Qt.TextElideMode.ElideRight, avail))


def render_report_charts(report):
    """Render the desktop layout at both breakpoints and in both system palettes."""
    import json
    from PySide6.QtCore import QIODevice, QSaveFile
    from PySide6.QtSvg import QSvgGenerator
    from PySide6.QtWidgets import QApplication
    from .battle_story import story_for_display
    from .ui_theme import themed_palette
    app = QApplication.instance() or QApplication([])
    for i, match in enumerate(json.loads(report.read_text(encoding="utf-8"))["matches"], 1):
        if not match.get("story"):
            continue
        widget = BattleChart()
        widget.setFont(app.font())
        widget.set_story(story_for_display(match["story"], match.get("players", ())))
        for suffix, width, dark in (("", 900, False), ("-dark", 900, True),
                                    ("-narrow", 410, False), ("-dark-narrow", 410, True)):
            widget.setPalette(themed_palette(dark))
            widget.ensurePolished()
            height = widget.heightForWidth(width) if widget.hasHeightForWidth() else widget.sizeHint().height()
            widget.resize(width, height)
            destination = QSaveFile(str(report.with_name(f"timeline-{i}{suffix}.svg")))
            if not destination.open(QIODevice.OpenModeFlag.WriteOnly):
                raise OSError(destination.errorString())
            output = QSvgGenerator()
            output.setOutputDevice(destination)
            output.setResolution(widget.logicalDpiX())
            output.setSize(widget.size())
            output.setViewBox(widget.rect())
            output.setTitle("本人及四位对手的交手时间图")
            widget.render(output)
            if not destination.commit():
                raise OSError(destination.errorString())


if __name__ == "__main__":
    from pathlib import Path
    import sys
    render_report_charts(Path(sys.argv[1]))
