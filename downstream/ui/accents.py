"""Sets of colours to choose from (Settings > Appearance), for either look.

A set is three colours, as the modern look's gradient runs through them; its other colours, and the legacy look's accent,
come from the middle one. Whatever is chosen, text stays readable: each is made darker or lighter until it holds the
contrast the usual colours hold (WCAG 2.2 AA; tests/test_customize.py measures them).
"""

from __future__ import annotations

import colorsys
import re

from .. import winapi
from . import fx

SETS: dict[str, tuple[str, tuple[str, str, str] | None]] = {
    "default": ("Downstream's own", None),
    "ocean": ("Ocean", ("#0ea5e9", "#0e9bd8", "#14b8a6")),
    "forest": ("Forest", ("#16a34a", "#0f9f6e", "#84cc16")),
    "sunset": ("Sunset", ("#e11d6b", "#ea580c", "#f59e0b")),
    "rose": ("Rose", ("#a855f7", "#db2777", "#fb7185")),
    "ruby": ("Ruby", ("#be123c", "#e0243f", "#fb923c")),
    "graphite": ("Graphite", ("#5b6477", "#69748a", "#94a3b8")),
    "windows": ("Windows' accent colour", None),
}


def valid(name: str) -> bool:
    return name in SETS or bool(re.fullmatch(r"#[0-9a-f]{6}", name))


def luminance(colour: str) -> float:
    def part(v):
        v /= 255
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4

    r, g, b = (part(v) for v in fx.rgb(colour))
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def contrast(a: str, b: str) -> float:
    x, y = sorted((luminance(a), luminance(b)))
    return (y + 0.05) / (x + 0.05)


def towards(colour: str, end: str, good) -> str:
    """The colour, as little as it takes nearer to `end` for good(colour) to hold."""
    for step in range(101):
        tried = fx.mix(colour, end, step / 100)
        if good(tried):
            return tried
    return end


def _turned(colour: str, degrees: float) -> str:
    h, l, s = colorsys.rgb_to_hls(*(v / 255 for v in fx.rgb(colour)))
    return fx.to_hex([v * 255 for v in colorsys.hls_to_rgb((h + degrees / 360) % 1, l, s)])


def stops(name: str) -> tuple[str, str, str] | None:
    """The three colours (None for the usual ones)."""
    if name in SETS and name != "windows":
        return SETS[name][1]
    base = winapi.accent_colour() if name == "windows" else name if valid(name) else ""
    return (_turned(base, -24), base, _turned(base, 28)) if base else None


def icon_stops(name: str) -> tuple[str, str, str] | None:
    """The three colours for the app's icon: none so dark or so light that it would be lost on the taskbar."""
    three = stops(name)
    if three is None:
        return None
    return tuple(towards(towards(c, "#ffffff", lambda x: luminance(x) >= 0.08), "#000000", lambda x: luminance(x) <= 0.56)
                 for c in three)


def colours(name: str, palette: dict[str, str], dark: bool, modern: bool) -> dict[str, str]:
    """What the set changes about a look's palette."""
    three = stops(name)
    if three is None:
        return {}
    base, white = three[1], "#ffffff"
    ink, ground = palette["text"], palette["surface"]
    accent = towards(base, "#000000", lambda x: contrast(x, white) >= 4.6)
    if dark:  # (on a dark ground it also has to stand out from it)
        hover = fx.mix(accent, white, 0.07)
        if contrast(hover, white) < 4.5:
            hover = fx.mix(accent, "#000000", 0.1)
    else:
        hover = fx.mix(accent, "#000000", 0.14)
    end = white if dark else "#000000"
    select = towards(fx.mix(ground, base, 0.26 if dark else 0.18), ground,
                     lambda x: contrast(x, ink) >= 7 and contrast(x, palette["muted"]) >= 4.5)
    side = towards(fx.mix(ground, base, 0.2 if dark else 0.13), ground,
                   lambda x: contrast(x, ink) >= 7 and contrast(x, palette["muted"]) >= 4.5)
    grounds = (palette["bg"], ground, palette["surface2"], palette["hover"], select)
    out = {
        "accent_text": white, "select": select, "select_side": side,
        "bar_done": towards(base, end, lambda x: contrast(x, palette["bar_bg"]) >= 3),
        "bar_active": fx.mix(base, white, 0.62 if dark else 0.5),
    }
    if modern:
        out.update(accent=accent, accent_hover=hover, link=towards(base, end, lambda x: all(contrast(x, g) >= 4.5 for g in grounds)),
                   grad_a=towards(three[0], "#000000", lambda x: contrast(x, white) >= 4),
                   grad_b=towards(three[1], "#000000", lambda x: contrast(x, white) >= 3.8), grad_c=three[2])
    else:  # (the legacy look's accent is also the colour of its links, so it stands out from the ground)
        as_text = towards(base, end, lambda x: all(contrast(x, g) >= 4.5 for g in grounds[:3]))
        out.update(accent=as_text, accent_hover=fx.mix(as_text, end, 0.18),
                   accent_text=white if contrast(as_text, white) >= contrast(as_text, "#0b0d12") else "#0b0d12")
    return out
