"""Learned numeric and lettering detectors for the scoreboard and notification strips."""
from functools import lru_cache
import json
from pathlib import Path

import cv2
import numpy as np

ASSETS = Path(__file__).with_name("assets")


@lru_cache(maxsize=1)
def _weights():
    with np.load(ASSETS / "hud-digit-classifier.npz", allow_pickle=False) as bank:
        return dict(bank)


@lru_cache(maxsize=1)
def _marker_specs():
    return json.loads((ASSETS / "hud-markers.json").read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def _marker_models():
    models = {}
    storage = cv2.FileStorage(str(ASSETS / "hud-markers.xml.gz"), cv2.FILE_STORAGE_READ)
    try:
        for name in _marker_specs():
            model = cv2.ml.RTrees_create()
            model.read(storage.getNode(name))
            models[name] = model
    finally:
        storage.release()
    return models


def marker_size(name):
    return tuple(_marker_specs()[name]["size"])


@lru_cache(maxsize=None)
def _cells(width, height):
    cells = []
    for columns, rows in ((6, 4), (4, 3)):
        for y in range(rows):
            for x in range(columns):
                cells.append((x * width // columns, y * height // rows,
                              (x + 1) * width // columns, (y + 1) * height // rows))
    return cells


def marker_features(image, width, height, x, y):
    """Measure pooled light, contrast and edge direction. Use no stored pixel patterns."""
    gray = np.asarray(image, dtype=np.float32)
    dx = np.abs(cv2.Sobel(gray, -1, 1, 0, ksize=1))
    dy = np.abs(cv2.Sobel(gray, -1, 0, 1, ksize=1))
    light, squared = cv2.integral2(gray, sdepth=cv2.CV_32F, sqdepth=cv2.CV_32F)
    edges = tuple(cv2.integral(edge, sdepth=cv2.CV_32F) for edge in (dx, dy))

    def mean(integral, left, top, right, bottom):
        return (integral[y+bottom, x+right] - integral[y+top, x+right]
                - integral[y+bottom, x+left] + integral[y+top, x+left]) / ((bottom-top)*(right-left))

    center = mean(light, 0, 0, width, height)
    variance = np.maximum(0, mean(squared, 0, 0, width, height) - center*center)
    scale = np.maximum(variance**.5, .05)
    rows = [center, scale]
    # The coarse nonlinear edge measurements and relative cell brightness
    # discriminate similar lettering without correlating against images.
    for bounds in _cells(width, height):
        rows.append((mean(light, *bounds) - center) / scale)
        rows.extend(mean(edge, *bounds) / scale for edge in edges)
    return np.asarray(rows, dtype=np.float32).T.copy()


def marker_scores(image, name):
    width, height = marker_size(name)
    rows, columns = image.shape[0] - height + 1, image.shape[1] - width + 1
    if rows <= 0 or columns <= 0:
        return np.zeros((1, 1), dtype=np.float32)
    grayscale = image.astype(np.float32) / max(float(np.max(image)), 1.)
    center = cv2.boxFilter(grayscale, -1, (width, height), anchor=(0, 0))[:rows, :columns]
    squared = cv2.sqrBoxFilter(grayscale, cv2.CV_32F, (width, height), anchor=(0, 0))
    y, x = np.nonzero(squared[:rows, :columns] - center*center > .012)
    scores = np.zeros((rows, columns), dtype=np.float32)
    if x.size == 0:
        return scores
    features = marker_features(grayscale, width, height, x, y)
    votes = _marker_models()[name].getVotes(features, 0)
    scores[y, x] = votes[1:, 1] / votes[1:].sum(axis=1)
    return scores


def digit_class(image, kind):
    weights = _weights()
    row = cv2.resize(image.astype(np.float32), (14, 18), interpolation=cv2.INTER_AREA).ravel()
    row -= row.mean()
    row /= max(float(np.linalg.norm(row)), 1.)
    scores = np.einsum("i,ij->j", row, weights[kind + "_w"])
    second, best = np.argsort(scores)[-2:]
    if scores[best] < .56 or scores[best] - scores[second] < .20:
        return None
    return weights[kind + "_classes"][best].item()
