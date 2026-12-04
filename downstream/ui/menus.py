"""Popup menus drawn with Tk widgets, so they take the app's colours.

Windows draws the frame, separators and greyed-out items of Tk's own menus itself, so in the dark theme
they came out with a white border, light 3D separator lines and embossed disabled text. These menus are
drawn here instead, and behave like Windows menus: they don't take activation away from the window,
submenus open on hover or click, the arrow keys, Enter, Esc and first letters work, and a click anywhere
else closes them.

In the modern look they also move: a menu fades and slides in, the highlight crossfades from item to item,
and a closing menu fades out. The legacy look's menus appear and disappear at once, as they always have.
"""

from __future__ import annotations

import tkinter as tk
from typing import TYPE_CHECKING, Any, Callable

from .. import winapi
from ..i18n import tr
from . import fx, motion

said: Callable | None = None  # told of the item that's lit (see reader.py)

if TYPE_CHECKING:
    from .theme import Theme

SUBMENU_DELAY = 300  # ms before a submenu opens or closes under the pointer (Windows uses about 400)
FOCUS_CHECK = 150  # ms between checks that the app still has the focus
KEY_TAG = "DownstreamMenuKeys"  # bind tag put in front of the focused widget's while a menu is open
# The modern look's transitions, in ms (from the timings everything shares: see fx). A menu goes away
# faster than it came.
OPEN_MS, CLOSE_MS, LIGHT_MS, UNLIGHT_MS, GLIDE_MS = fx.NORMAL, fx.FAST, fx.FAST, fx.NORMAL, fx.NORMAL
# Choosing an item: it blinks once while its menu holds, then the menu fades; the item's action runs a
# frame in, so a slow action can't freeze the blink before it shows.
BLINK_MS, ACT_AFTER_MS = 170, fx.ACT_AFTER
RIPPLE_MS = BLINK_MS + CLOSE_MS + 60  # a press's ripple: spread out and faded before the menu has gone


class PopupMenu:
    """The parts of tk.Menu the app uses (add_command, add_cascade, ...), plus popup() to show it."""

    def __init__(self, master, theme: Theme):
        self.master = master  # a widget, or the parent menu for a submenu
        self.theme = theme
        self.entries: list[dict[str, Any]] = []
        self.on_close: Callable[[], None] | None = None
        # For owners such as a menu bar: the pointer is over another widget (its Tk path name; return
        # True when that was handled), and Left/Right was pressed with no submenu to open or close.
        self.on_pointer: Callable[[str], bool] | None = None
        self.on_side: Callable[[int], None] | None = None
        self._session: _Session | None = None

    # ------------------------------------------------------------------ building

    def add_command(self, label: str, command: Callable | None = None, accelerator: str = "",
                    state: str = "normal") -> None:
        self._add("command", label, command=command, accelerator=accelerator, state=state)

    def add_checkbutton(self, label: str, variable: tk.Variable, command: Callable | None = None,
                        onvalue: Any = True, offvalue: Any = False, accelerator: str = "",
                        state: str = "normal") -> None:
        self._add("check", label, variable=variable, command=command, onvalue=onvalue, offvalue=offvalue,
                  accelerator=accelerator, state=state)

    def add_radiobutton(self, label: str, variable: tk.Variable, value: Any, command: Callable | None = None,
                        accelerator: str = "", state: str = "normal") -> None:
        self._add("radio", label, variable=variable, value=value, command=command, accelerator=accelerator,
                  state=state)

    def add_cascade(self, label: str, menu: PopupMenu, state: str = "normal", accelerator: str = "") -> None:
        self._add("cascade", label, menu=menu, state=state, accelerator=accelerator)

    def add_separator(self) -> None:
        self.entries.append({"type": "separator"})

    def _add(self, kind: str, label: str, **options) -> None:
        self.entries.append({"type": kind, "label": label, "command": None, "accelerator": "", **options})

    # ------------------------------------------------------------------ showing

    @property
    def widget(self) -> tk.Misc:
        """The widget this menu belongs to (a submenu's master is its parent menu)."""
        master = self.master
        while isinstance(master, PopupMenu):
            master = master.master
        return master

    @property
    def posted(self) -> bool:
        return self._session is not None

    def popup(self, x: int, y: int, above: int | None = None, select_first: bool = False,
              open_index: int | None = None) -> None:
        """Show the menu with its top-left corner at screen point (x, y), and return at once.

        If it doesn't fit below, it opens upwards, ending at `above` (default y). select_first highlights
        the first item, as when a menu is opened from the keyboard. open_index opens that item's submenu
        at once, with its first item highlighted (Alt and a menu's letter, from the ☰ menu).
        """
        self.unpost()
        self._session = _Session(self, x, y, above, select_first)
        if (open_index is not None and 0 <= open_index < len(self.entries)
                and self.entries[open_index]["type"] == "cascade" and self._session.levels):
            root = self._session.levels[0]
            self._session._set_active(root, open_index)
            self._session._open_child(root, open_index, select_first=True)

    def unpost(self) -> None:
        if self._session is not None:
            self._session.dismiss()


_PILLS: dict[tuple, tk.PhotoImage] = {}


def _pill(master, w: int, h: int, radius: float, color: str, alpha: float = 1.0) -> tk.PhotoImage:
    """A highlight picture for the modern look's menus (made once per size and colour, as menus come and go)."""
    key = (id(master.tk), w, h, radius, color, alpha)
    img = _PILLS.get(key)
    if img is None:
        if len(_PILLS) > 48:
            _PILLS.clear()
        img = _PILLS[key] = fx.rounded_image(master, w, h, radius, color, fill_alpha=alpha)
    return img


def _enabled(entry: dict) -> bool:
    return entry["type"] != "separator" and entry.get("state", "normal") != "disabled"


def _marked(entry: dict) -> bool:
    try:
        value = entry["variable"].get()
    except (tk.TclError, KeyError):
        return False
    if entry["type"] == "check":
        return value == entry["onvalue"]
    if entry["type"] == "radio":
        return value == entry["value"]
    return False


class _Level:
    """One open menu window: the root menu, or a submenu."""

    def __init__(self, menu: PopupMenu, win: tk.Toplevel):
        self.menu, self.win = menu, win
        self.x = self.y = self.width = 0  # where it was placed on screen
        # The items: in the legacy look, the cells (labels) of each entry; in the modern look, the ids of its
        # mark, label, shortcut and arrow on the canvas. None for separators.
        self.rows: list[list | None] = []
        self.active = -1
        self.child: _Level | None = None
        self.child_index = -1
        # The modern look's canvas, and what's drawn on it
        self.canvas: tk.Canvas | None = None
        self.row_y: list[tuple[int, int]] = []  # each entry's top and bottom on the canvas
        self.lights: dict[int, object] = {}  # entry -> its RevealLight
        self.pill: int | None = None  # the highlight
        self.pill_y: float | None = None  # where it is now (None: not shown)
        self.pics: dict = {}
        self.reveal = None
        self.arrow_x: dict[int, float] = {}  # where each submenu arrow rests

    def row_at(self, y: float) -> int:
        """The entry at a height on the canvas (-1 for a separator or the margins)."""
        for i, (top, bottom) in enumerate(self.row_y):
            if top <= y < bottom:
                return i if self.rows[i] is not None else -1
        return -1


class _Session:
    """Everything about one posted menu and its open submenus, from popup() to dismiss()."""

    def __init__(self, menu: PopupMenu, x: int, y: int, above: int | None, select_first: bool):
        self.menu = menu
        self.owner = menu.widget.winfo_toplevel()
        self.smooth = bool(getattr(menu.theme, "modern", False))  # the modern look's drawn menus, and their transitions
        self.moving = True  # (every look: menus fade in as they drop into place, and fade away, unless movement is off)
        self.clock = fx.clock_for(self.owner)
        self.levels: list[_Level] = []
        self.paths: dict[str, tuple[_Level, int]] = {}
        self.timer: tuple[_Level, int, str] | None = None
        self.poll: str | None = None
        self.pressed_inside = False
        self._rippled: tuple[_Level, int] | None = None  # the item a press last rippled
        self.closed = False
        self.grabbed = False
        self.key_widget = ""
        self.key_funcs: list[tuple[str, str]] = []
        self.prev_grab = self._call("grab", "current")
        self.prev_grab_global = bool(self.prev_grab) and self._call("grab", "status", self.prev_grab) == "global"
        root = self._open(menu, None, x, y, above)
        if select_first:
            self._move(root, 1)
        self._take_keys()
        self.poll = self.owner.after(FOCUS_CHECK, self._guarded(self._check_focus))

    # ------------------------------------------------------------------ plumbing

    def _call(self, *args) -> str:
        try:
            return str(self.owner.tk.call(*args))
        except tk.TclError:
            return ""

    def _guarded(self, handler: Callable) -> Callable:
        """Close the menu if a handler fails, so a global grab is never left behind."""

        def run(*args):
            if self.closed:
                return "break"
            try:
                return handler(*args)
            except Exception:
                self.dismiss()
                raise

        return run

    def _hit(self, x: int, y: int) -> tuple[tuple[_Level, int] | None, str]:
        """The (menu level, entry index) at a screen point (index -1 off the items), and the widget path there."""
        path = self._call("winfo", "containing", x, y)
        hit = self.paths.get(path)
        if hit is not None and hit[1] == "canvas":  # the modern look: which item is under it, by height
            level = hit[0]
            return (level, level.row_at(y - level.canvas.winfo_rooty())), path
        return hit, path

    def _take_keys(self) -> None:
        """Route the keyboard to the menu without moving the focus (which would deactivate the window)."""
        focus = self._call("focus")
        if not focus:
            return
        tags = self.owner.tk.splitlist(self.owner.tk.call("bindtags", focus))
        if KEY_TAG not in tags:
            self.owner.tk.call("bindtags", focus, (KEY_TAG, *tags))
        self.key_widget = focus
        for sequence, handler in (("<KeyPress>", self._key), ("<MouseWheel>", lambda e: "break")):
            self.key_funcs.append((sequence, self.owner.bind_class(KEY_TAG, sequence, self._guarded(handler))))

    def _give_back_keys(self) -> None:
        for sequence, func in self.key_funcs:
            try:
                self.owner.unbind_class(KEY_TAG, sequence)
                self.owner.deletecommand(func)
            except tk.TclError:
                pass
        self.key_funcs = []
        if self.key_widget and self._call("winfo", "exists", self.key_widget) == "1":
            tags = self.owner.tk.splitlist(self.owner.tk.call("bindtags", self.key_widget))
            self.owner.tk.call("bindtags", self.key_widget, tuple(t for t in tags if t != KEY_TAG))
        self.key_widget = ""

    # ------------------------------------------------------------------ windows

    def _open(self, menu: PopupMenu, parent: _Level | None, x: int, y: int, above: int | None = None) -> _Level:
        theme = menu.theme
        c, px, f = theme.c, theme.px, theme.fonts
        win = tk.Toplevel(parent.win if parent else self.owner, bg=c["border"], bd=0, highlightthickness=0)
        win.withdraw()
        win.overrideredirect(True)
        try:
            win.attributes("-topmost", True)
            win.transient(self.owner)
        except tk.TclError:
            pass
        level = _Level(menu, win)
        self.paths[str(win)] = (level, -1)
        if self.smooth:
            self._draw_items(level)
        else:
            self._make_cells(level)
        self._place(level, parent, x, y, above)
        for sequence, handler in (("<Motion>", self._motion), ("<ButtonPress>", self._press),
                                  ("<ButtonRelease>", self._release), ("<KeyPress>", self._key)):
            win.bind(sequence, self._guarded(handler))
        win.bind("<Map>", self._guarded(lambda e, w=win: self._mapped(e, w)))
        self.levels.append(level)
        win.deiconify()
        return level

    def _make_cells(self, level: _Level) -> None:
        """The legacy look: each item a row of labels in a grid."""
        menu, win = level.menu, level.win
        theme = menu.theme
        c, px, f = theme.c, theme.px, theme.fonts
        body = tk.Frame(win, bg=c["surface"], padx=px(4), pady=px(4), bd=0, highlightthickness=0)
        body.pack(fill="both", expand=True, padx=1, pady=1)
        self.paths[str(body)] = (level, -1)

        entries = menu.entries
        marks = any(e["type"] in ("check", "radio") for e in entries)
        accelerators = any(e.get("accelerator") for e in entries)
        body.columnconfigure(0, minsize=px(28) if marks else px(10))
        body.columnconfigure(1, minsize=px(130))
        body.columnconfigure(3, minsize=px(10))
        for i, entry in enumerate(entries):
            if entry["type"] == "separator":
                line = tk.Frame(body, bg=c["border"], height=1, bd=0, highlightthickness=0)
                line.grid(row=i, column=0, columnspan=4, sticky="we", padx=px(6), pady=px(4))
                self.paths[str(line)] = (level, -1)
                level.rows.append(None)
                continue
            enabled = _enabled(entry)
            fg = c["text"] if enabled else c["faint"]
            mark, mark_font = "", f["small"]
            if _marked(entry):
                if entry["type"] == "check":
                    mark, mark_font = theme.glyph("check"), f["icon_small"]
                else:
                    mark = "●"
            cascade = entry["type"] == "cascade"
            cells = [
                tk.Label(body, text=mark, font=mark_font, fg=c["accent"] if enabled else c["faint"]),
                tk.Label(body, text=entry["label"], font=f["base"], fg=fg, anchor="w", pady=px(5)),
                tk.Label(body, text=entry.get("accelerator", ""), font=f["base"], anchor="w",
                         fg=c["muted"] if enabled else c["faint"], padx=px(14) if accelerators else 0),
                tk.Label(body, text=theme.glyph("chevron") if cascade else "", font=f["icon_tiny"],
                         fg=c["muted"] if enabled else c["faint"], padx=px(6) if cascade else 0),
            ]
            for column, cell in enumerate(cells):
                cell.configure(bg=c["surface"], bd=0, highlightthickness=0)
                cell.grid(row=i, column=column, sticky="nsew")
                self.paths[str(cell)] = (level, i)
            level.rows.append(cells)

    def _draw_items(self, level: _Level) -> None:
        """The modern look: the items drawn on a canvas, over a highlight that glides from item to item. Each
        item's edge lights up near the pointer, and a press ripples from where it landed (see modern.Reveal)."""
        from .modern import Reveal, RevealLight

        menu, win = level.menu, level.win
        theme = menu.theme
        c, px, f = theme.c, theme.px, theme.fonts
        entries = menu.entries
        items = [e for e in entries if e["type"] != "separator"]
        pad = px(4)
        mark_w = px(28) if any(e["type"] in ("check", "radio") for e in entries) else px(10)
        label_w = max([px(130)] + [f["base"].measure(e["label"]) for e in items])
        shortcuts = [e.get("accelerator", "") for e in items if e.get("accelerator")]
        keys_w = max(f["base"].measure(s) for s in shortcuts) + 2 * px(14) if shortcuts else 0
        arrow = theme.glyph("chevron")
        arrow_w = max(px(10), f["icon_tiny"].measure(arrow) + 2 * px(6)) if any(
            e["type"] == "cascade" for e in entries) else px(10)
        row_h = f["base"].metrics("linespace") + 2 * px(5)
        gap_h = 1 + 2 * px(4)
        width = 2 * pad + mark_w + label_w + keys_w + arrow_w
        height = 2 * pad + sum(gap_h if e["type"] == "separator" else row_h for e in entries)
        canvas = tk.Canvas(win, width=width, height=height, bg=c["surface"], highlightthickness=0, bd=0)
        canvas.pack(padx=1, pady=1)
        level.canvas = canvas
        self.paths[str(canvas)] = (level, "canvas")
        lit_w, radius = width - 2 * pad, px(6)
        level.pics = {
            "lit": _pill(canvas, lit_w, row_h, radius, c["hover"]),
            "fading": [_pill(canvas, lit_w, row_h, radius, c["hover"], a) for a in (0.35, 0.7)],
            "chosen": _pill(canvas, lit_w, row_h, radius, fx.mix(c["hover"], c["accent"], 0.55)),
        }
        level.pill = canvas.create_image(pad, pad, anchor="nw", image=level.pics["lit"], state="hidden")
        level.reveal = Reveal(win, theme, self.clock, reach=px(60))
        y = pad
        for i, entry in enumerate(entries):
            if entry["type"] == "separator":
                canvas.create_line(pad + px(6), y + gap_h // 2, width - pad - px(6), y + gap_h // 2, fill=c["border"])
                level.rows.append(None)
                level.row_y.append((y, y + gap_h))
                y += gap_h
                continue
            enabled = _enabled(entry)
            light = level.reveal.add(RevealLight(canvas, theme))  # (over the highlight, under the text)
            light.place((pad, y, width - pad, y + row_h), radius)
            light.enabled = enabled
            level.lights[i] = light
            mark, mark_font = "", f["small"]
            if _marked(entry):
                if entry["type"] == "check":
                    mark, mark_font = theme.glyph("check"), f["icon_small"]
                else:
                    mark = "●"
            mid = y + row_h / 2
            dim = c["faint"]
            level.arrow_x[i] = width - pad - arrow_w / 2
            level.rows.append([
                canvas.create_text(pad + mark_w / 2, mid, text=mark, font=mark_font,
                                   fill=c["accent"] if enabled else dim),
                canvas.create_text(pad + mark_w, mid, text=entry["label"], font=f["base"], anchor="w",
                                   fill=c["text"] if enabled else dim),
                canvas.create_text(pad + mark_w + label_w + px(14), mid, text=entry.get("accelerator", ""),
                                   font=f["base"], anchor="w", fill=c["muted"] if enabled else dim),
                canvas.create_text(level.arrow_x[i], mid, text=arrow if entry["type"] == "cascade" else "",
                                   font=f["icon_tiny"], fill=c["muted"] if enabled else dim),
            ])
            level.row_y.append((y, y + row_h))
            y += row_h

    def _place(self, level: _Level, parent: _Level | None, x: int, y: int, above: int | None) -> None:
        """Put the menu at (x, y), on screen: to the left of the pointer or upwards if it must, and a submenu on
        the other side of its parent."""
        win = level.win
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        left, top, right, bottom = winapi.monitor_work_area(x, y) or (
            0, 0, win.winfo_screenwidth(), win.winfo_screenheight())
        upward = False
        if parent is None:
            if x + w > right and x - w >= left:
                x -= w  # open to the left of the pointer, as Windows does
            if y + h > bottom:
                y = (y if above is None else above) - h
                upward = True
        elif x + w > right:
            x = parent.x - w + 1  # submenu on the left of its parent
        x = max(left, min(x, right - w))
        y = max(top, min(y, bottom - h))
        win.geometry(f"+{x}+{y}")
        level.x, level.y, level.width = x, y, w
        if self.smooth or self.moving:
            self._arrive(win, x, y, parent, upward)

    def _arrive(self, win: tk.Toplevel, x: int, y: int, parent: _Level | None, upward: bool) -> None:
        """Fade the menu in while it slides the last few pixels into place: down from its button, up when it
        opens upwards, sideways out of its parent menu. (Modernized and the legacy look: the EG apps' pop-in.)"""
        shift = self.menu.theme.px(8 if self.smooth else 6)
        if parent is not None:
            x0, y0 = x + (-shift if x >= parent.x else shift), y
        else:
            x0, y0 = x, y + (shift if upward else -shift)

        def step(t):
            win.attributes("-alpha", t)
            win.geometry(f"+{round(x0 + (x - x0) * t)}+{round(y0 + (y - y0) * t)}")

        try:
            win.attributes("-alpha", 0.0)
        except tk.TclError:
            return
        win.geometry(f"+{x0}+{y0}")
        if self.smooth:
            self.clock.tween(("menu-open", str(win)), OPEN_MS, step, ease=fx.ease_out)
        else:
            self.clock.tween(("menu-open", str(win)), motion.FAST, step, ease=motion.enter)

    def _vanish(self, win: tk.Toplevel, ms: int = CLOSE_MS, hold: float = 0.0) -> None:
        """Close a menu window: in the modern look it fades out first (after staying put for the first
        `hold` part of `ms`). It's out of the session already, so it takes no more clicks or keys meanwhile."""
        self.clock.stop(("menu-open", str(win)))
        if not (self.smooth or self.moving):
            try:
                win.destroy()
            except tk.TclError:
                pass
            return
        try:
            start = float(win.attributes("-alpha"))
        except tk.TclError:
            return
        if self.clock.enabled:
            winapi.set_click_through(win)

        def gone():
            try:
                win.destroy()
            except tk.TclError:
                pass

        def ease(t):
            return 0.0 if t <= hold else fx.ease_out((t - hold) / (1 - hold))

        self.clock.tween(("menu-close", str(win)), ms, lambda t: win.attributes("-alpha", start * (1 - t)), gone,
                         ease=ease)

    def _mapped(self, event, win: tk.Toplevel) -> None:
        if str(event.widget) != str(win):
            return
        winapi.set_no_activate(win)  # clicks on the menu leave the window it belongs to active
        theme = self.menu.theme
        if getattr(theme, "modern_layout", False):  # rounded, like the controls (Windows 11)
            winapi.set_round_corners(win, small=True)
            winapi.set_window_colors(win, border=theme.c["border"])
        if self.grabbed or win is not self.levels[0].win:
            return
        # Grab the pointer once the menu is on screen, so a click anywhere else closes it.
        self.grabbed = True
        try:
            win.grab_set_global()
        except tk.TclError:
            try:
                win.grab_set()
            except tk.TclError:
                pass

    def _open_child(self, level: _Level, index: int, select_first: bool = False) -> None:
        if level.child is not None:
            if level.child_index == index:
                return
            self._close_below(level)
        # From the geometry we set (the parent may not be on screen yet), so the submenu's first item lines up
        # with the item that opened it.
        x = level.x + level.width - 1
        top = level.row_y[index][0] if level.canvas is not None else level.rows[index][1].winfo_y()
        y = level.y + top - level.menu.theme.px(4)
        child = self._open(level.menu.entries[index]["menu"], level, x, y)
        level.child, level.child_index = child, index
        self._set_active(level, index)
        self._nudge(level, index, True)
        if select_first:
            self._move(child, 1)

    def _close_below(self, level: _Level) -> None:
        """Close every submenu under this level."""
        keep = self.levels.index(level) + 1
        for gone in reversed(self.levels[keep:]):
            self._vanish(gone.win)
        self.levels = self.levels[:keep]
        self.paths = {p: v for p, v in self.paths.items() if v[0] in self.levels}
        self._nudge(level, level.child_index, False)
        level.child, level.child_index = None, -1

    def _nudge(self, level: _Level, index: int, out: bool) -> None:
        """The modern look: an item's › steps a few pixels right while its submenu is open, and back after."""
        if level.canvas is None or index not in level.arrow_x:
            return
        arrow = level.rows[index][3]
        rest = level.arrow_x[index]
        shift = level.menu.theme.px(3)
        try:
            start = level.canvas.coords(arrow)[0] - rest
        except tk.TclError:
            return
        target = shift if out else 0
        y = level.row_y[index][0] + (level.row_y[index][1] - level.row_y[index][0]) / 2

        def step(t):
            level.canvas.coords(arrow, rest + start + (target - start) * t, y)

        self.clock.tween(("menu-arrow", level, index), 140, step, ease=fx.ease_out_back if out else fx.ease_out)

    def _set_active(self, level: _Level, index: int) -> None:
        if index == level.active:
            return
        if 0 <= index < len(level.menu.entries) and said is not None:
            e = level.menu.entries[index]
            if e["type"] != "separator":
                state = "" if e["type"] not in ("check", "radio") else tr("on") if _marked(e) else tr("off")
                said(level.win, str(e.get("label", "")).replace("&", ""), str(e.get("accelerator", "") or ""),
                     str(e.get("state", "normal")) != "disabled", tr("opens a menu") if e["type"] == "cascade" else state)
        if level.canvas is not None:
            level.active = index
            self._glide(level, index)
            return
        c = level.menu.theme.c
        for i, color in ((level.active, c["surface"]), (index, c["hover"])):
            if 0 <= i < len(level.rows) and level.rows[i]:
                for cell in level.rows[i]:
                    cell.configure(bg=color)
        level.active = index

    def _glide(self, level: _Level, index: int) -> None:
        """The modern look's highlight: it glides from item to item, fades in where there was none, and fades
        out when the pointer leaves the items."""
        canvas, pill, pics = level.canvas, level.pill, level.pics
        key = ("menu-pill", level)
        pad = level.menu.theme.px(4)
        if not (0 <= index < len(level.rows) and level.rows[index]):
            if level.pill_y is None:
                return

            def fade(t):
                if t >= 1:
                    canvas.itemconfigure(pill, state="hidden")
                    level.pill_y = None
                else:
                    canvas.itemconfigure(pill, image=pics["fading"][1 if t < 0.5 else 0])

            self.clock.tween(key, UNLIGHT_MS, fade, ease=fx.linear)
            return
        target = level.row_y[index][0]
        if level.pill_y is None:  # nothing lit yet: it appears where it's wanted
            level.pill_y = target
            canvas.coords(pill, pad, target)

            def appear(t):
                canvas.itemconfigure(pill, image=pics["fading"][0] if t < 0.4 else pics["fading"][1] if t < 0.8
                                     else pics["lit"], state="normal")

            self.clock.tween(key, LIGHT_MS, appear, ease=fx.linear)
            return
        start = level.pill_y
        canvas.itemconfigure(pill, image=pics["lit"], state="normal")

        def move(t):
            level.pill_y = start + (target - start) * t
            canvas.coords(pill, pad, round(level.pill_y))

        self.clock.tween(key, GLIDE_MS, move, ease=fx.glide)

    # ------------------------------------------------------------------ timers

    def _schedule(self, level: _Level, index: int) -> None:
        if self.timer is not None and self.timer[0] is level and self.timer[1] == index:
            return
        self._cancel_timer()
        after = self.owner.after(SUBMENU_DELAY, self._guarded(lambda: self._settle(level, index)))
        self.timer = (level, index, after)

    def _cancel_timer(self) -> None:
        if self.timer is not None:
            try:
                self.owner.after_cancel(self.timer[2])
            except tk.TclError:
                pass
            self.timer = None

    def _settle(self, level: _Level, index: int) -> None:
        """The pointer rested on an item: close a submenu it moved away from, open the one it's on."""
        self.timer = None
        if level not in self.levels:
            return
        if level.child is not None and level.child_index != index:
            self._close_below(level)
        if 0 <= index < len(level.menu.entries) and level.menu.entries[index]["type"] == "cascade" \
                and _enabled(level.menu.entries[index]):
            self._open_child(level, index)

    def _check_focus(self) -> None:
        """Close when the user switches to another app (the grab doesn't see Alt+Tab or the Win key)."""
        self.poll = None
        if not self._call("focus"):
            self.dismiss()
            return
        self.poll = self.owner.after(FOCUS_CHECK, self._guarded(self._check_focus))

    # ------------------------------------------------------------------ mouse

    def _motion(self, event) -> None:
        hit, path = self._hit(event.x_root, event.y_root)
        if hit is None:
            if self.menu.on_pointer is not None and path and self.menu.on_pointer(path):
                return
            # Off the menus: only items whose submenu is open stay highlighted.
            self._cancel_timer()
            for level in self.levels:
                self._set_active(level, level.child_index)
            return
        level, index = hit
        for parent in self.levels[:self.levels.index(level)]:
            self._set_active(parent, parent.child_index)  # in a submenu: keep the items that opened it lit
        if index >= 0 and not _enabled(level.menu.entries[index]):
            index = -1
        if level.child is not None:
            # A submenu is open: it closes (and another may open) once the pointer rests elsewhere.
            self._set_active(level, index if index >= 0 else level.child_index)
            if index == level.child_index:
                self._cancel_timer()
            else:
                self._schedule(level, index)
            return
        self._set_active(level, index)
        if index >= 0 and level.menu.entries[index]["type"] == "cascade":
            self._schedule(level, index)
        else:
            self._cancel_timer()

    def _press(self, event) -> str:
        hit, _ = self._hit(event.x_root, event.y_root)
        if hit is None:
            self.dismiss()
            return "break"
        self.pressed_inside = True
        level, index = hit
        if index >= 0 and index in level.lights and _enabled(level.menu.entries[index]):
            # The modern look: a flash of the item's edge and a ripple from where it was pressed.
            level.lights[index].press(self.clock, event.x_root - level.canvas.winfo_rootx(),
                                      event.y_root - level.canvas.winfo_rooty(), ms=RIPPLE_MS)
            self._rippled = (level, index)
        if index >= 0 and _enabled(level.menu.entries[index]) and level.menu.entries[index]["type"] == "cascade":
            self._cancel_timer()
            self._open_child(level, index)
        return "break"

    def _release(self, event) -> str:
        if not self.pressed_inside or event.num not in (1, 3):
            return "break"
        hit, _ = self._hit(event.x_root, event.y_root)
        if hit is not None and hit[1] >= 0:
            level, index = hit
            entry = level.menu.entries[index]
            if _enabled(entry) and entry["type"] != "cascade":
                self._invoke(level, index)
        return "break"

    # ------------------------------------------------------------------ keyboard

    def _key(self, event) -> str:
        key = event.keysym
        level = self.levels[-1]
        self._cancel_timer()
        if key in ("Down", "Up", "Home", "End", "Tab", "ISO_Left_Tab"):
            self._move(level, {"Down": 1, "Tab": 1, "Up": -1, "ISO_Left_Tab": -1, "Home": "first",
                               "End": "last"}[key])
        elif key == "Right":
            if level.active >= 0 and level.menu.entries[level.active]["type"] == "cascade":
                self._open_child(level, level.active, select_first=True)
            elif self.menu.on_side is not None:
                self.menu.on_side(1)
        elif key == "Left":
            if len(self.levels) > 1:
                self._close_below(self.levels[-2])
            elif self.menu.on_side is not None:
                self.menu.on_side(-1)
        elif key in ("Return", "KP_Enter", "space"):
            if level.active >= 0:
                self._choose(level, level.active)
        elif key == "Escape":
            if len(self.levels) > 1:
                self._close_below(self.levels[-2])
            else:
                self.dismiss()
        elif key in ("Alt_L", "Alt_R", "F10"):
            self.dismiss()
        elif event.char and event.char.isprintable() and not event.char.isspace():
            self._jump(level, event.char)
        return "break"

    def _move(self, level: _Level, step) -> None:
        usable = [i for i, e in enumerate(level.menu.entries) if _enabled(e)]
        if not usable:
            return
        if step == "first":
            target = usable[0]
        elif step == "last":
            target = usable[-1]
        elif level.active not in usable:
            target = usable[0] if step > 0 else usable[-1]
        else:
            target = usable[(usable.index(level.active) + step) % len(usable)]
        if level.child is not None:
            self._close_below(level)
        self._set_active(level, target)

    def _jump(self, level: _Level, char: str) -> None:
        """Windows menus without mnemonics: a letter goes to the next item starting with it; if only one does,
        it's chosen."""
        matches = [i for i, e in enumerate(level.menu.entries)
                   if _enabled(e) and e["label"][:1].lower() == char.lower()]
        if not matches:
            return
        if len(matches) == 1:
            self._set_active(level, matches[0])
            self._choose(level, matches[0])
            return
        after = [i for i in matches if i > level.active]
        if level.child is not None:
            self._close_below(level)
        self._set_active(level, (after or matches)[0])

    def _choose(self, level: _Level, index: int) -> None:
        if level.menu.entries[index]["type"] == "cascade":
            self._open_child(level, index, select_first=True)
        else:
            self._invoke(level, index)

    # ------------------------------------------------------------------ closing

    def _invoke(self, level: _Level, index: int) -> None:
        entry = level.menu.entries[index]
        if entry["type"] == "check":
            entry["variable"].set(entry["offvalue"] if _marked(entry) else entry["onvalue"])
        elif entry["type"] == "radio":
            entry["variable"].set(entry["value"])
        command = entry.get("command")
        owner = self.owner
        if self.smooth and self.clock.enabled:
            if index in level.lights and self._rippled != (level, index):  # chosen from the keyboard
                level.lights[index].press(self.clock, ms=RIPPLE_MS - 60)
            self._blink(level, index)
            self.dismiss(hold=BLINK_MS)
            if command is not None:
                owner.after(ACT_AFTER_MS, command)
            return
        self.dismiss()
        if command is not None:
            owner.after_idle(command)  # once the menu is gone, as Tk's own menus do

    def _blink(self, level: _Level, index: int) -> None:
        """The chosen item blinks once (on, off, on) in the accent colour: you see what you picked."""
        if level.canvas is None or not level.rows[index]:
            return
        canvas, pill, pics = level.canvas, level.pill, level.pics
        self.clock.stop(("menu-pill", level))  # wherever the highlight was going, it's on this item now
        level.pill_y = level.row_y[index][0]
        canvas.coords(pill, level.menu.theme.px(4), level.pill_y)

        def step(t):
            on = t < 0.35 or t > 0.65
            canvas.itemconfigure(pill, image=pics["chosen" if on else "lit"], state="normal")

        self.clock.tween(("menu-blink", level, index), BLINK_MS, step, ease=fx.linear)

    def dismiss(self, hold: int = 0) -> None:
        """Close the menu (and its submenus). `hold`: ms the windows stay put before fading (modern look)."""
        if self.closed:
            return
        self.closed = True
        self._cancel_timer()
        if self.poll is not None:
            try:
                self.owner.after_cancel(self.poll)
            except tk.TclError:
                pass
        self._give_back_keys()
        if self.levels:
            try:
                self.levels[0].win.grab_release()
            except tk.TclError:
                pass
            for level in reversed(self.levels):
                self._vanish(level.win, CLOSE_MS + hold, hold / (CLOSE_MS + hold))
        self.levels = []
        self.paths = {}
        if self.prev_grab and self._call("winfo", "exists", self.prev_grab) == "1":
            self._call("grab", "set", *(("-global",) if self.prev_grab_global else ()), self.prev_grab)
        if self.menu._session is self:
            self.menu._session = None
        if self.menu.on_close is not None:
            self.menu.on_close()
