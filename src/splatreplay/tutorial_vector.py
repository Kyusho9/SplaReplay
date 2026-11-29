"""Guided original-UI tutorials: high-resolution images with native vector annotations.

All screenshots are bundled teaching assets. Playback never accesses OBS or
credentials; the camera and cursor are rendered at the actual window resolution.
"""
from __future__ import annotations

from dataclasses import dataclass
from collections import OrderedDict
import json
import math
import sys
from pathlib import Path

from PySide6.QtCore import QElapsedTimer, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QSizePolicy, QWidget

from .ui_theme import theme_colors, watch_theme


@dataclass(frozen=True)
class Action:
    kind: str
    heading: str
    instruction: str


@dataclass(frozen=True)
class Tutorial:
    title: str
    caption: str
    actions: tuple[Action, ...]


TUTORIALS = (
    Tutorial("连接 OBS", "在 OBS 开启连接，再把连接信息填入回放助手。", (
        Action("server", "OBS · 开启连接", "OBS「工具 → WebSocket 服务器设置」中开启服务器。"),
        Action("server_auth", "OBS · 连接信息", "保留身份认证；端口与密码用于下一步连接回放助手。"),
        Action("credentials", "回放助手 · 连接 OBS", "在回放助手填入 OBS 的端口与密码。"),
        Action("connect", "回放助手 · 读取游戏源", "检测连接后，回放助手会读取 OBS 中的场景和游戏源。"),
    )),
    Tutorial("接入游戏画面", "已有游戏画面时，直接在回放助手选择，无须重复创建。", (
        Action("capture_type", "OBS · 接入采集卡", "还没有游戏源时，在 OBS 添加视频采集设备。已有画面可跳到最后一步。"),
        Action("capture", "OBS · 接入采集卡", "为采集卡创建来源；此版本入口为「采集卡设备 → 创建新源」。"),
        Action("capture_device", "OBS · 确认游戏输入", "选择自己的采集卡；设备名称是示例，主机开机后应出现游戏画面。"),
        Action("source", "回放助手 · 关联 OBS 画面", "选择对应的原始游戏源和实时场景；OBS 中新增或改名的项目会自动同步。"),
    )),
    Tutorial("自动准备回放", "由回放助手建立回放场景、媒体源和配置脚本。", (
        Action("idle", "OBS · 停止输出后准备", "自动准备需要 OBS 空闲：先停止直播、录制与回放缓冲。"),
        Action("prepare", "回放助手 · 自动配置 OBS", "自动准备会建立回放场景和媒体源；如提示重开 OBS，重开后继续检查。"),
    )),
    Tutorial("加载脚本并检查", "首次加载生成的脚本；已有匹配脚本时无需重复添加。", (
        Action("script", "回放助手 · 找到生成的脚本", "打开脚本所在文件夹，下一步将这个 .lua 文件添加到 OBS。"),
        Action("load_script", "OBS · 加载回退脚本", "在 OBS「工具 → 脚本」点击 ＋，选择回放助手生成的脚本。"),
        Action("script_file", "OBS · 加载回退脚本", "加载生成的 .lua 文件；它会在连接异常时恢复游戏画面与声音。"),
        Action("verify", "回放助手 · 实际检查", "确认游戏画面和声音正常后，在回放助手重新检查。"),
    )),
    Tutorial("完成配置", "准备完成后即可使用。", ()),
)


# These workflows use different OBS source names or a native desktop dialog.
WINDOWS_GUIDE = {
    "credentials": ("填入 OBS 的端口和密码，可将密码保存到 Windows 凭据管理器。",
                    ("服务器地址和端口", "WebSocket 密码", "保存到 Windows 凭据管理器")),
    "capture_type": ("在 OBS 的来源列表点击 ＋，选择「视频采集设备」。已有游戏源可直接选用。",
                     ("来源", "＋ 添加来源", "视频采集设备")),
    "capture": ("选择「新建」，为游戏采集卡命名并确定。",
                ("视频采集设备", "新建 · 输入来源名称", "确定")),
    "capture_device": ("在视频采集设备属性的「设备」中选择采集卡，确认出现游戏画面。",
                       ("属性 · 视频采集设备", "设备 · 选择采集卡", "预览游戏画面")),
    "script": ("打开脚本所在文件夹，在文件资源管理器中确认生成的 .lua 脚本。",
               ("打开脚本所在文件夹", "文件资源管理器", "确认 .lua 脚本名称")),
    "script_file": ("在 Windows 文件选择窗口打开生成的 .lua 脚本，然后回到助手检查。",
                    ("选择脚本所在文件夹", "选择生成的 .lua 文件", "打开")),
}


BG = "#121622"
CARD = "#1d2435"
FIELD = "#293249"
LINE = "#414d68"
TEXT = "#f4f6ff"
MUTED = "#bdc4d8"


def _ease(value):
    value = max(0.0, min(1.0, value))
    return value * value * value * (value * (value * 6.0 - 15.0) + 10.0)


class VectorTutorialCanvas(QWidget):
    """Original-UI walkthrough with deterministic seeking for visual inspection.

    ``set_running`` expresses playback intent; a hidden canvas never has a live
    timer.  Pausing and hiding retain the position. ``seek_ms`` pauses playback,
    whereas ``go_action`` keeps the current playback intent.
    """

    changed = Signal()
    action_finished = Signal()
    sequence_finished = Signal()
    action_duration_ms = 7000

    def __init__(self, parent=None, *, manifest_path=None):
        super().__init__(parent)
        self.manifest_path = Path(manifest_path) if manifest_path else Path(__file__).parent / "assets/tutorial_ui/manifest.json"
        self._scenes = self._read_manifest()
        self._overview = False
        self._slideshow_mode = False
        self._slide_opacity = 1.
        self._image_key = None
        self._image = QImage()
        self._pictures = OrderedDict()
        self._step = 0
        self._position = 0
        self._wanted = False
        self._clock = QElapsedTimer()
        self._last_action = 0
        self._selected_action = None
        self._action_complete = False
        self._sequence_mode = False
        self._sequence_complete = False
        self._timer = QTimer(self)
        self._timer.setInterval(16)  # Smooth camera motion, only while visible.
        self._timer.timeout.connect(self._tick)
        self.setMinimumSize(280, 220)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self.setAccessibleName("配置向导原界面操作示范")
        self.set_step(0)
        self._theme_binding = watch_theme(self, self.update)

    @property
    def position_ms(self):
        elapsed = self._clock.elapsed() if self._timer.isActive() and self._clock.isValid() else 0
        if self._selected_action is not None:
            start = self._selected_action*self.action_duration_ms
            return min(start+self.action_duration_ms-1, max(start, self._position+elapsed))
        if self._sequence_mode:
            # A new shot becomes visible on the same tick that publishes its
            # caption. Reading elapsed time between ticks must not get ahead.
            return min(self.duration_ms-1, (self._last_action+1)*self.action_duration_ms-1,
                       max(0, self._position+elapsed))
        return (self._position + elapsed) % self.duration_ms

    @property
    def duration_ms(self):
        return max(1, self.action_count) * self.action_duration_ms

    @property
    def running(self):
        return self._timer.isActive()

    @property
    def action_complete(self):
        return self._action_complete

    @property
    def sequence_complete(self):
        return self._sequence_complete

    @property
    def current_action(self):
        return self.position_ms // self.action_duration_ms

    @property
    def action_count(self):
        return len(TUTORIALS[self._step].actions)

    @property
    def instruction(self):
        if not self.action_count:
            return self.step_caption
        return str(self.scene.get("instruction") or TUTORIALS[self._step].actions[self.current_action].instruction)

    @property
    def step_title(self):
        return TUTORIALS[self._step].title

    @property
    def step_caption(self):
        return TUTORIALS[self._step].caption

    def set_step(self, index):
        if type(index) is not int or not 0 <= index < len(TUTORIALS):
            raise ValueError("教程步骤必须为 0–4")
        self._step = index
        self._selected_action = None
        self._action_complete = False
        self._sequence_mode = False
        self._sequence_complete = False
        self._overview = False
        self._position = 0
        self._last_action = 0
        self._clock.restart()
        self._announce()

    def set_running(self, running):
        self._wanted = bool(running)
        self._sync_timer()

    def _sync_timer(self):
        should_run = self._wanted and self.isVisible() and bool(self.action_count)
        if should_run and not self.running:
            self._clock.restart()
            self._timer.start()
            self.changed.emit()
        elif not should_run and self.running:
            self._position = self.position_ms
            self._timer.stop()
            self.changed.emit()

    def restart(self):
        self._position = (self._selected_action or 0)*self.action_duration_ms
        self._action_complete = False
        self._sequence_complete = False
        self._clock.restart()
        self._last_action = 0
        self._announce()

    def seek_ms(self, milliseconds):
        self.set_running(False)
        self._selected_action = None
        self._action_complete = False
        self._sequence_mode = False
        self._sequence_complete = False
        self._position = max(0, int(milliseconds)) % self.duration_ms
        self._clock.restart()
        self._last_action = self.current_action
        self._announce()

    def go_action(self, delta):
        if not self.action_count:
            return
        index = self.current_action
        self._selected_action = None
        self._action_complete = False
        self._sequence_mode = False
        self._sequence_complete = False
        self._position = ((index + int(delta)) % self.action_count) * self.action_duration_ms
        self._clock.restart()
        self._last_action = self.current_action
        self._announce()

    def select_action(self, index):
        """Bind one carousel item; playback cannot cross into another caption."""
        self.set_running(False)
        if not self.action_count:
            return
        self._sequence_mode = False
        self._sequence_complete = False
        self._selected_action = int(index) % self.action_count
        self._position = self._selected_action*self.action_duration_ms
        self._last_action = self._selected_action
        self._action_complete = False
        self._clock.restart()
        self._announce()

    def play_sequence(self, start_action=0):
        """Cue one continuous walkthrough. The parent decides when to run it."""
        self.set_running(False)
        self._selected_action = None
        self._sequence_mode = True
        self._sequence_complete = False
        self._action_complete = False
        self._position = (int(start_action) % max(1, self.action_count))*self.action_duration_ms
        self._last_action = self._position // self.action_duration_ms
        self._clock.restart()
        self._announce()

    def _announce(self):
        self.setAccessibleDescription(self.instruction)
        self.update()
        self.changed.emit()

    def _tick(self):
        if self._sequence_mode:
            index = min(self.duration_ms-1, self._position+self._clock.elapsed()) // self.action_duration_ms
            if index != self._last_action:
                self._last_action = index
                self._announce()
        if self._sequence_mode and not self._sequence_complete and self._position+self._clock.elapsed() >= self.duration_ms:
            self.set_running(False)
            self._sequence_complete = True
            self.update()
            self.sequence_finished.emit()
            return
        if self._selected_action is not None:
            end = (self._selected_action+1)*self.action_duration_ms
            if not self._action_complete and self._position+self._clock.elapsed() >= end:
                self.set_running(False)
                self._action_complete = True
                self.update()
                # A subscriber may select/restart synchronously. Do not touch
                # its new clock or completion state after emitting.
                self.action_finished.emit()
                return
        if self.current_action != self._last_action:
            self._last_action = self.current_action
            self._announce()
        else:
            self.update()

    def showEvent(self, event):
        super().showEvent(event)
        self._sync_timer()

    def hideEvent(self, event):
        self._sync_timer()
        super().hideEvent(event)

    @property
    def scene(self):
        return self._scene_at(self.current_action)

    def _scene_at(self, index):
        if not self.action_count:
            return {}
        kind = TUTORIALS[self._step].actions[index].kind
        scene = self._scenes.get(kind, {})
        if sys.platform == "win32" and kind in WINDOWS_GUIDE:
            instruction, steps = WINDOWS_GUIDE[kind]
            return {**scene, "instruction": instruction, "windows_steps": steps}
        return scene

    @property
    def overview(self):
        return self._overview

    def set_slideshow_mode(self, enabled):
        self._slideshow_mode = bool(enabled)
        self.update()

    @property
    def slide_opacity(self):
        return self._slide_opacity

    def set_slide_opacity(self, value):
        self._slide_opacity = max(0., min(1., float(value)))
        self.update()

    def set_overview(self, enabled):
        self._overview = bool(enabled)
        self._announce()

    def _read_manifest(self):
        try:
            manifest = json.loads(self.manifest_path.read_text(encoding="utf-8"))
            return {action["kind"]: action for tutorial in manifest["tutorials"]
                    for action in tutorial["actions"] if isinstance(action.get("kind"), str)}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return {}

    def _picture_for(self, scene, phase):
        name = scene.get("image", "")
        for variant in scene.get("variants", []):
            if phase >= variant.get("at", 1):
                name = variant.get("image", name)
        if not isinstance(name, str) or not name:
            return QImage(), ""
        if name not in self._pictures:
            picture = QImage()
            try:
                path = (self.manifest_path.parent / name).resolve()
                if path.is_relative_to(self.manifest_path.parent.resolve()):
                    picture = QImage(str(path))
                    picture.setDevicePixelRatio(1.)
            except (OSError, ValueError):
                pass
            self._pictures[name] = picture
            # A few full-resolution screenshots, rather than every tutorial
            # image decoded into memory at once.
            if len(self._pictures) > 4:
                self._pictures.popitem(last=False)
        self._pictures.move_to_end(name)
        return self._pictures[name], name

    def _picture(self, phase):
        self._image, self._image_key = self._picture_for(self.scene, phase)
        return self._image

    @staticmethod
    def _fit(source, area):
        scale = min(area.width()/source.width(), area.height()/source.height())
        width, height = source.width()*scale, source.height()*scale
        return QRectF(area.center().x()-width/2, area.center().y()-height/2, width, height)

    @staticmethod
    def _interpolate(first, second, progress):
        return QRectF(first.x()+(second.x()-first.x())*progress,
                      first.y()+(second.y()-first.y())*progress,
                      first.width()+(second.width()-first.width())*progress,
                      first.height()+(second.height()-first.height())*progress)

    @staticmethod
    def _focus_rect(scene, picture, area):
        bounds = QRectF(picture.rect())
        try:
            focus = QRectF(*scene["focus"])
            if focus.isEmpty() or not bounds.contains(focus):
                focus = bounds
        except (KeyError, TypeError):
            focus = bounds
        ratio = area.width()/max(1., area.height())
        width = max(focus.width(), focus.height()*ratio)
        height = width/ratio
        if width <= bounds.width() and height <= bounds.height():
            left = max(0., min(bounds.width()-width, focus.center().x()-width/2))
            top = max(0., min(bounds.height()-height, focus.center().y()-height/2))
            focus = QRectF(left, top, width, height)
        return focus

    @staticmethod
    def _same_stage(first, second):
        return bool(first.get("stage")) and first.get("stage") == second.get("stage")

    def camera_rect(self, area, phase):
        picture = self._picture(phase)
        if picture.isNull():
            return QRectF(0, 0, 1, 1)
        bounds = QRectF(picture.rect())
        if self._overview:
            return bounds
        focus = self._focus_rect(self.scene, picture, area)
        if self.current_action == 0:
            # Establish the window once, then stay inside the workflow.
            return self._interpolate(bounds, focus, _ease((phase-.04)/.22))
        previous = self._scene_at(self.current_action-1)
        if self._same_stage(previous, self.scene):
            previous_image, _ = self._picture_for(previous, 1.)
            if previous_image.size() == picture.size():
                start = self._focus_rect(previous, previous_image, area)
                return self._interpolate(start, focus, _ease(phase/.22))
        # A different window enters at a readable scale. No repeated zoom
        # all the way out between every click; the renderer dissolves windows.
        return self._interpolate(self._interpolate(focus, bounds, .08), focus, _ease(phase/.20))

    def _target_rect(self, phase):
        target = QRectF(*self.scene["target"])
        if self.current_action and not self._overview:
            previous = self._scene_at(self.current_action-1)
            if self._same_stage(previous, self.scene):
                target = self._interpolate(QRectF(*previous["target"]), target, _ease(phase/.22))
        return target

    @staticmethod
    def _font(size=15, bold=False):
        font = QFont("Microsoft YaHei UI" if sys.platform == "win32" else "PingFang SC")
        font.setPixelSize(size)
        font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
        return font

    def _text(self, painter, rect, text, *, size=15, color=TEXT, bold=False, center=False):
        painter.setPen(QColor(color))
        painter.setFont(self._font(size, bold))
        flags = Qt.AlignmentFlag.AlignVCenter | Qt.TextFlag.TextWordWrap
        flags |= Qt.AlignmentFlag.AlignHCenter if center else Qt.AlignmentFlag.AlignLeft
        painter.drawText(rect, flags, text)

    @staticmethod
    def _box(painter, rect, color, border=None, radius=8):
        painter.setPen(QPen(QColor(border), 1.2) if border else Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawRoundedRect(rect, radius, radius)

    def _cursor(self, painter, target, phase, click):
        move = _ease((phase-.28)/.22)
        position = target + QPointF(-52*(1-move), 28*(1-move))
        painter.save()
        painter.setOpacity(painter.opacity() * _ease((phase-.25)/.1) * (1-_ease((phase-.72)/.08)))
        if click and .55 <= phase <= .72:
            pulse = (phase-.55)/.17
            color = QColor(theme_colors(dark=True)["accent"])
            color.setAlphaF((1-pulse)*.85)
            painter.setPen(QPen(color, 2))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawEllipse(target, 7+pulse*19, 7+pulse*19)
        painter.translate(position)
        shape = QPolygonF([QPointF(0, 0), QPointF(0, 20), QPointF(5, 15), QPointF(10, 24),
                           QPointF(14, 22), QPointF(9, 13), QPointF(17, 13)])
        painter.setPen(QPen(QColor(BG), 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap,
                            Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(QColor(TEXT))
        painter.drawPolygon(shape)
        painter.restore()

    @staticmethod
    def _map_rect(rect, camera, destination):
        scale = destination.width()/camera.width()
        return QRectF(destination.x()+(rect.x()-camera.x())*scale,
                      destination.y()+(rect.y()-camera.y())*scale,
                      rect.width()*scale, rect.height()*scale)

    @staticmethod
    def _spotlight(painter, destination, target, intensity=1.):
        """Feathered dimming outside the target; no outlined highlight box."""
        painter.save()
        painter.setClipRect(destination, Qt.ClipOperation.IntersectClip)
        for feather in range(14):
            spread = 5+feather*1.15
            outside = QPainterPath()
            outside.addRect(destination)
            outside.addRoundedRect(target.adjusted(-spread, -spread, spread, spread), 8+feather, 8+feather)
            outside.setFillRule(Qt.FillRule.OddEvenFill)
            painter.fillPath(outside, QColor(5, 8, 18, round(14*intensity)))
        painter.restore()

    def _draw_scene(self, painter, scene, phase, area, camera, *, current=False):
        picture, _ = self._picture_for(scene, phase)
        if picture.isNull():
            return
        destination = self._fit(camera, area)
        painter.drawImage(destination, picture, camera)
        # Soften screenshot-state changes (typing/button press) as well.
        for variant in reversed(scene.get("variants", [])):
            at = variant.get("at", 1.)
            if at <= phase < at+.045:
                before, _ = self._picture_for(scene, at-.001)
                painter.save()
                painter.setOpacity(painter.opacity()*(1-_ease((phase-at)/.045)))
                painter.drawImage(destination, before, camera)
                painter.restore()
                break
        try:
            target = self._target_rect(phase) if current else QRectF(*scene["target"])
            target = self._map_rect(target, camera, destination)
            intensity = 1.
            if current and self.current_action and not self._overview:
                previous = self._scene_at(self.current_action-1)
                if self._same_stage(previous, scene):
                    # While the camera travels, relax the dimming so that
                    # intermediate controls do not become accidental targets.
                    intensity -= .75*math.sin(math.pi*_ease(phase/.22))
            self._spotlight(painter, destination, target, intensity)
            if current and not self._overview:
                cursor = target.center()
                if "cursor" in scene:
                    point = QRectF(*scene["cursor"], 1, 1)
                    cursor = self._map_rect(point, camera, destination).topLeft()
                self._cursor(painter, cursor, phase, bool(scene.get("click", True)))
        except (KeyError, TypeError):
            pass

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        colors = theme_colors()
        self._box(painter, QRectF(self.rect()), colors["surface"], radius=10)
        painter.setOpacity(self._slide_opacity)
        if not self.action_count:
            painter.end()
            return
        phase = self.position_ms % self.action_duration_ms / self.action_duration_ms
        area = QRectF(10, 36, self.width()-20, self.height()-52)
        heading = self.scene.get("heading", TUTORIALS[self._step].actions[self.current_action].heading)
        self._text(painter, QRectF(12, 5, self.width()-114, 26), heading, size=14, color=colors["muted"])
        steps = self.scene.get("windows_steps")
        label = ("Windows 示例" if steps else "macOS 图示") if sys.platform == "win32" else "教学示例"
        self._text(painter, QRectF(self.width()-104, 5, 92, 26), label, size=14, color=colors["info"], center=True)
        if steps:
            row_height = min(46., area.height() / 3 - 5.)
            top = area.center().y() - (3 * row_height + 10) / 2
            active = min(2, int(phase * 3))
            for index, text in enumerate(steps):
                row = QRectF(area.left()+12, top + index*(row_height+5), area.width()-24, row_height)
                self._box(painter, row, colors["surface"], colors["accent" if index == active else "border"])
                self._text(painter, row.adjusted(12, 0, -8, 0), text, color=colors["text"], bold=index == active)
        elif self._picture(phase).isNull():
            self._text(painter, area.adjusted(14, 0, -14, 0), "示范资源暂不可用，请按照下方步骤操作。", color=colors["text"], center=True)
        else:
            camera = self.camera_rect(area, phase)
            painter.save()
            painter.setClipRect(area)
            previous = self._scene_at(self.current_action-1) if self.current_action else None
            crossfade = (previous and not previous.get("windows_steps") and not self._overview and phase < .14
                         and not self._same_stage(previous, self.scene))
            if crossfade:
                old_image, _ = self._picture_for(previous, 1.)
                if not old_image.isNull():
                    old_camera = self._focus_rect(previous, old_image, area)
                    self._draw_scene(painter, previous, 1., area, old_camera)
                    painter.setOpacity(painter.opacity()*_ease(phase/.14))
                    # Cover the previous window's letterbox bars too.
                    painter.fillRect(area, QColor(colors["surface"]))
            self._draw_scene(painter, self.scene, phase, area, camera, current=True)
            painter.restore()
        if not self._slideshow_mode:
            track = QRectF(12, self.height()-9, self.width()-24, 3)
            self._box(painter, track, colors["border"], radius=1.5)
            progress = self.position_ms/self.duration_ms
            self._box(painter, QRectF(track.x(), track.y(), max(2., track.width()*progress), track.height()),
                      colors["accent"], radius=1.5)
        painter.end()
