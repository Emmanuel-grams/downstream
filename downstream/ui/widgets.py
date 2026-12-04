"""Custom widgets: flat tool buttons, the ☰ menu, sidebar items, the segment map, toasts, dialogs.

The menus themselves are in menus.py.
"""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk
from typing import Callable

from .. import i18n, winapi
from .images import app_icon  # noqa: F401 - re-exported for main_window
from .menus import PopupMenu
from .theme import Theme
from . import fx, motion
from .touches import Fading, arrive, lit, unlit

# --------------------------------------------------------------------------- tooltip


class Tooltip:
    def __init__(self, widget, text: str | Callable[[], str], theme: Theme, delay: int = 600, beside: bool = False):
        self.widget, self.text, self.theme, self.delay = widget, text, theme, delay
        self.beside = beside  # to the right of the widget, its middle level with the widget's (the folded sidebar's)
        self._after = None
        self._tip = None
        widget.bind("<Enter>", self._schedule, add="+")
        widget.bind("<Leave>", self._hide, add="+")
        widget.bind("<ButtonPress>", self._hide, add="+")

    def _schedule(self, _e=None):
        self._cancel()
        self._after = self.widget.after(self.delay, self._show)

    def _cancel(self):
        if self._after:
            self.widget.after_cancel(self._after)
            self._after = None

    def _show(self):
        text = self.text() if callable(self.text) else self.text
        if not text:
            return
        c = self.theme.c
        self._tip = tk.Toplevel(self.widget)
        self._tip.wm_overrideredirect(True)
        self._tip.attributes("-topmost", True)
        arrive(self._tip)
        label = tk.Label(self._tip, text=text, bg=c["surface2"], fg=c["text"], font=self.theme.fonts["small"],
                         padx=self.theme.px(8), pady=self.theme.px(4), highlightthickness=1,
                         highlightbackground=c["border"], justify="left", wraplength=self.theme.px(520))
        label.pack()
        if self.beside:
            self._tip.update_idletasks()
            x = self.widget.winfo_rootx() + self.widget.winfo_width() + self.theme.px(6)
            y = self.widget.winfo_rooty() + (self.widget.winfo_height() - self._tip.winfo_reqheight()) // 2
        else:
            x = self.widget.winfo_rootx() + self.theme.px(4)
            y = self.widget.winfo_rooty() + self.widget.winfo_height() + self.theme.px(4)
        self._tip.wm_geometry(f"+{x}+{y}")

    def _hide(self, _e=None):
        self._cancel()
        if self._tip is not None:
            self._tip.destroy()
            self._tip = None


# --------------------------------------------------------------------------- toolbar button


class ToolButton(Fading, tk.Frame):
    """A flat toolbar button: an icon with a short caption beside it (or the icon alone), with hover, pressed,
    held (its menu is open) and disabled states."""

    def __init__(self, master, theme: Theme, glyph: str, text: str, command: Callable, tooltip: str | Callable[[], str] = "",
                 bg_key: str = "bg", caption: bool = True):
        super().__init__(master, cursor="hand2")
        self.theme, self.command, self.bg_key = theme, command, bg_key
        self._enabled = True
        self._hover = self._down = self._held = False
        px = theme.px
        self.icon = tk.Label(self, text=theme.glyph(glyph), font=theme.fonts["icon_small"])
        self.caption = tk.Label(self, text=text, font=theme.fonts["base"])
        self.has_caption = caption and bool(text)
        self.icon.pack(side="left", padx=px(10) if not self.has_caption else (px(10), px(6)), pady=px(7))
        self.captioned = False
        self.show_caption(self.has_caption)
        for w in (self, self.icon, self.caption):
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)
            w.bind("<ButtonPress-1>", self._press)
            w.bind("<ButtonRelease-1>", self._click)
        if tooltip:
            Tooltip(self, tooltip, theme)
        theme.on_change(self.recolor)
        self.recolor()

    def show_caption(self, on: bool) -> None:
        """With its caption, or the icon alone (the toolbar makes room so in a narrow window)."""
        on = on and self.has_caption
        if on == self.captioned:
            return
        self.captioned = on
        px = self.theme.px
        if on:
            self.icon.pack_configure(padx=(px(10), px(6)))
            self.caption.pack(side="left", padx=(0, px(12)), pady=px(7))
        else:
            self.caption.pack_forget()
            self.icon.pack_configure(padx=px(10))

    def set_glyph(self, glyph: str, text: str | None = None):
        self.icon.configure(text=self.theme.glyph(glyph))
        if text is not None:
            self.caption.configure(text=text)

    def set_enabled(self, enabled: bool):
        if enabled != self._enabled:
            self._enabled = enabled
            self.configure(cursor="hand2" if enabled else "arrow")
            self.recolor()

    def set_held(self, held: bool):
        """Lit while the menu it opened is open."""
        if held != self._held:
            self._held = held
            self.glide(fx.FAST if held else fx.NORMAL)

    def targets(self):
        c = self.theme.c
        lit = (self._hover or self._held) and self._enabled
        bg = c["hover"] if lit else c[self.bg_key]
        if (self._down or self._held) and self._enabled:
            bg = fx.mix(bg, c["accent"], 0.18)
        fg = c["text"] if self._enabled else c["faint"]
        icon_fg = c["accent"] if lit else fg
        return {(self, "bg"): bg, (self.icon, "bg"): bg, (self.icon, "fg"): icon_fg, (self.caption, "bg"): bg,
                (self.caption, "fg"): fg}

    def _enter(self, _e):
        self._hover = True
        lit(self, (self, self.icon, self.caption), self._out)  # (out again even if Tk doesn't say the pointer left)
        self.glide(fx.FAST)

    def _leave(self, e):
        x, y = self.winfo_pointerxy()
        if self.winfo_containing(x, y) in (self, self.icon, self.caption):
            return
        unlit(self)
        self._out()

    def _out(self):
        if self._hover or self._down:
            self._hover = self._down = False
            self.glide(fx.SLOW)

    def _press(self, _e):
        self._down = True
        self.glide(fx.FAST)

    def _click(self, _e):
        self._down = False
        self.glide(fx.NORMAL)
        if self._enabled:
            self.command()


# --------------------------------------------------------------------------- the menu


class MainMenu:
    """The window's menus (File, Downloads, View, Tools, Help), each a submenu of one menu behind the ☰ button at the
    top left. The button or F10 opens it; Alt and a menu's letter (Alt+F) opens it at that menu, as a menu bar would.
    (Drawn by menus.py in the app's colours: Windows draws its own menu bar light.)"""

    def __init__(self, window: tk.Misc, theme: Theme, anchor: Callable[[], tuple[int, int, int]] | None = None):
        self.window = window.winfo_toplevel()
        self.theme = theme
        # Where it opens: (x, y) of its top-left corner on screen, and the top of the button (where it ends if it
        # has to open upwards).
        self.anchor = anchor
        self.button = None  # the ☰ button (it's lit while the menu is open): anything with set_held()
        self.menus: list[tuple[str, int, Callable[[PopupMenu], None]]] = []  # (title, its letter, what fills it)
        self._keys: list[str] = []  # the window's bindings, taken away with the menu
        self._open: PopupMenu | None = None
        for sequence in ("<F10>",):
            self._bind(sequence, lambda e: self.post(keyboard=True))

    def _bind(self, sequence: str, handler) -> bool:
        try:
            self.window.bind(sequence, lambda e: (handler(e), "break")[1], add="+")
        except tk.TclError:  # a letter Tk has no key name for
            return False
        self._keys.append(sequence)
        return True

    def add(self, label: str, builder: Callable[[PopupMenu], None], underline: int = 0) -> None:
        # A translated title can choose its letter with & ("&Datei"); otherwise it's the first letter (or digit) from
        # `underline` on.
        if 0 <= label.find("&") < len(label) - 1:
            underline = label.find("&")
            label = label.replace("&", "", 1)
        letters = [i for i, ch in enumerate(label) if ch.isalnum() and i >= underline]
        letter = letters[0] if letters else -1
        index = len(self.menus)
        self.menus.append((label, letter, builder))
        if letter >= 0:
            self._bind(f"<Alt-{label[letter].lower()}>", lambda e, i=index: self.post(i, keyboard=True))

    @property
    def titles(self) -> list[str]:
        return [title for title, _, _ in self.menus]

    @property
    def posted(self) -> bool:
        return self._open is not None and self._open.posted

    def build(self) -> PopupMenu:
        menu = self.theme.make_menu(self.window)
        for title, letter, builder in self.menus:
            sub = self.theme.make_menu(menu)
            builder(sub)
            menu.add_cascade(label=title, menu=sub, accelerator=f"Alt+{title[letter].upper()}" if letter >= 0 else "")
        return menu

    def post(self, index: int | None = None, keyboard: bool = False) -> None:
        """Open it (at menu `index`, if given). From the keyboard, its first item is lit."""
        if self._open is not None:
            self._open.unpost()
        menu = self.build()
        menu.on_close = lambda: self._closed(menu)
        self._open = menu
        if self.anchor is not None:
            x, y, above = self.anchor()
        else:
            x, y = self.window.winfo_rootx(), self.window.winfo_rooty()
            above = y
        if self.button is not None:
            self.button.set_held(True)
        menu.popup(x, y, above=above, select_first=keyboard and index is None, open_index=index)

    def _closed(self, menu: PopupMenu) -> None:
        menu.on_close = None
        if self._open is menu:
            self._open = None
            if self.button is not None:
                try:
                    self.button.set_held(False)
                except tk.TclError:
                    pass

    def destroy(self) -> None:
        if self._open is not None:
            self._open.unpost()
        for sequence in self._keys:
            try:
                self.window.unbind(sequence)
            except tk.TclError:
                pass
        self._keys = []


# --------------------------------------------------------------------------- sidebar


class SidebarItem(Fading, tk.Frame):
    def __init__(self, master, theme: Theme, key: str, glyph: str, text: str, on_select: Callable[[str], None],
                 folded: bool = False):
        super().__init__(master, cursor="hand2")
        self.theme, self.key, self.on_select = theme, key, on_select
        self.text, self.folded = text, folded
        self.selected = False
        self._hover = False
        self.slid = False  # its list has a bar that slides to the one chosen (side_slider): its own stays plain
        self.shown = 1.0  # how much its name and number show (0 → 1 as they fade in)
        px = theme.px
        self.bar = tk.Frame(self, width=px(3))
        self.bar.pack(side="left", fill="y")
        self.icon = tk.Label(self, text=theme.glyph(glyph), font=theme.fonts["icon_small"], width=2)
        self.label = tk.Label(self, text=text, font=theme.fonts["base"], anchor="w")
        self.count = tk.Label(self, text="", font=theme.fonts["small"])
        if folded:  # the icon alone, in the middle; its name and number in a tip beside it
            self.icon.pack(side="left", fill="x", expand=True, padx=(0, px(3)), pady=px(6))
            Tooltip(self, self.said, theme, delay=300, beside=True)
        else:
            self.icon.pack(side="left", padx=(px(10), px(6)), pady=px(6))
            self.label.pack(side="left", fill="x", expand=True)
            self.count.pack(side="right", padx=(0, px(12)))
        for w in (self, self.icon, self.label, self.count, self.bar):
            w.bind("<Button-1>", lambda e: self.on_select(self.key))
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)
        theme.on_change(self.recolor)
        self.recolor()

    def _enter(self, _e):
        self._hover = True
        lit(self, (self, self.icon, self.label, self.count, self.bar), self._out)
        self.glide(fx.FAST)

    def _leave(self, _e):
        x, y = self.winfo_pointerxy()
        if self.winfo_containing(x, y) in (self, self.icon, self.label, self.count, self.bar):
            return
        unlit(self)
        self._out()

    def _out(self):
        if self._hover:
            self._hover = False
            self.glide(fx.SLOW)

    def set_selected(self, selected: bool):
        if selected == self.selected:  # (a font set again lays the sidebar out again, for nothing)
            return
        self.selected = selected
        self.label.configure(font=self.theme.fonts["bold" if selected else "base"])
        self.glide(fx.NORMAL)

    def set_count(self, n: int):
        text = str(n) if n else ""
        if self.count.cget("text") != text:
            self.count.configure(text=text)

    def said(self) -> str:
        """Its name, and how many there are (the folded sidebar's tip)."""
        n = self.count.cget("text")
        return f"{self.text} ({n})" if n else self.text

    def set_shown(self, shown: float):
        """Fade its name and number in or out (as the sidebar folds and unfolds): their colours alone, each frame."""
        self.shown = shown
        for (part, option), colour in self.targets().items():
            if part in (self.label, self.count) and option == "fg":
                part.configure(fg=colour)

    def targets(self):
        c = self.theme.c
        bg = c["select_side"] if self.selected else (c["hover"] if self._hover else c["surface"])
        text, muted = (fx.mix(bg, c[k], self.shown) if self.shown < 1 else c[k] for k in ("text", "muted"))
        return {(self, "bg"): bg, (self.bar, "bg"): c["accent"] if self.selected and not self.slid else bg, (self.icon, "bg"): bg,
                (self.icon, "fg"): c.get("link", c["accent"]) if self.selected else c["muted"], (self.label, "bg"): bg,
                (self.label, "fg"): text, (self.count, "bg"): bg, (self.count, "fg"): muted}

    def recolor(self):
        self.label.configure(font=self.theme.fonts["bold" if self.selected else "base"])
        super().recolor()


class _NavRow:
    """One page in a SideNav: where it is, what's drawn for it, and the colours it has now."""

    def __init__(self, key: str, glyph: str, text: str):
        self.key, self.glyph, self.text = key, glyph, text
        self.selected = False
        self.y = self.h = 0
        self.fill = self.rect = self.icon = self.label = None
        self.colours: dict[str, str] = {}  # part -> the colour it has now (rect, icon, label)


class SideNav(tk.Canvas):
    """Pages to choose from, one under another (Settings'), in the manner of the sidebar's rows (SidebarItem), with a
    bar that slides to the page chosen. (The retired modern look's is modern.ModernSidebar, which answers the same.)

    Drawn on one canvas, where each row the size and in the places a SidebarItem's parts have: fifteen rows of
    widgets of their own were seventy-five windows, and Settings opened that much slower."""

    def __init__(self, master, theme: Theme, items: list[tuple[str, str, str]], on_select: Callable[[str], None],
                 width: int):
        super().__init__(master, width=width, height=1, bg=theme.c["surface"], highlightthickness=0, bd=0,
                         takefocus=0)
        self.theme, self.on_select, self.current = theme, on_select, None
        self.rows = [_NavRow(*item) for item in items]
        self.items: dict[str, _NavRow] = {row.key: row for row in self.rows}
        self._hover: _NavRow | None = None
        self._draw()
        px = theme.px
        pill = px(16) if theme.modernized else 0  # (a short pill in Modernized, the row's height in the legacy look)

        def where(key: str):
            row = self.items.get(key)
            if row is None:
                return None
            return (row.y + (row.h - pill) // 2, pill) if pill and row.h > pill else (row.y, row.h)

        self.slider = motion.Slider(self, theme.c["accent"], px(3), where)
        self.bind("<Motion>", lambda e: self._hover_to(self._row_at(e.y)))
        self.bind("<Leave>", lambda e: self._hover_to(None))
        self.bind("<Button-1>", self._click)
        theme.on_change(self._recolour)
        self.bind("<Destroy>", lambda e: e.widget is self and (theme.off_change(self._recolour), unlit(self)), add="+")

    # ---- measures: a SidebarItem's (a bar; its icon, two letters wide; its name; packed in a row), worked out as Tk would
    def _measures(self) -> dict:
        f, px = self.theme.fonts, self.theme.px
        # (A label's size as Tk works it out, read from one never shown, so never a window of its own.)
        probe = tk.Label(self, font=f["icon_small"], width=2)
        inset = int(str(probe.cget("bd"))) + int(str(probe.cget("highlightthickness")))
        padx, pady = int(str(probe.cget("padx"))), int(str(probe.cget("pady")))
        icon_w, icon_h = probe.winfo_reqwidth(), probe.winfo_reqheight()
        probe.destroy()
        return {"inset": inset, "padx": padx, "pady": pady, "bar": px(3), "gap": px(6), "icon_pad": px(10),
                "icon_w": icon_w, "icon_h": icon_h,
                "count_h": f["small"].metrics("linespace") + 2 * (inset + pady)}

    def _draw(self) -> None:
        self.delete("all")
        self._m = self._measures()
        for row in self.rows:
            row.rect = self.create_rectangle(0, 0, 0, 0, width=0)
            row.icon = self.create_text(0, 0, text=self.theme.glyph(row.glyph), font=self.theme.fonts["icon_small"],
                                        anchor="nw")
            row.label = self.create_text(0, 0, text=row.text, anchor="nw")
            row.colours = {}
            self._paint(row, now=True)
        self._layout()

    def _font(self, row: _NavRow):
        return self.theme.fonts["bold" if row.selected else "base"]

    def _layout(self) -> None:
        m, width, y = self._m, int(str(self.cget("width"))), 0
        pad = self.theme.px(6)
        for row in self.rows:
            font = self._font(row)
            label_h = font.metrics("linespace") + 2 * (m["inset"] + m["pady"])
            h = max(m["icon_h"] + 2 * pad, label_h, m["count_h"])
            row.y, row.h = y, h
            icon_x = m["bar"] + m["icon_pad"]
            glyph = self.theme.fonts["icon_small"].measure(self.itemcget(row.icon, "text"))
            self.coords(row.rect, 0, y, width, y + h)
            self.coords(row.icon, icon_x + (m["icon_w"] - glyph - 2 * m["inset"]) // 2 + m["inset"],
                        y + pad + (h - 2 * pad - m["icon_h"]) // 2 + m["inset"] + m["pady"])
            self.coords(row.label, icon_x + m["icon_w"] + m["gap"] + m["inset"] + m["padx"],
                        y + (h - label_h) // 2 + m["inset"] + m["pady"])
            self.itemconfigure(row.label, font=font)
            y += h
        if int(str(self.cget("height"))) != y:
            self.configure(height=y)

    # ---- colours: a SidebarItem's, gliding as its did
    def _targets(self, row: _NavRow) -> dict[str, str]:
        c = self.theme.c
        bg = c["select_side"] if row.selected else (c["hover"] if row is self._hover else c["surface"])
        return {"rect": bg, "icon": c.get("link", c["accent"]) if row.selected else c["muted"], "label": c["text"]}

    def _set(self, row: _NavRow, colours: dict[str, str]) -> None:
        for part, colour in colours.items():
            if row.colours.get(part) != colour:
                row.colours[part] = colour
                self.itemconfigure(getattr(row, part), fill=colour)

    def _paint(self, row: _NavRow, ms: float = 0, now: bool = False) -> None:
        ends, clock = self._targets(row), fx.clock_for(self)
        if now or not ms or not clock.enabled or not row.colours:
            clock.stop((self, row.key))
            self._set(row, ends)
            return
        starts = {part: row.colours.get(part, end) for part, end in ends.items()}
        moving = {part: (starts[part], end) for part, end in ends.items() if starts[part] != end}
        if not moving:  # (there already: a glide that hadn't begun, towards what it was before, mustn't carry on)
            clock.stop((self, row.key))
            return
        clock.tween((self, row.key), ms, lambda t: self._set(row, {
            part: fx.mix(a, b, t) for part, (a, b) in moving.items()}), lambda: self._set(row, ends), ease=fx.ease_out)

    def _recolour(self) -> None:  # (the theme changed while it's open: the colours, and the letters' size with them)
        self.configure(bg=self.theme.c["surface"])
        for row in self.rows:
            self._paint(row, now=True)
        self._m = self._measures()
        self._layout()
        self.slider.recolor(self.theme.c["accent"])
        self.slider.follow()

    # ---- the pointer
    def _row_at(self, y: int) -> _NavRow | None:
        return next((row for row in self.rows if row.y <= y < row.y + row.h), None)

    def _hover_to(self, row: _NavRow | None) -> None:
        if row is self._hover:
            return
        old, self._hover = self._hover, row
        if row is None:
            unlit(self)
        else:  # (out again even if Tk doesn't say the pointer left)
            lit(self, (self,), lambda: self._hover_to(None))
        self.configure(cursor="hand2" if row is not None else "")
        if old is not None:
            self._paint(old, fx.SLOW)
        if row is not None:
            self._paint(row, fx.FAST)

    def _click(self, event) -> None:
        row = self._row_at(event.y)
        if row is not None:
            self.on_select(row.key)

    def select(self, key: str) -> None:
        changed = False
        for row in self.rows:
            if row.selected != (row.key == key):
                row.selected = row.key == key
                changed = True
                self._paint(row, fx.NORMAL)
        if changed:
            self._layout()  # (the chosen one's name is bold)
        self.current = key
        self.slider.show(key)


def side_slider(host: tk.Misc, theme: Theme, items: dict) -> motion.Slider:
    """The bar beside the page chosen in a side list, which slides to the next one chosen (Keyrondo's): a short pill in
    Modernized, the row's height in the legacy look. `items`: the list's SidebarItems, laid in `host` itself."""
    px = theme.px
    pill = px(16) if theme.modernized else 0

    def where(key: str):
        item = items.get(key)
        try:
            if item is None or not item.winfo_manager() or item.winfo_height() <= 1:
                return None  # (not laid out yet: its <Configure> brings the bar, see below)
            y, h = item.winfo_y(), item.winfo_height()
        except tk.TclError:
            return None
        return (y + (h - pill) // 2, pill) if pill and h > pill else (y, h)

    slider = motion.Slider(host, theme.c["accent"], px(3), where)
    for item in items.values():
        item.slid = True
        item.recolor()
        item.bind("<Configure>", lambda e: slider.follow(), add="+")  # (laid out, or moved: the bar goes with it)
    theme.on_change(lambda: slider.recolor(theme.c["accent"]))
    return slider


# --------------------------------------------------------------------------- segment map


class SegmentBar(tk.Canvas):
    """Draws which parts of the file are on disk and where each connection is writing."""

    def __init__(self, master, theme: Theme, height: int = 14):
        super().__init__(master, height=theme.px(height), highlightthickness=0, bd=0)
        self.theme = theme
        self._last = None
        theme.on_change(self._recolor)
        self.bind("<Configure>", lambda e: self.redraw(force=True))
        self._data = None
        self._recolor()

    def _recolor(self):
        self.configure(bg=self.theme.c["surface"])
        self.redraw(force=True)

    def update_task(self, task):
        if task is None:
            self._data = None
        else:
            size, segs = task.segment_view()
            self._data = (size, segs, task.status.value)
        self.redraw()

    def redraw(self, force: bool = False):
        key = (self._data, self.winfo_width())
        if not force and key == self._last:
            return
        self._last = key
        self.delete("all")
        w = self.winfo_width()
        h = self.winfo_height()
        if w <= 2:
            return
        c = self.theme.c
        self.create_rectangle(0, 0, w, h, fill=c["bar_bg"], width=0)
        if not self._data:
            return
        size, segs, status = self._data
        if status == "completed":
            self.create_rectangle(0, 0, w, h, fill=c["success"], width=0)
            return
        if not size:
            return
        scale = w / size
        for start, end, pos, active in segs:
            if pos > start:
                x0, x1 = start * scale, pos * scale
                self.create_rectangle(x0, 0, max(x1, x0 + 1), h, fill=c["bar_done"], width=0)
            if active and (end is None or pos <= end):
                x = pos * scale
                self.create_rectangle(x - 1, 0, x + 2, h, fill=c["bar_active"], width=0)
        # thin separators where ranges meet, so the connections are visible
        for start, *_ in segs[1:]:
            x = start * scale
            self.create_line(x, 0, x, h, fill=c["surface"])


# --------------------------------------------------------------------------- toasts


class ToastManager:
    """Small notifications that slide up from the bottom-right corner (or the one chosen), above the taskbar.

    In Modernized they're in the EG apps' style, laid out as Windows 11's own: a panel in the window's colours, rounded by
    Windows with a hairline round it, Downstream's logo and name at the top, an icon tinted by kind beside the title, and
    the actions as buttons along the foot. In the legacy look they're as they always were, in its colours and type. In
    both they come in from the screen's edge, fade quickly away, and those still showing glide into the room one leaves.
    """

    WIDTH = 360  # px at 100 %, in Modernized

    def __init__(self, root: tk.Tk, theme: Theme):
        self.root, self.theme = root, theme
        self.toasts: list[tk.Toplevel] = []
        # Accessibility (Settings > Accessibility):
        self.seconds = 0  # how long they stay: 0 as usual, -1 until closed
        self.still = False  # they appear at once, rather than fade in
        self.speak: Callable[[str, str], None] | None = None  # given the title and message of each
        self.told: Callable[[tk.Toplevel, str, str], None] | None = None  # and its window (see reader.py)
        self.corner = "br"  # where they appear: bottom or top, right or left (Settings > General)
        self.quiet = False  # none while something is full screen

    def show(self, title: str, message: str, kind: str = "info", actions: list[tuple[str, Callable]] | None = None,
             duration: int = 6000):
        if self.quiet and winapi.busy_screen():
            return
        px = self.theme.px
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        try:
            win.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
        win._closing = False

        def act(cb):
            if not win._closing:  # (once: it's fading away)
                self._close(win)
                cb()

        modernized = getattr(self.theme, "modernized", False)
        (self._eg if modernized else self._legacy)(win, title, message, kind, actions or [], act)
        win.update_idletasks()
        width = px(self.WIDTH) if modernized else max(px(340), win.winfo_reqwidth())
        height = win.winfo_reqheight()
        win._size = (width, height)
        win._shown = 1.0 if self.still else 0.0
        win._hover = False
        win._timers = []  # cancelled when it closes
        win.bind("<Enter>", lambda e=None: setattr(win, "_hover", True))
        win.bind("<Leave>", lambda e=None: setattr(win, "_hover", False))
        self.toasts.append(win)
        self._layout()
        win.deiconify()
        if modernized and winapi.rounds_windows():
            winapi.set_round_corners(win)
            winapi.set_window_colors(win, border=self.theme.c["border"])
        self._fade(win, 1.0 if self.still else 0.0)
        if self.seconds > 0:
            duration = max(duration, self.seconds * 1000)
        if self.seconds >= 0:
            win._timers.append(win.after(duration, lambda: self._expire(win)))
        if self.speak is not None:
            self.speak(title, message)
        if self.told is not None:
            self.told(win, title, message)

    def _legacy(self, win, title: str, message: str, kind: str, actions: list, act: Callable) -> None:
        """The legacy look's: square, in its own colours and type, the actions as links."""
        c, px, f = self.theme.legacy, self.theme.px, self.theme.toast_fonts
        frame = tk.Frame(win, bg=c["surface"], highlightthickness=1, highlightbackground=c["border"])
        frame.pack(fill="both", expand=True)
        color = {"success": c["success"], "error": c["danger"], "warning": c["warning"]}.get(kind, c["accent"])
        glyph = {"success": "check", "error": "error", "warning": "warning"}.get(kind, "info")
        tk.Label(frame, text=self.theme.glyph(glyph), font=f["icon"], bg=c["surface"], fg=color).grid(
            row=0, column=0, rowspan=2, sticky="n", padx=(px(14), px(10)), pady=px(14))
        tk.Label(frame, text=title, font=f["bold"], bg=c["surface"], fg=c["text"], anchor="w").grid(
            row=0, column=1, sticky="we", pady=(px(12), 0), padx=(0, px(14)))
        tk.Label(frame, text=message, font=f["base"], bg=c["surface"], fg=c["muted"], anchor="w", justify="left",
                 wraplength=px(270)).grid(row=1, column=1, sticky="we", padx=(0, px(14)), pady=(px(2), px(10)))
        close = tk.Label(frame, text="✕", font=f["small"], bg=c["surface"], fg=c["faint"], cursor="hand2")
        close.grid(row=0, column=2, sticky="ne", padx=(0, px(8)), pady=px(6))
        close.bind("<Button-1>", lambda e=None: self._close(win))
        if actions:
            bar = tk.Frame(frame, bg=c["surface"])
            bar.grid(row=2, column=1, columnspan=2, sticky="w", pady=(0, px(12)))
            for text, cb in actions:
                b = tk.Label(bar, text=text, font=f["bold"], bg=c["surface"], fg=c["accent"], cursor="hand2")
                b.pack(side="left", padx=(0, px(16)))
                b.bind("<Button-1>", lambda e=None, cb=cb: act(cb))
        frame.columnconfigure(1, weight=1)

    def _eg(self, win, title: str, message: str, kind: str, actions: list, act: Callable) -> None:
        """Modernized's, in the EG apps' style and Windows 11's layout (see the class)."""
        theme, c, px, f = self.theme, self.theme.c, self.theme.px, self.theme.fonts
        bg = c["surface"]
        edge = 0 if winapi.rounds_windows() else 1  # (Windows 11 draws the hairline, round the rounded corners)
        frame = tk.Frame(win, bg=bg, highlightthickness=edge, highlightbackground=c["border"],
                         padx=px(16), pady=0)
        frame.pack(fill="both", expand=True)
        frame.columnconfigure(1, weight=1)
        icon, gap = px(16), px(12)
        frame.columnconfigure(0, minsize=icon + gap)

        # whose it is, and the way to close it
        head = tk.Frame(frame, bg=bg)
        head.grid(row=0, column=0, columnspan=2, sticky="we", pady=(px(10), px(8)))
        from .modern import logo_image

        logo = logo_image(win, px(16))
        mark = tk.Label(head, image=logo, bg=bg, bd=0)
        mark.image = logo
        mark.pack(side="left")
        tk.Label(head, text="Downstream", font=f["small"], bg=bg, fg=c["muted"]).pack(side="left", padx=(px(8), 0))
        # (its glyph in line with the text's right edge, the room round it to click in reaching into the margin)
        close = tk.Label(frame, text=theme.glyph("clear"), font=f["icon_tiny"], bg=bg, fg=c["faint"], cursor="hand2",
                         padx=px(8), pady=px(6))
        close.place(in_=head, relx=1.0, x=px(8), rely=0.5, anchor="e")
        close.bind("<Button-1>", lambda e=None: self._close(win))
        close.bind("<Enter>", lambda e=None: close.configure(fg=c["text"]))
        close.bind("<Leave>", lambda e=None: close.configure(fg=c["faint"]))

        # what happened
        color = {"success": c["success"], "error": c["danger"], "warning": c["warning"]}.get(kind, c["accent"])
        glyph = {"success": "check", "error": "error", "warning": "warning"}.get(kind, "info")
        text = px(self.WIDTH) - 2 * px(16) - icon - gap
        tk.Label(frame, text=theme.glyph(glyph), font=f["icon_small"], bg=bg, fg=color, anchor="w").grid(
            row=1, column=0, sticky="nw", pady=(px(1), 0))
        tk.Label(frame, text=title, font=f["bold"], bg=bg, fg=c["text"], anchor="w", justify="left",
                 wraplength=text).grid(row=1, column=1, sticky="we")
        tk.Label(frame, text=message, font=f["base"], bg=bg, fg=c["muted"], anchor="w", justify="left",
                 wraplength=text).grid(row=2, column=1, sticky="we", pady=(px(2), 0))

        # what to do about it: buttons as wide as each other, across the foot
        if actions:
            bar = tk.Frame(frame, bg=bg)
            bar.grid(row=3, column=0, columnspan=2, sticky="we", pady=(px(14), 0))
            for i, (label, cb) in enumerate(actions):
                ttk.Button(bar, text=label, style="Surface.TButton", takefocus=False,
                           command=lambda cb=cb: act(cb)).grid(row=0, column=2 * i, sticky="we")
                bar.columnconfigure(2 * i, weight=1, uniform="action")
                if i:
                    bar.columnconfigure(2 * i - 1, minsize=px(8))  # (the gap between: a column of its own)
        tk.Frame(frame, bg=bg, height=px(16)).grid(row=4, column=0, columnspan=2)

    def _expire(self, win):
        if not win.winfo_exists():
            return
        if win._hover:
            win._timers.append(win.after(1500, lambda: self._expire(win)))
        else:
            self._close(win)

    def _fade(self, win, alpha):
        try:
            if not win.winfo_exists():
                return
            alpha = min(0.97, alpha + 0.12)
            win.attributes("-alpha", alpha)
            win._shown = alpha / 0.97
            at = getattr(win, "_at", None)
            if at is not None:  # (and it comes in the last few pixels from the screen's edge, as in the EG apps)
                win.geometry(f"+{at[0]}+{at[1] + self._rise(win)}")
            if alpha < 0.97:
                win._timers.append(win.after(16, lambda: self._fade(win, alpha)))
        except tk.TclError:
            pass

    def _rise(self, win) -> int:
        """How far it still has to come in (motion.TOAST_RISE as it starts to show, none once it shows)."""
        at, shown = getattr(win, "_at", None), getattr(win, "_shown", 1.0)
        if at is None or self.still or shown >= 1:
            return 0
        return round(at[2] * self.theme.px(motion.TOAST_RISE) * (1 - motion.enter(shown)))

    def _close(self, win, at_once: bool = False):
        """It goes: fading quickly away as it drops back towards the screen's edge (motion.FAST), while those still
        showing glide into the room it leaves. At once with movement kept to a minimum, or when asked."""
        if win in self.toasts:
            self.toasts.remove(win)
        for timer in getattr(win, "_timers", ()):
            try:
                win.after_cancel(timer)
            except tk.TclError:
                pass
        win._timers = []
        self._layout()
        clock = fx.clock_for(self.root)
        try:
            shown = win.winfo_exists() and win.winfo_viewable()
        except tk.TclError:
            shown = False
        if at_once or self.still or not clock.enabled or not shown or getattr(win, "_closing", False):
            clock.stop(("toast-out", str(win)))
            clock.stop(("toast-glide", str(win)))
            try:
                win.destroy()
            except tk.TclError:
                pass
            return
        win._closing = True
        winapi.set_click_through(win)  # (a second click goes to what's under it)
        clock.stop(("toast-glide", str(win)))
        start = float(win.attributes("-alpha"))
        x, y = win.winfo_x(), win.winfo_y()
        drop = self.theme.px(motion.TOAST_RISE) * (getattr(win, "_at", None) or (0, 0, 1))[2]

        def step(t):
            try:
                win.attributes("-alpha", start * (1 - t))
                win.geometry(f"+{x}+{y + round(drop * t)}")
            except tk.TclError:
                pass

        def gone():
            try:
                win.destroy()
            except tk.TclError:
                pass

        clock.tween(("toast-out", str(win)), motion.FAST, step, gone, ease=lambda t: t * t)

    def close_all(self, at_once: bool = True):
        for win in list(self.toasts):
            self._close(win, at_once)

    def _layout(self):
        px = self.theme.px
        area = winapi.work_area()
        left, top, right, bottom = area or (0, 0, self.root.winfo_screenwidth(), self.root.winfo_screenheight() - px(48))
        down, on_left = self.corner.startswith("t"), self.corner.endswith("l")
        y = top + px(12) if down else bottom - px(12)
        for win in reversed(self.toasts[-4:]):
            w, h = win._size
            if not down:
                y -= h
            was = getattr(win, "_at", None)
            win._at = (left + px(12) if on_left else right - w - px(12), y, -1 if down else 1)
            if was is not None and was[:2] != win._at[:2] and getattr(win, "_shown", 0) >= 1:
                self._glide(win, was)
            else:
                win.geometry(f"{w}x{h}+{win._at[0]}+{y + self._rise(win)}")
            y += h + px(8) if down else -px(8)
        for win in self.toasts[:-4]:
            self._close(win)

    def _glide(self, win, was) -> None:
        """From where it is to its new place (win._at), as the EG apps move things (motion.NORMAL, the move curve)."""
        clock = fx.clock_for(self.root)
        now = getattr(win, "_now", None) if clock.running(("toast-glide", str(win))) else None
        x0, y0 = now or was[:2]
        w, h = win._size

        def step(t):
            at = win._at
            win._now = (round(x0 + (at[0] - x0) * t), round(y0 + (at[1] - y0) * t))
            try:
                win.geometry(f"{w}x{h}+{win._now[0]}+{win._now[1]}")
            except tk.TclError:
                pass

        if self.still:
            step(1.0)
            return
        clock.tween(("toast-glide", str(win)), motion.NORMAL, step, ease=motion.move)


# --------------------------------------------------------------------------- dialogs


def make_button(parent, text: str, command: Callable | None = None, style: str = "TButton"):
    """A push button for a dialog. In the modern look its edge reveals the gradient as the pointer comes near
    (modern.RevealButton); in the legacy look, and for link-style buttons, it's ttk's own, as it always was."""
    top = parent.winfo_toplevel()
    theme = getattr(top, "theme", None)
    reveal = getattr(top, "reveal", None)
    if theme is None or reveal is None or not theme.modern or style == "Link.TButton":
        return ttk.Button(parent, text=text, command=command, **({} if style == "TButton" else {"style": style}))
    from . import fx
    from .modern import RevealButton

    return RevealButton(parent, theme, fx.clock_for(top), text, command, accent="Accent" in style,
                        danger="Danger" in style, small="Small" in style, bg_key="bg", reveal=reveal)


def same_width(buttons) -> None:
    """Buttons that stand under one another, as wide as the widest. (ttk's stretch; the modern look's own don't.)"""
    wide = [b for b in buttons if hasattr(b, "at_least")]
    least = max((b.winfo_reqwidth() for b in wide), default=0)
    for b in wide:
        b.at_least(least)


def order_buttons(theme: Theme, row) -> None:
    """Put a dialog's buttons in Windows' order, the main one first and the way out last, with Tab following. (In
    Modernized, on a band of their own across the dialog's foot: see _footer_band.)"""
    buttons = [b for b in row.pack_slaves()[::-1] if not getattr(b, "_ds_filler", False)]
    for b in buttons:
        b.pack_forget()
    for i, b in enumerate(buttons):
        b.pack(side="left", padx=(theme.px(8) if i else 0, 0))
        b.tk.call("raise", b._w)  # (not b.lift(): on a canvas that raises what's drawn on it)
    if getattr(theme, "modernized", False):
        _footer_band(theme, row, buttons)


# The style a button has on the footer band (whose colour shows at its rounded corners).
_ON_BAND = {"": "Surface.TButton", "TButton": "Surface.TButton", "Accent.TButton": "Surface.Accent.TButton",
            "Danger.TButton": "Surface.Danger.TButton"}


def _padding(frame) -> tuple[int, int, int, int]:
    """A ttk frame's padding: left, top, right, bottom (given as one, two, three or four)."""
    v = [int(float(str(x))) for x in frame.tk.splitlist(frame.cget("padding"))] or [0]
    left, top = v[0], v[1] if len(v) > 1 else v[0]
    return left, top, v[2] if len(v) > 2 else left, v[3] if len(v) > 3 else top


def _first(value) -> int:
    """The first of a padding option's one or two numbers."""
    parts = list(value) if isinstance(value, (tuple, list)) else str(value).split()
    return int(float(str(parts[0]))) if parts else 0


def _both(value) -> int:
    """A padding option's two sides added up (one number is both)."""
    parts = list(value) if isinstance(value, (tuple, list)) else str(value).split()
    parts = [int(float(str(x))) for x in parts] or [0]
    return parts[0] + (parts[1] if len(parts) > 1 else parts[0])


def _row_size(row) -> tuple[int, int]:
    """The size a frame of things packed side by side asks for, worked out from theirs: Tk only knows it after a
    pass of its idle work, which lays out the whole window first (a few dozen milliseconds in Settings)."""
    slaves = row.pack_slaves()
    if row.grid_slaves() or any(str(w.pack_info().get("side")) not in ("left", "right") for w in slaves):
        row.update_idletasks()
        return row.winfo_reqwidth(), row.winfo_reqheight()
    left, top, right, bottom = _padding(row)
    width = height = 0
    for w in slaves:
        info = w.pack_info()
        width += w.winfo_reqwidth() + _both(info.get("padx", 0)) + 2 * int(info.get("ipadx", 0))
        height = max(height, w.winfo_reqheight() + _both(info.get("pady", 0)) + 2 * int(info.get("ipady", 0)))
    return left + width + right, top + height + bottom


def _footer_band(theme: Theme, row, buttons: list) -> None:
    """A dialog's buttons on a band across its foot, a hairline above it, as Windows 11's dialogs have them (Modernized).

    Only a row of buttons alone, the last thing in the dialog's body (or the Settings window's page side): it leaves its
    place for a stand-in of its size, and lies over the body's foot, from one side of the window to the other."""
    box, top = row.master, row.winfo_toplevel()
    if getattr(row, "_ds_band", False) or not isinstance(row, ttk.Frame) or not isinstance(box, ttk.Frame):
        return
    if box is not getattr(top, "body", None) and row is not getattr(top, "_footer", None):
        return
    if not buttons or any(not isinstance(b, ttk.Button) for b in buttons):
        return
    manager = row.winfo_manager()
    if manager == "grid":
        info = row.grid_info()
        last = max(int(w.grid_info()["row"]) + int(w.grid_info()["rowspan"]) - 1 for w in box.grid_slaves())
        if box.pack_slaves() or int(info["row"]) < last:
            return
    elif manager == "pack":
        info = row.pack_info()
        if box.grid_slaves() or box.pack_slaves()[-1] is not row:
            return
    else:
        return
    row._ds_band = True
    c, px = theme.c, theme.px
    left, _, right, bottom = _padding(box)
    pad = px(12)
    row.configure(style="Surface.TFrame", padding=(left, pad, right, pad))
    for b in buttons:
        b.configure(style=_ON_BAND.get(str(b.cget("style")), str(b.cget("style"))))
    filler = ttk.Frame(row, style="Surface.TFrame")  # (the buttons stand at the right)
    filler._ds_filler = True
    filler.pack(side="left", fill="x", expand=True, before=buttons[0])
    hairline = tk.Frame(row, height=1, bg=c.get("line", c["border"]), bd=0, highlightthickness=0)
    hairline.place(x=-left, y=-pad, relwidth=1, width=left + right)  # (from inside the row's padding: out to its edges)
    width, height = _row_size(row)
    stand_in = ttk.Frame(box, width=max(1, width - left - right), height=max(1, height - bottom))
    above = _first(info.get("pady", 0))
    if manager == "grid":
        stand_in.grid(row=info["row"], column=info["column"], columnspan=info["columnspan"], sticky="we", pady=(above, 0))
        row.grid_forget()
    else:
        stand_in.pack(after=row, side=info.get("side", "top"), fill="x", pady=(above, 0))
        row.pack_forget()
    # (place measures from inside the box's padding: the band reaches past it, to the window's sides and foot)
    row.place(in_=box, x=-left, rely=1, y=bottom, relwidth=1, width=left + right, anchor="sw")
    row.tk.call("raise", row._w)  # (over the stand-in, and last for Tab, as the buttons were)


def make_notebook(parent) -> ttk.Notebook:
    """Tabs for a dialog. In the modern look the line under the chosen tab glides to the next one picked
    (modern.TabGlide); in the legacy look they're ttk's own, as they always were."""
    top = parent.winfo_toplevel()
    theme = getattr(top, "theme", None)
    if theme is None or not theme.modern:
        return ttk.Notebook(parent)
    from . import fx
    from .modern import TabGlide

    nb = ttk.Notebook(parent, style="Glide.TNotebook")
    nb.glide = TabGlide(nb, theme, fx.clock_for(top))
    return nb


def style_window(win, theme: Theme, caption: bool = True) -> None:
    """Dark or light title bar; in the modern look and Modernized, also a title bar and border in the window's colours
    (Windows 11). caption False: the title is there (for Alt+Tab and screen readers) but not shown, as the window
    says it itself just below."""
    winapi.set_dark_titlebar(win, theme.dark)
    if theme.modern_layout:
        c = theme.c
        winapi.set_window_colors(win, caption=c["bg"], text=c["text"] if caption else c["bg"], border=c["border"])
    else:
        winapi.set_window_colors(win)


class Dialog(tk.Toplevel):
    CAPTION = False  # the modern look: whether the title bar shows the title (most say it in a heading)

    def __init__(self, master, theme: Theme, title: str, modal: bool = True, resizable: bool = False):
        super().__init__(master)
        self.withdraw()
        self.theme = theme
        self.modal = modal
        self.title(i18n.auto(title))
        self.configure(bg=theme.c["bg"])
        if not getattr(master.winfo_toplevel(), "_ds_alone", False):  # (see alone.py)
            self.transient(master.winfo_toplevel())
        self.resizable(resizable, resizable)
        icon = getattr(master.winfo_toplevel(), "_app_icons", None)
        if icon:
            self.iconphoto(False, *icon)
        self.reveal = None
        if theme.modern:
            from . import fx
            from .modern import GradientLine, Reveal

            GradientLine(self, theme).pack(fill="x")
            self.reveal = Reveal(self, theme, fx.clock_for(self))  # for its buttons (see make_button())
        self.body = ttk.Frame(self, padding=theme.px(18))
        self.body.pack(fill="both", expand=True)
        self.protocol("WM_DELETE_WINDOW", self.cancel)
        self.bind("<Escape>", lambda e: self.cancel())
        self.result = None

    def after(self, ms, func=None, *args):
        """As Tk's, but remembered, so closing the dialog cancels it (a timer left behind would call a
        function Tk has already deleted with the dialog)."""
        timer = super().after(ms, func, *args)
        if func is not None:
            if not hasattr(self, "_timers"):
                self._timers = set()
            self._timers.add(timer)
        return timer

    def destroy(self):
        for timer in getattr(self, "_timers", ()):
            try:
                self.after_cancel(timer)
            except tk.TclError:
                pass
        self._timers = set()
        super().destroy()

    def button_row(self, parent=None) -> ttk.Frame:
        row = ttk.Frame(parent or self.body)
        return row

    def show(self, focus=None, wait: bool | None = None):
        self.update_idletasks()
        style_window(self, self.theme, self.CAPTION)
        master = self.master.winfo_toplevel()
        w, h = self.winfo_reqwidth(), self.winfo_reqheight()
        if master.winfo_viewable():
            x = master.winfo_rootx() + (master.winfo_width() - w) // 2
            y = master.winfo_rooty() + (master.winfo_height() - h) // 3
        else:
            x = (self.winfo_screenwidth() - w) // 2
            y = (self.winfo_screenheight() - h) // 3
        area = winapi.monitor_work_area(x + w // 2, max(0, y)) or (0, 0, self.winfo_screenwidth(),
                                                                  self.winfo_screenheight())
        frame = self.theme.px(40)  # (the title bar and the edge, which aren't in h)
        x = max(area[0], min(x, area[2] - w - self.theme.px(8)))
        y = max(area[1], min(y, area[3] - h - frame))  # its buttons are at its foot: they must be reachable
        self.geometry(f"+{x}+{y}")
        # (Quickly, as Windows 11's dialogs: most of the way at once, then settling. Never a wait to start on it.)
        arrive(self, (x, y), self.theme.px(8) if self.theme.modern_layout else 0, ms=motion.FAST, ease=motion.enter)
        self.deiconify()
        self.lift()
        self.attributes("-topmost", True)
        self.after(300, lambda: self.winfo_exists() and self.attributes("-topmost", False))
        self.focus_force()
        if focus is not None:
            focus.focus_set()
        if self.modal:
            self.grab_set()
        if wait if wait is not None else self.modal:
            self.wait_window(self)
        return self.result

    def cancel(self):
        self.result = None
        self.destroy()


class MessageDialog(Dialog):
    """Themed replacement for messagebox (which is always light on Windows)."""

    def __init__(self, master, theme: Theme, title: str, message: str, kind: str = "info",
                 buttons: tuple[str, ...] = ("OK",), default: int = 0, danger: bool = False,
                 checkbox: str | None = None, checkbox_value: bool = False):
        super().__init__(master, theme, title)
        c, px = theme.c, theme.px
        color = {"error": c["danger"], "warning": c["warning"], "question": c["accent"]}.get(kind, c["accent"])
        glyph = {"error": "error", "warning": "warning", "question": "info"}.get(kind, "info")
        tk.Label(self.body, text=theme.glyph(glyph), font=theme.fonts["icon_big"], fg=color, bg=c["bg"]).grid(
            row=0, column=0, rowspan=2, sticky="n", padx=(0, px(14)))
        ttk.Label(self.body, text=title, style="Heading.TLabel").grid(row=0, column=1, sticky="w")
        ttk.Label(self.body, text=message, wraplength=px(380), justify="left").grid(
            row=1, column=1, sticky="w", pady=(px(6), px(4)))
        self.check_var = tk.BooleanVar(value=checkbox_value)
        if checkbox:
            ttk.Checkbutton(self.body, text=checkbox, variable=self.check_var).grid(
                row=2, column=1, sticky="w", pady=(px(8), 0))
        row = ttk.Frame(self.body)
        row.grid(row=3, column=0, columnspan=2, sticky="e", pady=(px(18), 0))
        self._buttons = []
        for i, text in enumerate(buttons):
            style = ("Danger.TButton" if danger else "Accent.TButton") if i == default else "TButton"
            b = make_button(row, text, lambda i=i: self._choose(i), style)
            b.pack(side="left", padx=(px(8), 0))
            self._buttons.append(b)
        self.bind("<Return>", lambda e: self._choose(default))
        self._default = default

    def _choose(self, index: int):
        self.result = index
        self.destroy()

    def show(self, focus=None, wait=None):
        return super().show(focus=self._buttons[self._default] if self._buttons else None, wait=True)


def ask_yes_no(master, theme: Theme, title: str, message: str, yes: str = "Yes", no: str = "Cancel",
               kind: str = "question") -> bool:
    return MessageDialog(master, theme, title, message, kind=kind, buttons=(yes, no)).show() == 0


def show_message(master, theme: Theme, title: str, message: str, kind: str = "info") -> None:
    MessageDialog(master, theme, title, message, kind=kind).show()


def grid_form_row(parent, row: int, label: str, widget, theme: Theme, hint: str | None = None, pady=None):
    px = theme.px
    ttk.Label(parent, text=label).grid(row=row, column=0, sticky="w", padx=(0, px(12)), pady=pady or px(4))
    widget.grid(row=row, column=1, sticky="we", pady=pady or px(4))
    if hint:
        ttk.Label(parent, text=hint, style="Small.TLabel").grid(row=row, column=2, sticky="w", padx=(px(8), 0))
