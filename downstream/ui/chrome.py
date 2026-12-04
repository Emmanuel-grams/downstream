"""The main window's own title bar (Windows 11): Windows' strip goes, and the toolbar's row takes its place, with the
title at its left and the minimize, maximize and close buttons in its top right-hand corner.

Windows still does a title bar's work. Where nothing in the row takes the pointer, the row is the title bar as far as
Windows is concerned: dragging it moves the window (and snaps it), double-clicking it maximizes the window,
right-clicking it opens the window menu, and its top edge and corners resize the window. The maximize button is
Windows' own maximize button too, so Windows 11's snap layouts open over it. Downstream only draws the buttons and
says where everything is.

How: Tk's frame window (its "wrapper") is subclassed. It tells Windows that the client area starts at the very top of
the window (WM_NCCALCSIZE), and says what is where (WM_NCHITTEST); the windows Tk makes for the row's widgets pass that
question on to it (HTTRANSPARENT) where the row should act as a title bar.

A window procedure here never calls Tk through tkinter: tkinter keeps the Python thread state where only its own calls
look for it, and a call made from a ctypes callback inside Tk's event loop would lose it (the next Python binding Tk
ran would then stop the program). What Windows tells a procedure that Tk has to show (the pointer over the maximize
button, the window maximized, or no longer active) is queued for Tk as an event instead, with Tcl's C API, and shown
from there.
"""

from __future__ import annotations

import atexit
import ctypes
import sys
import tkinter as tk
from tkinter import font as tkfont

from .. import APP_NAME, winapi
from ..i18n import tr
from . import fx, motion
from .touches import Fading, lit, unlit
from .widgets import Tooltip

IS_WINDOWS = sys.platform == "win32"
ON = True  # (False: Windows' own title bar, as before)

WIDTH = 46  # a button's width, as Windows 11's own (at 100 %)
GLYPH = 10  # their glyphs' size
CLOSE = "#c42b1c"  # the close button under the pointer: Windows 11's red
GLYPHS = {"minimize": "", "maximize": "", "restore": "", "close": ""}  # Segoe Fluent Icons
PLAIN = {"minimize": "–", "maximize": "□", "restore": "❐", "close": "✕"}  # (without them)
ORDER = ("minimize", "maximize", "close")
EVENT = "<<TitleBar>>"  # (queued for Tk when Windows says something the title bar shows)
TAG = "DownstreamFrame"  # (a binding tag only the main window itself has: see TitleBar)

WM_WINDOWPOSCHANGED, WM_NCDESTROY, WM_NCCALCSIZE, WM_NCHITTEST, WM_NCACTIVATE = 0x0047, 0x0082, 0x0083, 0x0084, 0x0086
WM_NCMOUSEMOVE, WM_NCLBUTTONDOWN, WM_NCLBUTTONUP, WM_NCLBUTTONDBLCLK = 0x00A0, 0x00A1, 0x00A2, 0x00A3
WM_NCMOUSELEAVE, WM_SYSCOMMAND = 0x02A2, 0x0112
SC_MINIMIZE, SC_MAXIMIZE, SC_CLOSE, SC_RESTORE = 0xF020, 0xF030, 0xF060, 0xF120
HTTRANSPARENT, HTCLIENT, HTCAPTION, HTMAXBUTTON, HTTOP, HTTOPLEFT, HTTOPRIGHT = -1, 1, 2, 9, 12, 13, 14
SM_CYFRAME, SM_CXPADDEDBORDER = 33, 92
_ID = 0x4453  # this subclass's number, for Windows ("DS")


def zone(x: int, y: int, width: int, maximized: bool, edge: int, row: int,
         maximize: tuple[int, int, int, int] | None) -> int:
    """What is at (x, y) in the window's client area, where Windows itself sees only the client area: the top edge, to
    resize the window by (not while it's maximized), the maximize button, the title bar (the rest of the row), or the
    window's contents."""
    if not maximized and y < edge:
        return HTTOPLEFT if x < 2 * edge else HTTOPRIGHT if x >= width - 2 * edge else HTTOP
    if maximize and maximize[0] <= x < maximize[2] and maximize[1] <= y < maximize[3]:
        return HTMAXBUTTON
    return HTCAPTION if y < row else HTCLIENT


def passes(role: str, y: int, maximized: bool, edge: int, row: int) -> bool:
    """Whether a widget's window leaves the pointer at height y to the frame (see zone): the row's own parts do wherever
    they are in it, the maximize button always does, and what takes the pointer (the buttons, the search box) does
    at the top edge, so that the window can be resized there."""
    if role == "maximize" or (role == "row" and y < row):
        return True
    return not maximized and y < edge


def _walk(widget: tk.Misc):
    yield widget
    for child in widget.winfo_children():
        yield from _walk(child)


# --------------------------------------------------------------------------- Windows

if IS_WINDOWS:
    from ctypes import wintypes

    LRESULT = ctypes.c_ssize_t
    SUBCLASSPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM,
                                      ctypes.c_size_t, ctypes.c_size_t)

    class _NCCALCSIZE_PARAMS(ctypes.Structure):
        _fields_ = [("rgrc", wintypes.RECT * 3), ("lppos", ctypes.c_void_p)]

    class _TRACKMOUSEEVENT(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("dwFlags", wintypes.DWORD), ("hwndTrack", wintypes.HWND),
                    ("dwHoverTime", wintypes.DWORD)]

    class _APPBARDATA(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uCallbackMessage", wintypes.UINT),
                    ("uEdge", wintypes.UINT), ("rc", wintypes.RECT), ("lParam", wintypes.LPARAM)]

    class _MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]

    def _api():
        """Private DLL handles, so these prototypes don't change ctypes.windll's shared ones."""
        user, common, shell = ctypes.WinDLL("user32"), ctypes.WinDLL("comctl32"), ctypes.WinDLL("shell32")
        kernel = ctypes.WinDLL("kernel32")
        H, U, W, L = wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
        for dll, name, restype, argtypes in (
                (common, "SetWindowSubclass", wintypes.BOOL, [H, SUBCLASSPROC, ctypes.c_size_t, ctypes.c_size_t]),
                (common, "RemoveWindowSubclass", wintypes.BOOL, [H, SUBCLASSPROC, ctypes.c_size_t]),
                (common, "DefSubclassProc", LRESULT, [H, U, W, L]),
                (user, "GetParent", H, [H]),
                (user, "SetWindowPos", wintypes.BOOL, [H, H, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, U]),
                (user, "PostMessageW", wintypes.BOOL, [H, U, W, L]),
                (user, "IsZoomed", wintypes.BOOL, [H]),
                (user, "IsIconic", wintypes.BOOL, [H]),
                (user, "ScreenToClient", wintypes.BOOL, [H, ctypes.POINTER(wintypes.POINT)]),
                (user, "GetClientRect", wintypes.BOOL, [H, ctypes.POINTER(wintypes.RECT)]),
                (user, "GetWindowRect", wintypes.BOOL, [H, ctypes.POINTER(wintypes.RECT)]),
                (user, "GetSystemMetrics", ctypes.c_int, [ctypes.c_int]),
                (user, "TrackMouseEvent", wintypes.BOOL, [ctypes.POINTER(_TRACKMOUSEEVENT)]),
                (user, "MonitorFromWindow", wintypes.HMONITOR, [H, wintypes.DWORD]),
                (user, "GetMonitorInfoW", wintypes.BOOL, [wintypes.HMONITOR, ctypes.POINTER(_MONITORINFO)]),
                (shell, "SHAppBarMessage", ctypes.c_size_t, [wintypes.DWORD, ctypes.POINTER(_APPBARDATA)]),
                (kernel, "GetModuleHandleW", wintypes.HMODULE, [wintypes.LPCWSTR])):
            function = getattr(dll, name)
            function.restype, function.argtypes = restype, argtypes
        return user, common, shell, kernel

    _user, _common, _shell, _kernel = _api()

# Every window this changes, with its title bar and what it is: "frame" (Tk's frame window), "row" (a part of the row
# that doesn't take the pointer), "edge" (one that does) or "maximize" (the maximize button).
_windows: dict[int, tuple["TitleBar", str]] = {}


def _procedure(hwnd, msg, wparam, lparam, _id, _data):
    entry = _windows.get(hwnd)
    if entry is not None:
        if msg == WM_NCDESTROY:
            _forget(hwnd)
        else:
            bar, role = entry
            try:
                if role == "frame":
                    result = bar._frame_message(hwnd, msg, wparam, lparam)
                elif msg == WM_NCHITTEST:
                    result = bar._child_hit(role, lparam)
                else:
                    result = None
            except Exception:
                result = None
            if result is not None:
                return result
    return _common.DefSubclassProc(hwnd, msg, wparam, lparam)


if IS_WINDOWS:
    _PROCEDURE = SUBCLASSPROC(_procedure)  # (Windows keeps calling it: it lives as long as Downstream does)


def _subclass(hwnd: int, bar: "TitleBar", role: str) -> None:
    if hwnd in _windows or _common.SetWindowSubclass(hwnd, _PROCEDURE, _ID, 0):
        _windows[hwnd] = (bar, role)


def _forget(hwnd: int) -> None:
    _common.RemoveWindowSubclass(hwnd, _PROCEDURE, _ID)
    _windows.pop(hwnd, None)


@atexit.register
def _forget_all() -> None:
    """(Before Python goes: a window Tk destroyed after that would call a procedure that's no longer there.)"""
    for hwnd in list(_windows):
        try:
            _forget(hwnd)
        except Exception:
            pass


class _Tcl:
    """Tcl's C API, to queue an event for Tk from a window procedure (see the notes at the top). None of it calls
    Python, so it can be used wherever the procedure is called from."""

    NAMES = (("tcl86t.dll", ctypes.c_int), ("tcl86.dll", ctypes.c_int), ("tcl90.dll", ctypes.c_ssize_t),
             ("tcl9tcl90.dll", ctypes.c_ssize_t))

    def __init__(self, root: tk.Tk):
        self.interp = ctypes.c_void_p(root.tk.interpaddr())
        self.script = f"event generate {root._w} {EVENT} -when tail".encode()
        for name, size in self.NAMES:
            handle = _kernel.GetModuleHandleW(name)
            if handle:
                tcl = ctypes.CDLL(name, handle=handle)
                break
        else:
            raise OSError("Tcl isn't loaded")
        self.eval, self.save, self.restore = tcl.Tcl_EvalEx, tcl.Tcl_SaveInterpState, tcl.Tcl_RestoreInterpState
        self.eval.argtypes, self.eval.restype = [ctypes.c_void_p, ctypes.c_char_p, size, ctypes.c_int], ctypes.c_int
        self.save.argtypes, self.save.restype = [ctypes.c_void_p, ctypes.c_int], ctypes.c_void_p
        self.restore.argtypes, self.restore.restype = [ctypes.c_void_p, ctypes.c_void_p], ctypes.c_int

    def tell(self) -> None:
        """Queue the title bar's event: Tk handles it in its turn, as it does any other."""
        state = self.save(self.interp, 0)  # (what the program was in the middle of, if anything, is left as it was)
        try:
            self.eval(self.interp, self.script, -1, 0x20000)  # TCL_EVAL_GLOBAL
        finally:
            self.restore(self.interp, state)


def make(root: tk.Tk, theme) -> "TitleBar | None":
    """The main window's title bar, or None where Windows' own stays (before Windows 11, or elsewhere)."""
    if not (ON and IS_WINDOWS and winapi.rounds_windows()):
        return None
    try:
        return TitleBar(root, theme, _Tcl(root))
    except (OSError, AttributeError, tk.TclError):
        return None


# --------------------------------------------------------------------------- the title bar

class TitleBar:
    """The toolbar's row as the window's title bar: made once for the main window, and given each new toolbar (each
    time the window's contents are built: see take). Its title, and its buttons on the main window itself, in the top
    right-hand corner, over the room the row leaves them."""

    def __init__(self, root: tk.Tk, theme, tcl: _Tcl):
        self.root, self.theme, self.tcl = root, theme, tcl
        self.frame = 0  # Tk's frame window, once it has one
        self.on = False  # the row is the title bar (False: Windows' own is there)
        self.row = 0  # how far down the row goes, in the window's client area
        self.maximize_box: tuple[int, int, int, int] | None = None  # (left, top, right, bottom), there too
        self.zoomed = False  # the window is maximized
        self.active = True
        self.hover = self.down = False  # the maximize button's (Windows tells the frame window)
        self.buttons: dict[str, CaptionButton] = {}
        self.title: tk.Label | None = None
        self.room: tk.Frame | None = None
        self.line: tk.Misc | None = None
        self._row: tk.Misc | None = None
        self._active: list[tk.Misc] = []
        self.font = tkfont.Font(root)
        root.bindtags(root.bindtags()[:1] + (TAG,) + root.bindtags()[1:])  # (the window's own events, not its widgets')
        root.bind_class(TAG, "<Map>", lambda e: self.install(), add="+")
        root.bind(EVENT, lambda e: self._told(), add="+")

    # ---- what main_window makes with it

    def make_title(self, row: tk.Frame) -> tk.Label:
        """The title, for the row's left end (left of the menu button)."""
        self.title = tk.Label(row, text=APP_NAME, font=self.theme.fonts["base"], borderwidth=0)
        self.title.said_as = APP_NAME
        self._color_title()
        return self.title

    def make_room(self, row: tk.Frame) -> tk.Frame:
        """The room the buttons need at the row's right end."""
        self.room = tk.Frame(row, width=3 * self.theme.px(WIDTH), height=1, bg=self.theme.c["bg"])
        return self.room

    def take(self, row: tk.Frame, line: tk.Misc, active: list[tk.Misc]) -> None:
        """This build's toolbar is the title bar: `row` (with what make_title and make_room made in it), `line` the
        hairline under it (where the row ends), and `active` what in it takes the pointer."""
        self.line, self._row, self._active = line, row, list(active)
        self._make_font()
        self.buttons = {kind: CaptionButton(self, kind) for kind in ORDER}
        for button in self.buttons.values():
            button.place(relx=1.0, x=0, y=0, anchor="ne", width=1, height=1)
        line.bind("<Configure>", lambda e: self._lay_out(), add="+")
        if not self.on:
            self.on = True
            self._frame_changed()
        self.root.after_idle(lambda: (self._lay_out(), self._register()))

    def give_back(self) -> None:
        """Windows' own title bar again (for the retired modern look's header)."""
        self.buttons, self.title, self.room, self.line, self._row, self._active = {}, None, None, None, None, []
        if self.on:
            self.on = False
            self._frame_changed()

    def install(self) -> None:
        """Change Tk's frame window, once there is one (and the new one, if Tk ever makes it again)."""
        hwnd = _user.GetParent(self.root.winfo_id()) or 0
        if not hwnd or hwnd == self.frame:
            return
        self.frame = hwnd
        _subclass(hwnd, self, "frame")
        self.zoomed = bool(_user.IsZoomed(hwnd))
        self._frame_changed()

    def recolor(self) -> None:
        """In the theme's colours (and sizes) now."""
        self._make_font()
        if self.room is not None and self.room.winfo_exists():
            self.room.configure(bg=self.theme.c["bg"], width=3 * self.theme.px(WIDTH))
        self._color_title()
        for button in self.buttons.values():
            if button.winfo_exists():
                button.recolor()
        self._lay_out()

    def command(self, code: int) -> None:
        """Ask Windows to minimize, maximize, restore or close the window, as its own buttons do."""
        if self.frame:
            _user.PostMessageW(self.frame, WM_SYSCOMMAND, code, 0)

    # ---- laying it out

    def _make_font(self) -> None:
        family = self.theme.icon_family
        if family:
            self.font.configure(family=family, size=-self.theme.px(GLYPH))
        else:
            self.font.configure(**self.theme.fonts["base"].actual())

    def _color_title(self) -> None:
        if self.title is not None and self.title.winfo_exists():
            c = self.theme.c
            self.title.configure(bg=c["bg"], fg=c["text"] if self.active else c["muted"])

    def _lay_out(self) -> None:
        line = self.line
        if line is None or not line.winfo_exists() or not self.buttons:
            return
        width, row = line.winfo_width(), line.winfo_y()
        if width <= 1 or row <= 0:
            return
        w = self.theme.px(WIDTH)
        for i, kind in enumerate(reversed(ORDER)):
            self.buttons[kind].place_configure(x=-i * w, width=w, height=row)
        self.row, self.maximize_box = row, (width - 2 * w, 0, width - w, row)
        self._show_zoomed()

    def _register(self) -> None:
        """Tell the windows of the row's widgets what they are (see passes)."""
        if self.line is None or not self.line.winfo_exists():
            return
        roles = {self.root.winfo_id(): "row"}  # (the main window's own, under the row's margins)
        if self._row is not None and self._row.winfo_exists():
            for widget in _walk(self._row):
                roles[widget.winfo_id()] = "row"
        for part in self._active:
            if part.winfo_exists():
                for widget in _walk(part):
                    roles[widget.winfo_id()] = "edge"
        for kind, button in self.buttons.items():
            roles[button.winfo_id()] = "maximize" if kind == "maximize" else "edge"
        for hwnd, role in roles.items():
            _subclass(hwnd, self, role)

    def _show_zoomed(self) -> None:
        button = self.buttons.get("maximize")
        if button is not None and button.winfo_exists():
            button.show_glyph()

    def _frame_changed(self) -> None:
        """Have Windows measure the frame again (with or without its title bar), and keep what's in it the size it was:
        the window is that much shorter or taller instead. (Tk's size is its contents', which is what's kept between
        runs: otherwise it would grow by a title bar each time Downstream opens.)"""
        if not self.frame:
            return
        SWP_NOSIZE, SWP_NOMOVE, SWP_NOZORDER, SWP_NOACTIVATE, SWP_FRAMECHANGED = 0x1, 0x2, 0x4, 0x10, 0x20
        flags = SWP_NOMOVE | SWP_NOZORDER | SWP_NOACTIVATE
        before, after, outer = wintypes.RECT(), wintypes.RECT(), wintypes.RECT()
        _user.GetClientRect(self.frame, ctypes.byref(before))
        _user.SetWindowPos(self.frame, None, 0, 0, 0, 0, flags | SWP_NOSIZE | SWP_FRAMECHANGED)
        if _user.IsZoomed(self.frame) or _user.IsIconic(self.frame):
            return  # (its size is the screen's, or none)
        _user.GetClientRect(self.frame, ctypes.byref(after))
        wider, taller = after.right - before.right, after.bottom - before.bottom
        if not (wider or taller) or not _user.GetWindowRect(self.frame, ctypes.byref(outer)):
            return
        # (Tk's smallest size for the window may still count the title bar it had (as it does while the window is
        # hidden, when Downstream opens): not while it's put back to its size.)
        smallest = self.root.wm_minsize()
        self.root.wm_minsize(1, 1)
        try:
            width, height = outer.right - outer.left - wider, outer.bottom - outer.top - taller
            _user.SetWindowPos(self.frame, None, 0, 0, width, height, flags)
        finally:
            self.root.wm_minsize(*smallest)

    def _told(self) -> None:
        """Windows said something the title bar shows (queued by a window procedure)."""
        if not self.buttons:
            return
        self._show_zoomed()
        self._color_title()
        for kind, button in self.buttons.items():
            if button.winfo_exists():
                if kind == "maximize":
                    button.show(self.hover, self.down)
                else:
                    button.glide(motion.FAST)

    # ---- the window procedures (see _procedure): no tkinter in these

    def _edge(self) -> int:
        """How far down from the top the window can be resized (its frame's width)."""
        return _user.GetSystemMetrics(SM_CYFRAME) + _user.GetSystemMetrics(SM_CXPADDEDBORDER)

    def _point(self, lparam: int) -> tuple[int, int]:
        point = wintypes.POINT(ctypes.c_short(lparam & 0xFFFF).value, ctypes.c_short((lparam >> 16) & 0xFFFF).value)
        _user.ScreenToClient(self.frame, ctypes.byref(point))
        return point.x, point.y

    def _child_hit(self, role: str, lparam: int) -> int | None:
        if not (self.on and self.frame):
            return None
        _x, y = self._point(lparam)
        return HTTRANSPARENT if passes(role, y, bool(_user.IsZoomed(self.frame)), self._edge(), self.row) else None

    def _frame_message(self, hwnd: int, msg: int, wparam: int, lparam: int) -> int | None:
        if msg == WM_NCHITTEST:
            if not self.on:
                return None
            result = _common.DefSubclassProc(hwnd, msg, wparam, lparam)
            if result != HTCLIENT:
                return result  # (the frame's left, right and bottom edges)
            x, y = self._point(lparam)
            client = wintypes.RECT()
            _user.GetClientRect(hwnd, ctypes.byref(client))
            return zone(x, y, client.right, bool(_user.IsZoomed(hwnd)), self._edge(), self.row, self.maximize_box)
        if msg == WM_NCCALCSIZE:
            if not (wparam and self.on) or _user.IsIconic(hwnd):
                return None
            rect = _NCCALCSIZE_PARAMS.from_address(lparam).rgrc[0]
            top = rect.top
            result = _common.DefSubclassProc(hwnd, msg, wparam, lparam)
            try:
                self._client_area(hwnd, rect, top)
            except Exception:
                pass
            return result
        if msg == WM_WINDOWPOSCHANGED:  # (Tk answers it itself, so the WM_SIZE it would bring never comes)
            zoomed = bool(_user.IsZoomed(hwnd))
            if zoomed != self.zoomed and not _user.IsIconic(hwnd):
                self.zoomed = zoomed
                self._tell()
            return None
        if msg == WM_NCACTIVATE:
            if bool(wparam) != self.active:
                self.active = bool(wparam)
                self._tell()
            return None
        if not self.on:
            return None
        # The maximize button: Windows' own would be drawn over it (in the old style) if its messages went on.
        on_it = wparam == HTMAXBUTTON
        if msg == WM_NCMOUSEMOVE:
            if on_it:
                if not self.hover:
                    self.hover = True
                    TME_LEAVE, TME_NONCLIENT = 0x2, 0x10
                    track = _TRACKMOUSEEVENT(ctypes.sizeof(_TRACKMOUSEEVENT), TME_LEAVE | TME_NONCLIENT, hwnd, 0)
                    _user.TrackMouseEvent(ctypes.byref(track))
                    self._tell()
                return 0
            self._leave_button()
            return None
        if msg == WM_NCMOUSELEAVE:
            self._leave_button()
            return None
        if msg in (WM_NCLBUTTONDOWN, WM_NCLBUTTONDBLCLK) and on_it:
            self.down = True
            self._tell()
            return 0
        if msg == WM_NCLBUTTONUP and on_it:
            if self.down:
                self.down = False
                self._tell()
                self.command(SC_RESTORE if _user.IsZoomed(hwnd) else SC_MAXIMIZE)
            return 0
        return None

    def _leave_button(self) -> None:
        if self.hover or self.down:
            self.hover = self.down = False
            self._tell()

    def _client_area(self, hwnd: int, rect, top: int) -> None:
        """The client area from the window's top (Windows had put the title bar's height above it); while the window is
        maximized, from the screen's top (the frame is off the screen there), and a pixel short of a taskbar that
        hides itself (otherwise it wouldn't come back over a window as big as the screen)."""
        if not _user.IsZoomed(hwnd):
            rect.top = top
            return
        rect.top = top + self._edge()
        side = self._hidden_taskbar(hwnd)
        if side == 0:
            rect.left += 1
        elif side == 1:
            rect.top += 1
        elif side == 2:
            rect.right -= 1
        elif side == 3:
            rect.bottom -= 1

    def _hidden_taskbar(self, hwnd: int) -> int | None:
        """Which side of the window's screen a taskbar that hides itself is on (ABE_LEFT, TOP, RIGHT or BOTTOM)."""
        ABM_GETSTATE, ABM_GETAUTOHIDEBAREX, ABS_AUTOHIDE, MONITOR_DEFAULTTONEAREST = 0x4, 0xB, 0x1, 0x2
        data = _APPBARDATA(ctypes.sizeof(_APPBARDATA))
        if not _shell.SHAppBarMessage(ABM_GETSTATE, ctypes.byref(data)) & ABS_AUTOHIDE:
            return None
        info = _MONITORINFO(ctypes.sizeof(_MONITORINFO))
        if not _user.GetMonitorInfoW(_user.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST), ctypes.byref(info)):
            return None
        for side in range(4):
            data = _APPBARDATA(ctypes.sizeof(_APPBARDATA), None, 0, side, info.rcMonitor, 0)
            if _shell.SHAppBarMessage(ABM_GETAUTOHIDEBAREX, ctypes.byref(data)):
                return side
        return None

    def _tell(self) -> None:
        try:
            self.tcl.tell()
        except Exception:
            pass


class CaptionButton(Fading, tk.Label):
    """Minimize, maximize (or restore) and close, as Windows 11 draws its own: a glyph, a light fill under the pointer
    (Windows' red for close), dimmer while the window isn't active."""

    def __init__(self, bar: TitleBar, kind: str):
        tk.Label.__init__(self, bar.root, font=bar.font, borderwidth=0, highlightthickness=0, takefocus=0)
        self.bar, self.kind = bar, kind
        self.hover = self.down = False
        self.show_glyph()
        if kind != "maximize":  # (Windows tells the title bar about that one: see TitleBar._frame_message)
            self.bind("<Enter>", self._enter, add="+")
            self.bind("<Leave>", self._leave, add="+")
            self.bind("<ButtonPress-1>", self._press, add="+")
            self.bind("<ButtonRelease-1>", self._release, add="+")
            tip = (lambda: tr("Minimize")) if kind == "minimize" else (lambda: tr("Close"))
            Tooltip(self, tip, bar.theme)
        self.recolor()

    def show_glyph(self) -> None:
        kind = "restore" if self.kind == "maximize" and self.bar.zoomed else self.kind
        glyph = (GLYPHS if self.bar.theme.icon_family else PLAIN)[kind]
        if self.cget("text") != glyph:
            self.configure(text=glyph)

    def targets(self) -> dict[tuple[tk.Misc, str], str]:
        theme, c = self.bar.theme, self.bar.theme.c
        bg = c["bg"]
        if not (self.hover or self.down):
            fill, ink = bg, c["text"] if self.bar.active else c["faint"]
        elif theme.access.contrast:
            fill, ink = c["accent"], c["accent_text"]
        elif self.kind == "close":
            fill, ink = fx.mix(CLOSE, bg, 0.15) if self.down else CLOSE, "#ffffff"
        else:  # (pressed: a lighter fill than under the pointer, as Windows' own)
            fill, ink = (fx.mix(bg, c["hover"], 0.6), c["muted"]) if self.down else (c["hover"], c["text"])
        return {(self, "bg"): fill, (self, "fg"): ink}

    def show(self, hover: bool, down: bool) -> None:
        """(The maximize button: as Windows says the pointer is over it, or pressing it, and the window active or not.)"""
        self.hover, self.down = hover, down
        self.glide(motion.FASTER if hover or down else motion.FAST)  # (nothing, if it's already as it should be)

    def _enter(self, _e) -> None:
        self.hover = True
        lit(self, (self,), self._out)  # (out again even if Tk doesn't say the pointer left)
        self.glide(motion.FASTER)

    def _leave(self, _e) -> None:
        x, y = self.winfo_pointerxy()
        if self.winfo_containing(x, y) is self:
            return
        unlit(self)
        self._out()

    def _out(self) -> None:
        if self.hover or self.down:
            self.hover = self.down = False
            self.glide(motion.FAST)

    def _press(self, _e) -> None:
        self.down = True
        self.glide(motion.FASTER)

    def _release(self, e) -> None:
        pressed, self.down = self.down, False
        if pressed and 0 <= e.x < self.winfo_width() and 0 <= e.y < self.winfo_height():
            self.hover = False  # (the window goes, or asks first: either way the pointer is no longer here)
            unlit(self)
            self.recolor()
            self.bar.command(SC_MINIMIZE if self.kind == "minimize" else SC_CLOSE)
        else:
            self.glide(motion.NORMAL)
