"""Modernized's startup animation: about a second, in the EG apps' way of moving. On a plain card in the window's colour,
the logo's tile rises into place, its arrow drops in, and the water pours into the ring after it, a wave running across
it that calms as it reaches its level; the name and the version come up under it, and a thin orange line runs along the
foot of the card for as long as it lasts. Then the card fades out as the main window fades in. A click or a key skips to
the end.

No glow, falling light or gradients (those were the retired modern look's: modern.Splash): only movement that says where
the logo comes from, on Windows 11's timings (83 / 167 / 250 / 333 ms) and its "Enter" curve, fast out and slow in. It plays
only when movement isn't kept to a minimum (see App.__init__ and access.still).
"""

from __future__ import annotations

import time
import tkinter as tk
from tkinter import font as tkfont
from typing import Callable

from .. import APP_NAME, VERSION, winapi
from . import fx, logo
from .theme import Theme


def enter(t: float) -> float:
    """Windows 11's Enter curve (cubic-bezier(0, 0, 0, 1)), near enough: comes quickly and settles."""
    return 1 - (1 - t) ** 4


def poured(p: float) -> dict:
    """The water p of the way in (0 to 1), as logo.rgba_rows takes it: a stream falls from the arrow's point, the water
    rises quickly to meet it and slows as it nears its level, with a wave that runs across it and calms, and the stream
    thins away. At 1 it's the logo's own. (The README's film pours it the same way: design/film/pour.py.)"""
    if p >= 1:
        return {}
    q = max(0.0, (p - 0.12) / 0.88)
    e = 1 - (1 - q) ** 3
    return {"level": e, "wave": -1.6 * (1 - e),
            "swell": 1 + 1.2 * (1 - e) * min(1.0, e / 0.3),  # (a wave once there's depth for it)
            "stream": 6 * (1 - e) ** 0.6, "fall": min(1.0, p / 0.16)}


class Opening:
    """The card that opens Downstream in Modernized, over its main window while that's laid out unseen."""

    DURATION = 0.95  # seconds until the hand-over
    FADE = 0.25  # the cross-fade with the main window

    def __init__(self, root: tk.Tk, theme: Theme, area: tuple[int, int, int, int],
                 on_reveal: Callable[[], None], on_done: Callable[[], None] | None = None):
        self.root, self.theme = root, theme
        self.on_reveal, self.on_done = on_reveal, on_done
        self.clock = fx.Clock(root)  # its own, so it plays even when the window's other animations are off
        self.revealed = self.finished = False
        self._t0: float | None = None
        self._skip = 0.0
        c, px = theme.c, theme.px
        W, H = px(400), px(248)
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

        # the logo, as its layers: the tile with its ring, the water poured into it (drawn afresh as it rises), and the
        # arrow that drops in over them
        ts = self.logo_size = px(80)
        self.center = (W / 2, H * 0.36)
        cx, cy = self.center
        self._tile, self._arrow = (fx.photo(cv, ts, ts, logo.rgba_rows(ts, part, stops=theme.logo_stops))
                                   for part in ("tile", "arrow"))
        self._water = tk.PhotoImage(master=cv, width=ts, height=ts)
        self._poured: tuple | None = None  # (the water as last drawn, and when: see _pour)
        self.tile = cv.create_image(cx, cy, image=self._tile, state="hidden")
        self.water = cv.create_image(cx, cy, image=self._water, state="hidden")
        self.arrow = cv.create_image(cx, cy, image=self._arrow, state="hidden")
        # the name (the EG apps' Display size), and what it is
        family = theme.semibold_family or theme.ui_family
        self._font = tkfont.Font(root, family=family, size=-px(30), weight="normal" if theme.semibold_family else "bold")
        self.title_y = cy + ts / 2 + px(30)
        self.title = cv.create_text(cx, self.title_y, text=APP_NAME, font=self._font, fill=c["bg"])
        self.sub_y = self.title_y + px(28)
        self.sub = cv.create_text(cx, self.sub_y, text=f"Download manager  ·  {VERSION}",
                                  font=theme.fonts["base"], fill=c["bg"])
        # the line along the foot, as far as it has run
        margin = px(48)
        self.line_box = (margin, H - px(26), W - margin)
        self.line = cv.create_rectangle(margin, H - px(26), margin, H - px(26) + max(2, px(2)), width=0,
                                        fill=c["accent"], state="hidden")

        for widget in (win, cv):
            widget.bind("<Button-1>", lambda e: self.skip())
            widget.bind("<Key>", lambda e: self.skip())
        win.deiconify()
        win.lift()
        winapi.set_round_corners(win)
        self._safety = root.after(int((self.DURATION + self.FADE) * 1000) + 4000, self.finish)
        self.clock.loop(self, self._frame, fps=120, show=True)

    def skip(self) -> None:
        """Straight to the hand-over (a click or a key)."""
        if self._t0 is None or self.finished:
            return
        elapsed = time.perf_counter() - self._t0 + self._skip
        if elapsed < self.DURATION:
            self._skip += self.DURATION - elapsed

    def _frame(self, now: float) -> None:
        if self._t0 is None:
            self._t0 = now
        t = now - self._t0 + self._skip
        cv, px, c = self.canvas, self.theme.px, self.theme.c
        cx, cy = self.center

        def part(start: float, length: float) -> float:
            return min(1.0, max(0.0, (t - start) / length))

        # the card: in, then out (more quickly, as what leaves does) while the main window comes in
        if t < self.DURATION:
            alpha = part(0, 0.167)
        else:
            if not self.revealed:
                self.revealed = True
                self.on_reveal()
            alpha = 1 - part(self.DURATION, self.FADE) ** 2
        try:
            self.win.attributes("-alpha", alpha)
        except tk.TclError:
            pass
        if t >= self.DURATION + self.FADE:
            self.finish()
            return
        # the tile rises into place
        rise = part(0.04, 0.333)
        ty = cy + (1 - enter(rise)) * px(18)
        if rise > 0:
            cv.coords(self.tile, cx, ty)
            cv.itemconfigure(self.tile, state="normal")
        # its arrow drops in
        drop = part(0.14, 0.3)
        if drop > 0:
            cv.coords(self.arrow, cx, ty - (1 - enter(drop)) * px(26))
            cv.itemconfigure(self.arrow, state="normal")
        # and the water pours in after it
        self._pour(part(*self.POUR), now, ty)
        # the name, then what it is, come up under it
        p = enter(part(0.3, 0.25))
        cv.itemconfigure(self.title, fill=fx.mix(c["bg"], c["text"], p))
        cv.coords(self.title, cx, self.title_y + (1 - p) * px(8))
        q = enter(part(0.42, 0.25))
        cv.itemconfigure(self.sub, fill=fx.mix(c["bg"], c["muted"], q))
        cv.coords(self.sub, cx, self.sub_y + (1 - q) * px(6))
        # the line runs along the foot until the hand-over
        x0, y0, x1 = self.line_box
        run = fx.glide(part(0, self.DURATION))
        if run > 0:
            cv.coords(self.line, x0, y0, x0 + (x1 - x0) * run, y0 + max(2, px(2)))
            cv.itemconfigure(self.line, state="normal")

    POUR = (0.24, 0.62)  # s: when the water starts to pour in, and how long it takes to reach its level
    FRAME = 1 / 45  # s at least between drawings of the water (each is drawn afresh, in Python)

    def _pour(self, p: float, now: float, y: float) -> None:
        """The water, p of the way in (see poured)."""
        cv = self.canvas
        cv.coords(self.water, self.center[0], y)
        if p <= 0:
            return
        last = self._poured
        if last is not None and (last[0] >= 1 or (p < 1 and now - last[1] < self.FRAME)):
            return
        ts = self.logo_size
        fx.photo(cv, ts, ts, logo.rgba_rows(ts, "water", stops=self.theme.logo_stops, **poured(p)), image=self._water)
        self._poured = (p, now)
        cv.itemconfigure(self.water, state="normal")

    def finish(self) -> None:
        """Done (or skipped): the card goes, and the main window is there."""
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
