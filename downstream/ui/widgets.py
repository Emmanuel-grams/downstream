"""Custom widgets: flat tool buttons, a themed menu bar, sidebar items, the segment map, toasts, dialogs.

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
from . import fx
from .touches import Fading, arrive

# --------------------------------------------------------------------------- tooltip


class Tooltip:
    def __init__(self, widget, text: str | Callable[[], str], theme: Theme, delay: int = 600):
        self.widget, self.text, self.theme, self.delay = widget, text, theme, delay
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
    """Icon above a short caption, flat, with hover, pressed and disabled states."""

    def __init__(self, master, theme: Theme, glyph: str, text: str, command: Callable, tooltip: str = "",
                 bg_key: str = "bg", caption: bool = True):
        super().__init__(master, cursor="hand2")
        self.theme, self.command, self.bg_key = theme, command, bg_key
        self._enabled = True
        self._hover = self._down = False
        self.icon = tk.Label(self, text=theme.glyph(glyph), font=theme.fonts["icon"])
        self.caption = tk.Label(self, text=text, font=theme.fonts["small"])
        self.icon.pack(padx=theme.px(10), pady=(theme.px(6), 0 if caption else theme.px(6)))
        if caption:
            self.caption.pack(padx=theme.px(8), pady=(theme.px(1), theme.px(5)))
        for w in (self, self.icon, self.caption):
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)
            w.bind("<ButtonPress-1>", self._press)
            w.bind("<ButtonRelease-1>", self._click)
        if tooltip:
            Tooltip(self, tooltip, theme)
        theme.on_change(self.recolor)
        self.recolor()

    def set_glyph(self, glyph: str, text: str | None = None):
        self.icon.configure(text=self.theme.glyph(glyph))
        if text is not None:
            self.caption.configure(text=text)

    def set_enabled(self, enabled: bool):
        if enabled != self._enabled:
            self._enabled = enabled
            self.configure(cursor="hand2" if enabled else "arrow")
            self.recolor()

    def targets(self):
        c = self.theme.c
        bg = c["hover"] if (self._hover and self._enabled) else c[self.bg_key]
        if self._down and self._enabled:
            bg = fx.mix(bg, c["accent"], 0.18)
        fg = c["text"] if self._enabled else c["faint"]
        icon_fg = c["accent"] if (self._enabled and self._hover) else fg
        return {(self, "bg"): bg, (self.icon, "bg"): bg, (self.icon, "fg"): icon_fg, (self.caption, "bg"): bg,
                (self.caption, "fg"): fg}

    def _enter(self, _e):
        self._hover = True
        self.glide(fx.FAST)

    def _leave(self, e):
        x, y = self.winfo_pointerxy()
        if self.winfo_containing(x, y) in (self, self.icon, self.caption):
            return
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


# --------------------------------------------------------------------------- menu bar


class MenuBar(tk.Frame):
    """A themeable replacement for the native (always light) Windows menu bar."""

    def __init__(self, master, theme: Theme):
        super().__init__(master)
        self.theme = theme
        self._items: list[tuple[tk.Label, Callable[[PopupMenu], None]]] = []
        self._open: tuple[PopupMenu, tk.Label] | None = None
        self._keys: list[str] = []  # the window's Alt+letter bindings, removed with the menu bar
        # The modern look: a gradient line under the open menu's title, sliding from title to title.
        self._underline: tk.Canvas | None = None
        self._underline_pic: tk.PhotoImage | None = None
        self._underline_x: tuple[float, float] | None = None  # (x, width) it's heading for; None when hidden
        self._underline_now: tuple[float, float] = (0.0, 0.0)
        theme.on_change(self.recolor)
        self.recolor()
        self.bind("<Destroy>", self._destroyed)

    def _destroyed(self, event):
        if event.widget is self:
            for sequence in self._keys:
                try:
                    self.winfo_toplevel().unbind(sequence)
                except tk.TclError:
                    pass
            self._keys = []

    def add(self, label: str, builder: Callable[[PopupMenu], None], underline: int = 0):
        # Alt and the underlined letter open the menu. A translated title can choose its letter with & ("&Datei");
        # otherwise it's the first letter (or digit) from `underline` on.
        if 0 <= label.find("&") < len(label) - 1:
            underline = label.find("&")
            label = label.replace("&", "", 1)
        letters = [i for i, ch in enumerate(label) if ch.isalnum() and i >= underline]
        underline = letters[0] if letters else -1
        item = tk.Label(self, text=label, font=self.theme.fonts["base"], padx=self.theme.px(10),
                        pady=self.theme.px(4), underline=underline, bg=self.theme.c["bg"], fg=self.theme.c["text"])
        item.pack(side="left")
        item.bind("<Button-1>", lambda e, i=item, b=builder: self.post(i, b))
        item.bind("<Enter>", lambda e, i=item: self._light(i, True))
        item.bind("<Leave>", lambda e, i=item: self._leave(i))
        self._items.append((item, builder))
        if underline < 0:
            return
        sequence = f"<Alt-{label[underline].lower()}>"
        try:
            self.winfo_toplevel().bind(sequence, lambda e, i=item, b=builder: self.post(i, b, keyboard=True),
                                       add="+")
        except tk.TclError:  # a letter Tk has no key name for
            return
        self._keys.append(sequence)

    def post(self, item: tk.Label, builder: Callable[[PopupMenu], None], keyboard: bool = False):
        if self._open is not None:
            self._open[0].unpost()
        menu = self.theme.make_menu(self)
        builder(menu)
        menu.on_close = lambda: self._closed(menu, item)
        menu.on_pointer = lambda path: self._pointer_at(path, item)
        menu.on_side = lambda step: self._step(item, step)
        self._open = (menu, item)
        self._light(item, True)
        self._underline_to(item)
        menu.popup(item.winfo_rootx(), item.winfo_rooty() + item.winfo_height(), above=item.winfo_rooty(),
                   select_first=keyboard)

    def _underline_to(self, item: tk.Label | None) -> None:
        """The modern look: slide the line under `item` (growing out from its middle if there was none), or
        shrink it away (None)."""
        if not getattr(self.theme, "modern", False):
            return
        from . import fx

        px = self.theme.px
        h = max(2, px(2))
        if self._underline is None:
            self._underline = tk.Canvas(self, height=h, highlightthickness=0, bd=0, bg=self.theme.c["bg"])
            self._underline_item = self._underline.create_image(0, 0, anchor="nw")
        if item is None:
            if self._underline_x is None:
                return
            x, w = self._underline_now
            target = (x + w / 2, 0.0)
        else:
            self.update_idletasks()
            target = (float(item.winfo_x()), float(item.winfo_width()))
            if self._underline_now[1] < 1:  # none showing: it grows out from the title's middle
                self._underline_now = (target[0] + target[1] / 2, 0.0)
        start = self._underline_now
        self._underline_x = None if item is None else (int(target[0]), int(target[1]))
        line = self._underline

        def step(t):
            x = start[0] + (target[0] - start[0]) * t
            w = start[1] + (target[1] - start[1]) * t
            self._underline_now = (x, w)
            width = int(round(w))
            if width < 2:
                line.place_forget()
                return
            if self._underline_pic is None or self._underline_pic.width() != width:
                self._underline_pic = fx.gradient_strip(line, width, h, self.theme.gradient)
                line.itemconfigure(self._underline_item, image=self._underline_pic)
            line.place(x=int(round(x)), y=self.winfo_height() - h, width=width, height=h)

        fx.clock_for(self).tween((self, "underline"), fx.NORMAL, step,
                                 ease=fx.glide if item is not None else fx.ease_out)

    def _light(self, item: tk.Label, on: bool):
        """Light a title up (or not): at once in the legacy look, fading in the modern one."""
        target = self.theme.c["hover" if on else "bg"]
        if not getattr(self.theme, "modern", False):
            item.configure(bg=target)
            return
        from . import fx

        start = str(item.cget("bg"))
        if not (start.startswith("#") and len(start) == 7):
            start = target
        fx.clock_for(self).tween((self, str(item)), fx.FAST if on else fx.NORMAL,
                                 lambda t: item.configure(bg=fx.mix(start, target, t)), ease=fx.linear)

    def _leave(self, item: tk.Label):
        if self._open is None or self._open[1] is not item:  # the open menu's title stays lit
            self._light(item, False)

    def _closed(self, menu: PopupMenu, item: tk.Label):
        menu.on_close = menu.on_pointer = menu.on_side = None  # they refer back to the menu
        if self._open is not None and self._open[0] is menu:
            self._open = None
            self._underline_to(None)  # (another menu opening slides it over instead)
        if item.winfo_exists():
            x, y = item.winfo_pointerxy()
            over = str(item.tk.call("winfo", "containing", x, y)) == str(item)
            self._light(item, over)

    def _pointer_at(self, path: str, current: tk.Label) -> bool:
        """While a menu is open, pointing at another title opens that menu instead, as in Windows."""
        for item, builder in self._items:
            if str(item) == path:
                if item is not current:
                    self.post(item, builder)
                return True
        return False

    def _step(self, current: tk.Label, step: int):
        index = next(i for i, (item, _) in enumerate(self._items) if item is current)
        item, builder = self._items[(index + step) % len(self._items)]
        self.post(item, builder, keyboard=True)

    def recolor(self):
        c = self.theme.c
        self.configure(bg=c["bg"])
        for item, _ in self._items:
            item.configure(bg=c["bg"], fg=c["text"])


# --------------------------------------------------------------------------- sidebar


class SidebarItem(Fading, tk.Frame):
    def __init__(self, master, theme: Theme, key: str, glyph: str, text: str, on_select: Callable[[str], None]):
        super().__init__(master, cursor="hand2")
        self.theme, self.key, self.on_select = theme, key, on_select
        self.selected = False
        self._hover = False
        px = theme.px
        self.bar = tk.Frame(self, width=px(3))
        self.bar.pack(side="left", fill="y")
        self.icon = tk.Label(self, text=theme.glyph(glyph), font=theme.fonts["icon_small"], width=2)
        self.icon.pack(side="left", padx=(px(10), px(6)), pady=px(6))
        self.label = tk.Label(self, text=text, font=theme.fonts["base"], anchor="w")
        self.label.pack(side="left", fill="x", expand=True)
        self.count = tk.Label(self, text="", font=theme.fonts["small"])
        self.count.pack(side="right", padx=(0, px(12)))
        for w in (self, self.icon, self.label, self.count, self.bar):
            w.bind("<Button-1>", lambda e: self.on_select(self.key))
            w.bind("<Enter>", self._enter)
            w.bind("<Leave>", self._leave)
        theme.on_change(self.recolor)
        self.recolor()

    def _enter(self, _e):
        self._hover = True
        self.glide(fx.FAST)

    def _leave(self, _e):
        x, y = self.winfo_pointerxy()
        if self.winfo_containing(x, y) in (self, self.icon, self.label, self.count, self.bar):
            return
        self._hover = False
        self.glide(fx.SLOW)

    def set_selected(self, selected: bool):
        self.selected = selected
        self.label.configure(font=self.theme.fonts["bold" if selected else "base"])
        self.glide(fx.NORMAL)

    def set_count(self, n: int):
        text = str(n) if n else ""
        if self.count.cget("text") != text:
            self.count.configure(text=text)

    def targets(self):
        c = self.theme.c
        bg = c["select_side"] if self.selected else (c["hover"] if self._hover else c["surface"])
        return {(self, "bg"): bg, (self.bar, "bg"): c["accent"] if self.selected else bg, (self.icon, "bg"): bg,
                (self.icon, "fg"): c.get("link", c["accent"]) if self.selected else c["muted"], (self.label, "bg"): bg,
                (self.label, "fg"): c["text"], (self.count, "bg"): bg, (self.count, "fg"): c["muted"]}

    def recolor(self):
        self.label.configure(font=self.theme.fonts["bold" if self.selected else "base"])
        super().recolor()


class SideNav(tk.Frame):
    """Pages to choose from, one under another: the legacy look's, in the manner of its sidebar. (The modern look's is
    modern.ModernSidebar, which answers the same.)"""

    def __init__(self, master, theme: Theme, items: list[tuple[str, str, str]], on_select: Callable[[str], None],
                 width: int):
        super().__init__(master, bg=theme.c["surface"], width=width)
        self.on_select, self.current = on_select, None
        self.items: dict[str, SidebarItem] = {}
        self.columnconfigure(0, minsize=width)
        for row, (key, glyph, text) in enumerate(items):
            self.items[key] = item = SidebarItem(self, theme, key, glyph, text, on_select)
            item.grid(row=row, column=0, sticky="we")

    def select(self, key: str) -> None:
        for k, item in self.items.items():
            if item.selected != (k == key):
                item.set_selected(k == key)
        self.current = key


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
    """Small notifications that slide up from the bottom-right corner, above the taskbar.

    They keep the legacy look's colours in either look.
    """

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
        c, px, f = self.theme.legacy, self.theme.px, self.theme.toast_fonts
        win = tk.Toplevel(self.root)
        win.withdraw()
        win.overrideredirect(True)
        win.attributes("-topmost", True)
        try:
            win.attributes("-alpha", 0.0)
        except tk.TclError:
            pass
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
                b.bind("<Button-1>", lambda e=None, cb=cb: (self._close(win), cb()))
        frame.columnconfigure(1, weight=1)
        win.update_idletasks()
        width = max(px(340), win.winfo_reqwidth())
        height = win.winfo_reqheight()
        win._size = (width, height)
        win._hover = False
        win._timers = []  # cancelled when it closes
        win.bind("<Enter>", lambda e=None: setattr(win, "_hover", True))
        win.bind("<Leave>", lambda e=None: setattr(win, "_hover", False))
        self.toasts.append(win)
        self._layout()
        win.deiconify()
        self._fade(win, 1.0 if self.still else 0.0)
        if self.seconds > 0:
            duration = max(duration, self.seconds * 1000)
        if self.seconds >= 0:
            win._timers.append(win.after(duration, lambda: self._expire(win)))
        if self.speak is not None:
            self.speak(title, message)
        if self.told is not None:
            self.told(win, title, message)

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
            if alpha < 0.97:
                win._timers.append(win.after(16, lambda: self._fade(win, alpha)))
        except tk.TclError:
            pass

    def _close(self, win):
        if win in self.toasts:
            self.toasts.remove(win)
        for timer in getattr(win, "_timers", ()):
            try:
                win.after_cancel(timer)
            except tk.TclError:
                pass
        try:
            win.destroy()
        except tk.TclError:
            pass
        self._layout()

    def close_all(self):
        for win in list(self.toasts):
            self._close(win)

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
            win.geometry(f"{w}x{h}+{left + px(12) if on_left else right - w - px(12)}+{y}")
            y += h + px(8) if down else -px(8)
        for win in self.toasts[:-4]:
            self._close(win)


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
    """Put a dialog's buttons in Windows' order, the main one first and the way out last, with Tab following."""
    buttons = row.pack_slaves()[::-1]
    for b in buttons:
        b.pack_forget()
    for i, b in enumerate(buttons):
        b.pack(side="left", padx=(theme.px(8) if i else 0, 0))
        b.tk.call("raise", b._w)  # (not b.lift(): on a canvas that raises what's drawn on it)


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
    """Dark or light title bar; in the modern look, also a title bar and border in the window's colours
    (Windows 11). caption False: the title is there (for Alt+Tab and screen readers) but not shown, as the window
    says it itself just below."""
    winapi.set_dark_titlebar(win, theme.dark)
    if theme.modern:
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
        arrive(self, (x, y), self.theme.px(8) if self.theme.modern else 0)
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
