"""The modern look's own widgets.

Deprecated: the modern look is retired for now (config.MODERN_LOOK), so none of these widgets is shown while Downstream
runs; the tests keep them working.

AuroraHeader     the toolbar, over a slowly drifting glow, with a bright line along its foot that flows
                 faster while downloads run.
ModernSidebar    the filters; a gradient highlight glides to the one you pick.
GradientBar      the details pane's progress bar: a gradient that eases to each new value, with a light
                 sweeping along it while the download runs.
GradientSegments the connection map, filled with the same gradient.
GradientLine     a thin gradient rule (along the top of dialogs).
ring_image, tile_image, logo_image  row icons, the details pane's category tile, the logo (see logo.py).
Splash           the startup animation.

The legacy look's widgets are in widgets.py, untouched.
"""

from __future__ import annotations

import math
import random
import time
import tkinter as tk
from typing import Callable

from .. import APP_NAME, VERSION, i18n, winapi
from . import fx, logo, raised
from .images import _segment_distance, render
from .theme import Theme
from .touches import arrive
from .widgets import SegmentBar

# How a press feels, in ms: the button goes down quickly, comes back up gently, and its action runs once
# the press has had a frame or two on screen (a slow action, like opening Settings, would otherwise freeze
# the button before it ever showed being pressed). The timings are shared by everything (see fx).
PRESS_MS, RELEASE_MS, ACT_AFTER_MS = fx.FAST, fx.SPRING, fx.ACT_AFTER
WHY_MS = 2600  # how long a disabled button's "why" stays up

# --------------------------------------------------------------------------- small pictures


def ring_image(master, theme: Theme, size: int, width: int, cx: float, state: str, fraction: float,
               bg: str, marked: bool = False) -> tk.PhotoImage:
    """A row icon: a ring that fills clockwise in the gradient as the download goes; a solid disc with a
    tick when it's done, or a cross when it failed.

    Marked (the row is selected), a short upright bar in the gradient stands at its left end, marking the
    row."""
    c = theme.c
    r_out = size * 0.46
    r_in = r_out * 0.56
    cy = size / 2
    limit = fraction * 2 * math.pi
    track = c["bar_bg"]
    solid = {"queued": c["warning"], "paused": c["faint"], "completed": c["success"], "failed": c["danger"]}
    grad = theme.gradient
    bar_w = max(2.0, 3 * theme.scale)
    bar_x = max(1.0, theme.scale)
    bar_y0, bar_y1 = size * 0.08, size * 0.92

    def shader(x, y):
        if marked and x < bar_x + bar_w + 1:
            # the bar: rounded at both ends, violet at the top running to cyan at the foot
            half = bar_w / 2
            mx = bar_x + half
            yy = min(max(y, bar_y0 + half), bar_y1 - half)
            if math.hypot(x - mx, y - yy) <= half:
                return grad.at((y - bar_y0) / (bar_y1 - bar_y0))
            return None
        dx, dy = x - cx, y - cy
        d2 = dx * dx + dy * dy
        if d2 > r_out * r_out:
            return None
        if state == "completed":
            d = min(_segment_distance(x, y, cx - r_out * 0.42, cy + r_out * 0.02, cx - r_out * 0.1, cy + r_out * 0.34),
                    _segment_distance(x, y, cx - r_out * 0.1, cy + r_out * 0.34, cx + r_out * 0.46, cy - r_out * 0.3))
            return c.get("mark", "#ffffff") if d <= r_out * 0.12 else c["success"]
        if state == "failed":
            k = r_out * 0.32
            d = min(_segment_distance(x, y, cx - k, cy - k, cx + k, cy + k),
                    _segment_distance(x, y, cx - k, cy + k, cx + k, cy - k))
            return c.get("mark", "#ffffff") if d <= r_out * 0.11 else c["danger"]
        if d2 < r_in * r_in:
            return None
        angle = math.atan2(dx, -dy) % (2 * math.pi)
        if angle <= limit:
            return grad.at(angle / (2 * math.pi)) if state == "active" else solid.get(state, c["accent"])
        return track

    return render(tk.PhotoImage(master=master, width=width, height=size), width, size, bg, shader)


def tile_image(master, size: int, radius: float, gradient: fx.Gradient) -> tk.PhotoImage:
    """A rounded square in a diagonal gradient, with soft edges."""
    rows = []
    half = size / 2
    for y in range(size):
        row = bytearray()
        py = y + 0.5
        for x in range(size):
            px = x + 0.5
            cover = min(1.0, max(0.0, 0.5 - fx._rounded_sdf(px, py, half, half, half, half, radius)))
            if cover <= 0:
                row.extend(b"\x00\x00\x00\x00")
                continue
            col = gradient.rgb_at((px + py) / (2 * size))
            sheen = 0.14 * max(0.0, 1 - py / (size * 0.55)) ** 2  # a little light from the top
            col = [v + (255 - v) * sheen for v in col]
            row.extend((int(col[0]), int(col[1]), int(col[2]), int(round(255 * cover))))
        rows.append(row)
    return fx.photo(master, size, size, rows)


_logo_rows: dict[tuple, bytes] = {}  # (the logo's pictures already worked out: the About page, the empty list...)


def logo_image(master, size: int, part: str = "all", alpha: float = 1.0, stops=None) -> tk.PhotoImage:
    """The logo (or one of its layers, logo.PARTS, for the startup animation), on nothing. stops: its colours
    (Theme.logo_stops)."""
    key = (size, part, alpha, repr(stops))
    data = _logo_rows.get(key)
    if data is None:
        data = fx.png(size, size, logo.rgba_rows(size, part, alpha=alpha, stops=stops))
        while len(_logo_rows) >= 8:
            _logo_rows.pop(next(iter(_logo_rows)))
        _logo_rows[key] = data
    return tk.PhotoImage(master=master, data=data, format="png")


def quiet_logo(master, theme: Theme, size: int) -> tk.PhotoImage:
    """The logo, faded into the surface: shown over an empty list or details pane, so it isn't just text."""
    return logo_image(master, size, alpha=0.46 if theme.dark else 0.38, stops=theme.logo_stops)


def corner_masks(master, radius: int, color: str) -> list[tk.PhotoImage]:
    """Four small pictures, in `color` outside a rounded corner and see-through inside it, that round off
    the corners of whatever they're laid over: top-left, top-right, bottom-left, bottom-right."""
    col = fx.rgb(color)
    out = []
    for flip_x, flip_y in ((False, False), (True, False), (False, True), (True, True)):
        rows = []
        for y in range(radius):
            row = bytearray()
            for x in range(radius):
                px = (radius - x - 0.5) if flip_x else (x + 0.5)
                py = (radius - y - 0.5) if flip_y else (y + 0.5)
                d = math.hypot(radius - px, radius - py)
                inside = min(1.0, max(0.0, radius - d + 0.5))
                row.extend((col[0], col[1], col[2], int(255 * (1 - inside))))
            rows.append(row)
        out.append(fx.photo(master, radius, radius, rows))
    return out


class _Tip:
    """A tooltip shown on request (for things drawn on a canvas, which have no widget of their own)."""

    def __init__(self, widget: tk.Misc, theme: Theme):
        self.widget, self.theme = widget, theme
        self._after = None
        self._win: tk.Toplevel | None = None
        self.text = ""  # what it's showing

    def schedule(self, text: str, x: int, y: int, delay: int = 600):
        self.hide()
        if text:
            self._after = self.widget.after(delay, lambda: self._show(text, x, y))

    def show_now(self, text: str, x: int, y: int, hide_after: int = WHY_MS):
        """Show it at once, for a while (a disabled button saying why it can't be used)."""
        self.hide()
        if text:
            self._show(text, x, y)
            self._after = self.widget.after(hide_after, self.hide)

    def _show(self, text, x, y):
        self._after = None
        self.text = text
        c, px = self.theme.c, self.theme.px
        self._win = tk.Toplevel(self.widget)
        self._win.wm_overrideredirect(True)
        self._win.attributes("-topmost", True)
        arrive(self._win)
        tk.Label(self._win, text=text, bg=c["surface2"], fg=c["text"], font=self.theme.fonts["small"],
                 padx=px(8), pady=px(4), highlightthickness=1, highlightbackground=c["border"],
                 justify="left").pack()
        self._win.wm_geometry(f"+{x}+{y}")

    def hide(self):
        if self._after:
            try:
                self.widget.after_cancel(self._after)
            except tk.TclError:
                pass
            self._after = None
        if self._win is not None:
            try:
                self._win.destroy()
            except tk.TclError:
                pass
            self._win = None
        self.text = ""


def _why(reason) -> str:
    """A disabled button's reason: given as text, or worked out when asked (it depends on the moment)."""
    try:
        return (reason() if callable(reason) else reason) or ""
    except Exception:  # (a reason is only a courtesy: never let one break the click)
        return ""


# --------------------------------------------------------------------------- reveal

_SHAPES: dict[tuple, tuple[list, list]] = {}  # (w, h, radius, scale) -> (edge pixels, pixels outside the corners)


class RevealLight:
    """One button's share of the light: its edge, in the theme's gradient, lights up where the pointer is
    near, brighter the closer it comes; with the pointer on the button, a soft glow follows it inside.

    Pressed, the whole edge flashes and a ripple of the same light spreads from the point pressed.

    It draws on the button's canvas, in pictures laid just under the button's text.
    """

    FLASH_MS = 340
    RIPPLE_MS = 520

    def __init__(self, canvas: tk.Canvas, theme: Theme, below: int | None = None, glow: bool = True):
        self.canvas, self.theme = canvas, theme
        self.enabled = True
        self.glow = glow  # the glow inside (off where a widget covers the inside, as on the search box)
        self.box: tuple[int, int, int, int] | None = None  # on the canvas
        self.radius = theme.px(8)
        self._ring: list[tuple[int, int, float, int, int, int]] = []  # x, y, cover, r, g, b
        self._cols: list[tuple[int, int, int]] = []  # the gradient's colour in each column
        self._outside: list[tuple[int, int]] = []
        self._where = None  # (box, where the canvas sits in the window, window width): colours depend on it
        self._ring_img = tk.PhotoImage(master=canvas, width=1, height=1)
        self._spot_img = tk.PhotoImage(master=canvas, width=1, height=1)
        self._ripple_img = tk.PhotoImage(master=canvas, width=1, height=1)
        self.spot_item = canvas.create_image(0, 0, anchor="nw", image=self._spot_img, state="hidden")
        self.ripple_item = canvas.create_image(0, 0, anchor="nw", image=self._ripple_img, state="hidden")
        self.ring_item = canvas.create_image(0, 0, anchor="nw", image=self._ring_img, state="hidden")
        if below is not None:
            canvas.tag_lower(self.ring_item, below)
            canvas.tag_lower(self.ripple_item, self.ring_item)
            canvas.tag_lower(self.spot_item, self.ripple_item)
        self.lit = False
        self.flash = 0.0  # the whole edge lit, after a press: 1 → 0
        self._pointer: tuple[float, float, float, float] | None = None  # the last (x, y, reach, strength)
        self._shape: list[tuple[int, int, float]] = []

    def place(self, box: tuple[int, int, int, int], radius: float | None = None) -> None:
        box = tuple(int(round(v)) for v in box)
        if radius is not None:
            self.radius = radius
        if box == self.box:
            return
        self.box = box
        self._where = None
        for item in (self.ring_item, self.spot_item, self.ripple_item):
            self.canvas.coords(item, box[0], box[1])
        w, h = box[2] - box[0], box[3] - box[1]
        key = (w, h, self.radius, self.theme.scale)  # (a menu's rows are all one size: worked out once)
        if key not in _SHAPES:
            if len(_SHAPES) > 64:
                _SHAPES.clear()
            _SHAPES[key] = (fx.ring_pixels(w, h, self.radius, max(1.5, 1.5 * self.theme.scale)),
                            fx.outside_pixels(w, h, self.radius))
        self._shape, self._outside = _SHAPES[key]

    def _colour(self, top: tk.Misc | None = None) -> None:
        """The edge's colours: the gradient laid across the window, coming round every PERIOD pixels, so
        moving along a row of buttons reveals it running through them, a different stretch on each."""
        top = top or self.canvas.winfo_toplevel()
        x_in_window = self.canvas.winfo_rootx() - top.winfo_rootx() + self.box[0]
        where = (self.box, x_in_window)
        if where == self._where:
            return
        self._where = where
        period = self.theme.px(Reveal.PERIOD)
        grad = self.theme.flow
        lift = 0.3 if self.theme.dark else 0.0  # (on dark, a little lighter, so it reads as light)
        self._cols = cols = []
        for x in range(self.box[2] - self.box[0]):
            g = grad.rgb_at((x_in_window + x) / period)
            cols.append(tuple(int(v + (255 - v) * lift) for v in g))
        self._ring = [(x, y, int(255 * cover), *cols[x]) for x, y, cover in self._shape]

    def _fresh(self) -> None:
        """Its colours and shape made for the box as it is now: a button can change size while it's lit or rippling (its
        label changes when it's pressed, say)."""
        if self._where is None or self._where[0] != self.box:
            self._colour()

    def clear(self) -> None:
        if self.lit:
            self.lit = False
            self._pointer = None
            self.canvas.itemconfigure(self.ring_item, state="hidden")
            self.canvas.itemconfigure(self.spot_item, state="hidden")

    def draw(self, px: float, py: float, reach: float, strength: float, spot: tk.PhotoImage, top: tk.Misc) -> None:
        """Light the edge for a pointer at (px, py) on the canvas; nothing beyond `reach` pixels lights."""
        if self.box is None or not self.enabled or strength <= 0.01:
            self.clear()
            return
        x0, y0, x1, y1 = self.box
        if math.hypot(max(x0 - px, 0, px - x1), max(y0 - py, 0, py - y1)) >= reach and self.flash <= 0:
            self.clear()
            return
        self._colour(top)
        self._pointer = (px, py, reach, strength)
        self._paint_ring()
        w, h = x1 - x0, y1 - y0
        lx, ly = px - x0 - 0.5, py - y0 - 0.5
        # The glow inside: a piece of the shared glow picture, cut to the button, round corners and all.
        inside = 0 <= lx < w and 0 <= ly < h
        if inside and strength > 0.5 and self.glow:
            half = spot.width() // 2
            sx0, sy0 = int(lx) - half, int(ly) - half  # where the glow's corner falls on the button
            fx0, fy0 = max(0, -sx0), max(0, -sy0)
            fx1, fy1 = min(spot.width(), w - sx0), min(spot.height(), h - sy0)
            img = self._spot_img
            img.blank()
            img.configure(width=w, height=h)
            if fx1 > fx0 and fy1 > fy0:
                img.tk.call(img.name, "copy", spot.name, "-from", fx0, fy0, fx1, fy1,
                            "-to", sx0 + fx0, sy0 + fy0)
                for x, y in self._outside:
                    img.transparency_set(x, y, True)
            self.canvas.itemconfigure(self.spot_item, state="normal")
        else:
            self.canvas.itemconfigure(self.spot_item, state="hidden")
        self.lit = True

    def _paint_ring(self) -> None:
        """The edge: lit near the pointer (if it's near), and all round while a press's flash lasts."""
        self._fresh()
        x0, y0, x1, y1 = self.box
        w, h = x1 - x0, y1 - y0
        blank = bytes(4 * w)
        rows: list = [blank] * h  # only rows with light in them are made
        flash = 0.85 * self.flash
        if self._pointer is not None:
            px, py, reach, strength = self._pointer
            lx, ly = px - x0 - 0.5, py - y0 - 0.5  # (pixel centres)
            reach2 = reach * reach
        else:
            lx = ly = 0.0
            reach2 = strength = 0.0
        for x, y, cover, r, g, b in self._ring:
            k = 0.0
            if reach2:
                dx, dy = x - lx, y - ly
                d2 = dx * dx + dy * dy
                if d2 < reach2:
                    k = 1 - d2 / reach2  # bright close by, fading smoothly to nothing at `reach`
                    k = k * k * k * strength
            alpha = int(cover * max(k, flash))
            if alpha:
                row = rows[y]
                if row is blank:
                    row = rows[y] = bytearray(blank)
                i = 4 * x
                row[i], row[i + 1], row[i + 2], row[i + 3] = r, g, b, alpha
        fx.photo(self.canvas, w, h, rows, self._ring_img)
        self.canvas.itemconfigure(self.ring_item, state="normal")
        self.lit = True

    def press(self, clock: fx.Clock, x: float | None = None, y: float | None = None, ms: int | None = None) -> None:
        """A press at (x, y) on the canvas (the middle if not given, as for a key): the edge flashes and a
        ripple spreads from there. `ms`: how long the ripple takes, if not RIPPLE_MS (a menu's item: before it goes)."""
        if self.box is None or not self.enabled or not clock.enabled or not self.theme.modern:
            return
        x0, y0, x1, y1 = self.box
        w, h = x1 - x0, y1 - y0
        cx = (x - x0) if x is not None else w / 2
        cy = (y - y0) if y is not None else h / 2
        self._colour()
        # far enough to reach the farthest corner
        reach = max(math.hypot(cx - ex, cy - ey) for ex in (0, w) for ey in (0, h))

        def flash(t):
            self.flash = 1 - t
            self._paint_ring()

        def flash_done():
            self.flash = 0.0
            if self._pointer is None:
                self.canvas.itemconfigure(self.ring_item, state="hidden")
                self.lit = False

        def ripple(t):
            self._paint_ripple(cx, cy, reach * fx.ease_out(t), (1 - t) ** 1.4)

        clock.tween((self, "flash"), min(self.FLASH_MS, ms or self.FLASH_MS), flash, flash_done, ease=fx.ease_out)
        clock.tween((self, "ripple"), ms or self.RIPPLE_MS, ripple,
                    lambda: self.canvas.itemconfigure(self.ripple_item, state="hidden"), ease=fx.linear)

    def _paint_ripple(self, cx: float, cy: float, radius: float, strength: float) -> None:
        """A disc of light of this radius around (cx, cy), brightest along its spreading edge, cut to the
        button's rounded shape."""
        self._fresh()
        x0, y0, x1, y1 = self.box
        w, h = x1 - x0, y1 - y0
        if radius < 1 or strength <= 0.01:
            self.canvas.itemconfigure(self.ripple_item, state="hidden")
            return
        band = max(3.0, self.theme.px(6))
        inside_alpha = 0.16 * strength
        edge_alpha = 0.55 * strength
        cols = self._cols
        inner = bytearray()
        a = int(255 * inside_alpha)
        for r, g, b in cols:
            inner.extend((r, g, b, a))
        blank = bytes(4 * w)
        rows: list = [blank] * h
        r_in = radius - band
        for y in range(h):
            dy = y + 0.5 - cy
            dy2 = dy * dy
            if dy2 >= radius * radius:
                continue
            half = math.sqrt(radius * radius - dy2)
            xa, xb = max(0, int(cx - half)), min(w, int(cx + half) + 1)
            if xa >= xb:
                continue
            row = bytearray(blank)
            if r_in > 0 and dy2 < r_in * r_in:  # the inside of the ring, all one strength: copied in one go
                hi = math.sqrt(r_in * r_in - dy2)
                ia, ib = max(xa, int(cx - hi) + 1), min(xb, int(cx + hi))
            else:
                ia = ib = xa
            if ib > ia:
                row[4 * ia:4 * ib] = inner[4 * ia:4 * ib]
            for x in (*range(xa, max(xa, ia)), *range(max(ib, xa), xb)):  # the spreading edge
                d = math.hypot(x + 0.5 - cx, dy)
                if d >= radius + 0.5:
                    continue
                into = min(1.0, max(0.0, (radius - d) / band))  # 0 at the very edge, 1 a band inside
                peak = 1 - abs(2 * into - 1)
                alpha = inside_alpha * into + edge_alpha * peak
                alpha *= min(1.0, radius - d + 0.5)  # soft outer edge
                r, g, b = cols[x]
                i = 4 * x
                row[i], row[i + 1], row[i + 2], row[i + 3] = r, g, b, int(255 * alpha)
            rows[y] = row
        for x, y in self._outside:  # round corners
            row = rows[y]
            if row is not blank:
                row[4 * x + 3] = 0
        fx.photo(self.canvas, w, h, rows, self._ripple_img)
        self.canvas.itemconfigure(self.ripple_item, state="normal")


class Reveal:
    """Follows the pointer over a window and lights the edges of the buttons near it (see RevealLight).

    Only in the modern look, and only with animations on. It redraws once a frame at most (on the clock, with whatever
    else moves), and only while the pointer moves; when the pointer leaves the window, the light fades away.
    """

    REACH = 80  # px: how far from the pointer an edge lights up
    PERIOD = 380  # px: the gradient comes round again this far across the window

    def __init__(self, top: tk.Misc, theme: Theme, clock: fx.Clock, reach: int | None = None):
        self.top, self.theme, self.clock = top, theme, clock
        self.reach = reach  # px, instead of REACH (menus, whose items are close together, use less)
        self.lights: list[RevealLight] = []
        self.pointer: tuple[int, int] | None = None
        self.strength = 1.0
        self._after: str | None = None
        self._last = 0.0
        self._spot = None
        top.bind("<Motion>", self._motion, add="+")
        top.bind("<Leave>", self._leave, add="+")

    @property
    def active(self) -> bool:
        return self.theme.modern and self.clock.enabled

    def add(self, light: RevealLight) -> RevealLight:
        self.lights.append(light)
        return light

    def spot(self) -> tk.PhotoImage:
        """The glow that follows the pointer inside a button (made once per theme)."""
        key = (self.theme.name, self.theme.look)
        if self._spot is None or self._spot[0] != key:
            c = self.theme.c
            size = self.theme.px(96)
            colour = fx.lighten(c["grad_b"], 0.35) if self.theme.dark else c["grad_b"]
            alpha = 0.22 if self.theme.dark else 0.14
            self._spot = (key, fx.photo(self.top, size, size, fx.glow_rows(size, size, colour, alpha, power=1.8)))
        return self._spot[1]

    def _motion(self, event) -> None:
        if not self.active or not self.lights:
            return
        self.pointer = (event.x_root, event.y_root)
        if self.strength < 1.0:
            self.clock.stop((self, "fade"))
            self.strength = 1.0
        self._request()

    def _request(self) -> None:
        """Drawn in the next frame, with whatever else moves then (the pointer moves far more often than that)."""
        self.clock.soon((self, "redraw"), self.redraw)

    def redraw(self) -> None:
        self._after = None
        self._last = time.perf_counter()
        if self.pointer is None:
            return
        reach = self.reach or self.theme.px(self.REACH)
        spot = self.spot() if self.active else None
        x, y = self.pointer
        for light in list(self.lights):
            try:
                if not self.active or not light.canvas.winfo_viewable():
                    light.clear()
                    continue
                cv = light.canvas  # (canvasx/y: the pointer on a scrolled canvas's own drawing)
                light.draw(cv.canvasx(x - cv.winfo_rootx()), cv.canvasy(y - cv.winfo_rooty()), reach, self.strength,
                           spot, self.top)
            except tk.TclError:  # its button is gone
                self.lights.remove(light)

    def _leave(self, _event=None) -> None:
        """Fade the light out once the pointer has really left the window (not just gone from one part of it
        to another)."""
        if not self.lights:
            return
        try:
            x, y = self.top.winfo_pointerxy()
            under = str(self.top.tk.call("winfo", "containing", x, y))
            if under and str(self.top.tk.call("winfo", "toplevel", under)) == str(self.top):
                return
        except tk.TclError:
            pass
        start = self.strength

        def step(t):
            self.strength = start * (1 - t)
            self.redraw()

        self.clock.tween((self, "fade"), fx.SLOW, step, ease=fx.ease_out)


# --------------------------------------------------------------------------- header and toolbar


class HeaderButton:
    """A toolbar button drawn on the header: an icon with its caption beside it (or the icon alone), with a glassy
    highlight that fades in under the pointer. It answers the same calls as widgets.ToolButton."""

    def __init__(self, header: AuroraHeader, key: str, glyph: str, text: str, command: Callable, tip: str,
                 primary: bool = False):
        text = text if header.captions else ""
        self.header, self.key, self.text, self.command, self.tip = header, key, text, command, tip
        self.primary = primary  # the toolbar's main button: filled in the accent colour
        self.why: str | Callable[[], str] | None = None  # why it's disabled, said when it's clicked anyway
        self.enabled = True
        self.held = False  # lit while the menu it opened is open
        self.compact = False  # its caption left out, for room (a narrow window)
        self.glow = 0.0  # 0 → 1 as the highlight fades in
        self.down = 0.0  # 0 → 1 as it's pressed in
        self.shift = 0.0  # px sideways, while it shakes its head
        self.shown = 1.0  # how much its icon and caption show: 0 for a moment while they change
        self.rise = 0.0  # px up or down, as they change
        self.swapping = False  # the old icon and caption are fading out
        self.box = (0, 0, 0, 0)
        self.spots = (0.0, 0.0, 0.0)  # where its icon and caption sit: icon x, caption x, their y
        self.pill = header.create_image(0, 0, anchor="nw", state="hidden")
        self.light = RevealLight(header, header.theme)  # (made here: drawn over the pill, under the text)
        if header.reveal is not None:
            header.reveal.add(self.light)
        icon = header.theme.glyph(glyph)
        self.wanted = (icon, text)  # the icon and caption it's changing to
        self.icon = header.create_text(0, 0, text=icon, font=header.theme.fonts["icon_small"])
        self.caption = header.create_text(0, 0, text=text, font=header.theme.fonts["base"], anchor="w")

    def set_enabled(self, enabled: bool) -> None:
        if enabled != self.enabled:
            self.enabled = enabled
            self.light.enabled = enabled
            if not enabled:
                self.glow = 0.0
                self.header.clock.stop((self.header, self.key))
            self.header.paint(self)

    def set_glyph(self, glyph: str, text: str | None = None) -> None:
        wanted = (self.header.theme.glyph(glyph), self.wanted[1] if text is None or not self.header.captions else text)
        if wanted != self.wanted:  # (called on every refresh: change only on a change)
            self.wanted = wanted
            self.header.swap(self)

    def set_held(self, held: bool) -> None:
        self.header.hold(self, held)


class AuroraHeader(tk.Canvas):
    """The toolbar band: light in the theme's gradient rises from a bright line along the bottom and drifts
    slowly sideways. While downloads run, the line flows faster.

    One row: the ☰ menu and the sidebar's button, the toolbar's buttons with their captions beside their icons, and the
    search box at the right. Where a narrow window leaves too little room, the captions go (all but the main button's
    first), and the tooltips still name each button."""

    HEIGHT = 52
    BUTTON = 36  # the buttons' and the search box's height
    SEARCH_WIDTH, SEARCH_LEAST = 300, 170  # the search box's width, and how narrow it can get before the captions go
    # Speeds in pixels a second, (idle, downloading): the glow's drift and the line's flow.
    DRIFT = (22.54, 48.3)
    FLOW = (41.86, 193.2)

    def __init__(self, master, theme: Theme, clock: fx.Clock, reveal: Reveal | None = None, captions: bool = True):
        self.captions = captions
        super().__init__(master, height=theme.px(self.HEIGHT), highlightthickness=0, bd=0, bg=theme.c["bg"])
        self.theme, self.clock, self.reveal = theme, clock, reveal
        self.items: list[HeaderButton | None] = []  # None marks a separator
        self._separators: list[int] = []
        self.active = False  # set by the window while downloads run
        self._over: HeaderButton | None = None  # under the pointer
        self._pressed: HeaderButton | None = None
        self._tip = _Tip(self, theme)
        self._back_item = self.create_image(0, 0, anchor="nw")
        self._line_item = self.create_image(0, 0, anchor="nw")
        self._backdrop = self._line = None
        self._period = self._line_period = 1
        self._offset = self._line_offset = 0.0
        self._drawn: tuple[int, int] | None = None
        self._last = None
        self._size = (0, 0)
        self._render_after = None
        self._pills: dict[tuple[int, int, bool], list[tk.PhotoImage]] = {}
        self._search = None  # (frame, pill item, window item)
        self._search_pics: dict[bool, tk.PhotoImage] = {}
        self._search_focus = False
        self.bind("<Configure>", self._resized)
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", self._leave)
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Destroy>", self._destroyed)

    @property
    def line_height(self) -> int:
        return max(2, self.theme.px(2))

    # ---- building

    def add_button(self, key: str, glyph: str, text: str, command: Callable, tip: str = "",
                   primary: bool = False) -> HeaderButton:
        b = HeaderButton(self, key, glyph, text, command, tip, primary)
        self.items.append(b)
        self.paint(b)
        self.layout()
        return b

    def add_separator(self) -> None:
        self.items.append(None)
        self._separators.append(self.create_line(0, 0, 0, 0, fill=fx.mix(self.theme.c["bg"], self.theme.c["text"],
                                                                          0.14)))
        self.layout()

    def set_search(self, frame: tk.Widget) -> None:
        pill = self.create_image(0, 0, anchor="nw")
        # Its edge lights up like the buttons'. (The search field covers the inside, so no glow there.)
        self.search_light = RevealLight(self, self.theme, glow=False)
        if self.reveal is not None:
            self.reveal.add(self.search_light)
        win = self.create_window(0, 0, window=frame, anchor="nw")
        self._search = (frame, pill, win)
        self.layout()

    def search_focus(self, focused: bool) -> None:
        self._search_focus = focused
        if self._search is not None and focused in self._search_pics:
            self.itemconfigure(self._search[1], image=self._search_pics[focused])

    # ---- layout and drawing

    def layout(self) -> None:
        px, f = self.theme.px, self.theme.fonts
        width, height = self.winfo_width(), self.winfo_height()
        if height <= 1:
            height = px(self.HEIGHT)
        bh = px(self.BUTTON)
        top = (height - self.line_height - bh) // 2
        icon_w, gap = px(16), px(2)

        def widths(level: int) -> list[int]:
            """0: every caption shown; 1: only the main button's; 2: none."""
            out = []
            for item in self.items:
                if item is None:
                    out.append(px(14))
                    continue
                shown = bool(item.text) and (level == 0 or (level == 1 and item.primary))
                out.append(px(12) + icon_w + px(8) + f["base"].measure(item.text) + px(14) if shown else bh)
            return out

        room = width - px(8) - gap * len(self.items) - px(14) - px(self.SEARCH_LEAST) - px(10)
        for level in (0, 1, 2):
            sizes = widths(level)
            if width <= 1 or sum(sizes) <= room:
                break
        x = px(8)
        seps = iter(self._separators)
        for item, w in zip(self.items, sizes):
            if item is None:
                line = next(seps)
                self.coords(line, x + px(7), top + px(9), x + px(7), top + bh - px(9))
                x += w
                continue
            item.compact = bool(item.text) and w == bh
            item.box = (x, top, x + w, top + bh)
            alone = item.compact or not item.text
            item.spots = (x + w / 2 if alone else x + px(12) + icon_w / 2, x + px(12) + icon_w + px(8), top + bh / 2)
            self.coords(item.pill, x, top)
            item.light.place((x, top, x + w, top + bh), px(9))
            self._ensure_pills(w, bh, item.primary)
            self.paint(item)
            x += w + gap
        if self._search is not None and width > 1:
            frame, pill, win = self._search
            pw, ph = px(self.SEARCH_WIDTH), bh
            room = width - px(14) - x - px(10)  # (narrower where the buttons leave less)
            pw = min(pw, max(px(self.SEARCH_LEAST), room))
            self.itemconfigure(win, width=pw - 2 * px(10), height=ph - 2 * px(2))
            self._make_search_pics(pw, ph)
            sx = width - px(14) - pw
            sy = top
            self.coords(pill, sx, sy)
            self.coords(win, sx + px(10), sy + px(2))
            self.itemconfigure(pill, image=self._search_pics[self._search_focus])
            self.search_light.place((sx, sy, sx + pw, sy + ph), px(9))

    def _make_search_pics(self, w: int, h: int) -> None:
        if self._search_pics.get("size") == (w, h):
            return
        c, px = self.theme.c, self.theme.px
        r = px(9)
        self._search_pics = {
            False: fx.rounded_image(self, w, h, r, c["field"], border=c["border"],
                                    border_width=max(1.0, self.theme.scale)),
            True: fx.rounded_image(self, w, h, r, c["field"], border=c.get("focus", c["accent"]),
                                   border_width=self.theme.focus_line),
            "size": (w, h),
        }

    def _ensure_pills(self, w: int, h: int, primary: bool = False) -> None:
        if (w, h, primary) in self._pills:
            return
        c, px = self.theme.c, self.theme.px
        if primary:  # resting, hovered (three steps), pressed, and pressed all the way
            fills = [(fx.mix(c["accent"], c["accent_hover"], t), px(2)) for t in (0, 0.34, 0.67, 1.0)]
            fills += [(fx.mix(c["accent"], "#000000", 0.08), px(3)), (fx.mix(c["accent"], "#000000", 0.16), px(4))]
            self._pills[(w, h, True)] = [fx.rounded_image(self, w, h, px(9) - inset, fill, border=fx.lighten(fill, 0.14),
                                                          border_width=max(1.0, self.theme.scale), inset=inset)
                                         for fill, inset in fills]
            return
        ink = "#ffffff" if self.theme.dark else "#1a1f36"
        fill, edge = (0.08, 0.13) if self.theme.dark else (0.05, 0.08)
        pics = []
        # Fading in (three steps), then pressed: brighter, and drawn in from the edge, so it tightens.
        for level, inset in ((0.34, 0), (0.67, 0), (1.0, 0), (1.35, px(1)), (1.7, px(2))):
            pics.append(fx.rounded_image(self, w, h, px(9) - inset, ink, fill_alpha=fill * level, border=ink,
                                         border_alpha=min(1.0, edge * level), border_width=max(1.0, self.theme.scale),
                                         inset=inset))
        self._pills[(w, h, False)] = pics

    def paint(self, b: HeaderButton) -> None:
        c = self.theme.c
        x0, _, x1, y1 = b.box
        if not b.enabled:
            icon = caption = c["faint"]
        else:
            width = max(1, self.winfo_width())
            hue = self.theme.gradient.at(((x0 + x1) / 2) / width)
            lit = fx.lighten(hue, 0.35) if self.theme.dark else hue
            icon = fx.mix(c["text"], lit, max(b.glow, b.down))
            caption = fx.mix(c["muted"], c["text"], max(b.glow, b.down))
            if b.primary:
                icon = caption = c["accent_text"]
        ix, tx, my = b.spots
        if b.shown < 1.0:  # changing: faded towards whatever is behind it
            icon = fx.mix(self._behind(ix, my), icon, b.shown)
            caption = fx.mix(self._behind(tx, my), caption, b.shown)
        state = "normal" if b.shown > 0.04 else "hidden"
        self.itemconfigure(b.icon, fill=icon, state=state)
        self.itemconfigure(b.caption, fill=caption, state="hidden" if b.compact else state)
        sink = round(b.down * self.theme.px(1))  # pressed in: the icon and caption go down a pixel
        dx, dy = round(b.shift), sink + round(b.rise)
        self.coords(b.icon, ix + dx, my + dy)
        self.coords(b.caption, tx + dx, my + dy)
        pics = self._pills.get((x1 - x0, y1 - b.box[1], b.primary))
        if b.primary and pics and b.enabled:
            at = 5 if b.down > 0.66 else 4 if b.down > 0.2 else min(3, int(b.glow * 3.999))
            self.itemconfigure(b.pill, image=pics[at], state="normal")
            return
        if not pics or not b.enabled or (b.glow <= 0.01 and b.down <= 0.01):
            self.itemconfigure(b.pill, state="hidden")
            return
        if b.down > 0.66:
            pic = pics[4]
        elif b.down > 0.2:
            pic = pics[3]
        else:
            pic = pics[min(2, int(b.glow * 2.999))]
        self.itemconfigure(b.pill, image=pic, state="normal")

    def _sink(self, b: HeaderButton, down: bool, then: Callable | None = None) -> None:
        """Press a button in quickly, or let it come back up gently (overshooting a little)."""
        start, target = b.down, 1.0 if down else 0.0

        def step(t):
            b.down = start + (target - start) * t
            self.paint(b)

        self.clock.tween((self, b.key, "down"), PRESS_MS if down else RELEASE_MS, step, then,
                         ease=fx.ease_out if down else fx.ease_out_back)

    def _behind(self, x: float, y: float) -> str:
        """The colour of the glow behind a point (what a fading icon fades into)."""
        img = self._backdrop
        if img is None:
            return self.theme.c["bg"]
        try:
            return fx.to_hex(img.get(int(x + self._offset) % img.width(), min(img.height() - 1, max(0, int(y)))))
        except (tk.TclError, ValueError, TypeError):
            return self.theme.c["bg"]

    def swap(self, b: HeaderButton) -> None:
        """Change a button's icon and caption (Start queue ↔ Stop queue): the old ones fade out drifting up,
        the new ones fade in rising into place."""
        key = (self, b.key, "swap")

        def show_wanted():
            icon, text = b.wanted
            self.itemconfigure(b.icon, text=icon)
            if text != b.text:
                b.text = text
                self.itemconfigure(b.caption, text=text)
                self.layout()

        if not self.clock.enabled or not self.winfo_viewable():
            self.clock.stop(key)
            b.swapping, b.shown, b.rise = False, 1.0, 0.0
            show_wanted()
            self.paint(b)
            return
        if b.swapping:
            return  # on its way out already: what goes in is whatever's wanted by then
        b.swapping = True
        start, lift = b.shown, self.theme.px(3)

        def out(t):
            b.shown = start * (1 - t)
            b.rise = -lift * t
            self.paint(b)

        def back(t):
            b.shown = t
            b.rise = lift * (1 - t)
            self.paint(b)

        def gone():
            b.swapping = False
            show_wanted()
            self.clock.tween(key, fx.NORMAL, back, ease=fx.ease_out)

        self.clock.tween(key, max(1, fx.FAST * start), out, gone, ease=fx.linear)

    def hold(self, b: HeaderButton, held: bool) -> None:
        """Keep a button lit while the menu it opened is open (the ☰ button)."""
        if held == b.held:
            return
        b.held = held
        if held:
            self._fade(b, 1.0, fx.FAST)
        elif b is not self._over:
            self._fade(b, 0.0, fx.SLOW)

    def refuse(self, b: HeaderButton) -> None:
        """A disabled button, clicked: it shakes its head, and says why it can't be used just now."""
        amp = self.theme.px(3)

        def step(t):
            b.shift = amp * fx.shake(t)
            self.paint(b)

        self.clock.tween((self, b.key, "shake"), fx.SHAKE, step, ease=fx.linear)
        x0, _, _, y1 = b.box
        self._tip.show_now(_why(b.why), self.winfo_rootx() + x0 + self.theme.px(4),
                           self.winfo_rooty() + y1 + self.theme.px(4))

    def button(self, key: str) -> HeaderButton | None:
        return next((b for b in self.items if b is not None and b.key == key), None)

    def flash(self, key: str) -> bool:
        """Show a keyboard shortcut on its toolbar button: the button presses in and comes back up, with a
        ripple, as if clicked. If the button is disabled, it shakes its head instead and says why. Returns
        whether the shortcut's action should go ahead."""
        b = self.button(key)
        if b is None:
            return True
        if not b.enabled:
            self.refuse(b)
            return False
        self._tip.hide()
        b.light.press(self.clock)
        self._sink(b, True, then=lambda: self._pressed is not b and self._sink(b, False))
        return True

    def _resized(self, event) -> None:
        size = (event.width, event.height)
        if size == self._size:
            return
        self._size = size
        self.layout()
        if self._backdrop is None:
            self._render()
        else:
            if self._render_after:
                self.after_cancel(self._render_after)
            self._render_after = self.after(150, self._render)

    def _render(self) -> None:
        """Draw the glow and the line wide enough to slide a whole period without showing an edge."""
        self._render_after = None
        width, height = max(1, self.winfo_width()), max(1, self.winfo_height())
        px, c = self.theme.px, self.theme.c
        step = 4
        shown = -(-width // step) * step
        period = -(-max(px(900), shown) // step) * step
        self._period = period
        strength = 0.55 if self.theme.dark else 0.30
        self._backdrop = fx.aurora(self, shown + period, height, period, c["bg"], self.theme.flow, strength)
        self.itemconfigure(self._back_item, image=self._backdrop)
        lh = self.line_height
        self._line_period = period
        alphas = [0.45 + 0.55 * (y + 1) / lh for y in range(lh)]
        self._line = fx.gradient_strip(self, shown + period, lh, self.theme.flow, period=period, alphas=alphas)
        self.itemconfigure(self._line_item, image=self._line)
        self._drawn = None
        self._place_strips()
        if self.clock.loop(self, self._frame, fps=60, widget=self):
            self._last = None

    def _place_strips(self) -> None:
        a, b = int(self._offset), int(self._line_offset)
        if (a, b) == self._drawn:
            return
        self._drawn = (a, b)
        self.coords(self._back_item, -a, 0)
        # The line moves the other way, to the right: the way a download bar fills.
        self.coords(self._line_item, -(self._line_period - b), self.winfo_height() - self.line_height)

    def _frame(self, now: float) -> None:
        last = self._last
        if last is None or not self.winfo_viewable():
            self._last = now
            return
        self._last = now
        dt = min(0.1, now - last) * self.theme.scale
        self._offset = (self._offset + dt * self.DRIFT[self.active]) % self._period
        self._line_offset = (self._line_offset + dt * self.FLOW[self.active]) % self._line_period
        self._place_strips()

    # ---- the pointer

    def _button_at(self, x: int, y: int) -> HeaderButton | None:
        for item in self.items:
            if item is not None:
                x0, y0, x1, y1 = item.box
                if x0 <= x < x1 and y0 <= y < y1:
                    return item
        return None

    def _fade(self, b: HeaderButton, to: float, ms: int) -> None:
        start = b.glow

        def step(t):
            b.glow = start + (to - start) * t
            self.paint(b)

        self.clock.tween((self, b.key), ms, step)

    def _motion(self, event) -> None:
        b = self._button_at(event.x, event.y)
        if b is self._over:
            return
        old, self._over = self._over, b
        if old is not None and old.enabled and not old.held:
            self._fade(old, 0.0, fx.SLOW)
        self._tip.hide()
        if b is not None:
            if b.enabled:
                self._fade(b, 1.0, fx.NORMAL)
            x0, _, _, y1 = b.box
            self._tip.schedule(b.tip, self.winfo_rootx() + x0 + self.theme.px(4),
                               self.winfo_rooty() + y1 + self.theme.px(4))
        self.configure(cursor="hand2" if b is not None and b.enabled else "")

    def _leave(self, _event=None) -> None:
        self._tip.hide()
        if self._over is not None:
            old, self._over = self._over, None
            if old.enabled and not old.held:
                self._fade(old, 0.0, fx.SLOW)
        self.configure(cursor="")

    def _press(self, event) -> None:
        self._tip.hide()
        b = self._button_at(event.x, event.y)
        if b is not None and b.enabled:
            self._pressed = b
            self._sink(b, True)
            b.light.press(self.clock, event.x, event.y)  # a flash of the edge, and a ripple from the click
        elif b is not None:
            self.refuse(b)

    def _release(self, event) -> None:
        b, self._pressed = self._pressed, None
        if b is None:
            return
        self._sink(b, False)
        if self._button_at(event.x, event.y) is b and b.enabled:
            self.winfo_toplevel().after(ACT_AFTER_MS, b.command)  # once the press has shown

    def _destroyed(self, event) -> None:
        if event.widget is self:
            if self._render_after:
                self.after_cancel(self._render_after)
                self._render_after = None
            self.clock.stop(self)
            for item in self.items:
                if item is not None:
                    for job in ((self, item.key), (self, item.key, "down"), (self, item.key, "swap"),
                                (self, item.key, "shake")):
                        self.clock.stop(job)
            self._tip.hide()


# --------------------------------------------------------------------------- sidebar


class _SideEntry:
    """One filter in the sidebar (the same calls as widgets.SidebarItem)."""

    def __init__(self, bar: ModernSidebar, key: str, glyph: str, text: str, y: int):
        self.bar, self.key, self.y, self.text = bar, key, y, text
        self.selected = False
        self.n = 0
        x0 = bar.inset
        h = bar.item_height
        f = bar.theme.fonts
        px = bar.theme.px
        self.light = RevealLight(bar, bar.theme)  # over the highlights, under the text
        self.light.place((x0, y, bar.right, y + h), bar.radius)
        if bar.reveal is not None:
            bar.reveal.add(self.light)
        named = "hidden" if bar.folded else "normal"  # folded: the icon alone, its name in a tip
        if bar.folded:
            self.icon = bar.create_text((x0 + bar.right) / 2, y + h / 2, text=bar.theme.glyph(glyph), font=f["icon_small"])
        else:
            self.icon = bar.create_text(x0 + px(16), y + h / 2, text=bar.theme.glyph(glyph), font=f["icon_small"],
                                        anchor="w")
        self.label = bar.create_text(x0 + px(40), y + h / 2, text=text, font=f["base"], anchor="w", state=named)
        self.count = bar.create_text(bar.right - px(12), y + h / 2, text="", font=f["small"], anchor="e", state=named)
        self.lit = 0.0  # 1 when the highlight is under it
        self.dipped = False  # pressed: its text a pixel lower

    def set_selected(self, selected: bool) -> None:
        if selected:
            self.bar.select(self.key)

    def set_count(self, n: int) -> None:
        self.n = n
        text = str(n) if n else ""
        if self.bar.itemcget(self.count, "text") != text:
            self.bar.itemconfigure(self.count, text=text)

    def said(self) -> str:
        """Its name, and how many there are (the folded sidebar's tip)."""
        return f"{self.text} ({self.n})" if self.n else self.text


class ModernSidebar(tk.Canvas):
    """The filters, drawn on a canvas so the highlight can glide from one to the next.

    The chosen one sits on a soft wash of the theme's gradient, which flows slowly, with a bright mark at its left end
    and a little light round the mark (as Windows marks the page that's open). Folded, the sidebar is a narrow strip of
    the icons alone, at the same heights, each named in a tip beside it."""

    FLOW_PERIOD = 4.0  # seconds for the highlight's gradient to come round again
    FLOW_FRAMES = 96  # pictures in that time (drawn as first needed, then reused): 24 a second
    GLIDE_MS = 340
    WIDTH, FOLDED = 206, 56

    def __init__(self, master, theme: Theme, clock: fx.Clock, sections: list[tuple[str, list[tuple[str, str, str]]]],
                 on_select: Callable[[str], None], width: int, reveal: Reveal | None = None, item_height: int = 34,
                 folded: bool = False):
        super().__init__(master, width=width, highlightthickness=0, bd=0, bg=theme.c["surface"])
        self.theme, self.clock, self.on_select, self.reveal = theme, clock, on_select, reveal
        self.folded = folded
        px, c, f = theme.px, theme.c, theme.fonts
        self.inset = px(8) if folded else px(10)
        self.right = width - self.inset
        self.radius = px(8)
        self.item_height = px(item_height)
        self.entries: list[_SideEntry] = []
        self.items: dict[str, _SideEntry] = {}
        self.current: str | None = None
        self.shown = 1.0  # how much the names, numbers and headings show (they fade as it folds and unfolds)
        self._hover: _SideEntry | None = None
        self._sel_y: float | None = None
        self._tip = _Tip(self, theme)
        self._tip_for: _SideEntry | None = None
        w, h = self.right - self.inset, self.item_height
        r = self.radius
        # Pictures first, so the text is drawn over them.
        self._hover_pics = [fx.rounded_image(self, w, h, r, c["hover"], fill_alpha=a) for a in (0.4, 0.75, 1.0)]
        self._hover_item = self.create_image(self.inset, 0, anchor="nw", state="hidden")
        # The chosen one's wash: violet, blue and a little cyan, flowing round, faint enough for the text to stay
        # plain text colour.
        self._soft = 0.26 if theme.dark else 0.16
        self._flow = fx.Gradient([c["grad_a"], c["grad_b"], fx.mix(c["grad_b"], c["grad_c"], 0.45)], cyclic=True)
        self._pill_size = (w, h)
        shape = fx.rounded_rows(w, h, r, "#000000")
        self._pill_edges = [[(x, row[4 * x + 3]) for x in range(w) if row[4 * x + 3] < 255] for row in shape]
        self._pill_frames: list[tk.PhotoImage | None] = [None] * self.FLOW_FRAMES
        self._pill_index = 0
        self._pill_item = self.create_image(self.inset, 0, anchor="nw", image=self._pill_frame(0), state="hidden")
        # Its mark, and the light round the mark.
        mw, mh, g = max(2, px(3)), px(16), px(8)
        self._mark_size, self._mark_reach = (mw, mh), g
        mark = fx.mix(c["grad_a"], c["grad_b"], 0.5)
        self._mark_glow = fx.photo(self, mw + 2 * g, mh + 2 * g, fx.glow_rows(
            mw + 2 * g, mh + 2 * g, fx.lighten(mark, 0.1) if theme.dark else mark, 0.55 if theme.dark else 0.35, power=1.5))
        self._mark_glow_item = self.create_image(0, 0, anchor="nw", image=self._mark_glow, state="hidden")
        self._mark = fx.rounded_image(self, mw, mh, mw / 2, fx.lighten(mark, 0.18) if theme.dark else mark)
        self._mark_item = self.create_image(0, 0, anchor="nw", image=self._mark, state="hidden")
        self._headings: list[int] = []
        y = 0
        for n, (title, rows) in enumerate(sections):
            y += px(14)
            if title:
                tall = f["small_bold"].metrics("linespace")
                if not folded:
                    self._headings.append(self.create_text(self.inset + px(14), y, text=title, font=f["small_bold"],
                                                           fill=c["muted"], anchor="nw"))
                elif n:  # folded: a short line between the sections, where their headings were
                    mid = y + tall // 2
                    self._headings.append(self.create_line(self.inset + px(10), mid, self.right - px(10), mid,
                                                           fill=c["border"]))
                y += tall + px(6)
            for key, glyph, text in rows:
                entry = _SideEntry(self, key, glyph, text, y)
                self.entries.append(entry)
                self.items[key] = entry
                y += h + px(2)
        for entry in self.entries:
            self._paint(entry)
        # More filters than fit (a short window, or many queues): the mouse wheel scrolls them.
        self.content_height = y + px(10)
        self.configure(scrollregion=(0, 0, width, self.content_height), yscrollincrement=px(12))
        self.bind("<MouseWheel>", self._wheel)
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: (self._set_hover(None), self._show_tip(None)))
        self.bind("<Button-1>", self._click)
        self.bind("<Destroy>", self._destroyed)
        self.clock.loop((self, "flow"), self._flow_frame, fps=24, widget=self)

    def _wheel(self, event) -> None:
        if self.content_height > self.winfo_height():
            self.yview_scroll(-3 if event.delta > 0 else 3, "units")
            self._set_hover(self._entry_at(self.canvasy(event.y)))
            self._show_tip(None)

    def _destroyed(self, event) -> None:
        if event.widget is self:
            for job in ("glide", "flow", "hover"):
                self.clock.stop((self, job))
            self._tip.hide()

    def _pill_frame(self, index: int) -> tk.PhotoImage:
        """Picture `index` of the flowing wash: its gradient moved on by index/FLOW_FRAMES of a turn."""
        img = self._pill_frames[index]
        if img is None:
            w, h = self._pill_size
            phase = index / self.FLOW_FRAMES
            alpha = round(255 * self._soft)
            row = bytearray()
            for x in range(w):
                col = self._flow.rgb_at(phase + x / (2.2 * w))  # the pill shows under half the loop at once
                row.extend((int(col[0]), int(col[1]), int(col[2]), alpha))
            rows = []
            for edges in self._pill_edges:
                r = bytearray(row)
                for x, a in edges:
                    r[4 * x + 3] = a * alpha // 255
                rows.append(r)
            img = self._pill_frames[index] = fx.photo(self, w, h, rows)
        return img

    def _flow_frame(self, now: float) -> None:
        if not self.winfo_viewable():
            return
        index = int((now / self.FLOW_PERIOD) % 1.0 * self.FLOW_FRAMES)
        if index != self._pill_index:
            self._pill_index = index
            self.itemconfigure(self._pill_item, image=self._pill_frame(index))

    def _paint(self, e: _SideEntry) -> None:
        c = self.theme.c
        t, shown = e.lit, self.shown
        hovered = e is self._hover
        bg = c["surface"]
        self.itemconfigure(e.icon, fill=fx.mix(c["text"] if hovered else c["muted"], c.get("link", c["accent"]), t))
        label = c["text"]
        count = fx.mix(c["muted"], c["text"], t)
        if shown < 1:
            label, count = fx.mix(bg, label, shown), fx.mix(bg, count, shown)
        self.itemconfigure(e.label, fill=label, font=self.theme.fonts["bold" if t > 0.5 else "base"])
        self.itemconfigure(e.count, fill=count)

    def set_shown(self, shown: float) -> None:
        """Fade the names, numbers and headings in or out (as the sidebar unfolds and folds)."""
        self.shown = shown
        c = self.theme.c
        for item in self._headings:
            if self.type(item) == "text":
                self.itemconfigure(item, fill=fx.mix(c["surface"], c["muted"], shown))
        for e in self.entries:
            self._paint(e)

    def select(self, key: str) -> None:
        entry = self.items.get(key)
        if entry is None or key == self.current:
            return
        old = self.items.get(self.current) if self.current else None
        self.current = key
        for e in self.entries:  # the chosen one is lit already
            e.light.enabled = e is not entry
            if e is entry:
                e.light.clear()
        target = entry.y
        if self._sel_y is None or old is None:
            self._sel_y = target
            entry.lit = 1.0
            self._place_pill(target)
            for e in self.entries:
                if e is not entry:
                    e.lit = 0.0
                self._paint(e)
            return
        start = self._sel_y
        fading = [e for e in self.entries if e.lit > 0 and e is not entry]
        from_lit = {e: e.lit for e in fading}
        entry_from = entry.lit
        if self._hover is entry:
            self._set_hover(None)

        def step(t):
            self._sel_y = start + (target - start) * t
            self._place_pill(self._sel_y)
            for e in fading:
                e.lit = from_lit[e] * (1 - t)
                self._paint(e)
            entry.lit = entry_from + (1 - entry_from) * t
            self._paint(entry)

        # Eased in and out (not a fast start): smooth from the first frame, settling gently.
        self.clock.tween((self, "glide"), self.GLIDE_MS, step, ease=fx.glide)

    def _place_pill(self, y: float) -> None:
        y = round(y)
        mw, mh = self._mark_size
        mx, my = self.inset + self.theme.px(3), y + (self.item_height - mh) // 2
        g = self._mark_reach
        self.coords(self._pill_item, self.inset, y)
        self.coords(self._mark_item, mx, my)
        self.coords(self._mark_glow_item, mx - g, my - g)
        for item in (self._pill_item, self._mark_glow_item, self._mark_item):
            self.itemconfigure(item, state="normal")

    def _entry_at(self, y: int) -> _SideEntry | None:
        for e in self.entries:
            if e.y <= y < e.y + self.item_height:
                return e
        return None

    def _set_hover(self, entry: _SideEntry | None) -> None:
        if entry is not None and entry.key == self.current:
            entry = None
        if entry is self._hover:
            return
        old, self._hover = self._hover, entry
        if old is not None:
            self._paint(old)
        if entry is None:
            self.clock.stop((self, "hover"))
            self.itemconfigure(self._hover_item, state="hidden")
            self.configure(cursor="")
            return
        self._paint(entry)
        self.configure(cursor="hand2")
        self.coords(self._hover_item, self.inset, entry.y)

        def step(t):
            self.itemconfigure(self._hover_item, image=self._hover_pics[min(2, int(t * 2.999))], state="normal")

        self.clock.tween((self, "hover"), fx.NORMAL, step, ease=fx.linear)

    def _show_tip(self, entry: _SideEntry | None) -> None:
        """Folded: the name (and number) of the one under the pointer, beside it."""
        if not self.folded or entry is self._tip_for:
            return
        self._tip_for = entry
        if entry is None:
            self._tip.hide()
            return
        top = self.winfo_rooty() + round(entry.y - self.canvasy(0))
        self._tip.schedule(entry.said(), self.winfo_rootx() + self.winfo_width() + self.theme.px(6),
                           top + self.item_height // 2 - self.theme.px(13), delay=300)

    def _motion(self, event) -> None:
        entry = self._entry_at(self.canvasy(event.y))  # (canvasy: where it is, scrolled or not)
        self._set_hover(entry)
        self._show_tip(entry)

    def _click(self, event) -> None:
        x, y = self.canvasx(event.x), self.canvasy(event.y)
        entry = self._entry_at(y)
        if entry is None:
            return
        self._show_tip(None)
        self._tip_for = entry  # (no tip again until the pointer moves to another)
        if entry.key != self.current:
            entry.light.press(self.clock, x, y)  # a flash of its edge and a ripple from the click
            self._dip(entry, True)
            self.bind("<ButtonRelease-1>", lambda e: self._dip(entry, False))
        # The filter changes once the press has shown (filling the list can take a moment).
        self.winfo_toplevel().after(ACT_AFTER_MS, lambda: self.on_select(entry.key))

    def _dip(self, entry: _SideEntry, down: bool) -> None:
        """The pressed item's text goes down a pixel while the button is held."""
        dy = self.theme.px(1) if down else -self.theme.px(1)
        if down == entry.dipped:
            return
        entry.dipped = down
        for item in (entry.icon, entry.label, entry.count):
            self.move(item, 0, dy)
        if not down:
            self.unbind("<ButtonRelease-1>")


# --------------------------------------------------------------------------- buttons on a canvas


class RevealButton(tk.Canvas):
    """A push button drawn on a canvas, so its edge can take part in the reveal. It looks and behaves like
    the modern look's ttk buttons (hover fade, pressed and disabled looks, a focus ring, Space),
    and answers the calls the window makes on them: state(), instate(), cget("text"), configure(text=...),
    invoke().
    """

    def __init__(self, master, theme: Theme, clock: fx.Clock, text: str, command: Callable | None = None,
                 accent: bool = False, bg_key: str = "surface", reveal: Reveal | None = None,
                 danger: bool = False, small: bool = False):
        super().__init__(master, highlightthickness=0, bd=0, bg=theme.c[bg_key], takefocus=1, cursor="hand2")
        self.theme, self.clock, self.command = theme, clock, command
        self.accent, self.danger, self.small = accent and not danger, danger, small
        self.why: str | Callable[[], str] | None = None  # why it's disabled, said when it's clicked anyway
        text = i18n.auto(text)
        self._text = text  # its label (what cget says), which the drawn label may still be changing to
        self._enabled = True
        self._glow = 0.0  # hover, 0 → 1
        self._down = 0.0  # pressed in, 0 → 1
        self._shift = 0.0  # px sideways, while its label shakes its head
        self._shown = 1.0  # how much its label shows: 0 for a moment while it changes
        self._rise = 0.0  # px up or down, as its label changes
        self._swapping = False
        self._pressed = self._focused = False
        self._pics: dict[tuple, tk.PhotoImage] = {}
        self._stretched = tk.PhotoImage(master=self, width=1, height=1)  # its picture while it changes width
        self._tip: _Tip | None = None
        self.font = theme.fonts["small" if small else "bold" if accent or danger else "base"]
        self.bg_item = self.create_image(0, 0, anchor="nw")
        self.light = RevealLight(self, theme)
        if reveal is not None:
            reveal.add(self.light)
        self.text_item = self.create_text(0, 0, text=text, font=self.font)
        self._size = (0, 0)  # the size it should be
        self._least = 0  # how wide it is at least (see widgets.same_width)
        self._width = 0  # the width it is (moving towards _size's while it grows or shrinks)
        self._fit()
        for sequence, handler in (("<Enter>", lambda e: self._hover(True)), ("<Leave>", lambda e: self._hover(False)),
                                  ("<ButtonPress-1>", self._press), ("<ButtonRelease-1>", self._release),
                                  # Space presses it, as with ttk buttons. (Enter is the dialog's: its main
                                  # button, whichever has the focus.)
                                  ("<KeyPress-space>", lambda e: self._key_press()),
                                  ("<FocusIn>", lambda e: self._focus(True)), ("<FocusOut>", lambda e: self._focus(False))):
            self.bind(sequence, handler)
        self.bind("<Destroy>", self._destroyed)

    def _destroyed(self, event) -> None:
        if event.widget is self:
            for job in ("hover", "down", "text", "width", "shake"):
                self.clock.stop((self, job))
            if self._tip is not None:
                self._tip.hide()

    # ---- what ttk buttons answer

    def state(self, spec=None):
        for s in spec or ():
            if s in ("disabled", "!disabled"):
                enabled = s == "!disabled"
                if enabled != self._enabled:
                    self._enabled = enabled
                    if not enabled:
                        self._glow, self._down, self._pressed = 0.0, 0.0, False
                        self.clock.stop((self, "hover"))
                        self.clock.stop((self, "down"))
                    self.light.enabled = enabled
                    super().configure(cursor="hand2" if enabled else "", takefocus=1 if enabled else 0)
                    self._paint()
        return () if self._enabled else ("disabled",)

    def instate(self, spec) -> bool:
        """Only "disabled" is tracked (the other ttk states don't apply)."""
        for s in spec:
            if (s.lstrip("!") == "disabled" and not self._enabled) == s.startswith("!"):
                return False
        return True

    def cget(self, key):
        return self._text if key == "text" else super().cget(key)

    def configure(self, cnf=None, **kw):
        if isinstance(cnf, str):  # a question about an option
            return self._text if cnf == "text" else super().configure(cnf)
        kw.update(cnf or {})
        text, command, state = kw.pop("text", None), kw.pop("command", None), kw.pop("state", None)
        text = text if text is None else i18n.auto(text)
        if text is not None and text != self._text:
            self._text = text
            self._relabel()
        if command is not None:
            self.command = command
        if state is not None:
            self.state(["disabled" if state == "disabled" else "!disabled"])
        if kw:
            return super().configure(**kw)
        return None

    config = configure

    def invoke(self):
        if self._enabled and self.command is not None:
            return self.command()
        return None

    # ---- drawing

    def _animated(self) -> bool:
        try:
            return self.clock.enabled and self.theme.modern and bool(self.winfo_viewable())
        except tk.TclError:
            return False

    def at_least(self, width: int) -> None:
        self._least = width
        self._fit()

    def _fit(self) -> None:
        """Size it as a ttk button would be: the text plus padding, and at least 11 characters wide. A
        button already on screen grows or shrinks to its new width smoothly."""
        px = self.theme.px
        pad_x, pad_y = (px(8), px(2)) if self.small else (px(14), px(5))  # as Small.TButton / TButton
        w = max(self._least, max(self.font.measure(self._text), 11 * self.font.measure("0")) + 2 * pad_x + 2 * px(2))
        h = self.font.metrics("linespace") + 2 * pad_y + 2 * px(2)
        if (w, h) != self._size:
            old_w, old_h = self._width, self._size[1]
            self._size = (w, h)
            if old_w and old_h == h and self._animated():
                self.light.clear()  # (its edge is drawn for one width: it comes back once there)

                def step(t):
                    self._width = int(round(old_w + (w - old_w) * t))
                    super(RevealButton, self).configure(width=self._width)
                    self._paint()

                def done():
                    self.light.place((0, 0, w, h), px(6))

                self.clock.tween((self, "width"), fx.NORMAL, step, done, ease=fx.ease_in_out)
            else:
                self.clock.stop((self, "width"))
                self._width = w
                super().configure(width=w, height=h)
                self.light.place((0, 0, w, h), px(6))
        self._paint()

    def _relabel(self) -> None:
        """Change the label to self._text: the old one fades out drifting up, the button eases to its new
        width, and the new label fades in rising into place."""
        key = (self, "text")
        if not self._animated():
            self.clock.stop(key)
            self._swapping, self._shown, self._rise = False, 1.0, 0.0
            self.itemconfigure(self.text_item, text=self._text)
            self._fit()
            return
        if self._swapping:
            return  # on its way out already: what goes in is whatever the label is by then
        self._swapping = True
        start, lift = self._shown, self.theme.px(2)

        def out(t):
            self._shown = start * (1 - t)
            self._rise = -lift * t
            self._paint()

        def back(t):
            self._shown = t
            self._rise = lift * (1 - t)
            self._paint()

        def gone():
            self._swapping = False
            self.itemconfigure(self.text_item, text=self._text)
            self._fit()
            self.clock.tween(key, fx.NORMAL, back, ease=fx.ease_out)

        self.clock.tween(key, max(1, fx.FAST * start), out, gone, ease=fx.linear)

    def refuse(self) -> None:
        """Clicked while disabled: its label shakes its head, and a tip says why it can't be used."""
        amp = self.theme.px(3)

        def step(t):
            self._shift = amp * fx.shake(t)
            self._paint()

        self.clock.tween((self, "shake"), fx.SHAKE, step, ease=fx.linear)
        reason = _why(self.why)
        if reason:
            if self._tip is None:
                self._tip = _Tip(self, self.theme)
            self._tip.show_now(reason, self.winfo_rootx() + self.theme.px(4),
                               self.winfo_rooty() + self.winfo_height() + self.theme.px(4))

    def _look(self) -> tuple[str, str, float, int]:
        """Fill, edge, edge width, and how far it's drawn in from its edges (pressed), for the current state."""
        c = self.theme.c
        if self.danger:
            danger = c.get("danger_fill", c["danger"])
            normal = (danger, fx.lighten(danger, 0.12))
            hover = (fx.lighten(danger, 0.1), fx.lighten(danger, 0.2))
            pressed, disabled, ring = (fx.mix(danger, "#000000", 0.12), danger), (c["border"], c["border"]), c["text"]
        elif self.accent:
            normal, hover = (c["accent"], fx.lighten(c["accent"], 0.12)), (c["accent_hover"],
                                                                            fx.lighten(c["accent_hover"], 0.12))
            pressed, disabled, ring = (fx.mix(c["accent"], "#000000", 0.12), c["accent"]), (c["border"], c["border"]), \
                c["accent_text"]
        else:
            normal, hover = (c["surface2"], c["border"]), (c["hover"], fx.mix(c["border"], c["text"], 0.18))
            pressed, disabled, ring = (c["border"], c["border"]), (c["surface"], c["border"]), \
                c.get("focus", c["accent"])
        line = max(1.0, self.theme.scale)
        inset = 0
        if not self._enabled:
            fill, edge = disabled
        else:
            level = round(self._glow * 4) / 4  # five steps, as the ttk buttons have
            fill, edge = fx.mix(normal[0], hover[0], level), fx.mix(normal[1], hover[1], level)
            down = round(min(1.0, max(0.0, self._down)) * 5) / 5  # six steps on the way in or out
            if down:
                fill, edge = fx.mix(fill, pressed[0], down), fx.mix(edge, pressed[1], down)
                inset = round(down * self.theme.px(2))  # pressed in: it tightens by a pixel or two
        if self._focused and self._enabled:
            edge, line = ring, self.theme.focus_line
        return fill, edge, line, inset

    def _paint(self) -> None:
        w, h = self._size
        if w <= 0:
            return
        fill, edge, line, inset = self._look()
        key = (w, h, fill, edge, line, inset)
        pic = self._pics.get(key)
        if pic is None:
            if len(self._pics) > 160:  # (hover, press and focus make a few dozen; old widths add more)
                self._pics.clear()
            pic = self._pics[key] = fx.rounded_image(self, w, h, self.theme.px(6) - inset, fill, border=edge,
                                                     border_width=line, inset=inset)
        shown_w = self._width or w
        if shown_w != w:  # on its way to a new width: its picture, stretched or squeezed (rounded ends kept)
            pic = fx.stretch(pic, shown_w, self.theme.px(6) + self.theme.px(2), self._stretched)
        self.itemconfigure(self.bg_item, image=pic)
        sink = round(max(0.0, self._down) * self.theme.px(1))  # and its label goes down a pixel
        self.coords(self.text_item, shown_w / 2 + round(self._shift), h / 2 + sink + round(self._rise))
        c = self.theme.c
        if self.danger:
            colour = "#ffffff" if self._enabled else c["muted"]
        elif self.accent:
            colour = c["accent_text"] if self._enabled else c["muted"]
        else:
            colour = c["text"] if self._enabled else c["faint"]
        if self._shown < 1.0:  # changing: faded into the button's fill
            colour = fx.mix(fill, colour, self._shown)
        self.itemconfigure(self.text_item, fill=colour, state="normal" if self._shown > 0.04 else "hidden")

    # ---- the pointer and the keyboard

    def _hover(self, on: bool) -> None:
        if not on and self._tip is not None:
            self._tip.hide()
        if not self._enabled:
            return
        if not on and self._pressed:  # dragged off while held: it comes back up, and won't fire
            self._pressed = False
            self._sink(False)
        start, target = self._glow, 1.0 if on else 0.0

        def step(t):
            self._glow = start + (target - start) * t
            self._paint()

        self.clock.tween((self, "hover"), fx.NORMAL if on else fx.SLOW, step, ease=fx.ease_out)

    def _sink(self, down: bool) -> None:
        """Press in quickly; come back up gently, a touch past where it rests."""
        start, target = self._down, 1.0 if down else 0.0

        def step(t):
            self._down = start + (target - start) * t
            self._paint()

        self.clock.tween((self, "down"), PRESS_MS if down else RELEASE_MS, step,
                         ease=fx.ease_out if down else fx.ease_out_back)

    def _press(self, event) -> None:
        if self._enabled:  # (a click doesn't take the keyboard focus: ttk buttons don't either)
            self._pressed = True
            self._sink(True)
            self.light.press(self.clock, event.x, event.y)  # a flash of the edge, and a ripple from the click
        else:
            self.refuse()

    def _release(self, event) -> None:
        if not self._pressed:
            return
        self._pressed = False
        self._sink(False)
        if 0 <= event.x < (self._width or self._size[0]) and 0 <= event.y < self._size[1]:
            self.winfo_toplevel().after(ACT_AFTER_MS, self.invoke)  # once the press has shown

    def _key_press(self) -> None:
        """Space: the same press, from the middle."""
        if not self._enabled:
            return
        self._sink(True)
        self.light.press(self.clock)
        top = self.winfo_toplevel()
        top.after(PRESS_MS, lambda: self.winfo_exists() and self._sink(False))
        top.after(ACT_AFTER_MS, self.invoke)

    def _focus(self, on: bool) -> None:
        self._focused = on
        self._paint()


# --------------------------------------------------------------------------- progress


def _state_gradient(theme: Theme, state: str) -> fx.Gradient:
    c = theme.c
    if state == "completed":
        return fx.Gradient([c["success"], fx.mix(c["success"], c["grad_c"], 0.55)])
    if state == "failed":
        return fx.Gradient([c["danger"], fx.mix(c["danger"], c["warning"], 0.45)])
    if state == "paused":
        return fx.Gradient([c["faint"], fx.mix(c["faint"], c["muted"], 0.6)])
    return theme.gradient


class GradientBar(tk.Canvas):
    """A rounded progress bar in the theme's gradient. New values are eased to, and while the download runs
    (state "active") a soft light sweeps along the filled part."""

    def __init__(self, master, theme: Theme, clock: fx.Clock, height: int = 8, bg_key: str = "surface"):
        self.h = theme.px(height)
        super().__init__(master, height=self.h, highlightthickness=0, bd=0, bg=theme.c[bg_key])
        self.theme, self.clock = theme, clock
        self.shown = 0.0
        self.target = 0.0
        self.state = "idle"
        self._width = 0
        self._track = None
        self._fill = tk.PhotoImage(master=self, width=1, height=1)
        self._track_item = self.create_image(0, 0, anchor="nw")
        self._fill_item = self.create_image(0, 0, anchor="nw", image=self._fill, state="hidden")
        self._base: list[bytes] = []  # the full-width fill, row by row
        self._caps: list[list[int]] = []  # alpha of the rounded ends, row by row
        self._sweep: float | None = None
        self._last = None
        r = self.h / 2
        for y in range(self.h):
            cap = []
            for i in range(int(math.ceil(r))):
                d = math.hypot(i + 0.5 - r, y + 0.5 - r)
                cap.append(int(255 * min(1.0, max(0.0, r - d + 0.5))))
            self._caps.append(cap)
        self.bind("<Configure>", self._resized)
        self.bind("<Destroy>", lambda e: e.widget is self and (self.clock.stop((self, "value")),
                                                               self.clock.stop((self, "sweep"))))

    def set(self, fraction: float, state: str, animate: bool = True) -> None:
        fraction = min(1.0, max(0.0, fraction))
        if state != self.state:
            self.state = state
            self._make_base()
            if state == "active":
                self._sweep = None
                self._last = None
                self.clock.loop((self, "sweep"), self._sweep_frame, fps=60, widget=self)
            else:
                self.clock.stop((self, "sweep"))
                self._sweep = None
            self._draw()
        if abs(fraction - self.target) < 1e-4 and (animate or abs(fraction - self.shown) < 1e-4):
            return
        start, self.target = self.shown, fraction
        if not animate or not self.winfo_viewable():
            self.clock.stop((self, "value"))
            self.shown = fraction
            self._draw()
            return

        def step(t):
            self.shown = start + (fraction - start) * t
            self._draw()

        self.clock.tween((self, "value"), 380, step, ease=fx.ease_out)

    def _resized(self, event) -> None:
        if event.width != self._width:
            self._width = event.width
            c = self.theme.c
            self._track = fx.rounded_image(self, max(1, event.width), self.h, self.h / 2, c["bar_bg"])
            self.itemconfigure(self._track_item, image=self._track)
            self._make_base()
            self._draw()

    def _make_base(self) -> None:
        w, h = max(1, self._width), self.h
        grad = _state_gradient(self.theme, self.state)
        cols = [grad.rgb_at((x + 0.5) / w) for x in range(w)]
        rows = []
        for y in range(h):
            sheen = 0.18 * max(0.0, 1 - (y + 0.5) / (h * 0.6)) ** 2
            row = bytearray()
            for col in cols:
                row.extend((int(col[0] + (255 - col[0]) * sheen), int(col[1] + (255 - col[1]) * sheen),
                            int(col[2] + (255 - col[2]) * sheen), 255))
            rows.append(bytes(row))
        self._base = rows

    def _draw(self) -> None:
        w = int(round(self.shown * self._width))
        if w < 1 or not self._base:
            self.itemconfigure(self._fill_item, state="hidden")
            return
        sweep = self._sweep
        half = max(self.theme.px(36), 1)
        rows = []
        for y in range(self.h):
            row = bytearray(self._base[y][:4 * w])
            cap = self._caps[y]
            for i, a in enumerate(cap):
                if i >= w:
                    break
                if a < row[4 * i + 3]:
                    row[4 * i + 3] = a
                j = w - 1 - i
                if a < row[4 * j + 3]:
                    row[4 * j + 3] = a
            if sweep is not None:
                for x in range(max(0, int(sweep - half)), min(w, int(sweep + half))):
                    k = 1 - ((x - sweep) / half) ** 2
                    f = 0.42 * k * k
                    i = 4 * x
                    row[i] = int(row[i] + (255 - row[i]) * f)
                    row[i + 1] = int(row[i + 1] + (255 - row[i + 1]) * f)
                    row[i + 2] = int(row[i + 2] + (255 - row[i + 2]) * f)
            rows.append(row)
        fx.photo(self, w, self.h, rows, self._fill)
        self.itemconfigure(self._fill_item, state="normal")

    def _sweep_frame(self, now: float) -> None:
        last, self._last = self._last, now
        if last is None or not self.winfo_viewable():
            return
        w = self.shown * self._width
        if w < self.theme.px(24):
            if self._sweep is not None:
                self._sweep = None
                self._draw()
            return
        half = self.theme.px(36)
        speed = max(self.theme.px(160), w / 1.4)
        pos = (self._sweep if self._sweep is not None else -half) + (now - last) * speed
        if pos > w + half * 3:  # a pause off the end before the next sweep
            pos = -half
        self._sweep = pos
        self._draw()


class GradientSegments(SegmentBar):
    """The connection map, filled in the gradient, with rounded ends."""

    def __init__(self, master, theme: Theme, height: int = 14):
        self._grad: tk.PhotoImage | None = None
        self._grad_key = None
        self._masks: list[tk.PhotoImage] = []
        super().__init__(master, theme, height)

    def _picture(self, w: int, h: int, done: bool) -> tk.PhotoImage:
        key = (w, h, done, self.theme.name)
        if self._grad_key != key:
            grad = _state_gradient(self.theme, "completed" if done else "active")
            colors = " ".join(grad.at((x + 0.5) / w) for x in range(w))
            img = tk.PhotoImage(master=self, width=w, height=h)
            img.put("{" + colors + "}", to=(0, 0, w, h))
            self._grad, self._grad_key = img, key
            self._masks = corner_masks(self, max(2, min(h // 2, self.theme.px(5))), self.theme.c["surface"])
        return self._grad

    def redraw(self, force: bool = False):
        key = (self._data, self.winfo_width())
        if not force and key == self._last:
            return
        self._last = key
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w <= 2:
            return
        c = self.theme.c
        self.create_rectangle(0, 0, w, h, fill=c["bar_bg"], width=0)
        if self._data:
            size, segs, status = self._data
            if status == "completed":
                self.create_image(0, 0, anchor="nw", image=self._picture(w, h, True))
            elif size:
                scale = w / size
                self.create_image(0, 0, anchor="nw", image=self._picture(w, h, False))
                done = sorted((start * scale, pos * scale) for start, end, pos, _ in segs if pos > start)
                x = 0.0
                for a, b in done:  # cover what hasn't arrived yet
                    if a > x:
                        self.create_rectangle(x, 0, a, h, fill=c["bar_bg"], width=0)
                    x = max(x, max(b, a + 1))
                if x < w:
                    self.create_rectangle(x, 0, w, h, fill=c["bar_bg"], width=0)
                for start, end, pos, active in segs:
                    if active and (end is None or pos <= end):
                        px_ = pos * scale
                        self.create_rectangle(px_ - 1, 0, px_ + 2, h, fill=c["bar_active"], width=0)
                for start, *_ in segs[1:]:
                    x = start * scale
                    self.create_line(x, 0, x, h, fill=c["surface"])
        if not self._masks:
            self._picture(w, h, False)
        r = self._masks[0].width()
        for img, (mx, my) in zip(self._masks, ((0, 0), (w - r, 0), (0, h - r), (w - r, h - r))):
            self.create_image(mx, my, anchor="nw", image=img)


class GradientLine(tk.Canvas):
    """A thin rule in the theme's gradient."""

    def __init__(self, master, theme: Theme, height: int = 2):
        super().__init__(master, height=max(1, theme.px(height)), highlightthickness=0, bd=0, bg=theme.c["bg"])
        self.theme = theme
        self._img = None
        self._item = self.create_image(0, 0, anchor="nw")
        self.bind("<Configure>", self._resized)

    def _resized(self, event) -> None:
        w = max(1, event.width)
        if self._img is not None and self._img.width() == w:
            return
        colors = " ".join(self.theme.gradient.at((x + 0.5) / w) for x in range(w))
        self._img = tk.PhotoImage(master=self, width=w, height=event.height)
        self._img.put("{" + colors + "}", to=(0, 0, w, event.height))
        self.itemconfigure(self._item, image=self._img)


class EdgeLight:
    """The light going round a raised panel's edge: a glint of the gradient travels round it, like the header's line
    catching the light; while downloads run (light()), the whole edge lights up in the gradient, glowing a little
    outside and in, and its colours keep going round. With animations off, the glint rests a third of the way along the
    top. A Card has it, and so do the downloads page's panels (PanelLight).

    What has it sets .theme, .clock, .radius and .margins as the panel's picture has them (raised.Raised), ._tile_rows,
    that picture (Raised.tile_rows()), and .inset, how far inside the edge what's on the panel starts (the glow inside
    stays short of it); then calls _init_light(), and _place_light() with where the panel's edges are, whenever that
    changes.

    The light is drawn once per size, along four ribbons as long as the way round (one for each side, the right way round
    for it). Each frame then copies each side's stretch of its ribbon into place, and works out only the four small corners
    afresh."""

    SPEED = (240.0, 360.0)  # how fast the glint goes round, in pixels a second: idle, and while downloading
    LIGHT_MS = 700  # the edge lighting up, or going out
    LEVELS = 8  # the steps it lights up in (the ribbons are drawn afresh for each)
    # How strong the light is (dark theme, light theme): the glint on the edge; the whole edge, lit; the glow
    # beside the edge, lit, and how much more under the glint; and how much of the glow falls inside.
    GLINT = (0.85, 0.6)
    RING = (0.45, 0.36)
    GLOW = (0.32, 0.2)
    GLOW_GLINT = (0.34, 0.24)
    INSIDE = 0.45
    REBUILD = 0.15  # while the panel is being resized, its ribbons are drawn again at most this often (s)
    FAR_EVERY = 4  # parts the glint isn't on change colour very slowly: drawn every this many frames
    FPS = 60  # frames a second it moves at, at most

    # Places on the edge are measured along it, clockwise, from where the top's straight run starts (just past the
    # top-left corner): the top, the top-right bend, the right side, and so on round. The light is a pattern along that
    # way round (the gradient once round, and the glint), and moving it is sliding the pattern along.
    #
    # It is shown in four pictures laid over the panel's edge: the top (with both its corners), the right side, the
    # bottom (with its corners) and the left side. The straight runs are sliced from the ribbons; the corners are worked
    # out each frame (they're small).
    #
    # Solid, the pictures are the panel's own colours there with the light laid on, each on a little canvas of its own:
    # solid pictures are far quicker for Tk to put up and draw than see-through ones, and each little canvas is redrawn
    # alone, so a frame redraws only thin strips. (As items of one canvas, two parts changing would have all of the panel
    # between them redrawn.) That needs nothing on the edge but the panel. Over a picture inside a panel (the banner's
    # light), the pictures are the light alone, see-through, items of the canvas the panel is drawn on.

    def _init_light(self, host: tk.Canvas, solid: bool = True, under: tk.Misc | None = None, tags: tuple = ()) -> None:
        """host: the canvas the panel is on. solid (see above): its little canvases go beneath `under`, if given.
        See-through, its items are made each time _place_light() is called, which is to be after the panel is drawn and
        before what goes over it."""
        theme, px = self.theme, self.theme.px
        self._host, self._solid, self._tags = host, solid, tags
        self.lit = False  # lit up, while downloads run
        self._level = 0.0  # how lit, 0 to 1 (eased)
        self._turn = 0.0  # how far round the glint has gone, 0 to 1
        self._last: float | None = None
        self._frames = 0
        self._line = max(1.0, theme.scale)  # the edge line's width (as the tile draws it)
        lines = max(1, round(theme.scale))
        self._out = min(px(6), self.margins[1])  # how far the glow reaches outside the edge...
        self._in = max(0, min(px(3), self.inset - lines))  # ...and inside it, short of the contents
        # The rows across a side, from outside in: how much of each is edge line and how much glow.
        self._across = [self._weights(self._out - k - 0.5) for k in range(self._out + lines + self._in)]
        band, out, r = len(self._across), self._out, self.radius
        deep = band - out
        tile = self._tile_rows
        tw, th = len(tile[0]) // 4, len(tile)
        ml, mt, mr, mb = self.margins
        cl, ct = ml + r + 1, mt + r + 1  # (where the tile is cut: its middle column and row)

        def colour(x: int, y: int) -> bytes:
            return bytes(tile[y][4 * x:4 * x + 3])

        # The panel's own colours across each straight run's band, in the order its picture runs (top to
        # bottom, or left to right): top, right, bottom, left. And the rows the top and bottom pictures
        # hold beyond the band (behind the panel's contents, mostly).
        self._bases = [[colour(cl, mt - out + k) for k in range(band)],
                       [colour(tw - mr - deep + k, ct) for k in range(band)],
                       [colour(cl, th - mb - deep + k) for k in range(band)],
                       [colour(ml - out + k, ct) for k in range(band)]]
        size = self._bend_size = r + out
        self._beyond = ([colour(cl, mt - out + k) for k in range(band, size)],
                        [colour(cl, th - mb - r + k) for k in range(r - deep)])
        self._arc = max(1, round(math.pi * r / 2))  # the length of a corner's bend
        # Each corner, in order round (top-left, top-right, bottom-right, bottom-left): its picture as the
        # panel has it, and the pixels the light touches, grouped by how far along the bend they are, each
        # with where it is in the picture, how much edge line and glow it holds (out of 256), and its colour.
        self._bend_pixels = []
        self._bend_base = []
        boxes = ((ml - out, mt - out), (tw - mr - r, mt - out), (tw - mr - r, th - mb - r), (ml - out, th - mb - r))
        for (bx, by), ((cx, cy), (sx, sy), backwards) in zip(boxes, (
                ((size, size), (-1, -1), False), ((0, size), (1, -1), True),
                ((0, 0), (1, 1), False), ((size, 0), (-1, 1), True))):
            base = b"".join(colour(bx + x, by + y) for y in range(size) for x in range(size))
            self._bend_base.append(base)
            groups: dict[int, list] = {}
            for y in range(size):
                for x in range(size):
                    ux, uy = sx * (x + 0.5 - cx), sy * (y + 0.5 - cy)
                    wl, wg = self._weights(math.hypot(ux, uy) - r)
                    if wl + wg < 0.004:
                        continue
                    u = math.atan2(uy, ux) / (math.pi / 2)
                    along = min(self._arc - 1, int((1 - u if backwards else u) * self._arc))
                    o = 3 * (y * size + x)
                    groups.setdefault(along, []).append((o, int(wl * 256), int(wg * 256), *base[o:o + 3]))
            self._bend_pixels.append(sorted(groups.items()))
        self._geo: dict | None = None  # where everything goes, for the panel's size
        self._built: dict | None = None  # the ribbons, and what they were drawn for
        self._built_at = 0.0
        self._build_after = None
        self._light_pic = tk.PhotoImage(master=host, width=1, height=1)  # (working pictures for drawing them)
        self._work_pic = tk.PhotoImage(master=host, width=1, height=1)
        # The parts: top, right, bottom, left.
        self._parts = [tk.PhotoImage(master=host, width=1, height=1) for _ in range(4)]
        self._part_items: list[int | None] = []
        self._part_views: list[tk.Canvas] = []
        if solid:
            for img in self._parts:
                view = tk.Canvas(host, highlightthickness=0, bd=0, bg=theme.c["bg"], width=1, height=1)
                view.create_image(0, 0, anchor="nw", image=img)
                if under is not None:
                    host.tk.call("lower", view._w, under._w)
                self._part_views.append(view)
                self._part_items.append(host.create_window(0, 0, anchor="nw", window=view, state="hidden", tags=tags))
        else:
            self._part_items = [None] * 4
        self._shown = [False] * 4

    def _weights(self, d: float) -> tuple[float, float]:
        """How much of a pixel `d` from the edge (negative inside) is edge line, and how much glow."""
        line, out, inside = self._line, self._out, self._in
        outer = min(1.0, max(0.0, 0.5 - d))  # the part of the pixel inside the panel's outline
        inner = min(1.0, max(0.0, 0.5 - d - line))  # the part inside the edge line too
        glow = (1 - outer) * max(0.0, 1 - max(0.0, d) / out) ** 2 if out else 0.0
        if inside:
            glow += inner * self.INSIDE * max(0.0, 1 - max(0.0, -d - line) / inside) ** 2
        return outer - inner, glow

    def light(self, on: bool) -> None:
        """Light the whole edge up (downloads are running), or let it go back to the glint alone."""
        if on == self.lit:
            return
        self.lit = on
        start, target = self._level, 1.0 if on else 0.0

        def step(t: float) -> None:
            self._level = start + (target - start) * t
            if not self.clock.running((self, "round")):
                self._show()

        self.clock.tween((self, "light"), self.LIGHT_MS * abs(target - start), step, ease=fx.ease_in_out)

    def _stop_light(self) -> None:
        self.clock.stop((self, "round"))
        self.clock.stop((self, "light"))
        if self._build_after is not None:
            try:
                self._host.after_cancel(self._build_after)
            except tk.TclError:
                pass
            self._build_after = None

    def _light_seen(self) -> bool:
        """Whether any of it is to be seen (where its host is seen at all)."""
        return True

    def _place_light(self, x0: int, y0: int, x1: int, y1: int) -> None:
        """The panel's edges are at x0, y0, x1, y1 on the host now."""
        host, solid = self._host, self._solid
        r, out, arc, size = self.radius, self._out, self._arc, self._bend_size
        top, side = x1 - x0 - 2 * r, y1 - y0 - 2 * r  # the straight runs
        if top < 8 or side < 1:
            self._geo = None
            if solid:
                for item in self._part_items:
                    host.itemconfigure(item, state="hidden")
            else:
                self._part_items = [None] * 4
            self._shown = [False] * 4
            return
        band = len(self._across)
        deep = band - out
        # Where each stretch starts round the edge: the top, the top-right bend, the right, and so on.
        s_top, s_tr, s_right, s_br = 0, top, top + arc, top + arc + side
        s_bottom, s_bl, s_left, s_tl = s_br + arc, s_br + arc + top, s_br + 2 * arc + top, s_br + 3 * arc + top + side
        key = (top, side)
        changed = self._geo is None or self._geo["key"] != key
        if changed:
            for k, (img, (pw, ph)) in enumerate(zip(self._parts, ((top + 2 * size, size), (band, side),
                                                                  (top + 2 * size, size), (band, side)))):
                img.blank()
                img.configure(width=pw, height=ph)
                if solid:
                    host.itemconfigure(self._part_items[k], width=pw, height=ph)
            self._geo = {
                "key": key, "top": top, "side": side, "band": band, "period": 2 * top + 2 * side + 4 * arc,
                # each part's stretches round the edge, (start, length): the top's and bottom's with their corners
                "spans": (((s_tl, arc), (s_top, top), (s_tr, arc)), ((s_right, side),),
                          ((s_br, arc), (s_bottom, top), (s_bl, arc)), ((s_left, side),)),
                # the rows the top and bottom pictures hold beyond the band, as the panel has them (or, see-through, none)
                "beyond": tuple([c * top for c in rows] if solid else [bytes(4 * top)] * len(rows) for rows in self._beyond),
            }
        where = ((x0 - out, y0 - out), (x1 - deep, y0 + r), (x0 - out, y1 - r), (x0 - out, y0 + r))
        if solid:
            for item, (x, y) in zip(self._part_items, where):
                host.coords(item, x, y)
        else:  # (the host has just been drawn: they go over what's on it so far)
            self._part_items = [host.create_image(x, y, anchor="nw", image=img, tags=self._tags,
                                                  state="normal" if shown else "hidden")
                                for img, (x, y), shown in zip(self._parts, where, self._shown)]
        built = self._built
        if changed and built is not None and built["key"] != key:
            # Being resized: the ribbons drawn for the size it was serve a little longer (a little out, for a
            # moment, where the way round starts), unless they are too short now.
            wait = self.REBUILD - (time.perf_counter() - self._built_at)
            if max(top, side) > built["room"] or (wait <= 0 and self._build_after is None):
                self._built = None
            elif self._build_after is None:
                self._build_after = host.after(max(1, int(wait * 1000)), self._rebuild)
        if changed or self._built is None:
            self._show()
        self.clock.loop((self, "round"), self._frame, fps=self.FPS, widget=self._host)

    def _rebuild(self) -> None:
        self._build_after = None
        if self._geo is not None and self._built is not None and self._built["key"] != self._geo["key"]:
            self._built = None
            self._show()

    def _frame(self, now: float) -> None:
        if self._built is None or not self._host.winfo_viewable() or not self._light_seen():
            self._last = None
            return
        last, self._last = self._last, now
        if last is None:
            return
        idle, busy = self.SPEED
        speed = (idle + (busy - idle) * self._level) * self.theme.scale
        self._turn = (self._turn + speed * min(0.1, now - last) / self._built["period"]) % 1.0
        self._show(every=False)

    def _show(self, every: bool = True) -> None:
        """Put the light where it has got to: in every part, or (`every` False, a frame of the movement) in
        the parts the glint is on, and in turn in the others."""
        g = self._geo
        if g is None:
            return
        step = round(self._level * self.LEVELS)
        b = self._built
        if b is None or b["step"] != step:
            b = self._draw_light(step)
            every = True
        period, band, top = b["period"], g["band"], g["top"]
        shift = int(self._turn * period) % period
        glint_only = step == 0
        self._frames = (self._frames + 1) % self.FAR_EVERY
        host, solid = self._host, self._solid
        call = host.tk.call
        for part, spans in enumerate(g["spans"]):
            near = [self._near(b, start, length, shift) for start, length in spans]
            if glint_only and not any(near):
                if self._shown[part]:
                    host.itemconfigure(self._part_items[part], state="hidden")  # the panel's own edge, as it is
                    self._shown[part] = False
                continue
            if not (every or any(near) or self._frames == part or not self._shown[part]):
                continue
            ribbon = b["sides"][part]
            if part % 2:  # a side, standing: a row of the picture for each step along
                start, length = spans[0]
                at = (start - shift) % period if part == 1 else (shift - start - length + 1) % period
                if solid:
                    data = b"P6\n%d %d\n255\n" % (band, length) + ribbon[3 * band * at:3 * band * (at + length)]
                else:
                    n = 4 * band
                    run = ribbon[n * at:n * (at + length)]
                    data = fx.png_raw(band, length, b"".join(b"\0" + run[n * k:n * (k + 1)] for k in range(length)), level=0)
            else:  # the top or the bottom, from corner to corner
                (c0, l0), (start, length), (c1, l1) = spans
                first = self._bend(part, c0, shift, b, glint_only and not near[0])
                last = self._bend(part + 1, c1, shift, b, glint_only and not near[2])
                bpp = 3 if solid else 4
                if part == 0:
                    at = (start - shift) % period
                    run = [row[bpp * at:bpp * (at + length)] for row in ribbon] + g["beyond"][0]
                    rows = zip(first, run, last)
                else:  # (the bottom runs right to left round the edge, but its picture left to right)
                    at = (shift - start - length + 1) % period
                    run = g["beyond"][1] + [row[bpp * at:bpp * (at + length)] for row in ribbon]
                    rows = zip(last, run, first)
                width = length + 2 * self._bend_size
                if solid:
                    data = b"P6\n%d %d\n255\n" % (width, self._bend_size) + b"".join(b"".join(r) for r in rows)
                else:
                    data = fx.png_raw(width, self._bend_size, b"".join(b"\0" + b"".join(r) for r in rows), level=0)
            call(self._parts[part].name, "put", data, "-format", "ppm" if solid else "png")
            if not self._shown[part]:
                host.itemconfigure(self._part_items[part], state="normal")
                self._shown[part] = True

    @staticmethod
    def _near(b: dict, start: int, length: int, shift: int) -> bool:
        """Whether the glint reaches any of the stretch of edge from `start`, `length` long."""
        period, reach = b["period"], b["reach"]
        at = (start - shift) % period
        return (b["rest"] - at + reach) % period < length + 2 * reach

    def _bend(self, k: int, start: int, shift: int, b: dict, dark: bool) -> list[bytes]:
        """Corner k's picture, row by row: as the panel has it, or with the light laid on (see-through: the light
        alone, or nothing)."""
        size = self._bend_size
        if not self._solid:
            out = bytearray(4 * size * size)
            if not dark:
                period = b["period"]
                R, G, B, LA, GA = b["chans"]
                for along, pixels in self._bend_pixels[k % 4]:
                    i = (start - shift + along) % period
                    la, ga = LA[i], GA[i]
                    if not (la or ga):
                        continue
                    colour = (R[i], G[i], B[i])
                    for o, wl, wg, *_ in pixels:
                        a = (wl * la + wg * ga) >> 8
                        if a:
                            q = o // 3 * 4
                            out[q:q + 4] = bytes((*colour, min(255, a)))
            n = 4 * size
            return [bytes(out[n * y:n * (y + 1)]) for y in range(size)]
        base = self._bend_base[k % 4]
        if not dark:
            period = b["period"]
            R, G, B, LA, GA = b["chans"]
            out = bytearray(base)
            for along, pixels in self._bend_pixels[k % 4]:
                i = (start - shift + along) % period
                la, ga = LA[i], GA[i]
                if not (la or ga):
                    continue
                r, g, bl = R[i], G[i], B[i]
                for o, wl, wg, br, bg, bb in pixels:
                    a = (wl * la + wg * ga) >> 8
                    if a:
                        out[o] = br + ((r - br) * a >> 8)
                        out[o + 1] = bg + ((g - bg) * a >> 8)
                        out[o + 2] = bb + ((bl - bb) * a >> 8)
            base = out
        n = 3 * size
        return [bytes(base[n * y:n * (y + 1)]) for y in range(size)]

    def _draw_light(self, step: int) -> dict:
        """Draw the straight runs' ribbons for the panel's size, lit `step` of LEVELS steps. (Panels of one size and
        look share theirs at rest, unlit or lit, given a ._ribbon_cache.)"""
        g = self._geo
        cache = getattr(self, "_ribbon_cache", None)
        found = cache.get((g["key"], step, self._solid)) if cache is not None else None
        if found is not None:
            self._built, self._built_at = found, time.perf_counter()
            return found
        period, top, side, band = g["period"], g["top"], g["side"], g["band"]
        rest, spread = 0.34 * top, 0.26 * top  # where the glint rests, and how far it spreads
        reach = int(2.4 * spread) + 2
        old = self._built
        if old is not None and old["key"] == g["key"]:
            colours, bump = old["colours"], old["bump"]
        else:
            # The gradient once round the edge (worked out every 4 pixels: it changes far too slowly for more
            # to show), set so the glint, resting, has the colour the top's gradient has there.
            flow, first = self.theme.flow, 0.227 - rest / period
            cols = [flow.rgb_at(first + (x + 2) / period) for x in range(0, period, 4)]
            colours = tuple(bytes(int(c[ch]) for c in cols for _ in range(4))[:period] for ch in range(3))
            shape = bytearray(period)
            for x in range(int(rest) - reach, int(rest) + reach + 1):
                v = int(255 * math.exp(-((x + 0.5 - rest) / spread) ** 2))
                if v > shape[x % period]:
                    shape[x % period] = v
            bump = bytes(shape)
        dark = 0 if self.theme.dark else 1
        level = step / self.LEVELS
        ring, glow = self.RING[dark] * level, self.GLOW[dark] * level
        glint, more = self.GLINT[dark], self.GLOW_GLINT[dark] * level
        LA = bump.translate(bytes(int(255 * max(ring, glint * v / 255)) for v in range(256)))
        GA = bump.translate(bytes(int(255 * (glow + more * v / 255)) for v in range(256)))
        chans = (*colours, LA, GA)
        # The light alone, see-through, as one long picture: a row for each row across a run, from outside
        # in, and long enough for any run to be sliced from anywhere round (with room to grow, for resizing).
        room = max(top, side) * 5 // 4 + 64
        n = period + room
        reps = n // period + 2
        R, G, B, A1, A2 = [(ch * reps)[:n] for ch in chans]
        stride = 1 + 4 * n
        raw = bytearray(band * stride)
        for k, weights in enumerate(self._across):
            o = k * stride + 1
            end = o + 4 * n
            raw[o:end:4], raw[o + 1:end:4], raw[o + 2:end:4] = R, G, B
            raw[o + 3:end:4] = _alphas(A1, A2, *weights)
        ribbons = []
        if self._solid:
            call, light, work = self._host.tk.call, self._light_pic, self._work_pic
            fx.put_png(light, n, band, fx.png_raw(n, band, raw, level=0))
            # Each run: its band in the panel's own colours, the light laid over it (Tk does the mixing), read back
            # as plain colours.
            work.blank()
            work.configure(width=n, height=band)
            runs = []
            for i, base in enumerate(self._bases):
                inward = i in (0, 3)  # the top's and the left's run from outside in; the others the other way
                for k in range(band):
                    src = k if inward else band - 1 - k
                    work.put("#%02x%02x%02x" % tuple(base[k]), to=(0, k, n, k + 1))
                    call(work.name, "copy", light.name, "-from", 0, src, n, src + 1, "-to", 0, k,
                         "-compositingrule", "overlay")
                data = call(work.name, "data", "-format", "ppm")
                body = data[data.index(b"\n255\n") + 5:]
                runs.append([body[3 * n * k:3 * n * (k + 1)] for k in range(band)])
            for pic in (light, work):  # (done with: the memory goes back)
                pic.blank()
                pic.configure(width=1, height=1)
        else:  # the light alone
            rows = [bytes(raw[k * stride + 1:(k + 1) * stride]) for k in range(band)]
            runs = [rows if i in (0, 3) else rows[::-1] for i in range(4)]
        bpp = 3 if self._solid else 4
        for i, rows in enumerate(runs):
            if i >= 2:  # the bottom and the left run backwards round the edge
                rows = [_backwards(row, period, n, bpp) for row in rows]
            if i % 2:  # the right and the left stand up: a row of the picture for each step along
                stand = bytearray(bpp * n * band)
                for k, row in enumerate(rows):
                    for ch in range(bpp):
                        stand[bpp * k + ch::bpp * band] = row[ch::bpp]
                ribbons.append(bytes(stand))
            else:
                ribbons.append(rows)
        self._built = {"key": g["key"], "step": step, "period": period, "rest": rest, "reach": reach,
                       "room": room, "colours": colours, "bump": bump, "chans": chans, "sides": ribbons}
        self._built_at = time.perf_counter()
        if cache is not None and step in (0, self.LEVELS):
            cache[(g["key"], step, self._solid)] = self._built
            while len(cache) > 8:  # (a few sizes' worth: half a megabyte each)
                cache.pop(next(iter(cache)))
        return self._built


class Card(EdgeLight, tk.Canvas):
    """A raised panel: a rounded surface standing on the window's backdrop, with a soft shadow under it and
    its edge lit from above, and the light going round its edge (EdgeLight). What goes on the card goes in .inner, a
    frame in the surface colour laid inside its edge.

    The card is drawn from one small picture, cut in nine: the corners as they are, the edges stretched
    (copies Tk makes, so resizing costs next to nothing), the middle a plain rectangle."""

    def __init__(self, master, theme: Theme, inner_height: int | None = None, top: int | None = None,
                 bottom: int | None = None):
        """top, bottom: less room for the shadow there (two cards, one above the other, share theirs)."""
        c, px = theme.c, theme.px
        super().__init__(master, highlightthickness=0, bd=0, bg=c["bg"])
        self.theme = theme
        self.clock = fx.clock_for(self)
        self.radius = px(10)
        blur, drop = px(8), px(2)
        self.margins = (blur, blur - drop if top is None else top, blur,
                        blur + drop if bottom is None else bottom)  # left, top, right, bottom: room for the shadow
        self.inset = px(4)  # the contents stay this far inside the edge, clear of the rounded corners
        self.inner = tk.Frame(self, bg=c["surface"], highlightthickness=0, bd=0)
        ml, mt, mr, mb = self.margins
        if inner_height is not None:
            self.inner.configure(height=inner_height)
            self.configure(height=inner_height + mt + mb + 2 * self.inset)
        self._tile = self._draw_tile(blur, drop)
        R = self.radius + 1
        self._cuts = (ml + R, mt + R, mr + R, mb + R)
        cl, ct, cr, cb = self._cuts
        tw, th = self._tile.width(), self._tile.height()
        self._corners = [self._crop(x0, y0, x1, y1) for x0, y0, x1, y1 in
                         ((0, 0, cl, ct), (cl + 1, 0, tw, ct), (0, ct + 1, cl, th), (cl + 1, ct + 1, tw, th))]
        self._edges = [tk.PhotoImage(master=self, width=1, height=1) for _ in range(4)]  # top, bottom, left, right
        self._middle = self.create_rectangle(0, 0, 0, 0, fill=c["surface"], width=0)
        self._corner_items = [self.create_image(0, 0, anchor="nw", image=img) for img in self._corners]
        self._edge_items = [self.create_image(0, 0, anchor="nw", image=img) for img in self._edges]
        self._init_light(self, under=self.inner)
        self._window = self.create_window(0, 0, window=self.inner, anchor="nw")
        self._size = (0, 0)
        self.bind("<Configure>", self._resized)
        self.bind("<Destroy>", self._destroyed)

    def _draw_tile(self, blur: int, drop: int) -> tk.PhotoImage:
        """The whole card, as small as it can be drawn: shadow, rounded surface, lit edge (a raised panel's)."""
        ml, mt, mr, mb = self.margins
        rows = raised.Raised(self, self.theme, top=mt, bottom=mb).tile_rows()
        self._tile_rows = rows  # (the light along the edges is laid on these colours)
        return fx.photo(self, len(rows[0]) // 4, len(rows), rows)

    def _crop(self, x0: int, y0: int, x1: int, y1: int) -> tk.PhotoImage:
        img = tk.PhotoImage(master=self, width=x1 - x0, height=y1 - y0)
        img.tk.call(img.name, "copy", self._tile.name, "-from", x0, y0, x1, y1, "-to", 0, 0,
                    "-compositingrule", "set")
        return img

    def _stretch(self, img: tk.PhotoImage, src: tuple[int, int, int, int], w: int, h: int) -> None:
        img.blank()
        img.configure(width=max(1, w), height=max(1, h))
        if w > 0 and h > 0:
            img.tk.call(img.name, "copy", self._tile.name, "-from", *src, "-to", 0, 0, w, h,
                        "-compositingrule", "set")

    def _resized(self, event) -> None:
        w, h = event.width, event.height
        if (w, h) == self._size:
            return
        self._size = (w, h)
        cl, ct, cr, cb = self._cuts
        tw, th = self._tile.width(), self._tile.height()
        mw, mh = w - cl - cr, h - ct - cb  # the stretch between the corners
        if mw < 1 or mh < 1:
            return
        for item, (x, y) in zip(self._corner_items, ((0, 0), (w - cr, 0), (0, h - cb), (w - cr, h - cb))):
            self.coords(item, x, y)
        top, bottom, left, right = self._edges
        self._stretch(top, (cl, 0, cl + 1, ct), mw, ct)
        self._stretch(bottom, (cl, ct + 1, cl + 1, th), mw, cb)
        self._stretch(left, (0, ct, cl, ct + 1), cl, mh)
        self._stretch(right, (cl + 1, ct, tw, ct + 1), cr, mh)
        for item, (x, y) in zip(self._edge_items, ((cl, 0), (cl, h - cb), (0, ct), (w - cr, ct))):
            self.coords(item, x, y)
        self.coords(self._middle, cl, ct, w - cr, h - cb)
        ml, mt, mr, mb = self.margins
        i = self.inset
        self.coords(self._window, ml + i, mt + i)
        self.itemconfigure(self._window, width=max(1, w - ml - mr - 2 * i), height=max(1, h - mt - mb - 2 * i))
        self._lay_light(w, h)

    def _lay_light(self, w: int, h: int) -> None:
        ml, mt, mr, mb = self.margins
        self._place_light(ml, mt, w - mr, h - mb)

    def _destroyed(self, event) -> None:
        if event.widget is self:
            self._stop_light()


class PanelLight(EdgeLight):
    """The light round the edge of a panel drawn on a canvas (raised.Raised): the cards' own. place() it each time the
    panel is drawn; destroy() it when the panel goes.

    A page has several, each costing Tk a strip as wide as it is a frame, so they move at a lower rate: the light is soft
    and broad (the glint spreads over a quarter of the top), so at 20 frames a second no pixel of it changes by more than
    a twentieth from one to the next, too little to see it step."""

    FPS = 20

    def __init__(self, host: tk.Canvas, theme: Theme, clock: fx.Clock, panel: raised.Raised,
                 tile_rows: list | None = None, solid: bool = True, tags: tuple = (), ribbons: dict | None = None):
        """tile_rows: the panel's picture, if it's at hand. ribbons: where panels of a size share their light's."""
        self.theme, self.clock = theme, clock
        self.radius, self.margins = panel.radius, panel.margins
        self.inset = theme.px(4)  # (as a card's: what's on a panel stays further in than that)
        self._tile_rows = tile_rows if tile_rows is not None else panel.tile_rows()
        self._ribbon_cache = ribbons
        self.box: tuple[int, int, int, int] | None = None
        self._init_light(host, solid=solid, tags=tags)

    def place(self, x0: int, y0: int, x1: int, y1: int) -> None:
        """The panel's edges are at x0, y0, x1, y1 now."""
        self.box = (x0, y0, x1, y1)
        self._place_light(x0, y0, x1, y1)

    def _light_seen(self) -> bool:
        box, host = self.box, self._host
        if box is None:
            return False
        top = host.canvasy(0)
        return box[3] + self._out >= top and box[1] - self._out <= top + host.winfo_height()

    def destroy(self) -> None:
        self._stop_light()
        for item in self._part_items:
            if item is not None:
                try:
                    self._host.delete(item)
                except tk.TclError:
                    pass
        for view in self._part_views:
            try:
                view.destroy()
            except tk.TclError:
                pass
        self._part_items, self._part_views, self._geo, self._built = [None] * 4, [], None, None


def _alphas(line: bytes, glow: bytes, wl: float, wg: float) -> bytes:
    """A row's see-through-ness along a ribbon: so much of the edge line's light and so much of the glow's.
    (Rounded down, so the two never add up past 255.)"""

    def scaled(values: bytes, f: float) -> bytes:
        return values.translate(bytes(min(255, int(v * f)) for v in range(256)))

    if wg < 0.004:
        return scaled(line, wl)
    if wl < 0.004:
        return scaled(glow, wg)
    return bytes(map(int.__add__, scaled(line, wl), scaled(glow, wg)))


def _backwards(row: bytes, period: int, n: int, bpp: int = 3) -> bytes:
    """A ribbon row (pixels round the edge from where the way round starts, repeating every `period`, `bpp` bytes each)
    for a run that goes the other way: pixel k is the one k back from the start."""
    first, rest = row[:bpp], row[bpp:bpp * period]
    turned = bytearray(len(rest))
    for ch in range(bpp):
        turned[ch::bpp] = rest[ch::bpp][::-1]
    once = first + bytes(turned)
    return (once * (n // period + 2))[:bpp * n]


class TabGlide:
    """A notebook's tabs, in the modern look: the line under the chosen tab glides to the tab picked next,
    instead of jumping there. The notebook has the Glide.TNotebook style, whose tabs draw no line of their
    own; this draws one in the gradient, on a thin canvas laid along the foot of the tabs."""

    def __init__(self, notebook: tk.Misc, theme: Theme, clock: fx.Clock):
        self.nb, self.theme, self.clock = notebook, theme, clock
        inset, self.h, self.up = getattr(theme, "tab_line", (theme.px(4), max(2, theme.px(2)), theme.px(1)))
        self.inset = inset
        self.line = tk.Canvas(notebook, height=self.h, highlightthickness=0, bd=0, bg=theme.c["bg"])
        self._item = self.line.create_image(0, 0, anchor="nw")
        self._pic: tk.PhotoImage | None = None
        self.now: tuple[float, float] | None = None  # (x, width) as drawn
        self._y = 0
        self._after: str | None = None
        notebook.bind("<<NotebookTabChanged>>", lambda e: self._soon(), add="+")
        notebook.bind("<Configure>", lambda e: self._soon(jump=True), add="+")
        notebook.bind("<Destroy>", self._destroyed, add="+")
        self._jump = True

    def _destroyed(self, event) -> None:
        if event.widget is self.nb:
            self.clock.stop((self, "glide"))
            if self._after is not None:
                try:
                    self.nb.after_cancel(self._after)
                except tk.TclError:
                    pass
                self._after = None

    def _soon(self, jump: bool = False) -> None:
        """Once the tabs are laid out again (the chosen one is bold, so wider, and its neighbours move)."""
        self._jump = self._jump or jump
        if self._after is None:
            self._after = self.nb.after_idle(self._update)

    def spans(self) -> tuple[dict[int, tuple[int, int]], int]:
        """Where each tab is, left to right ({index: (x0, x1)}), and how tall the tabs are."""
        nb, call = self.nb, self.nb.tk.call
        y = self.theme.px(8)
        count = len(nb.tabs())
        spans: dict[int, tuple[int, int]] = {}

        def at(x):
            hit = call(nb._w, "identify", "tab", x, y)
            return None if hit == "" else int(hit)

        def note(x, i):
            if i is not None:
                x0 = spans.get(i, (x, x))[0]
                spans[i] = (min(x0, x), max(spans.get(i, (x, x))[1], x + 1))

        # Across in steps of 4, looking pixel by pixel only where one tab gives way to another; and no
        # farther than the last tab. (About 3 ms, where every pixel all the way across took 11.)
        step, prev, x = 4, None, 0
        width = nb.winfo_width()
        while x < width:
            i = at(x)
            if i != prev:
                for xx in range(max(0, x - step + 1), x):
                    note(xx, at(xx))
            note(x, i)
            if i is None and len(spans) == count:
                break
            prev, x = i, x + step
        height = 0
        if spans:  # down from the row the tabs were found in, to their foot
            x0, x1 = next(iter(spans.values()))
            height = y
            while height < self.theme.px(80) and call(nb._w, "identify", "tab", (x0 + x1) // 2, height) != "":
                height += 1
        return spans, height

    def _update(self) -> None:
        self._after = None
        jump, self._jump = self._jump, False
        try:
            if not self.theme.modern or not self.nb.winfo_ismapped():
                self.line.place_forget()
                self.now = None
                return
            spans, height = self.spans()
            current = self.nb.index("current")
        except tk.TclError:
            return
        if current not in spans or height <= 0:
            self.line.place_forget()
            return
        x0, x1 = spans[current]
        target = (float(x0 + self.inset), float(x1 - x0 - 2 * self.inset))
        self._y = height - self.h - self.up
        if self.now is None or jump or not self.clock.enabled:
            self.clock.stop((self, "glide"))
            self._draw(*target)
            return
        start = self.now

        def step(t):
            self._draw(start[0] + (target[0] - start[0]) * t, start[1] + (target[1] - start[1]) * t)

        self.clock.tween((self, "glide"), fx.SLOW, step, ease=fx.glide)

    def _draw(self, x: float, w: float) -> None:
        self.now = (x, w)
        width = max(2, int(round(w)))
        if self._pic is None or self._pic.width() != width:
            self._pic = fx.gradient_strip(self.line, width, self.h, self.theme.gradient)
            self.line.itemconfigure(self._item, image=self._pic)
        self.line.place(x=int(round(x)), y=self._y, width=width, height=self.h)


# --------------------------------------------------------------------------- startup animation


class Splash:
    """The startup animation, about a second and a half: over a softly lit card, the logo rises into place
    and its arrow drops in, light falls past it like a stream, the name fades up, and a gradient line runs
    along the bottom. Then the card fades out as the main window fades in. A click or a key skips to the
    end."""

    DURATION = 1.55  # seconds until the hand-over
    FADE = 0.32  # the cross-fade with the main window

    def __init__(self, root: tk.Tk, theme: Theme, area: tuple[int, int, int, int],
                 on_reveal: Callable[[], None], on_done: Callable[[], None] | None = None):
        self.root, self.theme = root, theme
        self.on_reveal, self.on_done = on_reveal, on_done
        self.clock = fx.Clock(root)  # its own, so it plays even when the window's animations are off
        self.revealed = self.finished = False
        self._t0: float | None = None
        self._skip = 0.0
        c, px = theme.c, theme.px
        W, H = px(460), px(280)
        self.size = (W, H)
        win = self.win = tk.Toplevel(root)
        win.withdraw()
        win.overrideredirect(True)
        try:
            win.attributes("-topmost", True)
            win.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        ax, ay, aw, ah = area
        x = max(0, min(ax + (aw - W) // 2, root.winfo_screenwidth() - W))
        y = max(0, min(ay + (ah - H) // 2, root.winfo_screenheight() - H))
        win.geometry(f"{W}x{H}+{x}+{y}")
        cv = self.canvas = tk.Canvas(win, width=W, height=H, highlightthickness=0, bd=0, bg=c["bg"], cursor="hand2")
        cv.pack()

        # the lit card
        self._back = self._backdrop(W + px(60), H)
        self.back = cv.create_image(0, 0, anchor="nw", image=self._back)
        cx, cy = W / 2, H * 0.40
        self.center = (cx, cy)
        # a glow behind the logo, at a few strengths for a slow pulse
        gs = px(240) // 3
        self._glows = [fx.photo(cv, gs, gs, fx.glow_rows(gs, gs, c["grad_b"], a, power=1.8)).zoom(3)
                       for a in (0.14, 0.22, 0.30, 0.38)]
        self.glow = cv.create_image(cx, cy, image=self._glows[0], state="hidden")
        # falling light
        rnd = random.Random(7)
        self._dots = []
        dot = max(4, px(6))
        for color in (c["grad_a"], c["grad_b"], c["grad_c"]):
            self._dots.append([fx.photo(cv, dot, dot, fx.glow_rows(dot, dot, fx.lighten(color, 0.3), a, power=1.2))
                               for a in (0.25, 0.5, 0.75, 1.0)])
        self.particles = []
        for i in range(16):
            item = cv.create_image(0, 0, state="hidden")
            self.particles.append((item, rnd.uniform(0, 1), rnd.uniform(0.55, 1.1), rnd.uniform(-1, 1),
                                   rnd.randrange(3), rnd.uniform(0, math.tau)))
        # the logo: its tile with the water in it, and the arrow that drops in over them
        ts = px(84)
        self._body, self._arrow = (logo_image(cv, ts, part, stops=theme.logo_stops) for part in ("body", "arrow"))
        self.body = cv.create_image(cx, cy, image=self._body, state="hidden")
        self.arrow = cv.create_image(cx, cy, image=self._arrow, state="hidden")
        # the name
        self.title_y = H * 0.40 + ts / 2 + px(36)
        self.title = cv.create_text(cx, self.title_y, text=APP_NAME, font=theme.fonts["display"], fill=c["bg"])
        self.sub_y = self.title_y + px(30)
        self.sub = cv.create_text(cx, self.sub_y, text=f"Download manager  ·  {VERSION}",
                                  font=theme.fonts["display_small"], fill=c["bg"])
        # the line along the bottom
        margin = px(48)
        self.line_box = (margin, H - px(26), W - margin)
        lw = W - 2 * margin
        self._line = fx.gradient_strip(cv, lw, max(2, px(2)), theme.gradient)
        # (shown as far as it has run: a picture that grows, copied from the whole line)
        self._line_shown = tk.PhotoImage(master=cv, width=1, height=max(2, px(2)))
        cv.create_image(margin, H - px(26), anchor="nw", image=self._line_shown)

        for widget in (win, cv):
            widget.bind("<Button-1>", lambda e: self.skip())
            widget.bind("<Key>", lambda e: self.skip())
        win.deiconify()
        win.lift()
        winapi.set_round_corners(win)
        self._safety = root.after(int((self.DURATION + self.FADE) * 1000) + 4000, self.finish)
        self.clock.loop(self, self._frame, fps=120, show=True)

    def _backdrop(self, w: int, h: int) -> tk.PhotoImage:
        """The card: the window colour, lit violet from the top left and cyan from the bottom right."""
        c = self.theme.c
        step = 4
        lw, lh = w // step, h // step
        base = fx.rgb(c["bg"])
        lights = [(fx.rgb(c["grad_a"]), 0.18, 0.10, 0.75, 0.30 if self.theme.dark else 0.20),
                  (fx.rgb(c["grad_c"]), 0.86, 1.00, 0.70, 0.22 if self.theme.dark else 0.16)]
        rows = []
        for y in range(lh):
            row = bytearray()
            v = (y + 0.5) / lh
            for x in range(lw):
                u = (x + 0.5) / lw
                col = list(base)
                for light, lx, ly, radius, strength in lights:
                    d = math.hypot((u - lx) * (w / h), v - ly) / radius
                    a = strength * max(0.0, 1 - d) ** 2
                    for k in range(3):
                        col[k] += (light[k] - col[k]) * a
                row.extend((int(col[0]), int(col[1]), int(col[2]), 255))
            rows.append(row)
        return fx.photo(self.canvas, lw, lh, rows).zoom(step, step)

    def skip(self) -> None:
        if self._t0 is None or self.finished:
            return
        now = time.perf_counter()
        elapsed = now - self._t0 + self._skip
        if elapsed < self.DURATION:
            self._skip += self.DURATION - elapsed

    def _frame(self, now: float) -> None:
        if self._t0 is None:
            self._t0 = now
        t = now - self._t0 + self._skip
        cv, px, c = self.canvas, self.theme.px, self.theme.c
        W, H = self.size
        cx, cy = self.center
        clamp = lambda v: min(1.0, max(0.0, v))  # noqa: E731

        # the window: in, then out as the main window comes in
        if t < self.DURATION:
            alpha = fx.ease_out(clamp(t / 0.25))
        else:
            if not self.revealed:
                self.revealed = True
                self.on_reveal()
            alpha = 1 - fx.ease_out(clamp((t - self.DURATION) / self.FADE))
        self.win.attributes("-alpha", alpha)
        if t >= self.DURATION + self.FADE:
            self.finish()
            return

        cv.coords(self.back, -px(60) * clamp(t / (self.DURATION + self.FADE)), 0)  # a slow drift
        # the glow breathes
        level = 0.5 + 0.5 * math.sin(t * 3.4 - 1.6)
        level *= clamp(t / 0.5)
        index = int(level * (len(self._glows) - 0.01))
        cv.itemconfigure(self.glow, image=self._glows[index], state="normal" if level > 0.05 else "hidden")
        # falling light, fading in at the top and out at the bottom
        top, span = px(-10), H * 0.78
        for item, offset, speed, sway, color, phase in self.particles:
            p = (offset + t * speed * 0.55) % 1.0
            y = top + p * span
            x = cx + sway * px(120) + math.sin(t * 1.7 + phase) * px(8)
            fade = min(p / 0.2, (1 - p) / 0.3, 1.0) * clamp(t / 0.3)
            if fade <= 0.05:
                cv.itemconfigure(item, state="hidden")
                continue
            cv.coords(item, x, y)
            cv.itemconfigure(item, image=self._dots[color][min(3, int(fade * 3.999))], state="normal")
        # the tile rises into place
        rise = clamp((t - 0.08) / 0.5)
        if rise > 0:
            ty = cy + (1 - fx.ease_out_back(rise)) * px(22)
            cv.coords(self.body, cx, ty)
            cv.itemconfigure(self.body, state="normal")
        # and the arrow drops in
        drop = clamp((t - 0.34) / 0.55)
        if drop > 0:
            cv.coords(self.arrow, cx, cy - (1 - fx.ease_out_bounce(drop)) * px(11))
            cv.itemconfigure(self.arrow, state="normal")
        # the name fades up
        p = fx.ease_out(clamp((t - 0.45) / 0.45))
        cv.itemconfigure(self.title, fill=fx.mix(c["bg"], c["text"], p))
        cv.coords(self.title, cx, self.title_y + (1 - p) * px(10))
        q = fx.ease_out(clamp((t - 0.62) / 0.45))
        cv.itemconfigure(self.sub, fill=fx.mix(c["bg"], c["muted"], q))
        cv.coords(self.sub, cx, self.sub_y + (1 - q) * px(8))
        # the line runs along the bottom
        x0, _, x1 = self.line_box
        width = max(1, round((x1 - x0) * fx.ease_in_out(clamp(t / self.DURATION))))
        if width != self._line_shown.width():
            self._line_shown.configure(width=width)
            self._line_shown.tk.call(self._line_shown.name, "copy", self._line.name, "-from", 0, 0, width,
                                     self._line.height(), "-to", 0, 0)

    def finish(self) -> None:
        if self.finished:
            return
        self.finished = True
        self.clock.stop(self)
        try:
            self.root.after_cancel(self._safety)
        except tk.TclError:
            pass
        try:
            self.win.destroy()
        except tk.TclError:
            pass
        if not self.revealed:
            self.revealed = True
            self.on_reveal()
        if self.on_done is not None:
            self.on_done()
