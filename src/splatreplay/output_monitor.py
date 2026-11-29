"""Read-only, bounded output screenshots on an independent OBS connection.

The recognition/control connection never waits for these optional images. One
in-flight request and a context key keep late frames out of a different clip.
"""
from __future__ import annotations

import time

from .archive_worker import ArchiveWorker
from .obs import OBSClient, screenshot


class OutputMonitor:
    INTERVAL = .2
    MAX_AGE = 1.5

    def __init__(self, host, port, password=None, *, worker=None, client_factory=OBSClient,
                 capture=screenshot, clock=time.monotonic):
        self.host, self.port, self.password = host, port, password
        self.worker = worker or ArchiveWorker()
        self.client_factory, self.capture, self.clock = client_factory, capture, clock
        self.client = None
        self.future = None
        self.job_target = None
        self.target = None
        self.frame = None
        self.frame_at = 0.
        self.message = ""
        self.next_capture = 0.
        self.closed = False

    def _capture(self):
        if self.client is None or not self.client.connected:
            if self.client is not None:
                self.client.close()
            self.client = self.client_factory(self.host, self.port, self.password, timeout=.8,
                                              event_subscriptions=0)
            self.client.connect()
        scene = self.client.request("GetCurrentProgramScene")["currentProgramSceneName"]
        frame, started, _cost = self.capture(self.client, scene, 640)
        after = self.client.request("GetCurrentProgramScene")["currentProgramSceneName"]
        if scene != after:
            # Never present a hidden scene as the current output if the switch
            # happened while its screenshot was being rendered.
            return None, started
        return frame, started

    def tick(self, target, *, transitioning=False):
        """target is (generation/context, clip id, kind), or None when hidden."""
        if self.closed:
            return
        if target != self.target:
            self.target = target
            self.frame, self.frame_at = None, 0.
            self.message = "正在获取 OBS 画面" if target else ""
            self.next_capture = 0.
        if transitioning and target is not None:
            # Source screenshots omit the private native transition at output 0.
            # Do not present the old frontend scene as the current output.
            self.frame, self.frame_at, self.job_target = None, 0., None
            self.message = "OBS 原生墨汁转场中，完成后恢复画面监控"
            self.next_capture = 0.
            if self.future is not None and self.future.done():
                self.future = None
            return
        if self.future is not None and self.future.done():
            future, context = self.future, self.job_target
            self.future = self.job_target = None
            try:
                frame, at = future.result()
                if target is not None and context == target and self.clock()-at <= self.MAX_AGE:
                    self.frame, self.frame_at = frame, at
                    self.message = "OBS 画面监控" if frame is not None else "画面正在切换"
                    if frame is None:
                        self.next_capture = 0.
            except Exception:
                if target is not None and context == target:
                    self.frame, self.frame_at = None, 0.
                    self.message = "暂时无法获取 OBS 画面，正在重试"
                    self.next_capture = self.clock()+1.
        if self.frame is not None and self.clock()-self.frame_at > self.MAX_AGE:
            self.frame = None
            self.message = "等待新的 OBS 画面"
        if target is not None and self.future is None and self.clock() >= self.next_capture:
            self.job_target = target
            self.future = self.worker.submit(self._capture)
            self.next_capture = self.clock()+self.INTERVAL

    def snapshot(self):
        return {"monitor_frame": self.frame, "monitor_frame_at": self.frame_at,
                "monitor_clip_id": self.target[1] if self.target else "",
                "monitor_kind": self.target[2] if self.target else "",
                "monitor_pending": self.target is not None and self.frame is None,
                "monitor_message": self.message}

    def _disconnect(self):
        if self.client is not None:
            self.client.close()
        self.password = None

    def close(self):
        if self.closed:
            return
        self.closed = True
        self.target = self.frame = None
        if self.future is None and self.client is None:
            self.password = None
            self.worker.close(timeout=0.)
            return
        # Closing stays on the worker behind any bounded request; never race a
        # socket replacement or hold up emergency scene/audio recovery.
        self.worker.submit(self._disconnect)
        self.worker.close(timeout=.1)
