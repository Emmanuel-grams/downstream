"""The EG apps' motion (Keyrondo's, after Windows 11), in Tk: a page that comes up into place out of the background, a
selection bar that slides to what's chosen, and the curves and timings they share.

Tk can't fade part of a window, so a page change lays a plain sheet in the page's colour over it, on a window of its own
that lets clicks and keys through and never takes the focus; the sheet fades away while the page rises the last few pixels
into place. A click, a key or the wheel finishes it at once, as does moving the window: nothing waits for it. All of it
goes by the window's clock (fx.clock_for), so none of it happens while movement is kept to a minimum.

Quiet enough for both looks (see touches.py): Modernized and the legacy look move alike.
"""

from __future__ import annotations

import time
import tkinter as tk
from typing import Callable

from .. import winapi
from . import fx

# Windows 11's durations, in ms, and its curves (the EG apps': Keyrondo's motion.cpp)
FASTER, FAST, NORMAL, SLOW = 83, 167, 250, 333
RISE = 18  # px at 100 %: how far a page comes up into place
TOAST_RISE = 22  # px at 100 %: how far a notification comes in from the screen's edge
SHOWN_FROM = 0.16  # how much of the new page shows at once, before it fades the rest of the way in
FADE_PART = 0.5  # of the page change's time, taken by that fade


def bezier(x1: float, y1: float, x2: float, y2: float) -> Callable[[float], float]:
    """A CSS cubic-bezier curve (from 0,0 to 1,1), as an easing function."""
    def coords(u: float) -> tuple[float, float]:
        a = 1 - u
        return 3 * a * a * u * x1 + 3 * a * u * u * x2 + u ** 3, 3 * a * a * u * y1 + 3 * a * u * u * y2 + u ** 3

    table = [coords(i / 64) for i in range(65)]  # (x rises with u: find x, then read y)

    def ease(t: float) -> float:
        if t <= 0:
            return 0.0
        if t >= 1:
            return 1.0
        lo, hi = 0, 64
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if table[mid][0] < t:
                lo = mid
            else:
                hi = mid
        (xa, ya), (xb, yb) = table[lo], table[hi]
        return ya + (yb - ya) * ((t - xa) / (xb - xa) if xb > xa else 0.0)

    return ease


enter = bezier(0, 0, 0, 1)  # arriving: fast, then settling
move = bezier(0.55, 0.55, 0, 1)  # from one place to another
leave = bezier(1, 0, 1, 1)  # going away: slow, then fast


class _Sheet:
    """The plain window laid over part of another while its page changes (one each, kept: making one takes a moment)."""

    def __init__(self, top: tk.Misc):
        self.top = top
        self.win = None
        self.started = 0.0
        self.done: Callable[[], None] | None = None
        for sequence in ("<ButtonPress>", "<KeyPress>", "<MouseWheel>"):
            top.bind(sequence, self._interrupted, add="+")
        top.bind("<Configure>", lambda e: e.widget is top and self.finish(), add="+")

    def window(self) -> tk.Toplevel:
        if self.win is None or not self.win.winfo_exists():
            win = self.win = tk.Toplevel(self.top)
            win.withdraw()
            win.overrideredirect(True)
            try:
                win.transient(self.top)  # (above its window, not above the others)
                win.attributes("-alpha", 0.0)
            except tk.TclError:
                pass
            win.update_idletasks()  # (its window made, to be told it's not to be clicked or chosen)
            winapi.set_no_activate(win)
            winapi.set_click_through(win)
        return self.win

    def _interrupted(self, _event=None) -> None:
        if time.perf_counter() - self.started > 0.05:  # (not the press that began it)
            self.finish()

    def finish(self) -> None:
        done, self.done = self.done, None
        if done is not None:
            fx.clock_for(self.top).stop((self, "page"))
            done()


def _sheet(top: tk.Misc) -> _Sheet:
    sheet = top.__dict__.get("_ds_sheet")
    if sheet is None:
        sheet = top._ds_sheet = _Sheet(top)
    return sheet


def page_change(area: tk.Misc, colour: str, mover: tk.Misc | None = None) -> None:
    """The page in `area` (just changed) comes out of the background, `colour`: shown at once a little, then fading the
    rest of the way in, while `mover` (a placed widget, the page's holder) rises the last few pixels into place."""
    clock = fx.clock_for(area)
    if not clock.enabled or not colour.startswith("#"):
        return
    try:
        if not area.winfo_viewable():
            return
        top = area.winfo_toplevel()
        x, y, w, h = area.winfo_rootx(), area.winfo_rooty(), area.winfo_width(), area.winfo_height()
    except tk.TclError:
        return
    if w < 8 or h < 8:
        return
    sheet = _sheet(top)
    sheet.finish()
    rise = round(RISE * getattr(getattr(top, "theme", None), "scale", 1.0)) if mover is not None else 0
    try:
        win = sheet.window()
        win.configure(bg=colour)
        win.geometry(f"{w}x{h}+{x}+{y}")
        win.attributes("-alpha", 1 - SHOWN_FROM)
        win.deiconify()
        if rise:
            mover.place_configure(y=rise)
    except tk.TclError:
        return
    sheet.started = time.perf_counter()
    last = [rise]

    def step(t: float) -> None:
        try:
            if t < FADE_PART:
                win.attributes("-alpha", (1 - SHOWN_FROM) * (1 - enter(t / FADE_PART)))
            elif float(win.attributes("-alpha")) > 0:
                win.attributes("-alpha", 0.0)
            if rise:
                now = round(rise * (1 - enter(t)))
                if now != last[0]:
                    last[0] = now
                    mover.place_configure(y=now)
        except tk.TclError:
            pass

    def done() -> None:
        sheet.done = None
        try:
            win.withdraw()
            win.attributes("-alpha", 0.0)
            if rise and mover.winfo_exists():
                mover.place_configure(y=0)
        except tk.TclError:
            pass

    sheet.done = done
    clock.tween((sheet, "page"), NORMAL, step, done, ease=fx.linear)


class Slider:
    """A bar beside what's chosen in a list of pages (the sidebar, Settings' list), that slides to the next one chosen.
    `host` is where it's laid (over the rows); `where(key)` gives a row's top and height in it, or None."""

    def __init__(self, host: tk.Misc, colour: str, width: int, where: Callable[[str], tuple[int, int] | None],
                 inset: int = 0):
        self.host, self.where, self.inset = host, where, inset
        self.bar = tk.Frame(host, bg=colour, width=width, bd=0, highlightthickness=0)
        self.key: str | None = None
        self.y = self.h = 0

    def recolor(self, colour: str) -> None:
        self.bar.configure(bg=colour)

    def show(self, key: str | None, glide: bool = True) -> None:
        """Beside this row (none: hidden); sliding there from the last, if it was showing."""
        clock = fx.clock_for(self.host)
        clock.stop((self, "slide"))
        was_shown = self.bar.winfo_manager() == "place"
        self.key = key
        place = self.where(key) if key is not None else None
        if place is None:  # (none chosen, or its row not laid out yet: see follow)
            self.bar.place_forget()
            return
        y, h = place[0] + self.inset, max(1, place[1] - 2 * self.inset)
        if not (glide and was_shown and clock.enabled) or (y, h) == (self.y, self.h):
            self.y, self.h = y, h
            self.bar.place(x=0, y=y, height=h)
            self.bar.lift()
            return
        y0, h0 = self.y, self.h
        self.y, self.h = y, h

        def step(t: float) -> None:
            u = move(t)
            self.bar.place_configure(y=round(y0 + (y - y0) * u), height=max(1, round(h0 + (h - h0) * u)))

        self.bar.lift()
        clock.tween((self, "slide"), NORMAL, step, lambda: self.bar.place_configure(y=y, height=h), ease=fx.linear)

    def follow(self) -> None:
        """Where its row is now (the list was laid out again)."""
        if self.key is not None:
            self.show(self.key, glide=False)
