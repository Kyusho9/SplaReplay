"""Build-time ink palettes and the shared, dependency-free theme selector."""
from __future__ import annotations

import random

DEFAULT_THEME = "purple_lime"
THEMES = {
    "purple_lime": {"name": "紫墨 × 青柠", "ink": "#7737fb", "accent": "#d8ff35",
                    "cream": "#fffceb", "shadow": "#16111f"},
    "blue_orange": {"name": "电蓝 × 橙黄", "ink": "#245de8", "accent": "#ffbd49",
                    "cream": "#fffceb", "shadow": "#16111f"},
    "pink_cyan": {"name": "桃紫 × 冰青", "ink": "#b826a9", "accent": "#63f4ed",
                  "cream": "#fffceb", "shadow": "#16111f"},
    "orange_blue": {"name": "橙墨 × 天蓝", "ink": "#ce4516", "accent": "#78dfff",
                    "cream": "#fffceb", "shadow": "#16111f"},
    "teal_pink": {"name": "青墨 × 樱粉", "ink": "#007d83", "accent": "#ff8ccf",
                  "cream": "#fffceb", "shadow": "#16111f"},
}


def choose_theme(mode: str, fixed: str, previous: str | None = None, rng=None) -> str:
    """Select once per transition; random rotation avoids an immediate repeat."""
    if mode == "fixed":
        return fixed if fixed in THEMES else DEFAULT_THEME
    if mode != "random":
        raise ValueError("墨汁配色模式必须是 random 或 fixed")
    choices = [key for key in THEMES if key != previous]
    return (rng or random).choice(choices)
