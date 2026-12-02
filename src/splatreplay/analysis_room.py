"""Native workspace and local clock bridge for the interactive battle analysis."""
from __future__ import annotations

import json
from pathlib import Path

from PySide6.QtCore import QFile, QIODevice, QObject, QRunnable, QThreadPool, Qt, QUrl, Signal, Slot
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QLabel, QStackedWidget, QVBoxLayout, QWidget

from .battle_room_data import room_match, upgrade_room_evidence
from .battle_attribution import RECORD_TYPE, number, valid_choice
from .clips import append_event
from .event_still import EventStill
from .ui_theme import CONTROL_GAP, ROW_GAP, SECTION_GAP, theme_colors

ASSETS = Path(__file__).with_name("assets") / "battle_room"


def _web_appearance(dark):
    colors = theme_colors(dark)
    css = {
        "--control-gap": f"{CONTROL_GAP}px", "--row-gap": f"{ROW_GAP}px", "--section-gap": f"{SECTION_GAP}px",
        "--brand-accent": colors["accent"], "--brand-accent-text": colors["accent_text"],
        "--brand-on-accent": colors["on_accent"],
        "--brand-accent-fill": colors["accent_fill"], "--brand-accent-soft": colors["accent_soft"],
        "--brand-accent-border": colors["accent_border"], "--brand-accent-glow": colors["accent"] + "38",
        "--border-focus": colors["nav_focus"],
        "--bracket-bg": colors["accent"] + "20", "--bracket-border": colors["accent"] + "8a",
    }
    for key in ("primary_fill", "primary_hover", "primary_pressed", "primary_ink",
                "primary_focus", "primary_disabled_bg", "primary_border", "primary_hover_border", "primary_pressed_border"):
        css["--" + key.replace("_", "-")] = colors[key]
    return {"css": css}


class _Loaded(QObject):
    finished = Signal(int, object, str)
    upgraded = Signal(int)


class _BuildRoom(QRunnable):
    def __init__(self, token, group, scan, folder, cfg, artwork_pack, upgrade):
        super().__init__()
        self.token, self.group, self.scan, self.folder, self.cfg = token, group, scan, folder, cfg
        self.signals = _Loaded()
        self.upgrade = upgrade
        self.artwork_pack = artwork_pack

    def run(self):
        try:
            data = room_match(self.group, self.scan, self.folder, window=self.cfg.multikill_window,
                              artwork_pack=self.artwork_pack, clip_settings=self.cfg)
        except (ValueError, TypeError, OSError, KeyError, RuntimeError) as error:
            self.signals.finished.emit(self.token, None, str(error))
        else:
            self.signals.finished.emit(self.token, data, "")
            if self.upgrade:
                try:
                    if upgrade_room_evidence(self.group, self.scan, self.folder,
                                             include_badges=bool(self.artwork_pack and
                                                                 (self.artwork_pack / "badges").is_dir())):
                        self.signals.upgraded.emit(self.token)
                except (OSError, ValueError, KeyError):
                    # A disconnected archive drive can still have a usable journal.
                    pass


class _CursorBridge(QObject):
    hoverFrame = Signal(int, int, str, int)
    previewSourceLost = Signal(str, str, int, str)
    stillReady = Signal(str, str, int, str)

    def __init__(self, room):
        super().__init__(room)
        self.room = room

    @Slot(str, str, int)
    def cursor(self, mid, generation, ms):
        self.room.receive_cursor(mid, generation, ms)

    @Slot(str, str)
    def workspaceFrame(self, mid, generation):
        room = self.room
        if (room.active and not room._closed and room._ready and
                mid == room._loaded_id == room.mid and generation == str(room._generation)):
            room.frame_presented.emit()

    @Slot(str, str, int)
    def library(self, mid, generation, ms):
        if self.room.receive_cursor(mid, generation, ms):
            self.room.open_vault.emit()

    @Slot(str, str, int, result=bool)
    def eventMedia(self, mid, generation, index):
        return self.room.open_event_media(mid, generation, index)

    @Slot(str, str, int, str, "QVariantMap", result=bool)
    def eventStillMedia(self, mid, generation, index, kind, rect):
        if self.room.handoff:
            return self.room.handoff.open_card(mid, generation, index, -1, -1, rect, still_kind=kind)
        return self.room.open_event_media(mid, generation, index)

    @Slot(str, str, int, str, "QVariantMap", result=str)
    def assignEvent(self, mid, generation, index, choice, view):
        return self.room.assign_event(mid, generation, index, choice, view)

    @Slot(str, str, int)
    def requestStill(self, mid, generation, index):
        event = self.room.current_event(mid, generation, index)
        if event:
            self.room.stills.request(mid, generation, index, event)

    @Slot(str, str, int, str, str, result=str)
    def stillAction(self, mid, generation, index, action, kind):
        event = self.room.current_event(mid, generation, index)
        return self.room.stills.action(event, mid, action, kind, self.room) if event else "事件已切换，请重新选择。"

    @Slot(str, str, int, int, bool, int)
    def hoverLoop(self, mid, generation, index, token, active, offset):
        if self.room.handoff:
            self.room.handoff.request_loop(mid, generation, index, token, active, offset)

    @Slot(str, str, int, int, bool, float, bool, int)
    def dockClock(self, mid, generation, token, position, playing, rate, active, volume):
        if self.room.handoff:
            self.room.handoff.sync_dock(mid, generation, token, position, playing, rate, active, volume)

    @Slot(str, str, int)
    def previewVolume(self, mid, generation, level):
        handoff = self.room.handoff
        if handoff and handoff._valid_room(mid, generation):
            handoff.loop.set_volume(level)

    @Slot(str, str, int, int, int, "QVariantMap", result=bool)
    def eventLoopMedia(self, mid, generation, index, token, offset, rect):
        if self.room.handoff:
            return self.room.handoff.open_card(mid, generation, index, token, offset, rect)
        return self.room.open_event_media(mid, generation, index)


class AnalysisRoom(QWidget):
    open_vault = Signal()
    frame_presented = Signal()

    def __init__(self, panel, window):
        super().__init__(window)
        from .room_chrome import _ChromeButton
        from .workspace_heading import WorkspaceHeading
        self.panel = panel
        self.setAccessibleName("对战分析室")
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.header = WorkspaceHeading(self)
        self.header.matchChosen.connect(self.select_match)
        self.return_button = _ChromeButton("回放资料库", "arrow_left", variant="subtle", parent=self)
        self.return_button.setAccessibleName("返回回放资料库")
        self.return_button.setToolTip("返回回放资料库")
        self.return_button.clicked.connect(self._return_to_vault)
        self.stack = QStackedWidget()
        self.status = QLabel("有对局记录后，可在这里查看交手经过。")
        self.status.setWordWrap(True)
        self.status.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.stack.addWidget(self.status)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)
        self.header.add_page_action(2, self.return_button)
        layout.addWidget(self.header)
        self.header.set_page(2)
        layout.addWidget(self.stack, 1)
        self.web = None
        self.mid, self.position_ms = "", 0
        self.active = False
        self._play_when_ready = False
        self._closed = False
        self._token = 0
        self._generation = 0
        self._key = self._data = None
        self._source = None
        self._ready = False
        self.handoff = None
        self.stills = EventStill(self)
        self._attribution_view = None
        self._jobs = {}
        self._upgrades = set()
        self._window = window
        self._items = ()
        self._locked_id = ""
        self._loaded_id = ""
        self.refresh_theme()

    def location(self):
        return self.mid, self.position_ms

    def _return_to_vault(self):
        if not self._ready or not self.web or not self.handoff:
            self.open_vault.emit()
            return
        generation = self._generation

        def opened(started):
            if not started and not self._closed and self.active and generation == self._generation:
                self.open_vault.emit()

        self.web.page().runJavaScript("Boolean(window.CometUI?.openCurrentPreview?.())", 0, opened)

    def activate(self, mid="", position_ms=0, playing=False):
        self.active = True
        self._play_when_ready = playing
        self._generation += 1
        if mid:
            self.mid, self.position_ms = mid, max(0, int(position_ms))
        self.refresh()
        self.setFocus(Qt.FocusReason.OtherFocusReason)
        if self._ready and self._loaded_id == self.mid:
            self._restore_cursor()
            self._focus_timeline()

    def keyPressEvent(self, event):
        if (self.active and self.mid and not self._ready and event.key() == Qt.Key.Key_Space
                and event.modifiers() == Qt.KeyboardModifier.NoModifier):
            if not event.isAutoRepeat():
                self._play_when_ready = not self._play_when_ready
            event.accept()
            return
        super().keyPressEvent(event)

    def _focus_timeline(self):
        self.web.setFocus(Qt.FocusReason.OtherFocusReason)
        self.web.page().runJavaScript("document.getElementById('overview-track')?.focus({preventScroll:true})")

    def deactivate(self, final_position=None):
        self.active = False
        self._play_when_ready = False
        self._generation += 1
        if not self.web or not self._ready:
            return
        mid, generation, stored = self.mid, self._generation, self.position_ms

        def stopped(value):
            if self._closed or self.active or generation != self._generation or mid != self.mid:
                return
            if isinstance(value, (float, int)) and value >= 0 and self.position_ms == stored:
                self.position_ms = round(value)
                if final_position:
                    final_position(mid, self.position_ms)

        self.web.page().runJavaScript(
            "(() => {const ui=window.CometUI;if (!ui) return -1;ui.pause();ui.dismissHover?.();"
            "return Math.round(ui.getState().time*1000)})()",
            0, stopped)

    def select_match(self, mid):
        if not self.active or not mid or mid == self.mid or not any(key == mid for key, _ in self._items):
            return
        self.mid, self.position_ms = mid, 0
        self._play_when_ready = False
        self._attribution_view = None
        self.refresh()

    def refresh(self):
        if self._closed or not self.active:
            return
        scan = self.panel.overview_history
        archive = self.panel.groups
        # The current live match is not a source of opponent intelligence while it is being played.
        state = self._window._monitor_state
        self._locked_id = (state.get("match_id") if state.get("connected") and
                           state.get("phase") in {"starting", "in_match", "active", "match_active", "match_start"} else "")
        groups = [g for g in archive if g.match_id != self._locked_id and (g.clips or g.photos)]
        items = tuple((g.match_id, g.overview_title or g.label) for g in groups)
        group = next((g for g in groups if g.match_id == self.mid), None)
        if group is None and groups:
            group = groups[0]
            self.mid, self.position_ms = group.match_id, 0
        self._items = items
        self.header.set_matches(items, self.mid, bool(items))
        if not group:
            self.mid, self.position_ms = "", 0
            if self._key is not None:
                if self.handoff:
                    self.handoff.stop_loop()
                self._token += 1
                self._generation += 1
                self._key = self._data = None
                self._source = None
                self._ready = False
                if self.web:
                    self.web.page().runJavaScript("window.CometUI?.pause()")
            self.status.setText("对局结束后，可在这里查看交手经过。" if self._locked_id else "有对局记录后，可在这里查看交手经过。")
            self.stack.setCurrentWidget(self.status)
            return
        cfg = self._window.cfg
        timing = (cfg.multikill_window, cfg.highlight_pre_roll, cfg.death_pre_roll, cfg.post_roll)
        artwork_pack = cfg.path(cfg.artwork_pack_path) if cfg.artwork_pack_path else None
        source = (self.panel.directory, group.match_id, scan, id(group), timing, artwork_pack)
        if self._source == source:
            return
        self._source = source
        # Other matches can be saving while this archive is being explored. A
        # fresh directory scan should not reset focus, playback or scroll here.
        report = scan.analyses.get(self.mid, {}) if scan else {}
        media = tuple((entry.clip_id, entry.path, entry.available, entry.duration_ms,
                       entry.clip.estimated_start, entry.clip.superseded_by) for entry in group.clips)
        full = next((entry for entry in group.clips if entry.available and entry.clip.kind == "full_match"), None)
        anchor = full or next((entry for entry in group.clips if entry.available), None)
        epoch = (anchor.clip.source_epoch if anchor else None) or report.get("source_epoch") or ""
        score_file = self.panel.directory / "cache" / "battle-scores" / epoch / (self.mid + ".json")
        game_dir = getattr(scan, "analysis_dirs", {}).get(self.mid)
        stamps = []
        for file in (score_file, game_dir / "player-art.json" if game_dir else None):
            try:
                stamps.append(file.stat().st_mtime_ns if file else None)
            except OSError:
                stamps.append(None)
        key = (self.panel.directory, group.match_id, timing, artwork_pack, media, group.photos, report,
               scan.events.get(self.mid, []) if scan else [], scan.story_signals.get(self.mid, []) if scan else [], stamps)
        if self._key == key:
            return
        if self.handoff:
            self.handoff.stop_loop()
        self._key, self._data, self._ready = key, None, False
        self.stills.reset()
        self._token += 1
        self._generation += 1
        self.status.setText("正在读取本局战况…")
        self.stack.setCurrentWidget(self.status)
        upgrade = (game_dir, self.mid, epoch, full.path if full else None, bool(artwork_pack and
                                                                              (artwork_pack / "badges").is_dir()))
        task = _BuildRoom(self._token, group, scan, self.panel.directory, cfg, artwork_pack,
                          bool((game_dir or full) and upgrade not in self._upgrades))
        if game_dir or full:
            self._upgrades.add(upgrade)
        task.signals.finished.connect(self._receive_data)
        task.signals.upgraded.connect(self._upgraded)
        self._jobs[self._token] = task
        QThreadPool.globalInstance().start(task)

    @Slot(int)
    def _upgraded(self, token):
        if not self._closed and token == self._token:
            self._source = self._key = None
            self.refresh()

    @Slot(int, object, str)
    def _receive_data(self, token, data, error):
        self._jobs.pop(token, None)
        if self._closed or token != self._token:
            return
        if data is None:
            self.status.setText("无法读取本局战况。" + error)
            self.stack.setCurrentWidget(self.status)
            self.frame_presented.emit()
            return
        self._data = data
        self.position_ms = min(self.position_ms, round(data["duration"] * 1000))
        self._create_web()
        from PySide6.QtWebEngineCore import QWebEngineScript
        page = self.web.page()
        scripts = page.scripts()
        scripts.clear()
        boot = QWebEngineScript()
        boot.setName("SplaReplay match and local review clock")
        boot.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        boot.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentCreation)
        session = {"matchId": self.mid, "generation": str(self._generation), "positionMs": self.position_ms, "dark": self.dark}
        session["visuals"] = self._window.cfg.analysis_visuals()
        session["appearance"] = _web_appearance(self.dark)
        # This is script source injected directly into Qt, never interpolated into HTML markup.
        boot.setSourceCode("window.battleMatch=" + json.dumps(data, allow_nan=False) +
                           ";window.SplaRoomSession=" + json.dumps(session) + ";\n" + self._channel_js)
        scripts.insert(boot)
        url = QUrl.fromLocalFile(str(ASSETS / "comets.html"))
        url.setQuery(f"match={self._token}")
        self.web.load(url)

    def _create_web(self):
        if self.web:
            return
        from PySide6.QtWebChannel import QWebChannel
        from PySide6.QtWebEngineCore import QWebEngineSettings
        from PySide6.QtWebEngineWidgets import QWebEngineView
        self.web = QWebEngineView(self.stack)
        self.web.setAccessibleName("对战分析室星轨")
        self.web.setContextMenuPolicy(Qt.ContextMenuPolicy.NoContextMenu)
        self.web.settings().setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        self.web.settings().setAttribute(QWebEngineSettings.WebAttribute.JavascriptCanOpenWindows, False)
        page = self.web.page()
        page.setAudioMuted(True)
        page.setBackgroundColor(QColor(theme_colors()["window"]))
        self.channel = QWebChannel(page)
        self.bridge = _CursorBridge(self)
        self.stills.picture.connect(self.bridge.stillReady)
        self.channel.registerObject("localReview", self.bridge)
        page.setWebChannel(self.channel)
        file = QFile(":/qtwebchannel/qwebchannel.js")
        if not file.open(QIODevice.OpenModeFlag.ReadOnly):
            raise RuntimeError("无法打开 Qt 本地时间轴通信组件")
        self._channel_js = bytes(file.readAll()).decode("utf-8") + """
new QWebChannel(qt.webChannelTransport, channel => {
  const bridge = channel.objects.localReview;
  window.SplaEvidenceBridge = bridge;
  bridge.stillReady.connect((mid, generation, index, url) => {
    if (mid === window.SplaRoomSession.matchId && generation === String(window.SplaRoomSession.generation))
      window.CometUI?.setStill?.(index, url);
  });
  bridge.hoverFrame.connect((token, index, image, offset) => {
    window.CometUI?.setHoverFrame?.(token, index, image, offset);
  });
  bridge.previewSourceLost.connect((matchId, generation, token, mediaId) => {
    window.dispatchEvent(new CustomEvent('spla-preview-source-lost',
      {detail:{matchId, generation, token, mediaId, sourceIndex:-1}}));
  });
  window.addEventListener('spla-hover-loop', e => {
    const d = e.detail;
    if (d && Number.isInteger(d.sourceIndex) && Number.isInteger(d.token))
      bridge.hoverLoop(d.matchId, String(d.generation), d.sourceIndex, d.token, !!d.active,
                       Number.isInteger(d.requestedOffsetMs) ? d.requestedOffsetMs : -1);
  });
  window.addEventListener('spla-dock-clock', e => {
    const d = e.detail;
    if (d && Number.isInteger(d.token) && Number.isFinite(d.positionMs) && Number.isFinite(d.rate))
      bridge.dockClock(d.matchId, String(d.generation), d.token, Math.round(d.positionMs), !!d.playing,
                       d.rate, !!d.active, Math.round(d.volume || 0));
  });
  window.addEventListener('spla-preview-volume', e => {
    const d = e.detail;
    if (d && Number.isFinite(d.volume))
      bridge.previewVolume(d.matchId, String(d.generation), Math.round(d.volume));
  });
  for (const [name, method] of [['spla-review-cursor','cursor'],['spla-open-library','library']]) {
    window.addEventListener(name, e => {
      const d = e.detail;
      if (d && Number.isFinite(d.positionMs)) bridge[method](d.matchId, String(d.generation), Math.round(d.positionMs));
    });
  }
  window.addEventListener('spla-open-event-media', e => {
    const d = e.detail;
    if (!d || !Number.isInteger(d.sourceIndex)) return;
    const done = opened => {
      if (!opened) window.dispatchEvent(new CustomEvent('spla-event-media-unavailable', {detail:d}));
    };
    if (d.rect && typeof d.stillKind === 'string')
      bridge.eventStillMedia(d.matchId, String(d.generation), d.sourceIndex, d.stillKind, d.rect, done);
    else if (d.rect && Number.isInteger(d.previewToken))
      bridge.eventLoopMedia(d.matchId, String(d.generation), d.sourceIndex, d.previewToken,
                            Number.isInteger(d.offsetMs) ? d.offsetMs : -1, d.rect, done);
    else bridge.eventMedia(d.matchId, String(d.generation), d.sourceIndex, done);
  });
  window.dispatchEvent(new Event('spla-evidence-ready'));
});"""
        self.web.loadFinished.connect(self._loaded)
        self.stack.addWidget(self.web)

    def _loaded(self, ok):
        if self._closed or self.web.url().query() != f"match={self._token}" or not self._data:
            return
        if not ok:
            self.status.setText("无法载入星轨视图。")
            self.frame_presented.emit()
            return
        token = self._token

        def initialized(ready):
            if self._closed or self._token != token:
                return
            self._ready = bool(ready)
            if not ready:
                self.status.setText("星轨视图未能启动。可在回放资料库查看本局录像。")
                self.stack.setCurrentWidget(self.status)
                self.frame_presented.emit()
                return
            self._loaded_id = self.mid
            focus_timeline = self.active and self.hasFocus()
            self.stack.setCurrentWidget(self.web)
            self._restore_cursor()
            if focus_timeline:
                self._focus_timeline()
            saved = self._attribution_view
            if saved and saved[0] == self.mid:
                _, identity, choice, view = saved
                event = next((e for e in self._data["events"] if e.get("attributionKey") == identity), {})
                if event.get("manualAttribution", "") == ("" if choice == "reset" else choice):
                    self._attribution_view = None
                    script = "window.CometUI?.restoreAttribution(...%s)" % json.dumps([identity, view], allow_nan=False)
                    self.web.page().runJavaScript(script)
            self.refresh_visuals()
            if self.handoff:
                self.handoff.room_ready()

        self.web.page().runJavaScript("typeof window.CometUI?.setPositionMs === 'function'", 0, initialized)

    def _restore_cursor(self):
        if self.web and self._ready:
            play = "window.CometUI?.togglePlay();" if self.active and self._play_when_ready else ""
            self._play_when_ready = False
            self.web.page().runJavaScript(
                f"window.SplaRoomSession.generation='{self._generation}';" + self._theme_script() +
                f"window.CometUI?.setPositionMs({self.position_ms});" + play + """
                (() => {
                  const {matchId, generation} = window.SplaRoomSession;
                  const report = () => requestAnimationFrame(() => requestAnimationFrame(() =>
                    window.SplaEvidenceBridge?.workspaceFrame(matchId, generation)));
                  if (window.SplaEvidenceBridge) report();
                  else window.addEventListener('spla-evidence-ready', report, {once:true});
                })()""")

    def receive_cursor(self, mid, generation, ms):
        if not self.active or not self._ready or mid != self.mid or generation != str(self._generation) or not self._data:
            return False
        self.position_ms = max(0, min(ms, round(self._data["duration"] * 1000)))
        return True

    def current_event(self, mid, generation, index):
        events = (self._data or {}).get("events", [])
        if (not self._closed and self.active and mid == self.mid and mid != self._locked_id
                and generation == str(self._generation) and 0 <= index < len(events)):
            return events[index]
        return None

    def assign_event(self, mid, generation, index, choice, view):
        event = self.current_event(mid, generation, index)
        if not event or not event.get("editableAttribution") or not valid_choice(event["kind"], choice):
            return "当前事件不能修改归属。"
        if self.panel._storage_busy or not any(g.match_id == mid and (g.clips or g.photos) for g in self.panel.groups):
            return "对局正在整理或已移除，请稍后重试。"
        if (event.get("manualAttribution") or "reset") == choice:
            return ""
        try:
            append_event(self.panel.directory, RECORD_TYPE, match_id=mid, source_epoch=self._data["sourceEpoch"],
                         encounter_key=event["attributionKey"], choice=choice)
        except (OSError, ValueError):
            return "归属未能保存，请检查回放资料库位置。"
        # Retain only review controls, never a video command or a path from the browser.
        saved = {k: v for k, v in view.items() if k in ("focus", "scope", "viewMode") and isinstance(v, str)}
        saved.update({k: v for k, v in view.items() if k in ("time", "scroll", "speed") and number(v)})
        if "time" in saved:
            self.position_ms = min(max(round(saved["time"] * 1000), 0), round(self._data["duration"] * 1000))
        self._attribution_view = mid, event["attributionKey"], choice, saved
        if self.panel._loading:
            self.panel._refresh_pending = True
        else:
            self.panel.refresh_library()
        return ""

    def open_event_media(self, mid, generation, index):
        from .match_history import MediaTarget

        if not self.active or not self._ready or mid != self.mid or generation != str(self._generation):
            return False
        events = (self._data or {}).get("events", [])
        if mid == self._locked_id or not 0 <= index < len(events):
            return False
        event = events[index]
        if not event.get("mediaId"):
            return False
        target = MediaTarget(mid, event["mediaId"], event["mediaOffsetMs"])
        if not self.panel.locate_overview_media(target):
            return False
        self.position_ms = round(event["at"] * 1000)
        self._window.desktop_shell.show_located_media()
        return True

    def refresh_visuals(self):
        if self.web and self._ready:
            options = json.dumps(self._window.cfg.analysis_visuals(), allow_nan=False)
            self.web.page().runJavaScript(f"window.CometUI?.setVisuals({options})")

    def _theme_script(self):
        appearance = json.dumps(_web_appearance(self.dark))
        return f"window.applyRoomAppearance?.({appearance});window.CometUI?.setTheme('{self.theme}');"

    def refresh_theme(self):
        self.dark = QColor(theme_colors()["window"]).lightness() < 128
        self.theme = "dark" if self.dark else "light"
        self.header.refresh_theme()
        self.return_button.apply_theme(theme_colors())
        if self.web:
            self.web.page().setBackgroundColor(QColor(theme_colors()["window"]))
            self.web.page().runJavaScript(self._theme_script())

    def shutdown(self):
        self._closed = True
        self.stills.reset()
        self._token += 1
        if self.web:
            self.web.stop()
