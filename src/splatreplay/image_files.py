"""OpenCV image files, including Windows paths with characters outside the ANSI code page."""
import os
from pathlib import Path

import cv2
import numpy as np


def read_image(path, flags=cv2.IMREAD_COLOR):
    if os.name != "nt":
        return cv2.imread(str(path), flags)
    try:
        data = Path(path).read_bytes()
    except OSError:
        return None
    return cv2.imdecode(np.frombuffer(data, dtype=np.uint8), flags) if data else None


def write_image(path, image):
    if os.name != "nt":
        return cv2.imwrite(str(path), image)
    path = Path(path)
    valid, data = cv2.imencode(path.suffix, image)
    if valid:
        path.write_bytes(data.tobytes())
    return valid
