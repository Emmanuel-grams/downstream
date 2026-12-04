"""The downloads as a page of sections, as games' download pages have them: a banner with what's downloading now and a graph of
the speed, then the downloads in groups (Downloading, Up next, Scheduled, Paused, Failed, Completed), each a row with a tile, its
name and size, what it's doing, and the button for what's most likely next.

It's a view of the list the window keeps anyway (App.tree): what's selected here is selected there, so the menus, the keys and
everything else work on it as on the list. Only the rows that can be seen are drawn.
"""

from __future__ import annotations

import base64
import collections
import datetime
import math
import time
import tkinter as tk
from tkinter import font as tkfont
from tkinter import ttk
from typing import TYPE_CHECKING, Callable

from .. import dates, i18n
from ..engine import Status
from ..engine.task import ACTIVE_STATUSES
from ..i18n import N_, ntr, tr
from ..util import human_duration, human_size, human_speed, split_ext
from . import accents, fx, raised, touches
from .modern import PanelLight
from .theme import CATEGORY_GLYPHS

if TYPE_CHECKING:
    from ..engine.task import DownloadTask
    from .main_window import App

# The groups, in the order they're shown.
GROUPS = (("active", N_("Downloading")), ("next", N_("Up next")), ("scheduled", N_("Scheduled")), ("paused", N_("Paused")),
          ("failed", N_("Failed")), ("done", N_("Completed")))
ALWAYS = ("next",)  # (shown even when there's nothing in it, as the place where downloads wait)
# The tiles' colours, by category (others take one by their name).
TILES = {"Video": "#7c3aed", "Music": "#db2777", "Compressed": "#d97706", "Programs": "#2563eb", "Documents": "#0d9488",
         "Images": "#16a34a", "Other": "#64748b"}
SPARE_TILES = ("#9333ea", "#0891b2", "#ca8a04", "#e11d48", "#4f46e5", "#059669")
HISTORY = 600  # seconds of speed the banner can show
PICTURES_AT_HAND = 240  # downloads' pictures kept made for Tk


def group_of(t: "DownloadTask") -> str:
    if t.is_running or t.status in ACTIVE_STATUSES:
        return "active"
    if t.status == Status.COMPLETED:
        return "done"
    if t.start_at:
        return "scheduled"
    if t.status == Status.QUEUED:
        return "next"
    return "failed" if t.status == Status.FAILED else "paused"


def sections(tasks: list["DownloadTask"]) -> list[tuple[str, list["DownloadTask"]]]:
    """The groups that are shown, each with its downloads in the list's order (the scheduled ones by their time)."""
    out: dict[str, list] = {key: [] for key, _ in GROUPS}
    for t in tasks:
        out[group_of(t)].append(t)
    out["scheduled"].sort(key=lambda t: t.start_at)
    return [(key, out[key]) for key, _ in GROUPS if out[key] or key in ALWAYS]


def tile_colour(category: str) -> str:
    return TILES.get(category) or SPARE_TILES[sum(category.encode()) % len(SPARE_TILES)]


class Row:
    """What's drawn of one entry, where."""

    __slots__ = ("kind", "y", "h", "key", "task", "text")

    def __init__(self, kind: str, y: int, h: int, key: str = "", task=None, text: str = ""):
        self.kind, self.y, self.h, self.key, self.task, self.text = kind, y, h, key, task, text


class PageLight:
    """The light behind the downloads page, in the modern look (unless Settings has it off): the banner's light, as if out
    of focus far behind the panels, drifting across the whole page; slower than the banner's own would, as it's farther off.
    The panels' shadows fall on it (raised.Raised, clear), and the banner's panel is a window onto it.

    It's one long picture (fx.soft_light, as the banner's), worked out for the page's size, from the banner's top to the
    list's foot, and made again once a resize stops. Each frame it has moved a whole pixel, a stretch of it is copied into
    a picture behind the banner and one behind the list (copies Tk makes, in C). The list's panels are laid into that
    picture too (lay()), shadows and all, rather than drawn on the canvas: see-through pictures cost Tk dearly to draw, and
    the canvas is drawn again each time the light moves. With animations off it rests.

    It's soft and far off, so it moves in few, small steps: each changes no pixel by more than a shade or two."""

    PERIOD = 1400  # the light repeats every this many pixels across
    # How fast it drifts, in pixels a second: with nothing downloading (barely: it's there, not busy), and at the banner's
    # FAST (on the banner's scale between).
    RATE = (2.5, 60.0)
    FPS = 8  # at most
    STRENGTH = (0.46, 0.26)  # dark theme, light theme
    STEP = (6, 8)  # worked out this much smaller, and enlarged: nothing to lose, it's out of focus

    def __init__(self, shelf: "Shelf"):
        self.shelf, self.theme, self.clock = shelf, shelf.theme, shelf.app.clock
        self.strip: tk.PhotoImage | None = None
        self.made_for = (0, 0)  # the page's size it was made for
        self.period = 1
        self.offset = 0.0
        self.rate = self.target = self.RATE[0]
        self._shown: int | None = None
        self._last: float | None = None
        self._sampled = 0.0
        self._remaking = None  # (an after() id, while the page is being resized)
        self.pictures: dict[str, tuple[tk.PhotoImage, int]] = {}  # behind each canvas: its picture, how far down the page
        self.layers: dict[str, tk.PhotoImage] = {}  # what's laid over the light there (the list's panels)

    def page_size(self) -> tuple[int, int]:
        banner, canvas = self.shelf.banner, self.shelf.canvas
        return max(banner.winfo_width(), canvas.winfo_width()), banner.winfo_height() + canvas.winfo_height()

    def put(self, canvas: tk.Canvas, down: int, top: float = 0) -> None:
        """Its picture behind what's drawn on `canvas` (drawn first), which is `down` pixels down the page; `top`: where the
        canvas is scrolled to."""
        w, h = canvas.winfo_width(), canvas.winfo_height()
        if w < 2 or h < 2:
            return
        if self.strip is None:
            self._make(*self.page_size())
        elif self.page_size() != self.made_for and self._remaking is None:
            self._remaking = self.shelf.after(150, self._remake)
        pic, was = self.pictures.get(str(canvas), (None, 0))
        fresh = pic is None or (pic.width(), pic.height()) != (w, h) or was != down
        if pic is None:
            pic = tk.PhotoImage(master=canvas, width=w, height=h)
        elif fresh:
            pic.configure(width=w, height=h)
        self.pictures[str(canvas)] = (pic, down)
        item = canvas.create_image(0, top, image=pic, anchor="nw")
        canvas.tag_lower(item)
        if fresh and self._shown is not None:
            self._copy(str(canvas), (self.period - self._shown) % self.period)
        self.show()
        if not self.clock.running((self, "drift")):
            self._last = None
            self.clock.loop((self, "drift"), self._frame, fps=self.FPS, widget=canvas)

    def _make(self, w: int, h: int) -> None:
        theme, c, px = self.theme, self.theme.c, self.theme.px
        sx, sy = self.STEP
        self.period = -(-px(self.PERIOD) // sx) * sx
        words = (c["text"], c["muted"], c.get("link", c["accent"]))  # (what's said on it: the empty page's words)
        self.strip = fx.soft_light(self.shelf, self.period + -(-max(1, w) // sx) * sx, max(1, h), self.period, c["bg"],
                                   theme.flow, self.STRENGTH[0 if theme.dark else 1], step=self.STEP,
                                   keep=lambda colour: all(accents.contrast(w, colour) >= 4.5 for w in words))
        self.made_for = (w, h)
        self.offset %= self.period
        self._shown = None

    def _remake(self) -> None:
        self._remaking = None
        size = self.page_size()
        if size != self.made_for and size[0] >= 2 and size[1] >= 2:
            self._make(*size)
            self.show()

    def show(self) -> None:
        """Where it has drifted to, behind both canvases (only when it has moved a whole pixel)."""
        strip = self.strip
        if strip is None:
            return
        at = int(self.offset) % self.period
        if at == self._shown:
            return
        self._shown = at
        x = (self.period - at) % self.period  # (it drifts to the right, as the banner's does)
        for name in self.pictures:
            self._copy(name, x)
        self.shelf.banner._show()

    def _copy(self, name: str, x: int) -> None:
        pic, down = self.pictures[name]
        strip = self.strip
        w, h = min(pic.width(), strip.width() - x), min(pic.height(), strip.height() - down)  # (while resizing: what there is)
        if w > 0 and h > 0:
            pic.tk.call(pic.name, "copy", strip.name, "-from", x, down, x + w, down + h, "-to", 0, 0, "-compositingrule", "set")
        layer = self.layers.get(name)
        if layer is not None:
            pic.tk.call(pic.name, "copy", layer.name, "-to", 0, 0, "-compositingrule", "overlay")

    def lay(self, canvas: tk.Canvas, panel: raised.Raised, boxes: list[tuple[int, int, int, int]]) -> None:
        """The panels at these boxes (on the canvas as it shows now), laid over the light behind it."""
        name = str(canvas)
        if name not in self.pictures:
            return
        pic = self.pictures[name][0]
        layer = self.layers.get(name)
        if layer is None:
            layer = self.layers[name] = tk.PhotoImage(master=canvas, width=pic.width(), height=pic.height())
        else:
            layer.blank()
            layer.configure(width=pic.width(), height=pic.height())
        for box in boxes:
            panel.paint(layer, *box)
        if self._shown is not None:
            self._copy(name, (self.period - self._shown) % self.period)

    def _frame(self, now: float) -> None:
        last, self._last = self._last, now
        if last is None or not self.shelf.winfo_viewable():
            return
        if now - self._sampled >= 0.25:
            self._sampled = now
            idle, busy = Banner.RATE
            k = (Banner.rate(self.shelf.app.manager.total_speed()) - idle) / (busy - idle)
            self.target = self.RATE[0] + (self.RATE[1] - self.RATE[0]) * k
        dt = min(0.1, now - last)
        self.rate += (self.target - self.rate) * min(1.0, dt / Banner.SETTLE)
        self.offset = (self.offset + dt * self.theme.scale * self.rate) % self.period
        self.show()

    def recolour(self) -> None:
        self.strip = None
        self.pictures.clear()
        self.layers.clear()

    def stop(self) -> None:
        self.clock.stop((self, "drift"))
        if self._remaking is not None:
            try:
                self.shelf.after_cancel(self._remaking)
            except tk.TclError:
                pass
            self._remaking = None


class Banner(tk.Canvas):
    """What's downloading now, and the speed of the last minutes as bars, on a panel. In the modern look light in the
    theme's colours drifts across its left side, out of focus behind the words: slowly while nothing downloads, faster
    the faster the downloads go.

    The light is a long strip worked out once (fx.soft_light). Each frame a stretch of it is copied into a picture the
    panel's size, and over that the panel's corners and edge and its surface fading in towards the right (raised.over_rows):
    two copies Tk makes in C, into one solid picture. With animations off, it rests where it is.

    Round the panel's edge goes the light the sections' panels have (see Shelf), see-through here, over the light in it.

    With the light behind the page on (PageLight), the panel is a window onto that: the same light shows in it, where it
    is behind, and moves with it."""

    TOP, BOTTOM, SIDE = 14, 10, 16  # the panel's margins, px at 100 %
    HEIGHT = {True: 154, False: 134}  # the banner's, in the modern look and Modernized, and in the legacy look
    LIGHT = 760  # how far the light reaches into the panel at most (it has faded into the panel's surface by there)
    PERIOD = 1040  # the light repeats every this many pixels
    # How fast the light drifts, in pixels a second: with nothing downloading, and at FAST bytes a second or more (and on
    # a log scale between: each tenfold speed-up is as plain as the last).
    RATE = (18.0, 260.0)
    FAST = 100e6
    SETTLE = 0.7  # seconds it takes, roughly, to take up a new speed

    def __init__(self, master, shelf: "Shelf"):
        self.shelf, self.app, self.theme = shelf, shelf.app, shelf.theme
        self.clock = self.app.clock
        px = self.theme.px
        super().__init__(master, height=px(self.HEIGHT[self.theme.modern_layout]), highlightthickness=0, bd=0, bg=self.theme.c["bg"])
        self._spots: list[tuple[int, int, int, int, Callable, str]] = []  # (x0, y0, x1, y1, what it does, its name)
        self._hover: Callable | None = None
        self._drawn = None
        self._look = None  # what the panel and its light were made for
        self._raised: raised.Raised | None = None
        self._strip: tk.PhotoImage | None = None  # the light, a period and a view long
        self._strip_h = 0  # the panel's height it was made for (the picture itself can be a pixel taller)
        self._mask: tk.PhotoImage | None = None  # what's laid over it
        self._view: tk.PhotoImage | None = None  # what's shown
        self._view_size = (0, 0)
        self._shaping = None  # (an after() id, while it's being resized)
        self._period = 1
        self._offset = 0.0
        self._shown: tuple | None = None
        self._spot: tuple[int, int] = (0, 0)  # where the panel is
        self._rate = self._target = self.RATE[0]
        self._last: float | None = None
        self._sampled = 0.0
        self._edge: PanelLight | None = None  # the light round its edge
        self._lit = False
        self.bind("<Configure>", lambda e: self.draw(force=True))
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self._set_hover(None))
        self.bind("<Button-1>", self._click)
        self.bind("<Destroy>", self._destroyed)

    # ---- what's in it

    def _figures(self) -> tuple:
        app = self.app
        history = app.speed_history
        running = [t for t in app.manager.tasks if group_of(t) == "active"]
        today = app.manager.usage.between(*(datetime.date.today(),) * 2)[0]
        return running, (history[-1] if history else 0.0), app.speed_peak, today

    def draw(self, force: bool = False) -> None:
        running, now, peak, today = self._figures()
        first = running[0] if running else None
        state = (self.winfo_width(), self.winfo_height(), tuple(self.app.speed_history)[-120:], peak, today, self._hover, len(running),
                 first and (first.id, first.downloaded, first.size, first.status, first.speed, first.stopping, first.active_connections),
                 self.shelf.pictures_version())
        if state == self._drawn and not force:
            return
        self._drawn = state
        self.delete("all")
        self._spots = []
        c, px = self.theme.c, self.theme.px
        w, h = self.winfo_width(), self.winfo_height()
        if w < 50:
            return
        self.configure(bg=c["bg"])
        if self.shelf.page_light is not None:
            self.shelf.page_light.put(self, 0)
        x0, y0, x1, y1 = px(self.SIDE), px(self.TOP), w - px(self.SIDE), h - px(self.BOTTOM)
        self._panel(x0, y0, x1, y1)
        self._graph(x0, y0, x1, y1)
        # The figures, as many as leave room for what's said on the left (the speed last to go).
        words = x0 + px(20) + (px(180) if first else 0)
        shown = 3
        while shown and x1 - px(94) - shown * px(118) < words + px(240):
            shown -= 1
        self._stats(x1, y0, shown)
        self._now(first, len(running), x0, y0, y1, min(self._graph_left(), x1 - px(94) - shown * px(118)))

    def _graph_left(self) -> int:
        return max(self.theme.px(560), int(self.winfo_width() * 0.46))

    def _graph(self, x0: int, y0: int, x1: int, y1: int) -> None:
        """The last minutes' speed, a bar a second, on the right: the newest at its right edge."""
        c, px = self.theme.c, self.theme.px
        history = list(self.app.speed_history)
        bar, gap = px(3), px(1)
        left, right = self._graph_left(), x1 - px(20)
        n = max(0, (right - left) // (bar + gap))
        history = history[-n:] if n else []
        top = max(history, default=0.0) or 1.0
        base = y1 - px(12)
        room = base - (y0 + px(58))
        colour = fx.mix(c["grad_c" if self.theme.modern else "accent"], c["surface"], 0.5)
        x = right - len(history) * (bar + gap)
        for v in history:
            if v > 0:
                self.create_rectangle(x, base - max(px(1), room * v / top), x + bar, base, fill=colour, width=0)
            x += bar + gap
        if n:
            self.create_line(left, base, right, base, fill=fx.mix(colour, c["surface"], 0.5))

    def _stats(self, x1: int, y0: int, shown: int = 3) -> None:
        c, px, f = self.theme.c, self.theme.px, self.theme.fonts
        running, now, peak, today = self._figures()
        x = x1 - px(94)
        self._button(x + px(48), y0 + px(10), px(32), px(32), "settings", "settings", lambda: self.app.settings_dialog())
        figures = ((N_("Network"), human_speed(now) or "0 B/s", c["grad_c"] if self.theme.modern else c["success"]),
                   (N_("Peak"), human_speed(peak) or "0 B/s", c["accent"]), (N_("Today"), human_size(today), c["muted"]))[:shown]
        x -= len(figures) * px(118)
        for label, value, colour in figures:
            self.create_rectangle(x, y0 + px(16), x + px(3), y0 + px(30), fill=colour, width=0)
            self.create_text(x + px(10), y0 + px(16), text=i18n.auto(label).upper(), font=f["small_bold"], fill=c["muted"], anchor="nw")
            self.create_text(x + px(10), y0 + px(32), text=value, font=f["bold"], fill=c["text"], anchor="nw")
            x += px(118)

    def _now(self, t, count: int, x0: int, y0: int, y1: int, limit: int) -> None:
        """What's downloading, or that nothing is, on the left: what's said of it ending before `limit`."""
        c, px, f = self.theme.c, self.theme.px, self.theme.fonts
        x, y = x0 + px(20), y0 + max(px(12), (y1 - y0 - px(88)) // 2 + px(2))  # (what's said of a download, in the middle)
        if t is None:
            self.create_text(x, y + px(4), text=tr("Nothing is downloading"), font=f["heading"], fill=c["text"], anchor="nw")
            waiting = [q for q in self.app.manager.tasks if q.status == Status.QUEUED and not q.start_at]
            stopped = waiting and not any(self.app.manager.queue_is_running(self.app.manager.queue_of(q)) for q in waiting)
            text = tr("{n} waiting in the queue", n=len(waiting)) if waiting else tr("Add a link to start.")
            self.create_text(x, y + px(36), text=text, font=f["base"], fill=c["muted"], anchor="nw")
            if stopped:
                self._link(x, y + px(62), tr("Start the queue"), self.app.toggle_queue, "queue")
            return
        tw, th = px(160), px(75)
        self.shelf.draw_tile(self, t, x, y + px(4), tw, th, f["icon_big"])
        left = x + tw + px(20)
        room = max(px(120), limit - left - px(24))
        self.create_text(left, y - px(2), text=self.shelf.fitted(t.filename, room, f["heading"]), font=f["heading"], fill=c["text"],
                         anchor="nw")
        p = t.progress or 0.0
        line = tr("Pausing…") if t.stopping else (f"{p:.0%}" if t.size else human_size(t.downloaded))
        if t.size:
            line += " · " + tr("{done} of {size}", done=human_size(t.downloaded), size=human_size(t.size))
        if t.eta is not None and not t.stopping:
            line += " · " + tr("{time} left", time=human_duration(t.eta))
        if count > 1:
            line += " · " + tr("and {n} more", n=count - 1)
        self.create_text(left, y + px(30), text=self.shelf.fitted(i18n.auto(line), room, f["small"]), font=f["small"], fill=c["muted"],
                         anchor="nw")
        self.shelf.bar(self, left, y + px(56), room - px(48), px(6), p)
        self.create_text(left, y + px(70), text=self.shelf.connections(t), font=f["small"], fill=c["muted"], anchor="nw")
        self._button(left + room - px(32), y + px(43), px(32), px(32), "pause", "pause", lambda t=t: self.app.pause([t]))

    def _button(self, x, y, w, h, glyph, name, run) -> None:
        c, f = self.theme.c, self.theme.fonts
        lit = self._hover == run
        self.shelf.box(self, x, y, w, h, c["hover"] if lit else c["surface2"], c["border"])
        self.create_text(x + w / 2, y + h / 2, text=self.theme.glyph(glyph), font=f["icon_small"], fill=c["text"])
        self._spots.append((x, y, x + w, y + h, run, name))

    def _link(self, x, y, text, run, name) -> None:
        f, c = self.theme.fonts, self.theme.c
        item = self.create_text(x, y, text=text, font=f["bold"], fill=c.get("link", c["accent"]), anchor="nw")
        x0, y0, x1, y1 = self.bbox(item)
        self._spots.append((x0, y0, x1, y1, run, name))

    # ---- the panel, and the light in it

    def _panel(self, x0: int, y0: int, x1: int, y1: int) -> None:
        theme, c = self.theme, self.theme.c
        page = self.shelf.page_light
        look = (theme.look, theme.dark, theme.scale, c["bg"], c["surface"], c["border"], c["text"], tuple(theme.flow.stops),
                page is not None)
        if look != self._look:
            self._look = look
            self._raised = raised.Raised(self, theme, clear=page is not None)
            self._strip = self._mask = self._view = None
            self._view_size = (0, 0)
            self._drop_edge()
        self._raised.draw(self, x0, y0, x1, y1)
        if not theme.modern:
            self.clock.stop((self, "light"))
            return
        w, h = max(1, min(theme.px(self.LIGHT), int((x1 - x0) * 0.58))), y1 - y0
        if self._spot != (x0, y0):
            self._spot = (x0, y0)
            self._shown = None
        if page is None and (self._strip is None or self._strip_h != h):  # (not the picture's own height: made in steps
            self._light(h)                                                # of 2, it can be a pixel taller, and would be
                                                                          # made again at every redraw)
        if self._view is None:
            self._shape(w, h)
        elif (w, h) != self._view_size:  # (being resized: made again once that stops, and meanwhile cut short if need be)
            if self._shaping is not None:
                self.after_cancel(self._shaping)
            self._shaping = self.after(120, lambda: self._shape(w, h))
            if w < self._view.width():
                self._view.configure(width=w)
        self.create_image(x0, y0, image=self._view, anchor="nw")
        if self._edge is None:
            self._edge = PanelLight(self, theme, self.clock, self._raised, solid=False)
            self._edge.light(self._lit)
        self._edge.place(x0, y0, x1, y1)  # (over the light in it, under what's said on it)
        if page is not None:
            self.clock.stop((self, "light"))  # (the page's light moves it)
        elif not self.clock.running((self, "light")):
            self._last = None
            self.clock.loop((self, "light"), self._frame, fps=60, widget=self)  # (with animations off it rests)

    def light(self, on: bool) -> None:
        """Downloads are running (or not): its edge lights up (or goes back to the glint alone)."""
        self._lit = on
        if self._edge is not None:
            self._edge.light(on)

    def _drop_edge(self) -> None:
        if self._edge is not None:
            self._edge.destroy()
            self._edge = None

    def _light(self, h: int) -> None:
        theme, px = self.theme, self.theme.px
        self._period = -(-px(self.PERIOD) // 4) * 4
        width = self._period + -(-px(self.LIGHT) // 4) * 4
        words = (theme.c["text"], theme.c["muted"], theme.c.get("link", theme.c["accent"]))  # (what's said on it: kept readable)
        self._strip = fx.soft_light(self, width, h, self._period, theme.c["surface"], theme.flow, 0.6 if theme.dark else 0.32,
                                    keep=lambda colour: all(accents.contrast(w, colour) >= 4.5 for w in words))
        self._strip_h = h
        self._shown = None

    def _shape(self, w: int, h: int) -> None:
        """The light's picture, w×h, and what's laid over it."""
        self._shaping = None
        if self._raised is None or self._source() is None or not self.theme.modern:
            return

        def fade(x: float) -> float:  # (the panel's surface coming in: none in the first tenth, all by the end)
            t = min(1.0, max(0.0, (x / w - 0.1) / 0.9))
            return t * t * (3 - 2 * t)

        self._mask = fx.photo(self, w, h, self._raised.over_rows(w, h, fade))
        if self._view is None:
            self._view = tk.PhotoImage(master=self, width=w, height=h)
        else:
            self._view.configure(width=w, height=h)
        self._view_size = (w, h)
        self._shown = None
        self._show()

    def _source(self) -> tuple | None:
        """The light that shows in the panel: (its picture, its period, how far it has drifted, where the panel is on it)."""
        page = self.shelf.page_light
        if page is not None:
            if page.strip is None:
                return None
            return page.strip, page.period, int(page.offset) % page.period, *self._spot
        if self._strip is None:
            return None
        return self._strip, self._period, int(self._offset) % self._period, 0, 0

    def _show(self) -> None:
        """The light, where it has drifted to (only when it has moved a whole pixel)."""
        view, mask, source = self._view, self._mask, self._source()
        if view is None or source is None or mask is None:
            return
        strip, period, at, left, down = source
        if (at, left, down, strip.name) == self._shown:
            return
        self._shown = (at, left, down, strip.name)
        w, h = self._view_size
        x = (period - at) % period + left  # (it drifts to the right, the way a download bar fills)
        w, h = min(w, strip.width() - x), min(h, strip.height() - down)  # (the page's, while it's resized: what there is)
        if w <= 0 or h <= 0:
            return
        view.tk.call(view.name, "copy", strip.name, "-from", x, down, x + w, down + h, "-to", 0, 0, "-compositingrule", "set")
        view.tk.call(view.name, "copy", mask.name, "-from", 0, 0, w, h, "-to", 0, 0, "-compositingrule", "overlay")

    @classmethod
    def rate(cls, speed: float) -> float:
        """How fast the light drifts (pixels a second) while the downloads go at `speed` bytes a second."""
        idle, fast = cls.RATE
        k = math.log1p(max(0.0, speed) / 32e3) / math.log1p(cls.FAST / 32e3)
        return idle + (fast - idle) * min(1.0, k)

    def _frame(self, now: float) -> None:
        last, self._last = self._last, now
        if last is None or not self.winfo_viewable():
            return
        if now - self._sampled >= 0.25:
            self._sampled = now
            self._target = self.rate(self.app.manager.total_speed())
        dt = min(0.1, now - last)
        self._rate += (self._target - self._rate) * min(1.0, dt / self.SETTLE)
        self._offset = (self._offset + dt * self.theme.scale * self._rate) % self._period
        self._show()

    def _destroyed(self, e) -> None:
        if e.widget is self:
            self.clock.stop((self, "light"))
            self._drop_edge()
            if self._shaping is not None:
                try:
                    self.after_cancel(self._shaping)
                except tk.TclError:
                    pass
                self._shaping = None

    # ---- the mouse

    def _at(self, x, y) -> Callable | None:
        return next((run for x0, y0, x1, y1, run, _ in self._spots if x0 <= x <= x1 and y0 <= y <= y1), None)

    def _motion(self, e):
        self._set_hover(self._at(e.x, e.y))

    def _set_hover(self, run):
        if run is not self._hover:
            self._hover = run
            self.configure(cursor="hand2" if run else "")
            self.draw(force=True)

    def _click(self, e):
        run = self._at(e.x, e.y)
        if run is not None:
            run()
            self.after(10, lambda: self.winfo_exists() and self.draw(force=True))


class Shelf(ttk.Frame):
    """The sections, each on a panel standing on the page (raised, in the modern look), its rows inside. In the modern look
    light goes round each panel's edge, as round the list's cards (modern.EdgeLight): a glint, and while downloads run, the
    whole edge in the gradient. It's shown on little canvases of its own over the edges, which stay while the page is
    drawn again under them, and are moved to where the panels are."""

    SIDE = 16  # the panels' margin from the page's sides, px at 100 %
    PAD = 6  # a row's highlight, inside its panel's edge
    INDENT = 16  # what's on a row, inside its panel's edge
    GAP = 16  # between panels

    def __init__(self, master, app: "App"):
        super().__init__(master)
        self.app, self.theme = app, app.theme
        px, c = self.theme.px, self.theme.c
        self.rowconfigure(1, weight=1)
        self.columnconfigure(0, weight=1)
        self.banner = Banner(self, self)
        self.banner.grid(row=0, column=0, sticky="we")  # (not over the scroll bar: its panel's right edge lines up with theirs)
        self.canvas = tk.Canvas(self, highlightthickness=0, bd=0, bg=c["bg"], takefocus=1, yscrollincrement=px(12))
        self.canvas.grid(row=1, column=0, sticky="nsew")
        self.canvas.said_now = self.said_now
        self.bar_widget = ttk.Scrollbar(self, orient="vertical", command=self._scroll)
        self.rows: list[Row] = []
        self.panels: list[tuple[int, int]] = []  # each section's panel: from, to (down the page)
        self.panel_keys: list[str] = []  # (the sections they're for)
        self._edges: dict[str, PanelLight] = {}  # the light round each one's edge, by section
        self._edge_rows: list | None = None  # (a panel's picture, which the light is laid on)
        self._ribbons: dict = {}  # (panels of a size share their light's ribbons)
        self._lit = False
        self.page_light = PageLight(self) if self.theme.modern and app.settings.page_light else None
        self.order: list[str] = []  # the downloads' ids, as shown
        self.height = 0
        self._tiles: dict[tuple, tk.PhotoImage] = {}
        self._boxes: dict[tuple, tk.PhotoImage] = {}
        self._lights: collections.OrderedDict[tuple, tk.PhotoImage] = collections.OrderedDict()  # rows' highlights
        self._raised = raised.Raised(self.canvas, self.theme, clear=self.page_light is not None)
        self._keys = False  # the keyboard was used last (its outline shows), not the mouse
        self._pressed_at = 0.0
        self._pictures: collections.OrderedDict[tuple, tk.PhotoImage] = collections.OrderedDict()  # (id, w, h, r, png's hash)
        self._spots: list[tuple[int, int, int, int, str, str]] = []  # (x0, y0, x1, y1, what, id)
        self._hover: str | None = None  # a row's id
        self._hover_spot: tuple | None = None
        self._drawn = None
        self._anchor: str | None = None
        self._drag: dict | None = None
        self._glows: dict[str, tuple[str, float]] = {}
        self.name_font = tkfont.Font(self, family=self.theme.fonts["base"].actual("family"),
                                     size=-px(16 if self.theme.modern else 15 if self.theme.modernized else 14))
        self.empty: tuple | None = None  # (title, text, action) while nothing is shown
        cv = self.canvas
        cv.bind("<Configure>", lambda e: self.draw(force=True))
        for sequence, run in (("<MouseWheel>", self._wheel), ("<Motion>", self._motion), ("<Leave>", lambda e: self._set_hover(None, None)),
                              ("<ButtonPress-1>", self._press), ("<B1-Motion>", self._dragging), ("<ButtonRelease-1>", self._release),
                              ("<Double-Button-1>", self._double), ("<Button-3>", self._menu), ("<FocusIn>", self._focus_in),
                              ("<FocusOut>", lambda e: self.draw(force=True)), ("<Up>", lambda e: self._step(-1, e)),
                              ("<Down>", lambda e: self._step(1, e)), ("<Shift-Up>", lambda e: self._step(-1, e, True)),
                              ("<Shift-Down>", lambda e: self._step(1, e, True)), ("<Home>", lambda e: self._step(-10 ** 6, e)),
                              ("<End>", lambda e: self._step(10 ** 6, e)), ("<Prior>", lambda e: self._step(-8, e)),
                              ("<Next>", lambda e: self._step(8, e)), ("<space>", lambda e: self._main_action()),
                              ("<App>", self._key_menu), ("<Shift-F10>", self._key_menu), ("<Escape>", lambda e: self._cancel_drag())):
            cv.bind(sequence, run)
        self.theme.on_change(self._recolour)
        self.bind("<Destroy>", lambda e: e.widget is self and (self.theme.off_change(self._recolour), self._drop_edges(),
                                                                self.page_light is not None and self.page_light.stop()))

    # ---- what's shown

    def _recolour(self):
        self._tiles.clear()
        self._boxes.clear()
        self._lights.clear()
        self._raised = raised.Raised(self.canvas, self.theme, clear=self.page_light is not None)
        self._drop_edges()
        if self.page_light is not None:
            self.page_light.recolour()
        self.canvas.configure(bg=self.theme.c["bg"])
        self.banner.draw(force=True)
        self.draw(force=True)

    def refresh(self, tasks: list["DownloadTask"], empty: tuple | None) -> None:
        """The downloads as the list shows them (already filtered and sorted), and what to say if there are none."""
        px = self.theme.px
        self.empty = empty
        rows, panels, keys, y, order = [], [], [], px(6), []
        if not tasks and empty is not None:
            rows.append(Row("empty", y, px(220)))
            y += px(220)
        else:
            for key, group in sections(tasks):
                top = y
                rows.append(Row("head", y, px(56), key, text=str(len(group))))
                y += px(56)
                if not group:
                    rows.append(Row("note", y, px(46), key))
                    y += px(46)
                for t in group:
                    rows.append(Row("task", y, px(84), key, t))
                    order.append(t.id)
                    y += px(84)
                y += px(8)
                panels.append((top, y))
                keys.append(key)
                y += px(self.GAP)
        self.rows, self.panels, self.panel_keys, self.order, self.height = rows, panels, keys, order, y + px(4)
        self.canvas.configure(scrollregion=(0, 0, 1, self.height))
        self._scrollbar()
        self.banner.draw()
        self.draw()

    def _scrollbar(self) -> None:
        if self.height > self.canvas.winfo_height() > 1:
            self.bar_widget.grid(row=1, column=1, sticky="ns")
        else:
            self.bar_widget.grid_remove()
            self.canvas.yview_moveto(0)

    def _scroll(self, *args):
        self.canvas.yview(*args)
        self.draw(force=True)

    def _wheel(self, e):
        if self.height > self.canvas.winfo_height():
            self.canvas.yview_scroll(-1 if e.delta > 0 else 1, "units")
            self.draw(force=True)
        return "break"

    def _row_state(self, t) -> tuple:
        return (t.id, t.filename, t.status, t.size, t.downloaded, round(t.speed, -3), t.error, t.start_at, t.priority, tuple(t.tags),
                t.stopping, t.completed_at, t.retry_at is not None, t.active_connections)

    def draw(self, force: bool = False) -> None:
        cv = self.canvas
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 50:
            return
        top = cv.canvasy(0)
        seen = [r for r in self.rows if r.y + r.h >= top and r.y <= top + h]
        selection = tuple(self.app.tree.selection())
        state = (w, h, top, selection, self.app.tree.focus(), self._hover, self._hover_spot, self.focus_get() is cv, self._keys,
                 tuple((r.kind, r.key, r.text, r.y, self._row_state(r.task) if r.task else None) for r in seen),
                 tuple(sorted(self._glows)), self._drag and self._drag.get("before"), self.empty, self.pictures_version())
        if state == self._drawn and not force:
            return
        self._drawn = state
        cv.delete("!edge")  # (the light round the panels' edges stays: it's moved, below)
        if self.page_light is not None:
            self.page_light.put(cv, self.banner.winfo_height(), top)
        self._spots = []
        bar = self.bar_widget.set
        self.bar_widget.configure(command=self._scroll)
        first, last = cv.yview()
        bar(first, last)
        px = self.theme.px
        seen_panels = [(px(self.SIDE), a, w - px(self.SIDE), b) for a, b in self.panels
                       if b + self._raised.margins[3] >= top and a - self._raised.margins[1] <= top + h]
        if self.page_light is not None:  # (laid into the light behind them)
            self.page_light.lay(cv, self._raised, [(x0, round(a - top), x1, round(b - top)) for x0, a, x1, b in seen_panels])
        else:
            for box in seen_panels:
                self._raised.draw(cv, *box)
        self._place_edges(w)
        for r in seen:
            if r.kind == "head":
                self._draw_head(r, w)
            elif r.kind == "note":
                self._draw_note(r)
            elif r.kind == "task":
                self._draw_task(r, w, r.task.id in selection)
            else:
                self._draw_empty(r, w)
        if self._drag and self._drag.get("line") is not None:
            y = self._drag["line"]
            cv.create_line(self.left, y, w - self.left, y, fill=self.theme.c["accent"], width=px(2))

    # ---- the light round the panels' edges

    def _place_edges(self, w: int) -> None:
        if not self.theme.modern:
            self._drop_edges()
            return
        px = self.theme.px
        wanted = dict(zip(self.panel_keys, self.panels))
        for key in [k for k in self._edges if k not in wanted]:
            self._edges.pop(key).destroy()
        for key, (a, b) in wanted.items():
            edge = self._edges.get(key)
            if edge is None:
                if self._edge_rows is None:
                    self._edge_rows = self._raised.tile_rows()
                solid = self.page_light is None  # (over the light behind the page, see-through: made again each draw)
                edge = self._edges[key] = PanelLight(self.canvas, self.theme, self.app.clock, self._raised, self._edge_rows,
                                                     solid=solid, tags=("edge",) if solid else (), ribbons=self._ribbons)
                for view in edge._part_views:  # (the wheel scrolls the page there too)
                    view.bind("<MouseWheel>", self._wheel)
                edge.light(self._lit)
            edge.place(px(self.SIDE), a, w - px(self.SIDE), b)

    def _drop_edges(self) -> None:
        for edge in self._edges.values():
            edge.destroy()
        self._edges.clear()
        self._edge_rows = None
        self._ribbons = {}

    def light(self, on: bool) -> None:
        """Downloads are running (or not): the panels' edges light up (or go back to the glint alone), the banner's too."""
        self._lit = on
        for edge in self._edges.values():
            edge.light(on)
        self.banner.light(on)

    # ---- drawing

    @property
    def left(self) -> int:
        """Where what's on the rows starts (and, from the right, ends)."""
        return self.theme.px(self.SIDE + self.INDENT)

    def box(self, canvas, x, y, w, h, fill, border=None):
        """A rounded box in the modern look and Modernized, a square one in the legacy look."""
        if not self.theme.modern_layout:
            return canvas.create_rectangle(x, y, x + w, y + h, fill=fill, outline=border or fill)
        key = (round(w), round(h), fill, border)
        pic = self._boxes.get(key)
        if pic is None:
            pic = self._boxes[key] = fx.rounded_image(canvas, round(w), round(h), self.theme.px(6), fill, border=border)
        return canvas.create_image(x, y, image=pic, anchor="nw")

    def bar(self, canvas, x, y, w, h, fraction: float) -> None:
        c = self.theme.c
        track = c.get("track", c["border"])
        done = max(0.0, min(1.0, fraction))
        if self.theme.modern_layout:
            self.box(canvas, x, y, w, h, track)
            if done > 0:
                key = ("bar", round(w * done), round(h))
                pic = self._boxes.get(key)
                if pic is None:  # (the modern look's in its gradient, Modernized's in its accent)
                    fill = fx.Gradient([c["grad_a"], c["grad_b"], c["grad_c"]]) if self.theme.modern else c["accent"]
                    pic = self._boxes[key] = fx.rounded_image(canvas, max(h, round(w * done)), round(h), h / 2, fill)
                canvas.create_image(x, y, image=pic, anchor="nw")
        else:
            canvas.create_rectangle(x, y, x + w, y + h, fill=track, width=0)
            if done > 0:
                canvas.create_rectangle(x, y, x + w * done, y + h, fill=c["accent"], width=0)

    def tile(self, t, w: int, h: int) -> tk.PhotoImage:
        """A download's picture: its category's colour, with its icon and its file's ending."""
        modern = self.theme.modern
        colour = tile_colour(t.category)
        key = (colour, w, h, self.theme.look)
        pic = self._tiles.get(key)
        if pic is None:
            fill = fx.Gradient([fx.mix(colour, "#ffffff", 0.18), fx.mix(colour, "#000000", 0.35)]) if modern else colour
            pic = self._tiles[key] = fx.rounded_image(self.canvas, w, h, self.theme.px(6) if self.theme.modern_layout else 0.01,
                                                      fill)
        return pic

    @staticmethod
    def connections(t) -> str:
        """How many connections it has now, as said under its progress bar."""
        if t.stopping:
            return ""
        n = t.active_connections
        if not n:
            return tr("Connecting…") if t.status == Status.CONNECTING else ""
        return ntr("{n} connection", "{n} connections", n)

    def fitted(self, text: str, width: int, font) -> str:
        if font.measure(text) <= width:
            return text
        while text and font.measure(text + "…") > width:
            text = text[:-1]
        return text + "…"

    def pictures_version(self) -> int:
        pictures = getattr(self.app.manager, "pictures", None)
        return pictures.version if pictures is not None else 0

    def picture(self, t, w: int, h: int) -> tuple[tk.PhotoImage, bool] | None:
        """Its own picture (see pictures.py), made for Tk, and whether it's an icon; or None (the tile has its category's)."""
        pictures = getattr(self.app.manager, "pictures", None)
        if pictures is None:
            return None
        r = self.theme.px(6) if self.theme.modern_layout else 0
        got = pictures.get(t, w, h, r)
        if got is None:
            return None
        data, icon = got
        key = (t.id, w, h, r, hash(data))
        pic = self._pictures.get(key)
        if pic is None:
            try:
                pic = tk.PhotoImage(master=self.canvas, data=base64.b64encode(data).decode("ascii"), format="png")
            except tk.TclError:
                return None
            self._pictures[key] = pic
            while len(self._pictures) > PICTURES_AT_HAND:
                self._pictures.popitem(last=False)
        else:
            self._pictures.move_to_end(key)
        return pic, icon

    def draw_tile(self, cv, t, x, y, w, h, icon_font=None) -> None:
        f, px = self.theme.fonts, self.theme.px
        w, h = round(w), round(h)
        own = self.picture(t, w, h)
        ext = split_ext(t.filename)[1].lstrip(".").upper()[:5]
        if own is not None and not own[1]:  # (a picture of it: its ending on a dark mark in its corner)
            cv.create_image(x, y, image=own[0], anchor="nw")
            if ext:
                tw, th = f["small_bold"].measure(ext) + px(10), f["small_bold"].metrics("linespace") + px(2)
                key = ("mark", tw, th, self.theme.modern_layout)
                mark = self._boxes.get(key)
                if mark is None:
                    mark = self._boxes[key] = fx.rounded_image(cv, tw, th, px(4) if self.theme.modern_layout else 0.01, "#111418")
                cv.create_image(x + w - px(4), y + h - px(4), image=mark, anchor="se")
                cv.create_text(x + w - px(4) - tw / 2, y + h - px(4) - th / 2, text=ext, font=f["small_bold"], fill="#ffffff")
            return
        cv.create_image(x, y, image=self.tile(t, w, h), anchor="nw")
        if own is not None:  # (its icon, in place of its category's)
            cv.create_image(x, y - px(4), image=own[0], anchor="nw")
        else:
            cv.create_text(x + w / 2, y + h / 2 - px(4), text=self.theme.glyph(CATEGORY_GLYPHS.get(t.category, "page")),
                           font=icon_font or f["icon"], fill="#ffffff")
        if ext:
            cv.create_text(x + w - px(6), y + h - px(4), text=ext, font=f["small_bold"], fill="#ffffff", anchor="se")

    def _highlight(self, x, y, w, h, fill: str | None = None, ring: str | None = None) -> None:
        """A row's highlight, or (ring) the keyboard's outline round it: rounded in the modern look and Modernized."""
        cv, px = self.canvas, self.theme.px
        strong = self.app.settings.strong_focus
        if not self.theme.modern_layout:
            if ring:
                cv.create_rectangle(x, y, x + w, y + h, outline=ring, width=px(3) if strong else max(1, px(1)))
            else:
                cv.create_rectangle(x, y, x + w, y + h, fill=fill, width=0)
            return
        key = (w, h, fill, ring, strong)
        pic = self._lights.get(key)
        if pic is None:
            if ring:
                pic = fx.rounded_image(cv, w, h, px(6), self.theme.c["surface"], fill_alpha=0.0, border=ring,
                                       border_width=px(3) if strong else self.theme.focus_line)
            else:
                pic = fx.rounded_image(cv, w, h, px(6), fill)
            self._lights[key] = pic
            while len(self._lights) > 8:  # (those drawn now are the newest)
                self._lights.popitem(last=False)
        else:
            self._lights.move_to_end(key)
        cv.create_image(x, y, image=pic, anchor="nw")

    def _draw_head(self, r: Row, w: int) -> None:
        cv, c, f, px = self.canvas, self.theme.c, self.theme.fonts, self.theme.px
        group = dict(GROUPS)[r.key]
        title = tr(group)
        mid = r.y + px(30)
        item = cv.create_text(self.left, mid, text=title, font=f["heading"], fill=c["text"], anchor="w")
        x = cv.bbox(item)[2] + px(8)
        cv.create_text(x, mid, text=f"({r.text})", font=f["base"], fill=c["muted"], anchor="w")
        right = w - self.left
        if r.key == "done":
            self._wide(right, mid, tr("Clear all"), "clear", "", c["surface2"], c["text"])
        elif r.key == "next":
            running = self.app.manager.queue_is_running()
            text = tr("Queue running") if running else tr("Queue stopped · Start it")
            item = cv.create_text(right, mid, text=text, font=f["small"], fill=c["muted"] if running else c.get("link", c["accent"]),
                                  anchor="e")
            x0, y0, x1, y1 = cv.bbox(item)
            self._spots.append((x0, y0, x1, y1, "queue", ""))

    def _wide(self, right, mid, text, what, tid, fill, ink) -> int:
        """A button with words, its right edge at `right`; gives its left edge."""
        cv, px, f = self.canvas, self.theme.px, self.theme.fonts
        w = max(px(110), f["bold"].measure(text) + px(32))
        h = px(34)
        lit = self._hover_spot == (what, tid)
        self.box(cv, right - w, mid - h / 2, w, h, fx.mix(fill, "#ffffff", 0.08) if lit else fill)
        cv.create_text(right - w / 2, mid, text=text, font=f["bold"], fill=ink)
        self._spots.append((right - w, mid - h / 2, right, mid + h / 2, what, tid))
        return right - w

    def _draw_note(self, r: Row) -> None:
        c, f, px = self.theme.c, self.theme.fonts, self.theme.px
        self.canvas.create_text(self.left, r.y + px(10), text=tr("There's nothing waiting in the queue"), font=f["base"], fill=c["muted"],
                                anchor="nw")

    def _draw_empty(self, r: Row, w: int) -> None:
        cv, c, f, px = self.canvas, self.theme.c, self.theme.fonts, self.theme.px
        title, text, action = self.empty
        cv.create_text(w / 2, r.y + px(70), text=title, font=f["heading"], fill=c["text"])
        cv.create_text(w / 2, r.y + px(104), text=text, font=f["base"], fill=c["muted"], width=px(420), justify="center")
        if action is not None:
            self._wide(w / 2 + max(px(110), f["bold"].measure(action[0]) + px(32)) / 2, r.y + px(150), action[0], "empty", "",
                       c["accent"], "#ffffff")

    def _status(self, t, key: str) -> tuple[str, str]:
        """(what's said at the right, in which colour)"""
        c = self.theme.c
        app = self.app
        if key == "active":
            if t.stopping:
                return tr("Pausing…"), c["muted"]
            parts = [human_speed(t.speed)] if t.speed else []
            if t.eta is not None:
                parts.append(tr("{time} left", time=human_duration(t.eta)))
            if t.retry_at is not None:
                return i18n.auto(app.status_text(t)), c["warning"]
            return (" · ".join(parts) or i18n.auto(app.status_text(t))), c["muted"]
        if key == "scheduled":
            when = datetime.datetime.fromtimestamp(t.start_at)
            today = datetime.date.today()
            day = tr("Today") if when.date() == today else tr("Tomorrow") if when.date() == today + datetime.timedelta(days=1) else \
                dates.on_day(when.date())
            hour = app._when(t.start_at).split(" ", 1)[-1] if when.date() == today else f"{when:%H:%M}"
            return f"{day} {hour}", c["muted"]
        if key == "next":
            queue = app.manager.queue_of(t)
            return (app.manager.queue_name(queue) if app.settings.queues and queue else tr("Queued")), c["muted"]
        if key == "paused":
            p = t.progress
            return (tr("Paused") + (f" · {p:.0%}" if p else "")), c["muted"]
        if key == "failed":
            return i18n.auto(t.error or tr("Failed")), c["danger"]
        return (app._when(t.completed_at) if t.completed_at else tr("Completed")), c["muted"]

    def _draw_task(self, r: Row, w: int, selected: bool) -> None:
        cv, c, f, px = self.canvas, self.theme.c, self.theme.fonts, self.theme.px
        t, y, h = r.task, r.y, r.h
        hovered = self._hover == t.id
        glow = self._glows.get(t.id)
        lx, lw = px(self.SIDE + self.PAD), w - 2 * px(self.SIDE + self.PAD)
        if selected or hovered or glow:
            fill = c["select"] if selected else c["hover"]
            if glow:  # (in a few steps: each is a picture, in the modern look)
                fill = fx.mix(fill if (selected or hovered) else c["surface"], glow[0], round(glow[1] * 20) / 20)
            self._highlight(lx, y + px(2), lw, h - px(4), fill=fill)
        if self.app.tree.focus() == t.id and self.focus_get() is self.canvas and (self._keys or self.app.settings.strong_focus):
            self._highlight(lx, y + px(2), lw, h - px(4), ring=c["focus"] if "focus" in c else c["accent"])
        tw, th = px(126), px(60)
        self.draw_tile(cv, t, self.left, y + (h - th) / 2, tw, th)
        left = self.left + tw + px(18)
        button_w = px(36) if r.key != "done" else max(px(110), f["bold"].measure(tr("Open")) + px(32))
        status, ink = self._status(t, r.key)
        status = status.upper() if r.key in ("scheduled", "done", "next", "paused") else status
        status_w = min(px(380), f["small_bold"].measure(status) + px(4))
        right = w - self.left - button_w - px(20)
        name_w = max(px(80), right - status_w - px(24) - left)
        cv.create_text(left, y + px(26), text=self.fitted(t.filename, name_w, self.name_font), font=self.name_font, fill=c["text"],
                       anchor="w")
        size = human_size(t.size) if t.size else human_size(t.downloaded) if t.downloaded else ""
        x = left
        if size:
            item = cv.create_text(x, y + px(52), text=size, font=f["small_bold"], fill=c["muted"], anchor="w")
            x = cv.bbox(item)[2] + px(12)
        if r.key == "active":
            self.bar(cv, x, y + px(49), min(px(240), max(px(60), name_w - (x - left))), px(6), t.progress or 0.0)
            cv.create_text(x, y + px(68), text=self.connections(t), font=f["small"], fill=c["muted"], anchor="w")
        else:
            link = (tr("Show in folder"), "folder") if r.key == "done" else (tr("Details"), "details") if r.key == "failed" else None
            for tag in t.tags[:3]:
                item = cv.create_text(x, y + px(52), text="#" + tag, font=f["small_bold"], fill=c.get("link", c["accent"]), anchor="w")
                x = cv.bbox(item)[2] + px(10)
            if link is not None:
                item = cv.create_text(x, y + px(52), text=link[0].upper(), font=f["small_bold"], fill=c.get("link", c["accent"]), anchor="w")
                x0, y0, x1, y1 = cv.bbox(item)
                self._spots.append((x0, y0 - px(4), x1, y1 + px(4), link[1], t.id))
        cv.create_text(right, y + h / 2, text=self.fitted(status, status_w, f["small_bold"]), font=f["small_bold"], fill=ink, anchor="e")
        if hovered and r.key == "next" and self.app.sort_key is None:  # (the handle to drag it by)
            cv.create_text(w / 2, y + h / 2, text="≡", font=f["heading"], fill=c["faint"])
            self._spots.append((w / 2 - px(16), y, w / 2 + px(16), y + h, "handle", t.id))
        bx, by = w - self.left - button_w, y + (h - px(36)) / 2
        if r.key == "done":
            there = t.file_complete or t.status == Status.COMPLETED
            green, ink = c["success"], "#06221a" if self.theme.dark else "#ffffff"
            self._wide(w - self.left, y + h / 2, tr("Open") if there else tr("Gone"), "open" if there else "", t.id,
                       green if there else c["surface2"], ink if there else c["muted"])
            return
        glyph, what = {"active": ("pause", "pause"), "next": ("download", "start"), "scheduled": ("download", "start"),
                       "paused": ("play", "resume"), "failed": ("refresh", "resume")}[r.key]
        lit = self._hover_spot == (what, t.id)
        self.box(cv, bx, by, button_w, px(36), c["hover"] if lit else c["surface2"], c["border"])
        cv.create_text(bx + button_w / 2, by + px(18), text=self.theme.glyph(glyph), font=f["icon_small"], fill=c["text"])
        self._spots.append((bx, by, bx + button_w, by + px(36), what, t.id))

    # ---- the mouse

    def _hit(self, e) -> tuple[Row | None, tuple | None]:
        x, y = self.canvas.canvasx(e.x), self.canvas.canvasy(e.y)
        spot = next(((what, tid) for x0, y0, x1, y1, what, tid in self._spots if x0 <= x <= x1 and y0 <= y <= y1 and what), None)
        row = next((r for r in self.rows if r.kind == "task" and r.y <= y < r.y + r.h), None)
        return row, spot

    def _motion(self, e):
        if self._drag is not None:
            return
        row, spot = self._hit(e)
        self._set_hover(row.task.id if row else None, spot)

    def _set_hover(self, tid, spot):
        if (tid, spot) != (self._hover, self._hover_spot):
            if tid is None:
                touches.unlit(self.canvas)
            else:  # (out again even if Tk doesn't say the pointer left: a menu opened from the row took it)
                touches.lit(self.canvas, (self.canvas,), lambda: self._set_hover(None, None))
            self._hover, self._hover_spot = tid, spot
            self.canvas.configure(cursor="hand2" if spot else "")
            self.draw()

    def _focus_in(self, e):
        if time.monotonic() - self._pressed_at > 0.3:  # (come to with the keyboard, not clicked)
            self._keys = True
        self.draw(force=True)

    def _press(self, e):
        self._pressed_at, self._keys = time.monotonic(), False
        self.canvas.focus_set()
        row, spot = self._hit(e)
        if spot is not None and spot[0] == "handle":
            self._choose(row.task.id, e)
            self._drag = {"id": spot[1], "y": e.y, "before": None, "line": None}
            return
        if spot is not None:
            self._act(*spot)
            return
        if row is None:
            if not e.state & 0x4:
                self.app.tree.selection_set(())
                self._changed()
            return
        self._choose(row.task.id, e)

    def _choose(self, tid: str, e=None) -> None:
        tree = self.app.tree
        ctrl, shift = bool(e and e.state & 0x4), bool(e and e.state & 0x1)
        if shift and self._anchor in self.order:
            a, b = sorted((self.order.index(self._anchor), self.order.index(tid)))
            tree.selection_set(self.order[a:b + 1])
        elif ctrl:
            tree.selection_toggle(tid)
            self._anchor = tid
        else:
            tree.selection_set(tid)
            self._anchor = tid
        tree.focus(tid)
        self._changed()

    def _changed(self):
        self.draw()
        self.canvas.event_generate("<<TreeviewSelect>>")
        self.app.update_details(force=True)
        self.app._update_toolbar()

    def _dragging(self, e):
        d = self._drag
        if d is None:
            return
        y = self.canvas.canvasy(e.y)
        nexts = [r for r in self.rows if r.kind == "task" and r.key == "next"]
        if not nexts:
            return
        target = next((r for r in nexts if y < r.y + r.h / 2), None)
        d["before"] = target.task.id if target else None
        d["line"] = target.y if target else nexts[-1].y + nexts[-1].h
        self.draw()

    def _release(self, e):
        d, self._drag = self._drag, None
        if d is None or d.get("line") is None:
            self.draw()
            return
        if d["before"] != d["id"]:
            self.app._rows_dropped([d["id"]], d["before"])
        self.draw(force=True)

    def _cancel_drag(self):
        if self._drag is not None:
            self._drag = None
            self.draw(force=True)

    def _double(self, e):
        row, spot = self._hit(e)
        if row is not None and spot is None:
            self._choose(row.task.id)
            self.app.activate(row.task)

    def _menu(self, e):
        row, _ = self._hit(e)
        if row is not None and row.task.id not in self.app.tree.selection():
            self._choose(row.task.id)
        self.app.task_menu(e.x_root, e.y_root)

    def _key_menu(self, e):
        self._keys = True
        at = self.app.tree.focus()
        r = next((r for r in self.rows if r.task is not None and r.task.id == at), None)
        y = (r.y - self.canvas.canvasy(0) + r.h / 2) if r else 20
        self.app.task_menu(self.canvas.winfo_rootx() + self.theme.px(200), self.canvas.winfo_rooty() + int(y))
        return "break"

    def _act(self, what: str, tid: str) -> None:
        app = self.app
        t = app.manager.get(tid) if tid else None
        if what == "queue":
            app.toggle_queue()
        elif what == "clear":
            app.clear_completed()
        elif what == "empty" and self.empty and self.empty[2]:
            self.empty[2][1]()
        elif t is not None:
            self._choose(tid)
            if what == "pause":
                app.pause([t])
            elif what in ("start", "resume"):
                app.resume_selected()
            elif what == "open":
                app.open_selected()
            elif what == "folder":
                app.open_folder_selected()
            elif what == "details":
                app.properties_selected()
        app.refresh()

    def _main_action(self):
        self._keys = True
        tasks = self.app.selected_tasks()
        if len(tasks) == 1:
            row = next((r for r in self.rows if r.task is tasks[0]), None)
            if row is not None:
                what = {"active": "pause", "next": "start", "scheduled": "start", "paused": "resume", "failed": "resume",
                        "done": "open"}[row.key]
                self._act(what, tasks[0].id)
        return "break"

    # ---- the keyboard

    def _step(self, by: int, e, extend: bool = False):
        self._keys = True
        if not self.order:
            return "break"
        tree = self.app.tree
        at = tree.focus()
        i = self.order.index(at) if at in self.order else (-1 if by > 0 else len(self.order))
        tid = self.order[max(0, min(len(self.order) - 1, i + by))]
        if extend:
            self._anchor = self._anchor if self._anchor in self.order else at or tid
            a, b = sorted((self.order.index(self._anchor), self.order.index(tid)))
            tree.selection_set(self.order[a:b + 1])
            tree.focus(tid)
            self._changed()
        else:
            self._choose(tid)
        self.show(tid)
        return "break"

    def show(self, tid: str) -> None:
        """Scroll so its row can be seen."""
        r = next((r for r in self.rows if r.task is not None and r.task.id == tid), None)
        cv = self.canvas
        if r is None or self.height <= cv.winfo_height():
            return
        top, h = cv.canvasy(0), cv.winfo_height()
        if r.y < top:
            cv.yview_moveto(max(0, r.y - self.theme.px(60)) / self.height)
        elif r.y + r.h > top + h:
            cv.yview_moveto((r.y + r.h - h + self.theme.px(8)) / self.height)
        self.draw(force=True)

    def glow(self, tid: str, colour: str) -> None:
        """Something happened to it: its row lights up for a moment."""
        clock = self.app.clock
        key = (self, "glow", tid)

        def step(t):
            self._glows[tid] = (colour, 0.35 * (1 - t))
            self.draw()

        def done():
            self._glows.pop(tid, None)
            if self.winfo_exists():
                self.draw()

        if clock.enabled:
            clock.tween(key, 1100, step, done)

    # ---- what screen readers are told (see reader.py)

    def said_now(self):
        from . import reader

        tree = self.app.tree
        at = tree.focus() if tree.focus() in self.order else None
        if at is None:
            n = len(self.order)
            return reader.Said(reader.LIST, tr("Downloads"), ntr("{n} download", "{n} downloads", n) if n else tr("empty"),
                               reader.FOCUSABLE)
        t = self.app.manager.get(at)
        row = next(r for r in self.rows if r.task is t)
        status, _ = self._status(t, row.key)
        group = dict(GROUPS)[row.key]
        name = ", ".join(x for x in (t.filename, tr(group), human_size(t.size) if t.size else "", status) if x)
        place = tr("{n} of {count}", n=self.order.index(at) + 1, count=len(self.order))
        return reader.Said(reader.ITEM, name, place, reader.FOCUSABLE | reader.SELECTABLE |
                           (reader.SELECTED if at in tree.selection() else 0))
