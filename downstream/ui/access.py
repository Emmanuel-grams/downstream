"""Accessibility: what Settings > Accessibility changes about how everything looks.

Each of these works in both looks and both themes. Those set to "system" go by what Windows is set to.
"""

from __future__ import annotations

from dataclasses import dataclass

from .. import winapi

SIZES = (100, 110, 125, 150)  # text sizes, in percent
TALLEST = 660  # px at 100%: the tallest window's inside (tests/test_access.py measures them)...
TITLE_BAR = 40  # ...and its frame, which Windows draws: all of them should fit the screen
HOLDS = (0, 10, 20, -1)  # seconds a notification stays: 0 as usual, -1 until it's closed


@dataclass(frozen=True)
class Access:
    zoom: float = 1.0
    contrast: bool = False  # stronger colours
    safe_colors: bool = False  # blue and orange for what went well and what didn't, not green and red
    underline: bool = False  # links are underlined
    focus: bool = False  # a thick outline around what has the keyboard


def zoom_room(dpi_scale: float) -> float:
    """How big everything can be with every window still fitting the screen."""
    area = winapi.work_area()
    if not area:
        return SIZES[-1] / 100
    dpi_scale = max(0.5, dpi_scale)
    return max(1.0, (area[3] - area[1] - TITLE_BAR * dpi_scale) / (TALLEST * dpi_scale))


def sizes_that_fit(dpi_scale: float) -> list[int]:
    room = zoom_room(dpi_scale)
    return [s for s in SIZES if s == 100 or s / 100 <= room]


def from_settings(s, dpi_scale: float) -> Access:
    fit = [size for size in sizes_that_fit(dpi_scale) if size <= s.text_size]
    contrast = winapi.high_contrast() if s.contrast == "system" else s.contrast == "high"
    return Access(zoom=fit[-1] / 100 if fit else 1.0, contrast=contrast, safe_colors=s.safe_colors,
                  underline=s.underline_links, focus=s.strong_focus)


def moving(s) -> bool:
    """Whether things may move."""
    return s.animations and not still(s)


def still(s) -> bool:
    """Whether movement is asked to be kept to a minimum."""
    return not winapi.animations_on() if s.reduce_motion == "system" else s.reduce_motion == "on"


# ---- colours
#
# Higher contrast, for either look: 7:1 for text on everything it stands on (WCAG AAA), and 4.5:1 for the edges of
# controls, buttons' words and the gradient under white words. tests/test_access.py measures them.
_HIGH: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#000000", "surface": "#07080c", "surface2": "#151823", "field": "#000000", "border": "#8790a8",
        "hover": "#262c3d", "text": "#ffffff", "muted": "#d9ddea", "faint": "#a3abbf", "outline": "#c3c9d9",
        "accent": "#6a50ff", "accent_hover": "#5b40f0", "accent_text": "#ffffff", "link": "#cbc5ff",
        "select": "#2a2f70", "select_side": "#2a2f70", "success": "#5ff0b8", "warning": "#ffd166",
        "danger": "#ffa3b0", "danger_fill": "#c4163f", "mark": "#000000", "bar_bg": "#2b3142", "bar_done": "#7f9bff",
        "bar_active": "#ffffff", "grad_a": "#7c4dff", "grad_b": "#3563f5", "grad_c": "#0a7d99",
    },
    "light": {
        "bg": "#ffffff", "surface": "#ffffff", "surface2": "#eff0f4", "field": "#ffffff", "border": "#5c6272",
        "hover": "#dfe1ea", "text": "#000000", "muted": "#2c3140", "faint": "#5a6070", "outline": "#333847",
        "accent": "#3a2fd0", "accent_hover": "#2a20a8", "accent_text": "#ffffff", "link": "#2a20a8",
        "select": "#cfd2ff", "select_side": "#cfd2ff", "success": "#0b5a24", "warning": "#643c00",
        "danger": "#93082a", "danger_fill": "#a80f35", "mark": "#ffffff", "bar_bg": "#d5d8e2", "bar_done": "#2f4fd0",
        "bar_active": "#101a6b", "grad_a": "#6a35e8", "grad_b": "#2f55dd", "grad_c": "#0a6f88",
    },
}
# The legacy look's own accent, where it isn't the modern look's violet.
_HIGH_LEGACY = {
    "dark": {"accent": "#2f6fe0", "accent_hover": "#245cc0", "select": "#1f3f7a", "select_side": "#1f3f7a",
             "link": "#9cc2ff", "bar_done": "#5b9bff"},
    "light": {"accent": "#1442b0", "accent_hover": "#0e338c", "select": "#c6d8ff", "select_side": "#c6d8ff",
              "link": "#0e338c", "bar_done": "#1e53cf"},
}
# Modernized's orange, lightened (dark) or darkened (light) to 7:1 against the window, with whichever ink reads better on
# it; hairlines as strong as edges, as the EG apps' contrast themes have them.
_HIGH_MODERNIZED = {
    "dark": {"accent": "#ff7a3d", "accent_hover": "#ff8a54", "accent_text": "#000000", "select": "#572915",
             "select_side": "#572915", "link": "#ffa277", "bar_done": "#ff7a3d"},
    "light": {"accent": "#8b4322", "accent_hover": "#7a3b1e", "accent_text": "#ffffff", "select": "#e5d6ce",
              "select_side": "#e5d6ce", "link": "#72371c", "bar_done": "#8b4322"},
}
# Blue and orange are told apart with any of the common kinds of colour blindness.
_SAFE = {"dark": {"success": "#5ab0ff", "warning": "#f5d547", "danger": "#ff9a4d", "danger_fill": "#b34a00"},
         "light": {"success": "#0a5cad", "warning": "#6b5600", "danger": "#a84300", "danger_fill": "#a84300"}}
_SAFE_HIGH = {"dark": {"success": "#8cc8ff", "warning": "#ffe27a", "danger": "#ffb27a", "danger_fill": "#9c4000"},
              "light": {"success": "#00468b", "warning": "#544300", "danger": "#7d3100", "danger_fill": "#8a3600"}}


def colors(palette: dict[str, str], theme: str, look: str, access: Access) -> dict[str, str]:
    """A look's palette, with what accessibility changes about it."""
    c = dict(palette)
    if access.contrast:
        high = dict(_HIGH[theme])
        if look == "legacy":
            high.update(_HIGH_LEGACY[theme])
        elif look == "modernized":
            high.update(_HIGH_MODERNIZED[theme], line=high["border"])
        # (the legacy look has no gradient)
        c.update({k: v for k, v in high.items() if k in c or k in ("link", "danger_fill", "mark")})
    if access.safe_colors:
        c.update((_SAFE_HIGH if access.contrast else _SAFE)[theme])
    if access.focus:
        c["focus"] = c["text"]
    return c
