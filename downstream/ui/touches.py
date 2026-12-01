"""Small touches, in both looks: colours that fade, windows that arrive, rows that light up when something happens to them,
and the last minute's speed as a little graph. All on the one clock and the one set of timings (fx), so they stop when
movement is turned off; nothing depends on them to be understood.

What they follow: Microsoft's motion guidance (things answer within a tenth of a second, arrive slowing down, and take
no longer than it takes to notice), and WCAG 2.2 (no movement that can't be turned off, nothing that flashes more than
once, and no meaning in colour alone).
"""

from __future__ import annotations

import collections
import tkinter as tk
from tkinter import ttk

from . import fx
from .theme import Theme

ARRIVE = fx.NORMAL  # a dialog or a tip
GLOW = 1100  # a row that just finished, going back to how the others look


def _colour(widget: tk.Misc, option: str) -> str:
    value = str(widget.cget(option))
    return value if value.startswith("#") and len(value) == 7 else ""


class Fading:
    """For a widget made of plain Tk parts: its colours glide to where they should be (see `targets`)."""

    def targets(self) -> dict[tuple[tk.Misc, str], str]:
        """{(part, option): colour}, for how it is now."""
        raise NotImplementedError

    def recolor(self) -> None:
        """At once (the theme changed, say)."""
        fx.clock_for(self).stop((self, "colours"))
        for (part, option), colour in self.targets().items():
            part.configure(**{option: colour})

    def glide(self, ms: float) -> None:
        clock = fx.clock_for(self)
        ends = self.targets()
        starts = {key: _colour(*key) or end for key, end in ends.items()}
        moving = {key: (starts[key], end) for key, end in ends.items() if starts[key] != end}
        if not moving:
            return
        if not clock.enabled:
            self.recolor()
            return

        def step(t: float) -> None:
            for (part, option), (a, b) in moving.items():
                part.configure(**{option: fx.mix(a, b, t)})

        clock.tween((self, "colours"), ms, step, self.recolor, ease=fx.ease_out)


def arrive(win: tk.Toplevel, at: tuple[int, int] | None = None, rise: int = 0) -> None:
    """A window that's about to be shown (at that place) fades in, coming up `rise` pixels."""
    clock = fx.clock_for(win)
    if not clock.enabled:
        return
    try:
        win.attributes("-alpha", 0.0)
    except tk.TclError:
        return

    def step(t: float) -> None:
        win.attributes("-alpha", t)
        if rise and at is not None:
            win.geometry(f"+{at[0]}+{at[1] + round(rise * (1 - t))}")

    def done() -> None:
        win.attributes("-alpha", 1.0)

    clock.tween(("arrive", str(win)), ARRIVE, step, done, ease=fx.ease_out)

    def sure() -> None:  # (whatever happens to the clock, it can't stay unseen)
        try:
            if win.winfo_exists() and float(win.attributes("-alpha")) < 1.0 and not clock.running(("arrive", str(win))):
                win.attributes("-alpha", 1.0)
        except (tk.TclError, ValueError):
            pass

    win.after(ARRIVE + 500, sure)


def appear(clock: fx.Clock, key: object, labels: list[tk.Misc], background: str, colours: dict | None = None,
           ms: float = fx.NORMAL) -> None:
    """Words that have just changed come out of the background. (ttk labels, whose colour is their style's, get it back
    in the end.)"""
    if not clock.enabled or not background.startswith("#"):
        return
    ends, back = {}, {}
    for label in labels:
        own = back[label] = str(label.cget("foreground"))
        if isinstance(label, ttk.Widget) and not own:
            own = str(ttk.Style(label).lookup(str(label.cget("style")) or label.winfo_class(), "foreground"))
        if own.startswith("#") and len(own) == 7:
            ends[label] = own
    if not ends:
        return

    def step(t: float) -> None:
        for label, colour in ends.items():
            label.configure(foreground=fx.mix(background, colour, 0.2 + 0.8 * t))

    def done() -> None:
        for label in ends:
            label.configure(foreground=back[label])

    clock.tween(key, ms, step, done, ease=fx.ease_out)


def contrast(a: str, b: str) -> float:
    """WCAG's, between two colours."""
    def luminance(colour: str) -> float:
        parts = [(v / 255) / 12.92 if v / 255 <= 0.04045 else ((v / 255 + 0.055) / 1.055) ** 2.4 for v in fx.rgb(colour)]
        return 0.2126 * parts[0] + 0.7152 * parts[1] + 0.0722 * parts[2]

    x, y = sorted((luminance(a), luminance(b)))
    return (y + 0.05) / (x + 0.05)


class RowGlow:
    """Rows of the list that something has just happened to light up, and go back to how the others look."""

    def __init__(self, tree: ttk.Treeview, theme: Theme, clock: fx.Clock):
        self.tree, self.theme, self.clock = tree, theme, clock
        self.tags: dict[str, str] = {}  # row: its tag, while it's lit

    def light(self, iid: str, colour: str, text: str = "") -> None:
        """text: what the row's words are in (they have to stay easy to read)."""
        if not self.clock.enabled or not self.tree.exists(iid) or iid in self.tree.selection():
            return
        tag = self.tags[iid] = f"glow-{iid}"
        self.tree.item(iid, tags=(*[t for t in self.tree.item(iid, "tags") if t != tag], tag))
        base = str(ttk.Style(self.tree).lookup(str(self.tree.cget("style")) or "Treeview", "fieldbackground")
                   or self.theme.c["surface"])
        if not base.startswith("#"):
            base = self.theme.c["surface"]
        strength, text = 0.30 if self.theme.dark else 0.24, text or self.theme.c["text"]
        while strength > 0.04 and contrast(text, fx.mix(base, colour, strength)) < 4.5:
            strength -= 0.02

        def step(t: float) -> None:
            self.tree.tag_configure(tag, background=fx.mix(base, colour, strength * (1 - t)))

        self.clock.tween((self, iid), GLOW, step, lambda: self._out(iid), ease=fx.ease_in_out)

    def _out(self, iid: str) -> None:
        tag = self.tags.pop(iid, "")
        if tag and self.tree.exists(iid):
            self.tree.item(iid, tags=[t for t in self.tree.item(iid, "tags") if t != tag])

    def clear(self) -> None:
        for iid in list(self.tags):
            self.clock.stop((self, iid))
            self._out(iid)


class SpeedGraph(tk.Canvas):
    """The last minute's speed, in the status bar: a line with its area filled. Nothing is shown (and no room taken) while
    there's none."""

    SECONDS = 60

    def __init__(self, master, theme: Theme, bg_key: str = "bg"):
        super().__init__(master, width=theme.px(84), height=theme.px(18), highlightthickness=0, bd=0,
                         bg=theme.c[bg_key], cursor="hand2")
        self.theme, self.bg_key = theme, bg_key
        self.samples: collections.deque[float] = collections.deque(maxlen=self.SECONDS)
        self._drawn = None

    @property
    def busy(self) -> bool:
        return any(self.samples)

    def add(self, speed: float) -> None:
        """Once a second."""
        self.samples.append(max(0.0, speed))
        if self.winfo_ismapped():
            self.draw()

    @property
    def top(self) -> float:
        return max(self.samples, default=0.0)

    def points(self, width: int, height: int) -> list[tuple[float, float]]:
        """The line, newest at the right edge."""
        top, n = self.top or 1.0, len(self.samples)
        step = (width - 1) / (self.SECONDS - 1)
        return [(width - 1 - (n - 1 - i) * step, height - 1.5 - (height - 3) * v / top) for i, v in enumerate(self.samples)]

    def draw(self) -> None:
        self.delete("all")
        c, (w, h) = self.theme.c, (int(self.cget("width")), int(self.cget("height")))
        self.configure(bg=c[self.bg_key])
        line = self.points(w, h)
        if len(line) < 2:
            return
        colour = c["grad_b"] if self.theme.modern else c["accent"]
        area = [(line[0][0], h), *line, (line[-1][0], h)]
        if self.theme.modern:  # two tones, as light fading down
            self.create_polygon([x for p in area for x in p], fill=fx.mix(c[self.bg_key], colour, 0.16), width=0)
            low = [(x, h - (h - y) * 0.45) for x, y in line]
            self.create_polygon([x for p in [(low[0][0], h), *low, (low[-1][0], h)] for x in p],
                                fill=fx.mix(c[self.bg_key], colour, 0.26), width=0)
        else:
            self.create_polygon([x for p in area for x in p], fill=fx.mix(c[self.bg_key], colour, 0.22), width=0)
        self.create_line([x for p in line for x in p], fill=colour, width=self.theme.px(1.5) if self.theme.scale > 1 else 1.5,
                         joinstyle="round", smooth=self.theme.modern)
        x, y = line[-1]
        if self.samples[-1]:
            r = max(1.5, self.theme.px(2))
            self.create_oval(x - 2 * r, y - r, x, y + r, fill=colour, width=0)

