"""Lightweight, read-only OBS inventory on one persistent background connection."""
from __future__ import annotations

import copy
import threading

from PySide6.QtCore import QThread, Qt, Signal


UUID_ROLE = Qt.ItemDataRole.UserRole + 1
MISSING_ROLE = Qt.ItemDataRole.UserRole + 2


def sync_combo(combo, options, *, preferred=None):
    """Preserve identity, including missing choices; never silently pick a replacement."""
    previous = (str(combo.currentData() or ""), str(combo.currentData(UUID_ROLE) or ""),
                bool(combo.currentData(MISSING_ROLE)))
    name, uuid, _missing = previous if preferred is None else (preferred, "", False)
    selected = next((row for row in options if uuid and row.get("uuid") == uuid), None)
    if selected is None:
        selected = next((row for row in options if row["name"] == name and
                         (not uuid or not row.get("uuid"))), None)
    blocked = combo.blockSignals(True)
    try:
        combo.clear()
        if selected is None:
            combo.addItem(f"已缺失 · {name}" if name else "请选择…", name)
            combo.setItemData(0, uuid, UUID_ROLE)
            combo.setItemData(0, bool(name), MISSING_ROLE)
        for row in options:
            combo.addItem(row.get("label", row["name"]), row["name"])
            index = combo.count()-1
            combo.setItemData(index, row.get("uuid", ""), UUID_ROLE)
            combo.setItemData(index, False, MISSING_ROLE)
            combo.setItemData(index, row.get("label", row["name"]), Qt.ItemDataRole.ToolTipRole)
        combo.setCurrentIndex(combo.findData(selected["name"]) if selected else 0)
        combo.setToolTip(combo.currentText())
    finally:
        combo.blockSignals(blocked)
    current = (str(combo.currentData() or ""), str(combo.currentData(UUID_ROLE) or ""),
               bool(combo.currentData(MISSING_ROLE)))
    # Learning a UUID for the same name is metadata, not a changed mapping.
    return previous[0] != current[0] or previous[2] != current[2]


def choice_available(combo, options):
    name, uuid = combo.currentData(), combo.currentData(UUID_ROLE)
    if not name:
        return False
    return any((row.get("uuid") == uuid if uuid and row.get("uuid") else row["name"] == name)
               for row in options)


def scene_options(inventory):
    uuids = {row["sceneName"]: row.get("sceneUuid", "") for row in inventory.get("scene_details", [])}
    return [{"name": name, "uuid": uuids.get(name, "")} for name in inventory.get("scenes", [])]


def inventory_signature(result):
    inventory = result.get("inventory", {})
    sources = [(row.get("inputName", ""), row.get("inputUuid", ""),
                row.get("unversionedInputKind", row.get("inputKind", ""))) for row in inventory.get("inputs", [])]
    options = [(row.get("name", ""), row.get("uuid", "")) for row in result.get("source_options", [])]
    scenes = [(row["name"], row["uuid"]) for row in scene_options(inventory)]
    return tuple(sorted(sources)), tuple(sorted(options)), tuple(sorted(scenes))


def source_options(inputs, cfg):
    audio_kinds = {"coreaudio_input_capture", "coreaudio_output_capture", "wasapi_input_capture",
                   "wasapi_output_capture", "pulse_input_capture", "pulse_output_capture", "alsa_input_capture"}
    options = []
    for row in inputs:
        name = row.get("inputName", "")
        kind = row.get("unversionedInputKind", row.get("inputKind", ""))
        if name and kind not in audio_kinds and name not in {cfg.media_input, cfg.overlay_input} and not name.startswith("SplaReplay "):
            options.append({"name": name, "label": name, "kind": kind, "uuid": row.get("inputUuid", "")})
    return options


def read_inventory(client, cfg):
    scenes = client.request("GetSceneList")
    inputs = client.request("GetInputList").get("inputs", [])
    return {"inventory": {"scenes": [row["sceneName"] for row in scenes.get("scenes", [])],
                          "scene_details": scenes.get("scenes", []), "inputs": inputs,
                          "current_scene": scenes.get("currentProgramSceneName", "")},
            "source_options": source_options(inputs, cfg)}


class InventoryWatcher(QThread):
    updated = Signal(int, dict)
    unavailable = Signal(int, str)

    def __init__(self, cfg, password, generation, parent=None, *, interval=1.5):
        super().__init__(parent)
        self.cfg = copy.deepcopy(cfg)
        self.password = password
        self.generation = generation
        self.interval = interval
        self._lock = threading.Lock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._paused = False

    def configure(self, cfg, generation, *, paused=False):
        with self._lock:
            self.cfg = copy.deepcopy(cfg)
            self.generation = generation
            self._paused = paused
        self._wake.set()

    def refresh_now(self):
        self._wake.set()

    def stop(self):
        self._stop.set()
        self._wake.set()

    def run(self):
        from .obs import OBSClient
        from .gui import safe_error
        client, delay, failures = None, 0.0, 0
        try:
            while not self._stop.is_set():
                self._wake.wait(delay)
                self._wake.clear()
                if self._stop.is_set():
                    break
                with self._lock:
                    cfg, generation, paused = copy.deepcopy(self.cfg), self.generation, self._paused
                if paused:
                    delay = self.interval
                    continue
                try:
                    if client is None:
                        client = OBSClient(cfg.obs_host, cfg.obs_port, self.password or None,
                                           timeout=2.0, event_subscriptions=0)
                        client.connect()
                    snapshot = read_inventory(client, cfg)
                    if not self._stop.is_set():
                        self.updated.emit(generation, snapshot)
                    failures, delay = 0, self.interval
                except Exception as error:
                    if not self._stop.is_set():
                        self.unavailable.emit(generation, safe_error(error, self.password))
                    if client is not None:
                        try:
                            client.close()
                        except Exception:
                            pass
                    client = None
                    failures += 1
                    delay = min(12.0, self.interval * 2 ** min(failures-1, 4))
        finally:
            if client is not None:
                try:
                    client.close()
                except Exception:
                    pass
            self.password = None
