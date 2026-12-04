"""Colours, fonts, icon glyphs and the ttk style sheet.

Three looks, each dark or light: "modernized" (the one Downstream starts with: the legacy look's stillness, with the
modern look's layout and rounded controls, in the colours of the EG apps), "legacy" (the original flat look, unchanged)
and "modern" (gradients, glow and animation). Notifications follow the look: in the EG style in Modernized, as they
always were in the others (in the legacy colours and type: self.legacy, self.toast_fonts).

The modern look is deprecated: retired for now (config.MODERN_LOOK), so Downstream offers Modernized and legacy. Its
styles stay here, kept working by the tests, until it comes back or goes for good. Modernized shares its layout and its
controls (self.modern_layout); self.modern is the modern look's own style.
"""

from __future__ import annotations

import sys
import tkinter as tk
from pathlib import Path
from tkinter import font as tkfont
from tkinter import ttk

from .. import winapi
from . import accents, fx, motion
from .access import Access, colors

LOOKS = ("modernized", "modern", "legacy")

# Modernized's type: EG Tessel, the EG apps' own family, free under the SIL Open Font License 1.1 (downstream/fonts/
# OFL.txt). Downstream carries its static TTFs (Regular, SemiBold and Bold) and makes them usable to itself alone as it
# starts: nothing is installed in Windows. As with Segoe UI, its SemiBold is a family of its own. Should they not load,
# Modernized has Segoe UI, as before; the legacy look always does.
EG_TYPE = ("EG Tessel", "EG Tessel SemiBold")
TYPE_FILES = ("EGTessel-Regular.ttf", "EGTessel-SemiBold.ttf", "EGTessel-Bold.ttf")
_type_loaded: dict[Path, bool] = {}  # (each folder loaded from: whether its fonts could be)


def type_folder() -> Path:
    """Where Downstream keeps EG Tessel's files (and its licence): in the program files, or beside the source."""
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", "")) / "downstream" / "fonts"
    return Path(__file__).resolve().parent.parent / "fonts"


def load_type() -> bool:
    """Make EG Tessel usable by Downstream (once; after that, say whether it was)."""
    folder = type_folder()
    if folder not in _type_loaded:
        files = [folder / name for name in TYPE_FILES]
        _type_loaded[folder] = all(f.is_file() for f in files) and all([winapi.add_private_font(f) for f in files])
    return _type_loaded[folder]

# The legacy look's colours. Notifications use these in both looks.
PALETTES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#1b1d21",
        "surface": "#22252a",
        "surface2": "#2a2e34",
        "field": "#1f2226",
        "border": "#353a42",
        "hover": "#2f343b",
        "text": "#e8eaed",
        "muted": "#9ba2ac",
        "faint": "#6c737d",
        "accent": "#4c8dff",
        "accent_hover": "#6ea2ff",
        "accent_text": "#ffffff",
        "select": "#26406b",
        "select_side": "#2b3545",
        "success": "#3fb950",
        "warning": "#d6a234",
        "danger": "#f26a64",
        "outline": "#6f7681",  # the edge of a check box
        "bar_bg": "#30353d",
        "bar_done": "#3a7de0",
        "bar_active": "#8ab4ff",
    },
    "light": {
        "bg": "#f3f4f6",
        "surface": "#ffffff",
        "surface2": "#f6f7f9",
        "field": "#ffffff",
        "border": "#d7dbe1",
        "hover": "#eceef2",
        "text": "#1f2328",
        "muted": "#5d6670",
        "faint": "#9aa1aa",
        "accent": "#2563eb",
        "accent_hover": "#1e54d1",
        "accent_text": "#ffffff",
        "select": "#d5e3fd",
        "select_side": "#e3eaf7",
        "success": "#1f883d",
        "warning": "#b07a00",
        "danger": "#cf222e",
        "outline": "#868d97",
        "bar_bg": "#e2e5ea",
        "bar_done": "#2f6fe4",
        "bar_active": "#86aef5",
    },
}

# The modern look: deeper colours, and a violet-blue-cyan gradient (grad_a/b/c) for highlights. Text holds at
# least 4.5:1 against what it stands on and the outlines of controls 3:1 (WCAG 2.2 AA; tests/test_looks.py
# measures them). faint is only for what's disabled or decorative, which needn't. link: accent-coloured text;
# outline: the edge of a check box, and the foot of a text field (the retired modern look's).
MODERN_PALETTES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#0e1016",
        "surface": "#141722",
        "surface2": "#1b1f2d",
        "field": "#11141d",
        "border": "#262b3c",
        "hover": "#1f2435",
        "text": "#eef0f8",
        "muted": "#9aa2b8",
        "faint": "#5f677d",
        "accent": "#6453f2",
        "accent_hover": "#6d5efc",
        "accent_text": "#ffffff",
        "link": "#a99fff",
        "outline": "#717a92",
        "select": "#272c52",
        "select_side": "#232847",
        "success": "#34d399",
        "warning": "#f6b93b",
        "danger": "#fb6f84",
        "bar_bg": "#232839",
        "bar_done": "#5b7cff",
        "bar_active": "#c7d2fe",
        "grad_a": "#8b5cf6",
        "grad_b": "#4f7cff",
        "grad_c": "#22d3ee",
    },
    "light": {
        "bg": "#f4f5fa",
        "surface": "#ffffff",
        "surface2": "#f1f2f8",
        "field": "#ffffff",
        "border": "#dde1ec",
        "hover": "#eceef8",
        "text": "#151925",
        "muted": "#596178",
        "faint": "#9aa1b3",
        "accent": "#5b54f0",
        "accent_hover": "#4a43dd",
        "accent_text": "#ffffff",
        "link": "#4b43e0",
        "outline": "#7d8599",
        "select": "#e2e3ff",
        "select_side": "#e8e9ff",
        "success": "#15803d",
        "warning": "#9a5b00",
        "danger": "#cc1440",
        "bar_bg": "#e5e8f1",
        "bar_done": "#5b7cff",
        "bar_active": "#a5b4fc",
        "grad_a": "#7c4dff",
        "grad_b": "#4f6bff",
        "grad_c": "#06b6d4",
    },
}

# Modernized: the colours of the EG apps (Keyrondo, Freepad, EG Player). A dark window comes in three shades (SHADES):
# near-black, true black (for OLED screens) and a soft grey for whoever finds near-black too hard. One orange accent,
# with dark ink on it; the chosen row is the accent at about a fifth, not solid. line: the hairlines between areas
# (and round cards); border: the edges of controls. Measured as the modern look's are (tests/test_access.py).
MODERNIZED_PALETTES: dict[str, dict[str, str]] = {
    "dark": {
        "bg": "#151517", "surface": "#1a1a1d", "surface2": "#242428", "field": "#111113", "line": "#26262a",
        "border": "#35353b", "hover": "#303034", "text": "#e6e6ea", "muted": "#a0a0aa", "faint": "#74747e",
        "accent": "#ff7a3d", "accent_hover": "#ff854d", "accent_text": "#17120f", "link": "#ff7a3d",
        "outline": "#707074", "select": "#4c2f24", "select_side": "#3f2922", "success": "#56c28a",
        "warning": "#f0b13c", "danger": "#ff6b5e", "danger_fill": "#c25147", "bar_bg": "#353538",
        "bar_done": "#ff7a3d", "bar_active": "#ffb694",
    },
    "black": {
        "bg": "#000000", "surface": "#08080a", "surface2": "#17171a", "field": "#0c0c0e", "line": "#1b1b1f",
        "border": "#2b2b31", "hover": "#232326", "text": "#e6e6ea", "muted": "#a0a0aa", "faint": "#74747e",
        "accent": "#ff7a3d", "accent_hover": "#ff854d", "accent_text": "#17120f", "link": "#ff7a3d",
        "outline": "#66666b", "select": "#3e2115", "select_side": "#301a12", "success": "#56c28a",
        "warning": "#f0b13c", "danger": "#ff6b5e", "danger_fill": "#c25147", "bar_bg": "#252527",
        "bar_done": "#ff7a3d", "bar_active": "#ffb694",
    },
    "grey": {
        "bg": "#24252a", "surface": "#292a30", "surface2": "#34353c", "field": "#1f2024", "line": "#36373e",
        "border": "#45464f", "hover": "#3f4047", "text": "#e9e9ee", "muted": "#adaeb8", "faint": "#82838e",
        "accent": "#ff7a3d", "accent_hover": "#ff854d", "accent_text": "#17120f", "link": "#ff915e",
        "outline": "#818187", "select": "#583c33", "select_side": "#4b3732", "success": "#56c28a",
        "warning": "#f0b13c", "danger": "#ff7266", "danger_fill": "#bd544b", "bar_bg": "#424349",
        "bar_done": "#ff7a3d", "bar_active": "#ffb694",
    },
    "light": {
        "bg": "#eeeef1", "surface": "#f6f6f8", "surface2": "#ffffff", "field": "#ffffff", "line": "#e0e0e5",
        "border": "#d0d0d7", "hover": "#e6e6e9", "text": "#1d1d22", "muted": "#5a5a64", "faint": "#85858f",
        "accent": "#ec7139", "accent_hover": "#db6935", "accent_text": "#17120f", "link": "#a04d27",
        "outline": "#85858a", "select": "#f4d9ce", "select_side": "#f4e1d9", "success": "#1c7b4a",
        "warning": "#9b5c00", "danger": "#c93326", "danger_fill": "#c93326", "bar_bg": "#dcdcde",
        "bar_done": "#c25d2f", "bar_active": "#f6b89c",
    },
}
SHADES = ("dark", "black", "grey")  # a dark window's shade, in Modernized

# The type ramp. The legacy look's sizes are in points (as Windows' classic 9 pt interface); the modern look's in
# pixels at 100%, after Windows 11's ramp: body 14, caption 12, emphasis in semibold rather than bold.
LEGACY_TYPE = {"base": 9, "small": 8, "small_bold": (8, "bold"), "bold": (9, "bold"), "heading": (11, "bold"),
               "title": (13, "bold"), "mono": 9, "icon": 14, "icon_small": 10, "icon_tiny": 7, "icon_big": 22}
MODERN_TYPE = {"base": 14, "small": 12, "small_bold": (12, "semibold"), "bold": (14, "semibold"),
               "heading": (18, "semibold"), "title": (20, "semibold"), "mono": 13, "icon": 20, "icon_small": 16,
               "icon_tiny": 10, "icon_big": 28}
# Modernized's, in pixels too: the EG apps' ramp (caption 11, body 13, emphasis 13 semibold, subtitle 15, title 20).
MODERNIZED_TYPE = {"base": 13, "small": 11, "small_bold": (11, "semibold"), "bold": (13, "semibold"),
                   "heading": (15, "semibold"), "title": (20, "semibold"), "mono": 12, "icon": 18, "icon_small": 14,
                   "icon_tiny": 9, "icon_big": 26}

# Layouts the modern look replaces; the legacy look puts clam's own back.
_MODERN_LAYOUTS = ("TButton", "Accent.TButton", "Danger.TButton", "Link.TButton", "TEntry", "TCombobox",
                   "TSpinbox", "Horizontal.TProgressbar", "Success.Horizontal.TProgressbar",
                   "Danger.Horizontal.TProgressbar", "Muted.Horizontal.TProgressbar", "TNotebook.Tab", "TNotebook",
                   "Treeview.Heading")

# Button styles that fade between normal and hovered in the modern look.
FADE_STYLES = ("TButton", "Small.TButton", "Surface.TButton", "Accent.TButton", "Surface.Accent.TButton",
               "Danger.TButton", "Surface.Danger.TButton")
# The five steps of that fade (0 = normal look, 4 = hovered), as combinations of ttk's spare states, which
# a button only has while it's fading.
_FADE_BITS = [(1, 0, 0), (0, 1, 0), (1, 1, 0), (0, 0, 1), (1, 0, 1)]
FADE_STATES = [" ".join(("" if on else "!") + f"user{i + 1}" for i, on in enumerate(bits)) for bits in _FADE_BITS]
FADE_CLEAR = ["!user1", "!user2", "!user3"]

# State maps the modern look changes; each apply first puts back clam's own.
_MODERN_MAPS = [(style, option) for style, options in (
    ("TButton", ("foreground", "background")), ("Accent.TButton", ("foreground", "background")),
    ("Danger.TButton", ("background",)), ("TEntry", ("background",)),
    ("TCombobox", ("background", "lightcolor", "bordercolor", "darkcolor")),
    ("TSpinbox", ("background", "lightcolor", "bordercolor", "darkcolor")),
    ("TNotebook.Tab", ("foreground", "font", "padding")), ("Treeview.Heading", ("foreground",)),
) for option in options]

# Segoe Fluent Icons (Windows 11) / Segoe MDL2 Assets (Windows 10) code points.
GLYPHS = {
    "chevron": "",
    "add": "", "batch": "", "play": "", "pause": "", "stop": "",
    "delete": "", "settings": "", "folder": "", "open": "", "clock": "",
    "calendar": "", "link": "", "paste": "", "up": "", "down": "",
    "refresh": "", "search": "", "globe": "", "check": "", "error": "",
    "warning": "", "info": "", "download": "", "video": "", "music": "",
    "document": "", "package": "", "apps": "", "picture": "", "page": "",
    "all": "", "queue": "", "speed": "", "menu": "", "clear": "",
    "undo": "\ue7a7", "chart": "\ue9d2", "window": "\ue737", "keyboard": "\ue765",
    "lock": "\ue72e", "shield": "\uea18", "paint": "\ue790", "person": "\ue776", "bolt": "\ue945", "tag": "\ue8ec", "history": "\ue81c", "feed": "\ue701",
    "fold": "\ue8a0", "unfold": "\ue89f",  # (the sidebar's button: ClosePane, OpenPane)
    "paused": "", "done": "", "failed": "", "active": "", "copy": "",
}

FALLBACK_GLYPHS = {
    "add": "+", "batch": "≡", "play": "▶", "pause": "॥", "stop": "■", "delete": "✕", "settings": "⚙",
    "folder": "▭", "open": "↗", "clock": "◷", "calendar": "◷", "link": "∞", "paste": "⎘", "up": "▲",
    "down": "▼", "refresh": "↻", "search": "⌕", "globe": "◍", "check": "✓", "error": "✕", "warning": "!",
    "info": "i", "download": "↓", "video": "▶", "music": "♪", "document": "▤", "package": "▦",
    "apps": "▣", "picture": "▨", "page": "▯", "all": "≡", "queue": "☰", "speed": "»", "menu": "☰",
    "undo": "↶", "chart": "▤", "window": "▢", "keyboard": "⌨",
    "lock": "⚿", "shield": "⛉", "paint": "◑", "person": "☺", "bolt": "ϟ", "tag": "#", "history": "◷", "feed": "≋", "clear": "✕", "paused": "॥", "done": "✓", "failed": "✕", "active": "↓", "copy": "⎘", "chevron": "›",
    "fold": "«", "unfold": "»",
}

CATEGORY_GLYPHS = {
    "Video": "video", "Music": "music", "Documents": "document", "Compressed": "package",
    "Programs": "apps", "Images": "picture", "Other": "page",
}


def _over(dst: bytes | bytearray, src: bytes | bytearray) -> bytearray:
    """RGBA pixels `src` laid over opaque pixels `dst`."""
    out = bytearray(dst)
    for i in range(0, min(len(dst), len(src)), 4):
        a = src[i + 3] / 255
        for k in range(3):
            out[i + k] = int(src[i + k] * a + dst[i + k] * (1 - a))
        out[i + 3] = 255
    return out


# How tall the list's rows are, in each look (and how the settings call them).
ROWS = {"modern": {"compact": 29, "normal": 36, "roomy": 44}, "legacy": {"compact": 23, "normal": 28, "roomy": 36}}
ROWS["modernized"] = ROWS["modern"]


class Theme:
    def __init__(self, root: tk.Tk, name: str = "dark", look: str = "modernized", access: Access = Access(),
                 accent: str = "default", density: str = "normal", accent_icon: bool = True, shade: str = "dark"):
        self.root = root
        self.access = access
        self.accent_icon = accent_icon  # the app's icon is in those colours too
        self.accent = accent if accents.valid(accent) else "default"  # a set of colours (see accents.py)
        self.density = density if density in ROWS["modern"] else "normal"
        self.name = name if name in PALETTES else "dark"
        self.look = look if look in LOOKS else "modernized"
        self.shade = shade if shade in SHADES else "dark"  # (Modernized's dark windows)
        self._set_colors()
        self.dpi_scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
        self._first_zoom = access.zoom
        load_type()
        families = set(tkfont.families(root))
        self.icon_family = next((f for f in ("Segoe Fluent Icons", "Segoe MDL2 Assets") if f in families), None)
        self.mono_family = "Cascadia Mono" if "Cascadia Mono" in families else "Consolas"
        # (the type: its family, and its SemiBold's if it has one) Windows' own, and the EG apps' if it could be loaded
        self.windows_type = ("Segoe UI" if "Segoe UI" in families else tkfont.nametofont("TkDefaultFont").actual("family"),
                             "Segoe UI Semibold" if "Segoe UI Semibold" in families else None)
        self.eg_type = EG_TYPE if all(f in families for f in EG_TYPE) else None
        self.fonts = {name: tkfont.Font(root) for name in LEGACY_TYPE}
        # Notifications keep the legacy look's type in either look, as they keep its colours.
        self.toast_fonts = {name: tkfont.Font(root) for name in ("base", "bold", "small", "icon")}  # (the legacy look's notifications')
        self.link_font = tkfont.Font(root)
        self._set_type()
        # Only the modern look's own pieces (the startup animation, the toolbar) use these.
        display = next((f for f in ("Segoe UI Variable Display", "Segoe UI Semibold") if f in families),
                       self.ui_family)
        self.fonts["display"] = tkfont.Font(root, family=display, size=self._points(22), weight="bold")
        self.fonts["display_small"] = tkfont.Font(root, family=self.ui_family, size=self._points(10))
        self._listeners: list = []
        self._images: dict[str, tk.PhotoImage] = {}  # the modern look's ttk pictures, redrawn in place
        self._fading: dict[str, list] = {}  # buttons mid hover transition: path -> [0..1 now, target]

    def _points(self, size: int) -> int:
        """A font size in points: in pixels (as Tk takes them, below 0) when everything's size has been changed."""
        return size if self.access.zoom == 1.0 else -round(size * 96 / 72 * self.scale)

    @property
    def type(self) -> tuple[str, str | None]:
        """The look's type: EG Tessel in Modernized, Segoe UI in the others (its family, and its SemiBold's)."""
        return self.eg_type if self.modernized and self.eg_type else self.windows_type

    @property
    def ui_family(self) -> str:
        return self.type[0]

    @property
    def semibold_family(self) -> str | None:
        return self.type[1]

    def _set_type(self) -> None:
        """The look's type ramp, put on the fonts everything already uses."""
        def put(font, name, spec, modern, type_):
            size, weight = spec if isinstance(spec, tuple) else (spec, "normal")
            ui, semibold = type_
            family = (self.icon_family or ui) if name.startswith("icon") else self.mono_family if name == "mono" else ui
            if weight == "semibold":
                family, weight = (semibold, "normal") if semibold else (family, "bold")
            font.configure(family=family, size=-self.px(size) if modern else self._points(size), weight=weight)

        ramp = MODERNIZED_TYPE if self.modernized else MODERN_TYPE if self.modern else LEGACY_TYPE
        for name, spec in ramp.items():
            put(self.fonts[name], name, spec, self.modern_layout, self.type)
        for name, font in self.toast_fonts.items():
            put(font, name, LEGACY_TYPE[name], False, self.windows_type)
        put(self.link_font, "base", ramp["base"], self.modern_layout, self.type)
        self.link_font.configure(underline=self.access.underline)
        if "display" in self.fonts:
            self.fonts["display"].configure(size=self._points(22))
            self.fonts["display_small"].configure(size=self._points(10))

    def _set_colors(self) -> None:
        self.legacy = colors(PALETTES[self.name], self.name, "legacy", self.access)
        palette = self.palette()
        if self.accent != "default" and not self.access.contrast:
            palette = {**palette, **accents.colours(self.accent, palette, self.dark, self.modern_layout)}
        self.c = colors(palette, self.name, self.look, self.access)
        c = self.c
        self.gradient = fx.Gradient([c.get("grad_a", c["accent"]), c.get("grad_b", c["accent"]),
                                     c.get("grad_c", c["accent_hover"])])
        # The same colours as a loop, for things that slide along forever.
        self.flow = fx.Gradient(self.gradient.stops, cyclic=True)

    @property
    def logo_stops(self):
        """The app's icon's colours, as three stops (None for its own)."""
        if not self.accent_icon or self.accent == "default" or self.access.contrast:
            return None
        return accents.icon_stops(self.accent)

    @property
    def dark(self) -> bool:
        return self.name == "dark"

    @property
    def modern(self) -> bool:
        """The modern look's own style: gradients, glow, light, ripples (retired: config.MODERN_LOOK)."""
        return self.look == "modern"

    @property
    def modernized(self) -> bool:
        return self.look == "modernized"

    @property
    def modern_layout(self) -> bool:
        """The modern look's layout, sizes and rounded controls: the modern look's, and Modernized's."""
        return self.look in ("modern", "modernized")

    def palette(self, name: str | None = None) -> dict[str, str]:
        """The look's own colours for a theme (this one's if not said), before accents and accessibility."""
        name = name or self.name
        if self.modernized:
            return MODERNIZED_PALETTES[self.shade if name == "dark" else "light"]
        return (MODERN_PALETTES if self.modern else PALETTES)[name]

    @property
    def scale(self) -> float:
        return self.dpi_scale * self.access.zoom

    @property
    def focus_line(self) -> float:
        """How thick the outline is around what has the keyboard."""
        return max(1.4, 1.4 * self.scale) * (2 if self.access.focus else 1)

    def px(self, n: float) -> int:
        return int(round(n * self.scale))

    def glyph(self, key: str) -> str:
        if self.icon_family:
            return GLYPHS.get(key, "")
        return FALLBACK_GLYPHS.get(key, "")

    def on_change(self, callback) -> None:
        self._listeners.append(callback)

    def off_change(self, callback) -> None:
        if callback in self._listeners:
            self._listeners.remove(callback)

    def switch(self, name: str | None = None, look: str | None = None, access: Access | None = None,
               accent: str | None = None, density: str | None = None, accent_icon: bool | None = None,
               shade: str | None = None) -> None:
        if accent_icon is not None:
            self.accent_icon = accent_icon
        name = name if name in PALETTES else self.name
        look = look if look in LOOKS else self.look
        access = self.access if access is None else access
        accent = accent if accent and accents.valid(accent) else self.accent
        density = density if density in ROWS["modern"] else self.density
        shade = shade if shade in SHADES else self.shade
        if (name, look, access, accent, density, shade) == (self.name, self.look, self.access, self.accent,
                                                             self.density, self.shade):
            return
        self.name, self.look, self.access, self.accent, self.density = name, look, access, accent, density
        self.shade = shade
        self._set_colors()
        self.apply()
        for cb in list(self._listeners):
            try:
                cb()
            except tk.TclError:
                self.off_change(cb)

    def refresh(self) -> None:
        """Take up self.access, at the start (later, see switch)."""
        self._first_zoom = self.access.zoom
        self._set_colors()
        self.apply()

    # ------------------------------------------------------------------ ttk styling

    def apply(self) -> None:
        root, c, px, f = self.root, self.c, self.px, self.fonts
        self._set_type()
        self._settle_buttons()
        root._ds_theme = self  # the window's buttons answer to this theme now (see _button_hover)
        winapi.enable_dark_menus(self.dark)
        for name in ("TkDefaultFont", "TkTextFont", "TkMenuFont", "TkHeadingFont"):
            try:
                tkfont.nametofont(name).configure(family=self.ui_family, size=f["base"].cget("size"))
            except tk.TclError:
                pass
        root.configure(bg=c["bg"])
        style = ttk.Style(root)
        style.theme_use("clam")
        if not hasattr(self, "_clam_layouts"):
            self._clam_layouts = {name: style.layout(name.split(".", 1)[-1] if name.startswith(
                ("Accent.", "Danger.", "Link.", "Success.", "Muted.")) else name) for name in _MODERN_LAYOUTS}
            self._clam_maps = {pair: style.map(*pair) for pair in _MODERN_MAPS}
        # Put back clam's own state maps that the modern look changes, before styling on top as always. (A style
        # with no map of its own inherits the "." map; an empty one would block that, so a foreground with
        # none gets what "." gives it: faint when disabled.)
        for (name, option), value in self._clam_maps.items():
            if not value and option == "foreground":
                value = [("disabled", c["faint"])]
            style.map(name, **{option: value})

        style.configure(
            ".", background=c["bg"], foreground=c["text"], fieldbackground=c["field"], bordercolor=c["border"],
            lightcolor=c["bg"], darkcolor=c["bg"], troughcolor=c["bar_bg"], focuscolor=c["accent"],
            selectbackground=c["select"], selectforeground=c["text"], insertcolor=c["text"], font=f["base"],
            arrowcolor=c["muted"],
        )
        style.map(".", foreground=[("disabled", c["faint"])])

        style.configure("TFrame", background=c["bg"])
        style.configure("Surface.TFrame", background=c["surface"])
        style.configure("Card.TFrame", background=c["surface"], bordercolor=c.get("line", c["border"]), relief="solid", borderwidth=1)
        style.configure("TLabel", background=c["bg"], foreground=c["text"])
        style.configure("Muted.TLabel", foreground=c["muted"])
        style.configure("Small.TLabel", foreground=c["muted"], font=f["small"])
        style.configure("Bold.TLabel", font=f["bold"])
        style.configure("Heading.TLabel", font=f["heading"])
        style.configure("Title.TLabel", font=f["title"])
        style.configure("Danger.TLabel", foreground=c["danger"])
        style.configure("Success.TLabel", foreground=c["success"])
        style.configure("Warning.TLabel", foreground=c["warning"])
        for base in ("Surface", "SurfaceMuted", "SurfaceTitle", "SurfaceBold", "SurfaceSmall"):
            style.configure(f"{base}.TLabel", background=c["surface"])
        style.configure("SurfaceMuted.TLabel", foreground=c["muted"])
        style.configure("SurfaceSmall.TLabel", foreground=c["muted"], font=f["small"])
        style.configure("SurfaceTitle.TLabel", font=f["heading"])
        style.configure("SurfacePage.TLabel", background=c["surface"], font=f["title"])
        style.configure("SurfaceBold.TLabel", font=f["bold"])

        focus = c.get("focus", c["accent"])
        pad = (px(14), px(5))
        # (On the light window the raised surface barely shows, so a button there is a step darker instead.)
        fill = c["surface2"] if self.dark else fx.mix(c["bg"], c["border"], 0.55)
        over, down = (c["hover"], c["border"]) if self.dark else (c["border"], fx.mix(c["border"], c["text"], 0.12))
        off = c["surface"] if self.dark else fx.mix(c["bg"], c["border"], 0.2)
        style.configure(
            "TButton", background=fill, foreground=c["text"], bordercolor=c["border"],
            lightcolor=fill, darkcolor=fill, padding=pad, relief="flat", anchor="center",
        )
        style.map(
            "TButton",
            background=[("disabled", off), ("pressed", down), ("active", over)],
            lightcolor=[("disabled", off), ("pressed", down), ("active", over)],
            darkcolor=[("disabled", off), ("pressed", down), ("active", over)],
            bordercolor=[("focus", focus)],
        )
        danger = c.get("danger_fill", c["danger"])
        style.configure(
            "Accent.TButton", background=c["accent"], foreground=c["accent_text"], bordercolor=c["accent"],
            lightcolor=c["accent"], darkcolor=c["accent"], font=f["bold"],
        )
        style.map(
            "Accent.TButton",
            background=[("disabled", c["border"]), ("pressed", c["accent_hover"]), ("active", c["accent_hover"])],
            lightcolor=[("active", c["accent_hover"])],
            darkcolor=[("active", c["accent_hover"])],
            foreground=[("disabled", c["muted"])],
            bordercolor=[("focus", c["accent_text"])],
        )
        style.configure(
            "Danger.TButton", background=danger, foreground="#ffffff", bordercolor=danger,
            lightcolor=danger, darkcolor=danger, font=f["bold"],
        )
        style.map("Danger.TButton", background=[("active", danger), ("pressed", danger)],
                  bordercolor=[("focus", c["text"])])
        # Their edges, which the legacy look's flat buttons don't show, when edges are asked for.
        edges = not self.modern_layout and (self.access.contrast or self.access.focus)
        style.configure("TButton", relief="raised" if edges else "flat")
        for name in ("TButton", "Accent.TButton", "Danger.TButton") if self.access.focus and not self.modern_layout else ():
            for option in ("lightcolor", "darkcolor"):  # (inside its edge: twice as thick)
                style.map(name, **{option: [("focus", c["text"])] + style.map(name, option)})
        style.configure("Small.TButton", padding=(px(8), px(2)), font=f["small"])
        style.configure("Link.TButton", background=c["bg"], foreground=c.get("link", c["accent"]), bordercolor=c["bg"],
                        lightcolor=c["bg"], darkcolor=c["bg"], padding=(0, 0), font=self.link_font)
        style.map("Link.TButton", background=[("active", c["bg"])],
                  bordercolor=[("focus", c["focus"] if self.access.focus else c["bg"])],
                  foreground=[("active", c["text"] if self.modern_layout else c["accent_hover"])],
                  lightcolor=[("active", c["bg"])], darkcolor=[("active", c["bg"])])

        field_pad = (px(6), px(4))
        style.configure(
            "TEntry", fieldbackground=c["field"], foreground=c["text"], bordercolor=c["border"],
            lightcolor=c["field"], darkcolor=c["field"], insertcolor=c["text"], padding=field_pad,
        )
        style.map(
            "TEntry",
            bordercolor=[("focus", focus)], lightcolor=[("focus", focus)],
            darkcolor=[("focus", focus)] if self.access.focus else [],
            fieldbackground=[("readonly", c["surface2"]), ("disabled", c["surface"])],
            background=[("readonly", c["bg"]), ("disabled", c["bg"])],  # (clam's is light grey, and shows at the corners)
        )
        style.configure("Search.TEntry", background=c["surface"], fieldbackground=c["surface2"],
                        lightcolor=c["surface2"], darkcolor=c["surface2"])  # (Settings' search box, on its side panel)
        for widget in ("TCombobox", "TSpinbox"):
            style.configure(
                widget, fieldbackground=c["field"], background=c["surface2"], foreground=c["text"],
                arrowcolor=c["muted"], bordercolor=c["border"], lightcolor=c["field"], darkcolor=c["field"],
                padding=field_pad, insertcolor=c["text"], arrowsize=px(12),
            )
            style.map(
                widget,
                fieldbackground=[("readonly", c["field"]), ("disabled", c["surface"])],
                foreground=[("readonly", c["text"]), ("disabled", c["faint"])],
                selectbackground=[("readonly", c["field"])], selectforeground=[("readonly", c["text"])],
                bordercolor=[("focus", focus)], lightcolor=[("focus", focus)],
                darkcolor=[("focus", focus)] if self.access.focus else [],
                background=[("active", c["hover"]), ("pressed", c["border"])], arrowcolor=[("active", c["text"])],
            )
        root.option_add("*TCombobox*Listbox.background", c["field"])
        root.option_add("*TCombobox*Listbox.foreground", c["text"])
        root.option_add("*TCombobox*Listbox.selectBackground", c["select"])
        root.option_add("*TCombobox*Listbox.selectForeground", c["text"])
        root.option_add("*TCombobox*Listbox.font", f["base"])
        root.option_add("*TCombobox*Listbox.borderWidth", 0)

        self._make_indicators(style)
        for widget in ("TCheckbutton", "TRadiobutton"):
            style.configure(widget, background=c["bg"], foreground=c["text"], padding=(0, px(2)),
                            focuscolor=c["focus"] if self.access.focus else c["bg"], focusthickness=px(2))
            style.map(widget, background=[("active", c["bg"])], foreground=[("disabled", c["faint"])])

        style.configure("TNotebook", background=c["bg"], bordercolor=c["border"], lightcolor=c["bg"],
                        darkcolor=c["bg"], tabmargins=(0, 0, 0, 0))
        style.configure("TNotebook.Tab", background=c["surface2"], foreground=c["muted"], padding=(px(14), px(6)),
                        bordercolor=c["border"], lightcolor=c["surface2"], darkcolor=c["surface2"])
        style.map("TNotebook.Tab", background=[("selected", c["bg"]), ("active", c["hover"])],
                  foreground=[("selected", c["text"])], lightcolor=[("selected", c["bg"])],
                  expand=[("selected", (0, 0, 0, 0))],
                  padding=[])  # (clam gives the chosen tab other padding, which sets its words lower than the rest)
        # Bare.TNotebook: pages only, chosen from a list beside them (Settings).
        style.layout("Bare.TNotebook", [])
        style.layout("Bare.TNotebook.Tab", [])
        style.configure("Bare.TNotebook", padding=0, borderwidth=0, background=c["bg"])

        style.configure(
            "Treeview", background=c["surface"], fieldbackground=c["surface"], foreground=c["text"],
            bordercolor=c["surface"], lightcolor=c["surface"], darkcolor=c["surface"], rowheight=px(ROWS["legacy"][self.density]),
            font=f["base"],
        )
        style.map("Treeview", background=[("selected", c["select"])], foreground=[("selected", c["text"])])
        style.layout("Treeview", [("Treeview.treearea", {"sticky": "nswe"})])
        # No expand indicator or dotted focus ring: this is a flat list, not a tree.
        style.layout("Treeview.Item", [("Treeitem.padding", {"sticky": "nswe", "children": [
            ("Treeitem.image", {"side": "left", "sticky": ""}),
            ("Treeitem.text", {"side": "left", "sticky": ""})]})])
        style.configure(
            "Treeview.Heading", background=c["surface"], foreground=c["muted"], bordercolor=c["border"],
            lightcolor=c["surface"], darkcolor=c["surface"], relief="flat", padding=(px(2), px(6)),  # (over their cells)
            font=f["small_bold"],
        )
        style.map("Treeview.Heading", background=[("active", c["hover"])], lightcolor=[("active", c["hover"])],
                  darkcolor=[("active", c["hover"])])

        for orient in ("Vertical", "Horizontal"):
            style.configure(
                f"{orient}.TScrollbar", background=c["border"], troughcolor=c["surface"], bordercolor=c["surface"],
                lightcolor=c["border"], darkcolor=c["border"], arrowcolor=c["muted"], gripcount=0,
                arrowsize=px(10),
            )
            style.map(f"{orient}.TScrollbar", background=[("active", c["faint"]), ("pressed", c["muted"])],
                      lightcolor=[("active", c["faint"])], darkcolor=[("active", c["faint"])])
        style.layout("Vertical.TScrollbar", [
            ("Vertical.Scrollbar.trough", {"sticky": "ns", "children": [
                ("Vertical.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])
        style.layout("Horizontal.TScrollbar", [
            ("Horizontal.Scrollbar.trough", {"sticky": "we", "children": [
                ("Horizontal.Scrollbar.thumb", {"expand": "1", "sticky": "nswe"})]})])

        style.configure("Horizontal.TProgressbar", background=c["accent"], troughcolor=c["bar_bg"],
                        bordercolor=c["bar_bg"], lightcolor=c["accent"], darkcolor=c["accent"], thickness=px(8))
        style.configure("Success.Horizontal.TProgressbar", background=c["success"], lightcolor=c["success"],
                        darkcolor=c["success"])
        style.configure("Danger.Horizontal.TProgressbar", background=c["danger"], lightcolor=c["danger"],
                        darkcolor=c["danger"])
        style.configure("Muted.Horizontal.TProgressbar", background=c["faint"], lightcolor=c["faint"],
                        darkcolor=c["faint"])

        # A hairline (clam's divider is a bright groove).
        separator = self._element(style, "DS.Separator.line", self._picture("divider", 240, 1, fx.solid_rows(
            240, 1, fx.rgb(c.get("line", c["border"])))), [], sticky="we", width=8, height=1)
        style.layout("Horizontal.TSeparator", [(separator, {"sticky": "we"})])
        style.configure("TLabelframe", background=c["bg"], bordercolor=c["border"], lightcolor=c["bg"],
                        darkcolor=c["bg"], padding=px(10))
        style.configure("TLabelframe.Label", background=c["bg"], foreground=c["muted"], font=f["small_bold"])
        style.configure("TPanedwindow", background=c["bg"])
        style.configure("Sash", sashthickness=px(5), gripcount=0, background=c["bg"], lightcolor=c["bg"],
                        bordercolor=c["bg"])

        root.option_add("*Text.background", c["field"])
        root.option_add("*Text.foreground", c["text"])
        root.option_add("*Text.insertBackground", c["text"])
        root.option_add("*Text.selectBackground", c["select"])
        root.option_add("*Text.selectForeground", c["text"])
        root.option_add("*Text.font", f["base"])
        root.option_add("*Text.relief", "flat")
        root.option_add("*Text.highlightThickness", 1)
        root.option_add("*Text.highlightBackground", c["border"])
        root.option_add("*Text.highlightColor", c["accent"])

        if self.modern_layout:
            self._apply_modern(style)
        else:
            for name, layout in self._clam_layouts.items():
                style.layout(name, layout)
            style.configure("TNotebook.Tab", font=f["base"])  # what it inherits anyway

    # ------------------------------------------------------------------ the modern look's controls (Modernized's too)

    def _picture(self, key: str, width: int, height: int, rows) -> tk.PhotoImage:
        """A ttk element picture, redrawn in place when the colours change (elements can't be re-made)."""
        self._images[key] = fx.photo(self.root, width, height, rows, self._images.get(key))
        return self._images[key]

    def _named(self, name: str) -> str:
        """An element's name at this size: one can't be made again, and its options hold sizes."""
        return name if self.access.zoom == self._first_zoom else f"Z{round(self.access.zoom * 100)}.{name}"

    def _element(self, style: ttk.Style, name: str, default: tk.PhotoImage, states: list, **options) -> str:
        name = self._named(name)
        if name not in style.element_names():  # (made on an earlier apply: its pictures were just redrawn)
            style.element_create(name, "image", default, *states, **options)
        return name

    def _apply_modern(self, style: ttk.Style) -> None:
        """Rounded buttons, fields, progress bars and scroll bars, and underlined notebook tabs."""
        c, px, f = self.c, self.px, self.fonts
        r = px(6 if self.modernized else 4)  # (the EG apps' controls are rounder)
        hairline = c.get("line", c["border"])
        size = 2 * (r + 1) + 2
        line = max(1.0, self.scale)
        focus_line = self.focus_line
        focus = c.get("focus", c["accent"])
        danger = c.get("danger_fill", c["danger"])
        n = self._named
        # ttk fills a control by repeating the middle of its picture, one copy at a time, so a tiny middle
        # means hundreds of copies per redraw (about 10 ms a button). The pictures are drawn with a big
        # middle instead (one or two copies, about 1 ms), and width/height keep the control's size what
        # the small picture asked for.
        big_w, big_h = size + 96, size + 40

        def box(key, fill, border, width=line, fill_alpha=1.0):
            return self._picture(key, big_w, big_h, fx.rounded_rows(big_w, big_h, r, fill, fill_alpha=fill_alpha,
                                                                    border=border, border_width=width))

        def field_box(key, fill, border, foot, width=line):
            """A text field: a quiet edge, and a foot that shows where it is (3:1)."""
            rows = fx.rounded_rows(big_w, big_h, r, fill, border=border, border_width=width)
            strong = fx.rounded_rows(big_w, big_h, r, fill, border=foot, border_width=max(width, line))
            deep = max(1, round(line))
            return self._picture(key, big_w, big_h, rows[:-deep] + strong[-deep:])

        # ---- buttons
        b = {
            "normal": box("btn", c["surface2"], c["border"]),
            "hover": box("btn_hover", c["hover"], fx.mix(c["border"], c["text"], 0.18)),
            "pressed": box("btn_pressed", c["border"], c["border"]),
            "disabled": box("btn_disabled", c["surface"], c["border"]),
            "focus": box("btn_focus", c["surface2"], focus, focus_line),
            "focus_hover": box("btn_focus_hover", c["hover"], focus, focus_line),
        }
        accent_edge = fx.lighten(c["accent"], 0.12)
        a = {
            "normal": box("acc", c["accent"], accent_edge),
            "hover": box("acc_hover", c["accent_hover"], fx.lighten(c["accent_hover"], 0.12)),
            "pressed": box("acc_pressed", fx.mix(c["accent"], "#000000", 0.12), c["accent"]),
            "disabled": box("acc_disabled", c["border"], c["border"]),
            "focus": box("acc_focus", c["accent"], c["accent_text"], focus_line),
        }
        d = {
            "normal": box("dng", danger, fx.lighten(danger, 0.12)),
            "hover": box("dng_hover", fx.lighten(danger, 0.1), fx.lighten(danger, 0.2)),
            "pressed": box("dng_pressed", fx.mix(danger, "#000000", 0.12), danger),
            "focus": box("dng_focus", danger, c["text"], focus_line),
        }
        # Hover transitions: a ttk button is hovered or not, so the moments in between are five more
        # pictures per kind of button, from its normal look (0) to its hovered one (4). A button shows
        # picture n while it has the spare states FADE_STATES[n] (see _button_hover): changing a state only
        # redraws the button, where changing its style would rebuild it.
        kinds = {
            "Plain": (c["surface2"], c["border"], c["hover"], fx.mix(c["border"], c["text"], 0.18), focus),
            "Accent": (c["accent"], accent_edge, c["accent_hover"], fx.lighten(c["accent_hover"], 0.12),
                       c["accent_text"]),
            "Danger": (danger, fx.lighten(danger, 0.12), fx.lighten(danger, 0.1),
                       fx.lighten(danger, 0.2), c["text"]),
        }
        fades = {}
        for kind, (fill0, edge0, fill1, edge1, focus_edge) in kinds.items():
            focused, plain = [], []
            for i, spec in enumerate(FADE_STATES):
                fill, edge = fx.mix(fill0, fill1, i / 4), fx.mix(edge0, edge1, i / 4)
                focused.append((f"focus {spec}", box(f"fade_{kind}_{i}_focus", fill, focus_edge, focus_line)))
                plain.append((spec, box(f"fade_{kind}_{i}", fill, edge)))
            fades[kind] = focused + plain
        opts = {"border": r + 1, "padding": px(2), "sticky": "nsew", "width": size, "height": size}
        self._element(style, "Modern.Button.border", b["normal"], [
            ("disabled", b["disabled"]), ("pressed", b["pressed"]), *fades["Plain"],
            ("focus active", b["focus_hover"]), ("active", b["hover"]), ("focus", b["focus"])], **opts)
        self._element(style, "Modern.Accent.border", a["normal"], [
            ("disabled", a["disabled"]), ("pressed", a["pressed"]), *fades["Accent"], ("active", a["hover"]),
            ("focus", a["focus"])], **opts)
        self._element(style, "Modern.Danger.border", d["normal"], [
            ("pressed", d["pressed"]), *fades["Danger"], ("active", d["hover"]), ("focus", d["focus"])], **opts)
        if not getattr(self.root, "_ds_hover_bound", False):
            self.root._ds_hover_bound = True
            for sequence, entering in (("<Enter>", True), ("<Leave>", False)):
                self.root.bind_class("TButton", sequence, lambda e, on=entering: self.root._ds_theme._button_hover(
                    e.widget, on, event=True), add="+")

        def button_layout(element):
            # (No "border" flag: with an image element it hides the label.)
            return [(element, {"sticky": "nswe", "children": [
                ("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})]})]

        style.layout("TButton", button_layout(n("Modern.Button.border")))
        style.layout("Accent.TButton", button_layout(n("Modern.Accent.border")))
        style.layout("Danger.TButton", button_layout(n("Modern.Danger.border")))
        link = [("Button.padding", {"sticky": "nswe", "children": [("Button.label", {"sticky": "nswe"})]})]
        if self.access.focus:
            link = [("Button.focus", {"sticky": "nswe", "children": link})]
            style.configure("Link.TButton", focuscolor=c["focus"], focusthickness=px(2))
        style.layout("Link.TButton", link)
        # A widget's background shows through the rounded corners: make it the colour around the button.
        for name in ("TButton", "Accent.TButton", "Danger.TButton"):
            style.configure(name, background=c["bg"])
            style.map(name, background=[])
        for name in ("Surface.TButton", "Surface.Accent.TButton", "Surface.Danger.TButton"):  # buttons on panels
            style.configure(name, background=c["surface"])  # (the details pane, Modernized's footer bands)
        style.configure("TButton", padding=(px(14), px(4)))
        style.map("TButton", foreground=[("disabled", c["faint"])])
        style.map("Accent.TButton", foreground=[("disabled", c["muted"])])

        # ---- text fields
        hover_edge = fx.mix(c["border"], c["text"], 0.2)
        if self.modernized:  # (the EG apps' fields: one even edge all round, flush, no line along the foot)
            e = {"normal": box("field", c["field"], c["border"]), "hover": box("field_hover", c["field"], hover_edge)}
        else:
            e = {"normal": field_box("field", c["field"], c["border"], c["outline"]),
                 "hover": field_box("field_hover", c["field"], hover_edge, c["muted"])}
        e.update({
            "focus": box("field_focus", c["field"], focus, focus_line),
            "disabled": box("field_disabled", c["surface"], c["border"]),
            "readonly": box("field_readonly", c["surface2"], c["border"]),
        })
        self._element(style, "Modern.Entry.field", e["normal"], [
            ("disabled", e["disabled"]), ("focus", e["focus"]), ("readonly", e["readonly"]),
            ("hover", e["hover"])], border=r + 1, padding=px(2), sticky="nsew", width=size, height=size)
        self._element(style, "Modern.Combobox.field", e["normal"], [
            ("disabled", e["disabled"]), ("focus", e["focus"]), ("hover", e["hover"])],
            border=r + 1, padding=px(2), sticky="nsew", width=size, height=size)
        style.layout("TEntry", [(n("Modern.Entry.field"), {"sticky": "nswe", "border": "1", "children": [
            ("Entry.padding", {"sticky": "nswe", "children": [("Entry.textarea", {"sticky": "nswe"})]})]})])

        # The arrows: chevrons drawn on nothing, so the rounded field shows round them. (clam's arrow buttons are
        # filled with the widget's background, which then had to be the field's colour, and showed at the field's
        # rounded corners: dark corners on a card.) The names end as clam's do: ttk's spinbox finds its arrows by them.
        from .images import _segment_distance

        def chevron(key, colour, w, h, up=False):
            ink, half = fx.rgb(colour), max(0.65, 0.65 * self.scale)
            s, cx, cy = px(4), w / 2, h / 2
            tip, ends = (cy - s / 2, cy + s / 2) if up else (cy + s / 2, cy - s / 2)
            rows = []
            for y in range(h):
                row = bytearray()
                for x in range(w):
                    d = min(_segment_distance(x + 0.5, y + 0.5, cx - s, ends, cx, tip),
                            _segment_distance(x + 0.5, y + 0.5, cx, tip, cx + s, ends))
                    row += bytes((*ink, round(255 * max(0.0, min(1.0, half + 0.5 - d)))))
                rows.append(row)
            return self._picture(key, w, h, rows)

        aw, ah = px(12) + 1, px(12)  # (clam's arrow's room, arrowsize and a pixel: the controls keep their size)
        arrow = {state: chevron(f"arrow_{state}", c[colour], aw, ah)
                 for state, colour in (("normal", "muted"), ("active", "text"), ("disabled", "faint"))}
        down = self._element(style, "Modern.Combobox.downarrow", arrow["normal"], [
            ("disabled", arrow["disabled"]), ("active", arrow["active"])], sticky="")
        sw, sh = px(12) + 1, px(9)
        spin = {(way, state): chevron(f"spin_{way}_{state}", c[colour], sw, sh, up=way == "up")
                for way in ("up", "down") for state, colour in (("normal", "muted"), ("active", "text"), ("disabled", "faint"))}
        up_name, down_name = (self._element(style, f"Modern.Spinbox.{way}arrow", spin[(way, "normal")], [
            ("disabled", spin[(way, "disabled")]), ("active", spin[(way, "active")])], sticky="")
            for way in ("up", "down"))
        style.layout("TCombobox", [(n("Modern.Combobox.field"), {"sticky": "nswe", "children": [
            (down, {"side": "right", "sticky": "ns"}),
            ("Combobox.padding", {"sticky": "nswe", "children": [("Combobox.textarea", {"sticky": "nswe"})]})]})])
        style.layout("TSpinbox", [(n("Modern.Entry.field"), {"side": "top", "sticky": "we", "children": [
            ("null", {"side": "right", "sticky": "", "children": [
                (up_name, {"side": "top", "sticky": "e"}),
                (down_name, {"side": "bottom", "sticky": "e"})]}),
            ("Spinbox.padding", {"sticky": "nswe", "children": [("Spinbox.textarea", {"sticky": "nswe"})]})]})])
        for widget in ("TCombobox", "TSpinbox"):
            # The colour round the field, at its rounded corners (as a text field's: on a card, the card's: cards.py).
            style.configure(widget, background=c["bg"], lightcolor=c["field"], darkcolor=c["field"],
                            bordercolor=c["field"])
            style.map(widget, background=[], lightcolor=[], bordercolor=[], darkcolor=[])

        # ---- progress bars: a rounded track and fill
        h = px(8)
        cap = h // 2
        width = 2 * cap + 2
        long_w = width + 240  # (a big middle, as above)

        def stadium(key, color):
            return self._picture(key, long_w, h, fx.rounded_rows(long_w, h, h / 2, color))

        trough = stadium("trough", c["bar_bg"])
        self._element(style, "Modern.Progress.trough", trough, [], border=(cap, 0), sticky="nsew", width=width)
        for name, color in (("Horizontal", c["accent"]), ("Success.Horizontal", c["success"]),
                            ("Danger.Horizontal", c["danger"]), ("Muted.Horizontal", c["faint"])):
            element = f"Modern.Progress.{name}.pbar"
            self._element(style, element, stadium(f"pbar_{name}", color), [], border=(cap, 0), sticky="nsew",
                          width=width)
            style.layout(f"{name}.TProgressbar", [(n("Modern.Progress.trough"), {"sticky": "nswe", "children": [
                (n(element), {"side": "left", "sticky": "ns"})]})])
            style.configure(f"{name}.TProgressbar", background=c["bg"])  # shows at the rounded ends

        # ---- scroll bars: a thin rounded thumb that widens under the pointer
        sw = px(12)
        tl = sw // 2 - 1
        for orient in ("Vertical", "Horizontal"):
            short = 2 * tl + 4
            wide, long_ = (sw, short + 160) if orient == "Vertical" else (short + 160, sw)
            pics = {}
            for state, inset, color in (("normal", px(3), fx.mix(c["surface"], c["text"], 0.22)),
                                        ("active", px(2), fx.mix(c["surface"], c["text"], 0.34)),
                                        ("pressed", px(2), fx.mix(c["surface"], c["text"], 0.45))):
                pics[state] = self._picture(f"thumb_{orient}_{state}", wide, long_, fx.rounded_rows(
                    wide, long_, sw, color, inset=inset))
            element = f"Modern.{orient}.thumb"
            size_opt = {"height": short} if orient == "Vertical" else {"width": short}
            self._element(style, element, pics["normal"], [("pressed", pics["pressed"]), ("active", pics["active"])],
                          border=tl, sticky="nsew", **size_opt)
            sticky = "ns" if orient == "Vertical" else "we"
            style.layout(f"{orient}.TScrollbar", [(f"{orient}.Scrollbar.trough", {"sticky": sticky, "children": [
                (n(element), {"expand": "1", "sticky": "nswe"})]})])
            style.configure(f"{orient}.TScrollbar", troughcolor=c["surface"], bordercolor=c["surface"],
                            lightcolor=c["surface"], darkcolor=c["surface"])

        # ---- notebook: plain tabs, the chosen one underlined in the accent colour
        ts = px(16)
        tw, th = ts + 96, ts + 24  # (a big middle, as above)
        under = max(2, px(2))

        def tab_rows(bar):
            rows = [bytearray(row) for row in fx.solid_rows(tw, th, fx.rgb(c["bg"]))]
            if bar:
                x0 = 4 * px(4)
                line_rows = fx.rounded_rows(tw - 2 * px(4), under, under / 2, bar)
                for i, lr in enumerate(line_rows):
                    y = th - under - px(1) + i
                    rows[y][x0:x0 + len(lr)] = _over(rows[y][x0:x0 + len(lr)], lr)
            return rows

        tab = {
            "normal": self._picture("tab", tw, th, tab_rows(None)),
            "active": self._picture("tab_active", tw, th, tab_rows(c["border"])),
            "selected": self._picture("tab_selected", tw, th, tab_rows(c["accent"])),
        }
        self._element(style, "Modern.Notebook.tab", tab["normal"], [("selected", tab["selected"]),
                                                                    ("active", tab["active"])],
                      border=px(6), sticky="nsew", width=ts, height=ts)
        cw, ch = 8 + 480, 8 + 360  # the panel under the tabs is large: so is the middle of its picture
        client_rows = [bytearray(row) for row in fx.solid_rows(cw, ch, fx.rgb(c["bg"]))]
        client_rows[0] = bytearray(fx.solid_rows(cw, 1, fx.rgb(hairline))[0])
        self._element(style, "Modern.Notebook.client", self._picture("client", cw, ch, client_rows), [],
                      border=(1, 2, 1, 1), sticky="nsew", width=8, height=8)
        style.layout("TNotebook.Tab", [(n("Modern.Notebook.tab"), {"sticky": "nswe", "children": [
            ("Notebook.padding", {"side": "top", "sticky": "nswe", "children": [
                ("Notebook.label", {"side": "top", "sticky": ""})]})]})])
        # Glide.TNotebook: the chosen tab draws no line of its own; modern.TabGlide draws one that glides
        # from tab to tab.
        self._element(style, "Modern.Notebook.glidetab", tab["normal"], [("selected", tab["normal"]),
                                                                         ("active", tab["active"])],
                      border=px(6), sticky="nsew", width=ts, height=ts)
        style.layout("Glide.TNotebook.Tab", [(n("Modern.Notebook.glidetab"), {"sticky": "nswe", "children": [
            ("Notebook.padding", {"side": "top", "sticky": "nswe", "children": [
                ("Notebook.label", {"side": "top", "sticky": ""})]})]})])
        self.tab_line = (px(4), under, px(1))  # the line: in from the tab's sides, thick, up from its foot
        style.layout("TNotebook", [(n("Modern.Notebook.client"), {"sticky": "nswe"})])
        style.configure("TNotebook", tabmargins=(0, 0, 0, 0))
        style.configure("TNotebook.Tab", padding=(px(14), px(7)), font=f["base"])
        # (Bold would make the chosen tab wider, and move its neighbours.)
        style.map("TNotebook.Tab", foreground=[("selected", c["text"]), ("active", c["text"])], font=[], padding=[])

        style.configure("Sash", sashthickness=px(3))  # (between the cards, whose shadows make up the rest of the gap)

        # ---- the download list: taller rows, quieter headings
        style.configure("Treeview", rowheight=px(ROWS["modern"][self.density]))
        style.configure("Treeview.Heading", padding=(px(4), px(7)), foreground=c["muted"])
        style.map("Treeview.Heading", foreground=[("active", c["text"])])
        # The headings stand a little proud of the rows: a band that's lighter at the top, with a hairline
        # under it. (Lighter still under the pointer.) In Modernized the band is flat, as the EG apps' table headers.
        hw, hh = 64 + 160, px(30) + 40

        def heading_rows(lift):
            rows = []
            top = fx.rgb(fx.mix(c["surface"], c["text"] if self.dark else c["accent"], lift))
            base = fx.rgb(c["surface"])
            band = px(30)
            for y in range(hh - 1):
                k = 1.0 if self.modernized else max(0.0, 1 - y / band) ** 1.6
                col = [base[i] + (top[i] - base[i]) * k for i in range(3)]
                rows.append(bytes(fx.solid_rows(hw, 1, col)[0]))
            rows.append(bytes(fx.solid_rows(hw, 1, fx.rgb(hairline))[0]))
            return rows

        lift = (0.0, 0.05) if self.modernized else (0.05, 0.09) if self.dark else (0.035, 0.06)
        self._element(style, "Modern.Treeheading.cell", self._picture("heading", hw, hh, heading_rows(lift[0])),
                      [("active", self._picture("heading_active", hw, hh, heading_rows(lift[1])))],
                      border=(0, 0, 0, 1), sticky="nsew", width=8, height=8)
        style.layout("Treeview.Heading", [(n("Modern.Treeheading.cell"), {"sticky": "nswe"}), (
            "Treeheading.padding", {"sticky": "nswe", "children": [
                ("Treeheading.image", {"side": "right", "sticky": ""}), ("Treeheading.text", {"sticky": "we"})]})])

    def _button_hover(self, widget, entering: bool, event: bool = False) -> None:
        """Fade a button's hover look in or out (the modern look and Modernized; legacy buttons change at once)."""
        if not self.modern_layout or not isinstance(widget, ttk.Button):
            return
        clock = fx.clock_for(self.root)
        if not clock.enabled:
            return
        key = str(widget)
        if event:
            # Go by where the pointer really is: Tk can send a Leave and an Enter again while it stays put.
            try:
                x, y = widget.winfo_pointerxy()
                entering = str(widget.tk.call("winfo", "containing", x, y)) == key
            except tk.TclError:
                return
        if len(self._fading) > 32:  # forget buttons that were closed mid-transition
            self._fading = {k: v for k, v in self._fading.items() if int(self.root.tk.call("winfo", "exists", k))}
        target = 1.0 if entering else 0.0
        fade = self._fading.get(key)
        if fade is not None and fade[1] == target:
            return  # already on its way
        try:
            if fade is None:
                style = (str(widget.cget("style")) or "TButton").removeprefix("Card.")  # (a button on a card: cards.py)
                if widget.instate(["disabled"]) or style not in FADE_STYLES:
                    return  # link buttons and anything unusual change at once, as ttk does it
                fade = self._fading[key] = [1.0 - target, target]
        except tk.TclError:
            return
        fade[1] = target
        start = fade[0]

        def step(t):
            fade[0] = start + (target - start) * t
            widget.state(FADE_STATES[round(fade[0] * 4)].split())

        def done():
            self._fading.pop(key, None)
            widget.state(FADE_CLEAR)  # its own look again: hovered or not, as ttk says

        if self.modernized:  # (the EG apps': quicker, 83 ms in and 167 out)
            clock.tween((self, key), motion.FASTER if entering else motion.FAST, step, done, ease=motion.enter)
        else:
            clock.tween((self, key), fx.NORMAL if entering else fx.SLOW, step, done, ease=fx.ease_out)

    def _settle_buttons(self) -> None:
        """End every button transition at once (before the look changes)."""
        clock = fx.clock_for(self.root)
        for key in list(self._fading):
            clock.stop((self, key))
            try:
                self.root.nametowidget(key).state(FADE_CLEAR)
            except (KeyError, tk.TclError):
                pass
        self._fading.clear()

    def _make_indicators(self, style: ttk.Style) -> None:
        """Draw our own check boxes and radio buttons (clam's look dated) and swap them into the layouts."""
        from .images import checkbox_image

        size, gap = self.px(16), self.px(7)
        first = not hasattr(self, "_indicators")
        if first:
            self._indicators = {}
        for kind in ("check", "radio"):
            for checked in (False, True):
                for disabled in (False, True):
                    key = (kind, checked, disabled)
                    self._indicators[key] = checkbox_image(
                        self.root, size, kind, checked, self.c, self.c["bg"], disabled, gap,
                        img=self._indicators.get(key))
        if first:
            for kind, widget in (("check", "Checkbutton"), ("radio", "Radiobutton")):
                i = self._indicators
                try:
                    style.element_create(
                        f"DS.{widget}.indicator", "image", i[(kind, False, False)],
                        ("disabled", "selected", i[(kind, True, True)]),
                        ("disabled", i[(kind, False, True)]),
                        ("selected", i[(kind, True, False)]),
                        sticky="w",
                    )
                except tk.TclError:
                    pass
        if self.modern_layout:
            self._make_ticks(style, size, gap)
        for widget in ("Checkbutton", "Radiobutton"):
            # The modern look's check box draws its tick in (see _tick); its pictures are otherwise the same.
            prefix = "DSM" if self.modern_layout and widget == "Checkbutton" else "DS"
            label = (f"{widget}.label", {"side": "left", "sticky": "nswe"})
            if self.access.focus:
                label = (f"{widget}.focus", {"side": "left", "sticky": "w", "children": [
                    (f"{widget}.label", {"sticky": "nswe"})]})
            style.layout(f"T{widget}", [(f"{widget}.padding", {"sticky": "nswe", "children": [
                (f"{prefix}.{widget}.indicator", {"side": "left", "sticky": ""}), label]})])

    # The tick drawing itself into a check box: (how much of the tick, how much of the box's colour), for the
    # pictures shown on the way (while the box has the spare state user1, user2 or user3).
    TICK_STEPS = ((0.0, 0.55), (0.4, 1.0), (0.75, 1.0))
    _TICK_STATES = ("user1 !user2 !user3", "!user1 user2 !user3", "!user1 !user2 user3")

    def _make_ticks(self, style: ttk.Style, size: int, gap: int) -> None:
        if not hasattr(self, "_tick_pics"):
            self._tick_pics = [tk.PhotoImage(master=self.root, width=size + gap, height=size) for _ in self.TICK_STEPS]
        self._ticks_for = None  # the colours they're drawn in (drawn when first wanted, or soon after this)
        if "DSM.Checkbutton.indicator" not in style.element_names():
            i, t = self._indicators, self._tick_pics
            style.element_create(
                "DSM.Checkbutton.indicator", "image", i[("check", False, False)],
                ("disabled", "selected", i[("check", True, True)]),
                ("disabled", i[("check", False, True)]),
                ("selected", "user1", t[0]), ("selected", "user2", t[1]), ("selected", "user3", t[2]),
                ("selected", i[("check", True, False)]),
                sticky="w",
            )
        if not getattr(self.root, "_ds_tick_bound", False):
            # (After ttk's own bindings, which have already changed the box by the time these run.)
            self.root._ds_tick_bound = True
            root = self.root
            root.bind_class("TCheckbutton", "<ButtonPress-1>", lambda e: root._ds_theme._ticked(e.widget, "press"),
                            add="+")
            root.bind_class("TCheckbutton", "<ButtonRelease-1>",
                            lambda e: root._ds_theme._ticked(e.widget, "release"), add="+")
            root.bind_class("TCheckbutton", "<KeyPress-space>", lambda e: root._ds_theme._ticked(e.widget, "key"),
                            add="+")

            def destroyed(e):  # (a drawing still waiting would otherwise go off with its command gone)
                if e.widget is root and getattr(root, "_ds_ticks_after", None):
                    root.after_cancel(root._ds_ticks_after)
                    root._ds_ticks_after = None

            root.bind("<Destroy>", destroyed, add="+")
        try:
            if getattr(self.root, "_ds_ticks_after", None):
                self.root.after_cancel(self.root._ds_ticks_after)
            # (about 11 ms each: drawn while nothing else is going on)
            self.root._ds_ticks_after = self.root.after(400, self._draw_ticks)
        except tk.TclError:
            pass

    def _draw_ticks(self) -> None:
        from .images import checkbox_image

        if not self.modern_layout or self._ticks_for == (self.name, self.look, self.shade, self.access):
            return
        self._ticks_for = (self.name, self.look, self.shade, self.access)
        size, gap = self.px(16), self.px(7)
        for img, (tick, fill) in zip(self._tick_pics, self.TICK_STEPS):
            checkbox_image(self.root, size, "check", True, self.c, self.c["bg"], False, gap, img=img, tick=tick,
                           fill=fill)

    def _ticked(self, widget, how: str) -> None:
        """A check box was pressed, clicked or Space pressed on it. If that ticked it, draw the tick in.

        Space always changes it (unless it's disabled). A click changes it only if released over it, so
        whether it was ticked is noted at the press."""
        try:
            now = bool(widget.instate(["selected"]))
            if how == "press":
                self._was_ticked = (str(widget), now)
                return
            if not now or widget.instate(["disabled"]):
                return
            if how == "release" and getattr(self, "_was_ticked", None) != (str(widget), False):
                return  # it was ticked already, or let go of somewhere else
        except tk.TclError:
            return
        self._tick(widget)

    def _tick(self, widget) -> None:
        if not self.modern_layout or not fx.clock_for(self.root).enabled:
            return
        self._draw_ticks()
        states = self._TICK_STATES

        def step(t):
            n = int(t * 3.999)
            widget.state(states[n].split() if n < 3 else FADE_CLEAR)

        fx.clock_for(self.root).tween((self, "tick", str(widget)), fx.SLOW, step, lambda: widget.state(FADE_CLEAR),
                                      ease=fx.ease_out)

    def style_text(self, widget: tk.Text) -> None:
        c = self.c
        widget.configure(
            background=c["field"], foreground=c["text"], insertbackground=c["text"],
            selectbackground=c["select"], selectforeground=c["text"], relief="flat", highlightthickness=1,
            highlightbackground=c["border"], highlightcolor=c["accent"], padx=self.px(6), pady=self.px(4),
        )

    def make_menu(self, master):
        """A popup menu in this theme's colours (Windows draws Tk's own menus with a light frame)."""
        from .menus import PopupMenu

        return PopupMenu(master, self)
