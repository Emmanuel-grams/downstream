"""Settings' pages in Modernized: each group of settings on a card of its own, its heading inside, as the EG apps lay out
their settings. A page is built as it always was (a grid: a heading, then its rows, then the next heading...); lay() then
stands a card behind each group's rows, gives them room inside it, and puts what's on the card in the card's colours.

A group starts at a heading (a bold label in the first column) and ends at the next one, or at a separator, which the cards
take the place of. The legacy look (and the retired modern look) keep their pages as they were.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

from . import raised

HEADING = "Bold.TLabel"
# Styles that have a counterpart on a panel already (the buttons' fade on hover knows those: theme.FADE_STYLES).
ON_PANEL = {"TButton": "Surface.TButton", "Accent.TButton": "Surface.Accent.TButton", "Danger.TButton": "Surface.Danger.TButton",
            "TLabel": "Surface.TLabel", "Muted.TLabel": "SurfaceMuted.TLabel", "Small.TLabel": "SurfaceSmall.TLabel",
            "Bold.TLabel": "SurfaceBold.TLabel", "TFrame": "Surface.TFrame"}
# What a style can have in the window's colour, that on a card is the card's.
OPTIONS = ("background", "bordercolor", "lightcolor", "darkcolor", "fieldbackground", "focuscolor")


def _two(value) -> tuple[int, int]:
    """A grid's padx or pady, as (before, after)."""
    parts = list(value) if isinstance(value, (tuple, list)) else str(value).split()
    v = [int(float(str(p))) for p in parts] or [0]
    return v[0], v[-1]


class _Card(tk.Canvas):
    """The card itself: a rounded panel with a hairline round it, filling its place in the grid."""

    def __init__(self, master, theme):
        # (asking for no room of its own: a grid shares what a widget asks for over the rows it spans)
        super().__init__(master, width=1, height=1, bg=theme.c["bg"], highlightthickness=0, bd=0, takefocus=0)
        self.theme = theme
        self.panel = raised.Raised(self, theme)
        self.bind("<Configure>", lambda e: self._draw(e.width, e.height))
        theme.on_change(self._recolour)
        self.bind("<Destroy>", lambda e: theme.off_change(self._recolour) if e.widget is self else None, add="+")

    def _draw(self, width: int, height: int) -> None:
        self.delete("all")
        if width > 4 and height > 4:
            self.panel.draw(self, 1, 1, width - 1, height - 1)

    def _recolour(self) -> None:  # (the theme changed while the page was open: Windows went dark, say)
        self.configure(bg=self.theme.c["bg"])
        self.panel = raised.Raised(self, self.theme)
        self._draw(self.winfo_width(), self.winfo_height())


def lay(theme, page) -> list[tk.Canvas]:
    """Stand the page's groups on cards (Modernized only); returns the cards."""
    if theme is None or not getattr(theme, "modernized", False) or page.pack_slaves() or page.place_slaves():
        return []
    slaves = page.grid_slaves()
    if not slaves:
        return []
    if len(slaves) == 1 and isinstance(slaves[0], ttk.Frame) and str(slaves[0].cget("style")) in ("", "TFrame"):
        return lay(theme, slaves[0])  # (a page built in a frame of its own: its groups are in there)
    info = {w: w.grid_info() for w in slaves}
    columns = page.grid_size()[0]
    rows: dict[int, list] = {}
    for w, i in info.items():
        rows.setdefault(int(i["row"]), []).append(w)
    heads = {r for r, ws in rows.items() if any(
        isinstance(w, ttk.Label) and str(w.cget("style")) == HEADING and int(info[w]["column"]) == 0 for w in ws)}
    breaks = {r for r, ws in rows.items() if all(isinstance(w, ttk.Separator) for w in ws)}
    groups: list[list[int]] = []
    current: list[int] = []
    for r in sorted(rows):
        if r in breaks:
            for w in rows[r]:
                w.grid_remove()
            if current:
                groups.append(current)
                current = []
            continue
        if r in heads and current:
            groups.append(current)
            current = []
        current.append(r)
    if current:
        groups.append(current)

    px = theme.px
    across, down, gap = px(14), px(8), px(10)
    cards = []
    for n, group in enumerate(groups):
        first, members = group[0], [w for r in group for w in rows[r]]
        last = max(int(info[w]["row"]) + int(info[w]["rowspan"]) - 1 for w in members)
        above = gap if n else 0
        card = _Card(page, theme)
        card.grid(row=first, column=0, rowspan=last - first + 1, columnspan=columns, sticky="nsew", pady=(above, 0))
        card.tk.call("lower", card._w)  # (behind the rows: not Canvas.lower, which lowers what's drawn on it)
        cards.append(card)
        for w in members:
            i = info[w]
            column, span = int(i["column"]), int(i["columnspan"])
            start = int(i["row"])
            (left, right), (top, bottom) = _two(i["padx"]), _two(i["pady"])
            if column == 0:
                left += across
            if column + span >= columns:
                right += across
            if start == first:  # (a heading's own room above was the gap between groups: the card's now)
                top = above + down + (0 if first in heads else top)
            if start + int(i["rowspan"]) - 1 == last:
                bottom += down
            w.grid_configure(padx=(left, right), pady=(top, bottom))
            on_card(theme, w)
    return cards


def on_card(theme, widget) -> None:
    """Put a widget, and what's in it, in a card's colours: where it had the window's, the card's."""
    c = theme.c
    bg, card = c["bg"], c["surface"]
    if isinstance(widget, ttk.Widget):
        widget.configure(style=card_style(theme, str(widget.cget("style")) or widget.winfo_class()))
        _keep_on_card(theme, widget)
    else:
        for option in ("bg", "highlightbackground"):
            try:
                if str(widget.cget(option)).lower() == bg:
                    widget.configure(**{option: card})
                    _following(theme)["widgets"].append((widget, option))
            except tk.TclError:
                pass
    for child in widget.winfo_children():
        if not isinstance(child, tk.Toplevel):
            on_card(theme, child)


def card_style(theme, style: str) -> str:
    """The style to use on a card for what would have `style` elsewhere."""
    if style.startswith(("Card.", "Surface")):
        return style
    new = ON_PANEL.get(style)
    if new is None:
        new = "Card." + style
        _card_style(theme, style, new)
        _following(theme)["styles"][style] = new
    return new


def _following(theme) -> dict:
    """What's been put in a card's colours, to put in the new ones when the theme changes while it's open."""
    kept = theme.__dict__.get("_on_cards")
    if kept is None:
        kept = theme._on_cards = {"styles": {}, "widgets": []}

        def changed():
            for style, new in kept["styles"].items():
                _card_style(theme, style, new)
            for widget, option in list(kept["widgets"]):
                try:
                    widget.configure(**{option: theme.c["surface"]})
                except tk.TclError:  # (gone with its window)
                    kept["widgets"].remove((widget, option))

        theme.on_change(changed)
    return kept


def _keep_on_card(theme, widget) -> None:
    """A widget given another style later (a status that turns to a warning, say) gets the card's kind of it."""
    if "configure" in widget.__dict__:
        return
    plain = type(widget).configure

    def configure(cnf=None, **kw):
        if isinstance(cnf, dict) and "style" in cnf:
            cnf = {**cnf, "style": card_style(theme, str(cnf["style"]))}
        if "style" in kw:
            kw["style"] = card_style(theme, str(kw["style"]))
        return plain(widget, cnf, **kw)

    widget.configure = widget.config = configure


def _card_style(theme, style: str, new: str) -> None:
    """A style like `style`, with the card's colour wherever it has the window's (and so in each of its states)."""
    s = ttk.Style(theme.root)
    bg, card = theme.c["bg"], theme.c["surface"]
    for option in OPTIONS:
        value = str(s.lookup(style, option))
        if value:  # (each time from the style it's like, so a theme changed since leaves nothing behind)
            s.configure(new, **{option: card if value.lower() == bg else value})
        states = s.map(style, option)
        s.map(new, **{option: [(*spec[:-1], card if str(spec[-1]).lower() == bg else spec[-1]) for spec in states]})

