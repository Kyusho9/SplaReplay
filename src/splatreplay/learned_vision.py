"""Offline learned cue scores with the existing temporal notification tracker."""
import json
import math

import cv2
import numpy as np

from .vision import NotificationRow, NotificationTracker, SplatoonAdapter, crop, pixel_rect


def normalized_patch(image):
    pixels = image.astype(np.float32).ravel()
    pixels -= pixels.mean()
    pixels /= max(float(np.linalg.norm(pixels)), 1.)
    return pixels


def cue_features(image, size):
    return normalized_patch(cv2.resize(image, tuple(size), interpolation=cv2.INTER_AREA))


class LearnedAdapter(SplatoonAdapter):
    """Use trained coefficients and geometry at inference without loading reference bitmaps."""

    @property
    def missing_kinds(self):
        return sorted({"death", "match_end", "match_intro"} - {r["kind"] for r in self.rules})

    def _load(self):
        with np.load(self.path, allow_pickle=False) as bank:
            model = json.loads(bank["metadata"].item())
            self.weights = {key: bank[key] for key in bank.files if key != "metadata"}
        if model["schema"] != 1:
            raise ValueError("不支持的识别模型版本")
        self.profile = {"aspect_tolerance": .03, "max_frame_gap": 1.0}
        self.game_roi = (0, 0, 1, 1)
        self.reference_size = self.canonical_size = tuple(model["size"])
        self.rules = model["rules"]
        self.death_lifecycle_enabled = True
        cfg = self.notification_config = model["notification"]
        self.notification_tracker = NotificationTracker(
            cfg["confirm_frames"], cfg["release_seconds"], cfg["similarity_threshold"],
            settle_new_row=cfg.get("settle_new_row", False))
        self.anchor_weights = self.weights["notification_anchor"]
        self.anchor_norm = max(float(np.linalg.norm(self.anchor_weights)), 1e-4)

    def _evidence_score(self, area, evidence):
        score = float(np.dot(self.weights[evidence["weights"]], cue_features(area, evidence["size"])))
        return 1 / (1 + math.exp(-max(-30., min(30., 4 * (score - evidence["bias"])))))

    def notification_panels(self, frame):
        """Locate notification rows at the model resolution and crop the source pixels."""
        try:
            game = self.game_image(frame)
        except ValueError:
            return []
        self.last_boxes = []
        _, complete, _ = self._rows(cv2.cvtColor(game, cv2.COLOR_BGR2GRAY))
        if not complete:
            return []
        sx = frame.shape[1] / game.shape[1]
        sy = frame.shape[0] / game.shape[0]
        return [frame[round(y0 * sy):round(y1 * sy), round(x0 * sx):round(x1 * sx)]
                for _, (x0, y0, x1, y1), _ in self.last_boxes]

    def _rows(self, game):
        cfg = self.notification_config
        height, width = game.shape
        x0, y0, x1, y1 = pixel_rect(cfg["roi"], width, height)
        origin_x, last_x = cfg["anchor_x"]
        origin_x = max(x0, origin_x)
        ah, aw = self.anchor_weights.shape
        area = game[y0:y1, origin_x:min(x1, last_x+aw)]
        if area.shape[1] < aw:
            return [], False, 0.
        scores = cv2.matchTemplate(area.astype(np.float32), self.anchor_weights, cv2.TM_CCOEFF_NORMED)
        scores *= self.anchor_norm
        scores -= cfg["anchor_bias"]
        peak = float(scores.max())
        peaks = []
        for _ in range(cfg["max_rows"] + 1):
            _, value, _, (x, y) = cv2.minMaxLoc(scores)
            if value < 0:
                break
            peaks.append((x + origin_x, y + y0, value))
            scores[max(0, y - ah//2):y + ah//2 + 1, :] = -1e6
        display = 1 / (1 + math.exp(-max(-30., min(30., 4*peak))))
        if len(peaks) > cfg["max_rows"]:
            return [], False, display
        rw, rh = cfg["row_size_px"]
        ox, oy = cfg["anchor_offset_px"]
        rows = []
        for x, y, value in sorted(peaks, key=lambda item: item[1]):
            x, y = x-ox, y-oy
            if x < x0 or y < y0 or x+rw > x1 or y+rh > y1 or (rows and y / height-rows[-1].y < rh / height*.65):
                return [], False, display
            signature = crop(game[y:y+rh, x:x+rw], cfg["fingerprint_roi"])
            if float(signature.std()) < 3:
                return [], False, display
            confidence = 1 / (1 + math.exp(-max(-30., min(30., value + 2.))))
            rows.append(NotificationRow(signature.copy(), y / height, confidence))
            self.last_boxes.append(("kill-row", (x, y, x+rw, y+rh), confidence))
        return rows, True, display
