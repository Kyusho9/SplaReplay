"""Interface colors for the native desktop and embedded analysis room."""

from __future__ import annotations

import colorsys
import re
from functools import lru_cache

__all__ = [
    "DEFAULT_PRESET",
    "DEFAULT_CUSTOM_COLOR",
    "PRESET_LABELS",
    "preset_seed",
    "build_palette",
    "logo_paints",
]

type _RGB = tuple[float, float, float]

DEFAULT_PRESET = "silver"
DEFAULT_CUSTOM_COLOR = "#49b99b"
SCHEME_LABELS = {"system": "跟随系统", "light": "浅色", "dark": "深色"}

PRESET_LABELS: dict[str, str] = {
    "silver": "霜银",
    "ink": "墨汁青柠",
    "lagoon": "潮汐青",
    "violet": "电光紫",
    "moss": "暖石苔绿",
    "custom": "自定义",
}

_PRESET_SEEDS: dict[str, str] = {
    "ink": "#c2ee32",
    "lagoon": "#1fd1c7",
    "violet": "#885cf6",
    "moss": "#7e9669",
    "silver": "#dce4f0",
}

_HEX_RE = re.compile(r"^#?([0-9a-fA-F]{3}|[0-9a-fA-F]{6})$")

_DARK_BG: _RGB = (15 / 255, 18 / 255, 23 / 255)
_DARK_CARD: _RGB = (26 / 255, 31 / 255, 40 / 255)
_LIGHT_BG: _RGB = (245 / 255, 246 / 255, 248 / 255)
_LIGHT_CARD: _RGB = (1.0, 1.0, 1.0)

_DARK_DISABLED_BG = "#262c37"
_LIGHT_DISABLED_BG = "#e6e8ec"

_MOSS_PALETTE: dict[bool, dict[str, str]] = {
    True: {
        "accent": "#a6bd92",
        "accent_fill": "#7e9669",
        "on_accent": "#101913",
        "accent_soft": "#253024",
        "accent_border": "#5b724f",
        "accent_text": "#b3c8a0",
        "checked_hover": "#8fa77b",
        "nav_bg": "#253024",
        "nav_ink": "#f2efe8",
        "nav_mark": "#a6bd92",
        "nav_focus": "#93ac80",
        "primary_fill": "#7e9669",
        "primary_hover": "#8fa77b",
        "primary_pressed": "#748c60",
        "primary_ink": "#101913",
        "primary_focus": "#fbf9f4",
        "primary_disabled_bg": "#262c37",
    },
    False: {
        "accent": "#536d4a",
        "accent_fill": "#536d4a",
        "on_accent": "#faf9f5",
        "accent_soft": "#e3e8dd",
        "accent_border": "#b4c1aa",
        "accent_text": "#425b3c",
        "checked_hover": "#465e3f",
        "nav_bg": "#e3e8dd",
        "nav_ink": "#1f2d23",
        "nav_mark": "#425b3c",
        "nav_focus": "#5b7453",
        "primary_fill": "#536d4a",
        "primary_hover": "#465e3f",
        "primary_pressed": "#3a4f34",
        "primary_ink": "#faf9f5",
        "primary_focus": "#101a13",
        "primary_disabled_bg": "#e6e8ec",
    },
}

_MOSS_LOGO_DARK: dict[str, str] = {
    "#EAE5DD": "#c2beb4",
    "#C5C4BD": "#78766e",
    "#738A6A": "#637a57",
    "#516B4B": "#435c3e",
    "#374E38": "#2e4431",
}

_SILVER_PALETTE: dict[bool, dict[str, str]] = {
    True: {
        "accent": "#cfd8e6", "accent_fill": "#dce4f0", "on_accent": "#0e1218",
        "accent_soft": "#252c38", "accent_border": "#8c99ad", "accent_text": "#dce5f2",
        "checked_hover": "#eef3fa", "nav_bg": "#28303d", "nav_ink": "#f2f5fa",
        "nav_mark": "#dce4f0", "nav_focus": "#f4f7fc", "primary_fill": "#dce4f0",
        "primary_hover": "#eef3fa", "primary_pressed": "#b9c4d4", "primary_ink": "#0e1218",
        "primary_focus": "#f4f7fc", "primary_disabled_bg": "#262d38", "primary_border": "#eef3fa",
    },
    False: {
        "accent": "#4c5768", "accent_fill": "#e3e8f0", "on_accent": "#11161f",
        "accent_soft": "#eef2f7", "accent_border": "#4a5362", "accent_text": "#2b3442",
        "checked_hover": "#d4dce8", "nav_bg": "#e6ebf2", "nav_ink": "#11161f",
        "nav_mark": "#3c4657", "nav_focus": "#1b2330", "primary_fill": "#e9edf3",
        "primary_hover": "#d5dde8", "primary_pressed": "#bcc8d9", "primary_ink": "#11161f",
        "primary_focus": "#0f172a", "primary_disabled_bg": "#f0f2f6", "primary_border": "#79879b",
        "primary_hover_border": "#475569", "primary_pressed_border": "#1e293b",
    },
}

# Map the existing SVG fills so every preset preserves the same artwork.
_PRESET_LOGOS: dict[str, dict[bool, dict[str, str]]] = {
    "silver": {
        False: {
            "#EAE5DD": "#1d2430", "#C5C4BD": "#0f141c", "#738A6A": "#f7f9fc",
            "#516B4B": "#d5deeb", "#374E38": "#a3b0c4", "#22382C": "#ffffff",
            "#15251D": "#68758a", "#22312A": "#f7f9fc", "#DCE8DF": "#ffffff", "#A5BFA9": "#c4d0e0",
        },
        True: {
            "#EAE5DD": "#202733", "#C5C4BD": "#647187", "#738A6A": "#ffffff",
            "#516B4B": "#dce5f2", "#374E38": "#9aa7bc", "#22382C": "#f4f8ff",
            "#15251D": "#6e7b90", "#22312A": "#f4f8ff", "#DCE8DF": "#ffffff", "#A5BFA9": "#b8c6db",
        },
    },
    "ink": {
        False: {
            "#EAE5DD": "#edf2e3",
            "#C5C4BD": "#c5ceb4",
            "#738A6A": "#93cf24",
            "#516B4B": "#5c9516",
            "#374E38": "#325f13",
            "#22382C": "#1b3410",
            "#15251D": "#0f1f09",
            "#22312A": "#1a2d12",
            "#DCE8DF": "#e6f6bf",
            "#A5BFA9": "#b5e060",
        },
        True: {
            "#EAE5DD": "#ced4c4",
            "#C5C4BD": "#7e8772",
            "#738A6A": "#a2dc2e",
            "#516B4B": "#67a31b",
            "#374E38": "#396a16",
            "#22382C": "#1a3310",
            "#15251D": "#0e1e08",
            "#22312A": "#192c11",
            "#DCE8DF": "#dff2b2",
            "#A5BFA9": "#a7d84b",
        },
    },
    "lagoon": {
        False: {
            "#EAE5DD": "#e3f1f0",
            "#C5C4BD": "#b5cecc",
            "#738A6A": "#2dc9be",
            "#516B4B": "#138f8a",
            "#374E38": "#0d5b5d",
            "#22382C": "#0b363c",
            "#15251D": "#062026",
            "#22312A": "#0d2f36",
            "#DCE8DF": "#d2f7f3",
            "#A5BFA9": "#84dfd7",
        },
        True: {
            "#EAE5DD": "#c3d2d1",
            "#C5C4BD": "#738786",
            "#738A6A": "#37d4c8",
            "#516B4B": "#189993",
            "#374E38": "#106365",
            "#22382C": "#0a353b",
            "#15251D": "#051f25",
            "#22312A": "#0c2e35",
            "#DCE8DF": "#cdf2ee",
            "#A5BFA9": "#7ed7cf",
        },
    },
    "violet": {
        False: {
            "#EAE5DD": "#ece9f6",
            "#C5C4BD": "#c5bedb",
            "#738A6A": "#9a73ff",
            "#516B4B": "#6b43d6",
            "#374E38": "#432694",
            "#22382C": "#28165c",
            "#15251D": "#170c38",
            "#22312A": "#26184c",
            "#DCE8DF": "#e7dfff",
            "#A5BFA9": "#bfa6ff",
        },
        True: {
            "#EAE5DD": "#cac6d8",
            "#C5C4BD": "#7c7691",
            "#738A6A": "#a682ff",
            "#516B4B": "#754ce0",
            "#374E38": "#4a2b9e",
            "#22382C": "#27155b",
            "#15251D": "#160b37",
            "#22312A": "#25174a",
            "#DCE8DF": "#e2d9ff",
            "#A5BFA9": "#b69bff",
        },
    },
}


def _norm_preset(preset: str) -> str:
    p = preset.strip().lower() if isinstance(preset, str) else ""
    return p if p in PRESET_LABELS else DEFAULT_PRESET


def _norm_hex(value: str, fallback: str = DEFAULT_CUSTOM_COLOR) -> str:
    if isinstance(value, str):
        m = _HEX_RE.match(value.strip())
        if m:
            raw = m.group(1).lower()
            if len(raw) == 3:
                raw = "".join(ch * 2 for ch in raw)
            return f"#{raw}"
    return fallback.lower()


def _clamp(x: float, lo: float = 0.0, hi: float = 1.0) -> float:
    return lo if x < lo else hi if x > hi else x


def _hex_rgb(code: str) -> _RGB:
    return (int(code[1:3], 16) / 255.0, int(code[3:5], 16) / 255.0, int(code[5:7], 16) / 255.0)


def _q(rgb: _RGB) -> _RGB:
    return (
        round(_clamp(rgb[0]) * 255) / 255.0,
        round(_clamp(rgb[1]) * 255) / 255.0,
        round(_clamp(rgb[2]) * 255) / 255.0,
    )


def _rgb_hex(rgb: _RGB) -> str:
    r, g, b = (int(round(_clamp(c) * 255)) for c in rgb)
    return f"#{r:02x}{g:02x}{b:02x}"


def _hls_rgb(h: float, lightness: float, s: float) -> _RGB:
    return colorsys.hls_to_rgb(h % 1.0, _clamp(lightness), _clamp(s))


def _mix(a: _RGB, b: _RGB, t: float) -> _RGB:
    u = 1.0 - t
    return (a[0] * u + b[0] * t, a[1] * u + b[1] * t, a[2] * u + b[2] * t)


def _luma(rgb: _RGB) -> float:
    r, g, b = (c / 12.92 if c <= 0.04045 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def _contrast(a: _RGB, b: _RGB) -> float:
    la, lb = _luma(a), _luma(b)
    return (max(la, lb) + 0.05) / (min(la, lb) + 0.05)


def _min_contrast(rgb: _RGB, bgs: tuple[_RGB, ...]) -> float:
    q = _q(rgb)
    return min(_contrast(q, bg) for bg in bgs)


def _fit_luma(
    h: float, s: float, lightness: float, bgs: tuple[_RGB, ...], ratio: float, lighter: bool
) -> tuple[_RGB, float]:
    # Check the rounded sRGB colors that Qt and the browser will actually paint.
    l0 = _clamp(lightness)
    c0 = _q(_hls_rgb(h, l0, s))
    if _min_contrast(c0, bgs) >= ratio:
        return c0, l0
    lo, hi = (l0, 1.0) if lighter else (0.0, l0)
    best_l = hi if lighter else lo
    best = _q(_hls_rgb(h, best_l, s))
    for _ in range(20):
        mid = (lo + hi) * 0.5
        cand = _q(_hls_rgb(h, mid, s))
        if _min_contrast(cand, bgs) >= ratio:
            best, best_l = cand, mid
            if lighter:
                hi = mid
            else:
                lo = mid
        else:
            if lighter:
                lo = mid
            else:
                hi = mid
    return best, best_l


def _seed_metrics(seed: str) -> tuple[float, float, float, float]:
    rgb = _hex_rgb(seed)
    h, lightness, s = colorsys.rgb_to_hls(*rgb)
    c = max(rgb) - min(rgb)
    scale = 0.0 if (c < 0.045 or s < 0.06) else min(1.0, (c - 0.03) / 0.15)
    sat = min(0.90, s * scale)
    y0 = _luma(_hls_rgb(h, 0.5, 1.0)) if sat > 0.0 else 0.5
    return h, lightness, sat, y0


@lru_cache(maxsize=64)
def _derive_palette(seed: str, dark: bool) -> dict[str, str]:
    h, seed_l, sat, y0 = _seed_metrics(seed)
    if dark:
        bg, card = _DARK_BG, _DARK_CARD
        base_nav = _q((30 / 255, 36 / 255, 46 / 255))
        nav_bg = (
            _q(_mix(base_nav, _hls_rgb(h, 0.32, min(sat, 0.65)), 0.16))
            if sat
            else _q((37 / 255, 43 / 255, 54 / 255))
        )
        accent_soft = _q(_mix(card, _hls_rgb(h, 0.38, min(sat, 0.70)), 0.17)) if sat else nav_bg

        primary_ink = _q(_hls_rgb(h, 0.075, min(sat, 0.34)))
        target_l = 0.78 if sat == 0.0 else _clamp(0.74 - 0.21 * y0, 0.54, 0.76)
        primary_pressed, pressed_l = _fit_luma(h, sat, target_l - 0.06, (primary_ink,), 4.6, True)
        primary_fill, fill_l = _fit_luma(h, sat, max(target_l, pressed_l + 0.055), (primary_ink,), 5.2, True)
        primary_hover, _ = _fit_luma(h, sat, min(0.92, fill_l + 0.06), (primary_ink,), 5.8, True)
        primary_focus = _q(_hls_rgb(h, 0.97, min(sat, 0.22)))

        accent, accent_l = _fit_luma(h, sat, max(fill_l, 0.56), (card, bg), 4.6, True)
        accent_text, _ = _fit_luma(
            h, min(sat, 0.85), min(0.88, accent_l + 0.05), (card, bg, accent_soft), 5.0, True
        )
        accent_border, _ = _fit_luma(h, sat * 0.70, 0.36, (card, accent_soft), 2.1, True)

        nav_ink, _ = _fit_luma(h, min(sat, 0.16), 0.95, (nav_bg,), 10.0, True)
        nav_mark, _ = _fit_luma(h, sat, accent_l, (nav_bg,), 4.5, True)
        nav_focus, _ = _fit_luma(h, min(sat, 0.72), max(0.54, accent_l - 0.05), (nav_bg, bg), 4.0, True)

    else:
        bg, card = _LIGHT_BG, _LIGHT_CARD
        nav_bg = _q(_mix(bg, _hls_rgb(h, 0.54, sat), 0.16)) if sat else _q((230 / 255, 233 / 255, 239 / 255))
        accent_soft = (
            _q(_mix(bg, _hls_rgb(h, 0.56, sat), 0.13)) if sat else _q((234 / 255, 237 / 255, 242 / 255))
        )

        accent_s = min(sat, 0.84)
        accent_start = 0.34 if sat == 0.0 else _clamp(0.60 - 0.24 * y0, 0.34, 0.58)
        accent, accent_l = _fit_luma(h, accent_s, accent_start, (bg, card), 4.6, False)
        accent_text, _ = _fit_luma(
            h, accent_s, max(0.14, accent_l - 0.03), (bg, card, accent_soft), 4.7, False
        )
        accent_border = _q(_mix(bg, accent, 0.38))

        nav_ink, _ = _fit_luma(h, min(sat, 0.34), 0.13, (nav_bg,), 10.0, False)
        nav_mark, _ = _fit_luma(h, accent_s, accent_l, (nav_bg,), 4.5, False)
        nav_focus, _ = _fit_luma(h, min(sat, 0.72), min(0.55, accent_l + 0.04), (nav_bg, bg), 3.6, False)

        bright_light = sat >= 0.48 and y0 >= 0.60 and seed_l >= 0.38
        if bright_light:
            primary_ink = _q(_hls_rgb(h, 0.08, min(sat, 0.35)))
            fill_l = _clamp(0.54 - max(0.0, y0 - 0.76) * 0.20, 0.49, 0.55)
            primary_pressed, pressed_l = _fit_luma(h, sat, fill_l - 0.10, (primary_ink,), 4.6, True)
            primary_hover, hover_l = _fit_luma(
                h, sat, max(fill_l - 0.05, pressed_l + 0.045), (primary_ink,), 5.2, True
            )
            primary_fill, _ = _fit_luma(h, sat, max(fill_l, hover_l + 0.045), (primary_ink,), 5.8, True)
        else:
            primary_ink = _q(_hls_rgb(h, 0.985, min(sat, 0.24)))
            start_l = 0.24 if sat == 0.0 else _clamp(0.62 - 0.24 * y0, 0.34, 0.60)
            primary_fill, fill_l = _fit_luma(h, min(sat, 0.86), start_l, (primary_ink,), 4.8, False)
            primary_hover, hover_l = _fit_luma(
                h, min(sat, 0.86), max(0.08, fill_l - 0.055), (primary_ink,), 5.5, False
            )
            primary_pressed, _ = _fit_luma(
                h, min(sat, 0.86), max(0.05, hover_l - 0.055), (primary_ink,), 6.2, False
            )

        primary_focus = _q(_hls_rgb(h, 0.09, min(sat, 0.30)))

    return {
        "accent": _rgb_hex(accent),
        "accent_fill": _rgb_hex(primary_fill),
        "on_accent": _rgb_hex(primary_ink),
        "accent_soft": _rgb_hex(accent_soft),
        "accent_border": _rgb_hex(accent_border),
        "accent_text": _rgb_hex(accent_text),
        "checked_hover": _rgb_hex(primary_hover),
        "nav_bg": _rgb_hex(nav_bg),
        "nav_ink": _rgb_hex(nav_ink),
        "nav_mark": _rgb_hex(nav_mark),
        "nav_focus": _rgb_hex(nav_focus),
        "primary_fill": _rgb_hex(primary_fill),
        "primary_hover": _rgb_hex(primary_hover),
        "primary_pressed": _rgb_hex(primary_pressed),
        "primary_ink": _rgb_hex(primary_ink),
        "primary_focus": _rgb_hex(primary_focus),
        "primary_disabled_bg": _DARK_DISABLED_BG if dark else _LIGHT_DISABLED_BG,
    }


@lru_cache(maxsize=64)
def _derive_logo(seed: str, dark: bool) -> dict[str, str]:
    h, _, sat, y0 = _seed_metrics(seed)
    shift = (0.45 - y0) * 0.14 if sat > 0.0 else 0.0
    lift = 0.03 if dark else 0.0
    fs = min(0.84, sat * 1.15) if sat > 0.0 else 0.0

    tile = _hls_rgb(h, 0.78 if dark else 0.925, sat * (0.14 if dark else 0.22))
    rim = _hls_rgb(h, 0.49 if dark else 0.77, sat * (0.14 if dark else 0.20))
    face_hi = _hls_rgb(h, _clamp(0.52 + shift + lift, 0.42, 0.68), fs)
    face_mid = _hls_rgb(h, _clamp(0.37 + shift + lift * 0.7, 0.28, 0.52), fs * 0.95)
    face_lo = _hls_rgb(h, _clamp(0.24 + shift * 0.8 + lift * 0.4, 0.17, 0.36), fs * 0.90)
    edge_hi = _hls_rgb(h, 0.145, min(0.60, sat * 0.75))
    edge_lo = _hls_rgb(h, 0.088, min(0.60, sat * 0.75))
    play = _hls_rgb(h, 0.135, min(0.45, sat * 0.55))
    sheen_hi = _hls_rgb(h, 0.86 if dark else 0.89, min(0.65, sat * 0.65))
    sheen_lo = _hls_rgb(h, 0.68 if dark else 0.72, min(0.70, sat * 0.72))

    return {
        "#EAE5DD": _rgb_hex(tile),
        "#C5C4BD": _rgb_hex(rim),
        "#738A6A": _rgb_hex(face_hi),
        "#516B4B": _rgb_hex(face_mid),
        "#374E38": _rgb_hex(face_lo),
        "#22382C": _rgb_hex(edge_hi),
        "#15251D": _rgb_hex(edge_lo),
        "#22312A": _rgb_hex(play),
        "#DCE8DF": _rgb_hex(sheen_hi),
        "#A5BFA9": _rgb_hex(sheen_lo),
    }


def preset_seed(preset: str = DEFAULT_PRESET, custom: str = DEFAULT_CUSTOM_COLOR) -> str:
    p = _norm_preset(preset)
    if p == "custom":
        return _norm_hex(custom, DEFAULT_CUSTOM_COLOR)
    return _PRESET_SEEDS[p]


def build_palette(
    preset: str = DEFAULT_PRESET,
    custom: str = DEFAULT_CUSTOM_COLOR,
    dark: bool = True,
) -> dict[str, str]:
    p = _norm_preset(preset)
    is_dark = bool(dark)
    if p == "moss":
        colors = dict(_MOSS_PALETTE[is_dark])
    elif p == "silver":
        colors = dict(_SILVER_PALETTE[is_dark])
    else:
        colors = dict(_derive_palette(preset_seed(p, custom), is_dark))
    for state in ("primary_hover", "primary_pressed"):
        colors.setdefault(state + "_border", colors.get("primary_border", colors[state]))
    colors.setdefault("primary_border", colors["primary_fill"])
    return colors


def logo_paints(
    preset: str = DEFAULT_PRESET,
    custom: str = DEFAULT_CUSTOM_COLOR,
    dark: bool = True,
) -> dict[str, str]:
    p = _norm_preset(preset)
    is_dark = bool(dark)
    if p == "moss":
        return dict(_MOSS_LOGO_DARK) if is_dark else {}
    if p in _PRESET_LOGOS:
        return dict(_PRESET_LOGOS[p][is_dark])
    return dict(_derive_logo(_norm_hex(custom, DEFAULT_CUSTOM_COLOR), is_dark))
