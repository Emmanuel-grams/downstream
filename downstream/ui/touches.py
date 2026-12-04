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
        if not moving:  # (there already: a glide that hadn't begun, towards what it was before, mustn't carry on)
            clock.stop((self, "colours"))
            return
        if not clock.enabled:
            self.recolor()
            return

        def step(t: float) -> None:
            for (part, option), (a, b) in moving.items():
                part.configure(**{option: fx.mix(a, b, t)})

        clock.tween((self, "colours"), ms, step, self.recolor, ease=fx.ease_out)


# ---- lit while the pointer is over it

_lit: dict[str, tuple[frozenset, object]] = {}  # widget -> (its parts, what puts it out)


def lit(widget: tk.Misc, parts, out) -> None:
    """`widget` is lit while the pointer is over it (over any of `parts`); `out()` puts it out. Tk doesn't always say
    when the pointer has left: a menu or a dialog that opens from a click takes the pointer, and when it gives it back
    elsewhere nothing is said. So the next movement, press or change of focus anywhere in the program that isn't over
    it puts it out too."""
    root = widget._root()
    if not root.__dict__.get("_ds_lit"):
        root._ds_lit = True
        for sequence in ("<Motion>", "<Enter>", "<ButtonPress>"):
            root.bind_all(sequence, _pointer_moved, add="+")
        root.bind_all("<FocusIn>", _focus_moved, add="+")
    _lit[str(widget)] = (frozenset(str(p) for p in parts), out)


def unlit(widget: tk.Misc) -> None:
    _lit.pop(str(widget), None)


def _put_out(under: str) -> None:
    for key, (parts, out) in list(_lit.items()):
        if under not in parts:
            _lit.pop(key, None)
            try:
                out()
            except tk.TclError:  # (gone)
                pass


def _pointer_moved(event) -> None:
    if _lit:
        _put_out(str(event.widget))


def _focus_moved(event) -> None:
    if not _lit:
        return
    try:  # (where the pointer is: the window that took the focus may not be under it)
        w = event.widget if isinstance(event.widget, tk.Misc) else None
        if w is None:
            return
        x, y = w.winfo_pointerxy()
        under = str(w.tk.call("winfo", "containing", x, y))
    except tk.TclError:
        under = ""
    _put_out(under)


def arrive(win: tk.Toplevel, at: tuple[int, int] | None = None, rise: int = 0, ms: float = ARRIVE,
           ease=fx.ease_out) -> None:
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

    clock.tween(("arrive", str(win)), ms, step, done, ease=ease)

    def sure() -> None:  # (whatever happens to the clock, it can't stay unseen)
        try:
            if win.winfo_exists() and float(win.attributes("-alpha")) < 1.0 and not clock.running(("arrive", str(win))):
                win.attributes("-alpha", 1.0)
        except (tk.TclError, ValueError):
            pass

    win.after(round(ms) + 500, sure)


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


class RowDrag:
    """Rows dragged up or down the list, to put them in another order. A line shows where they'd go; Esc lets them be."""

    def __init__(self, tree, theme: Theme, why_not, dropped):
        """why_not(): why they can't be put in another order just now ("" if they can). dropped(rows, the one they go before,
        or None)."""
        self.tree, self.theme, self.why_not, self.dropped = tree, theme, why_not, dropped
        self.rows: tuple = ()
        self.before: str | None = None
        self.dragging = self._refused = False
        self._at: tuple[int, int] | None = None
        self._alone: str | None = None  # the row that's selected on its own if it turns out to be a click
        self._line = None
        self._scroll = None
        tree.bind("<ButtonPress-1>", self._press, add="+")
        tree.bind("<B1-Motion>", self._move, add="+")
        tree.bind("<ButtonRelease-1>", self._release, add="+")
        tree.bind("<Escape>", lambda e: self.stop(), add="+")
        tree.bind("<Destroy>", lambda e: self.stop(), add="+")

    def _press(self, e):
        self.stop()
        row = self.tree.identify_row(e.y)
        if not row or self.tree.identify_region(e.x, e.y) not in ("tree", "cell") or e.state & 0x5:  # (Ctrl or Shift select)
            return None
        self._at = (e.x, e.y)
        if row in self.tree.selection() and len(self.tree.selection()) > 1:
            self._alone = row  # (what's selected stays, to be dragged together)
            self.tree.focus(row)
            self.tree.focus_set()
            return "break"
        return None

    def _move(self, e):
        if self._at is None or self._refused:
            return None
        if not self.dragging:
            if abs(e.y - self._at[1]) < self.theme.px(6):
                return None
            self.rows = self.tree.selection()
            if not self.rows or self.why_not(True):
                self._refused = True
                return None
            self.dragging = True
            self._line = tk.Frame(self.tree, height=max(2, self.theme.px(2)), bg=self.theme.c.get("link", self.theme.c["accent"]))
            self.tree.configure(cursor="sb_v_double_arrow")
        self._show(e.y)
        self._edge(e.y)
        return "break"

    def _show(self, y: int) -> None:
        """Where they'd go for the pointer there."""
        shown = [(row, box) for row in self.tree.get_children() if (box := self.tree.bbox(row))]
        if not shown:
            return
        for row, (x, top, w, h) in shown:
            if y < top + h / 2:
                self.before, at = row, top
                break
        else:
            row, (x, top, w, h) = shown[-1]
            self.before, at = self.tree.next(row) or None, top + h
        self._line.place(x=0, y=at - 1, relwidth=1)
        self._line.lift()

    def _edge(self, y: int) -> None:
        """Held near an edge, the list scrolls."""
        first = next((box for row in self.tree.get_children() if (box := self.tree.bbox(row))), None)
        near, height = self.theme.px(22), self.tree.winfo_height()
        by = -1 if first and y < first[1] + near and self.tree.yview()[0] > 0 else 1 if y > height - near and self.tree.yview()[1] < 1 else 0
        if self._scroll is not None:
            self.tree.after_cancel(self._scroll)
            self._scroll = None
        if by:
            self.tree.yview_scroll(by, "units")
            self._show(y)
            self._scroll = self.tree.after(90, lambda: self.dragging and self._edge(y))

    def _release(self, e):
        rows, before, dragged, alone = self.rows, self.before, self.dragging, self._alone
        self.stop()
        if dragged:
            self.dropped(rows, before)
            return "break"
        if alone and self.tree.exists(alone):
            self.tree.selection_set(alone)
        return None

    def stop(self) -> None:
        self._at, self._alone, self.rows, self.before = None, None, (), None
        self.dragging = self._refused = False
        try:
            if self._scroll is not None:
                self.tree.after_cancel(self._scroll)
            if self._line is not None:
                self._line.destroy()
                self.tree.configure(cursor="")
        except tk.TclError:
            pass
        self._line = self._scroll = None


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
        colour = c["grad_b"] if self.theme.modern else c["bar_done"] if self.theme.modernized else c["accent"]  # (3:1 or more)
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

