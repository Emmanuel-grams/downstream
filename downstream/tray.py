"""The notification-area (system tray) icon, with its tooltip and right-click menu.

It runs on its own thread with a hidden window that receives the icon's mouse messages, so it
never waits on Tk. Clicks and menu choices are handed to the app through on_command(name), which
must be safe to call from another thread (the app puts them on its UI queue).

The icon comes back by itself when Explorer restarts (the TaskbarCreated broadcast), and if
Explorer isn't ready yet when Downstream starts at sign-in, adding it is retried for a while.
"""

from __future__ import annotations

import ctypes
import logging
import sys
import threading
from pathlib import Path
from typing import Callable

from .i18n import tr
from .winapi import IS_WINDOWS

log = logging.getLogger(__name__)

# Menu item IDs and the commands they send.
_MENU = {
    1: "show",
    2: "add",
    3: "pause_all",
    4: "resume_all",
    5: "toggle_queue",
    6: "toggle_browser",
    7: "quit",
}

if IS_WINDOWS:
    from ctypes import wintypes

    LRESULT = ctypes.c_ssize_t
    WNDPROC = ctypes.WINFUNCTYPE(LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

    class WNDCLASSEXW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                    ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                    ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                    ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR),
                    ("hIconSm", wintypes.HICON)]

    class _GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8)]

    class NOTIFYICONDATAW(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("hWnd", wintypes.HWND), ("uID", wintypes.UINT),
                    ("uFlags", wintypes.UINT), ("uCallbackMessage", wintypes.UINT), ("hIcon", wintypes.HICON),
                    ("szTip", wintypes.WCHAR * 128), ("dwState", wintypes.DWORD), ("dwStateMask", wintypes.DWORD),
                    ("szInfo", wintypes.WCHAR * 256), ("uVersion", wintypes.UINT),
                    ("szInfoTitle", wintypes.WCHAR * 64), ("dwInfoFlags", wintypes.DWORD), ("guidItem", _GUID),
                    ("hBalloonIcon", wintypes.HICON)]

    def _api():
        """Private DLL handles, so these prototypes don't change ctypes.windll's shared ones."""
        u = ctypes.WinDLL("user32", use_last_error=True)
        s = ctypes.WinDLL("shell32", use_last_error=True)
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        H, U, W, L = wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
        protos = {
            (u, "RegisterClassExW"): (wintypes.ATOM, [ctypes.POINTER(WNDCLASSEXW)]),
            (u, "CreateWindowExW"): (H, [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                         ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, H,
                                         wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]),
            (u, "DefWindowProcW"): (LRESULT, [H, U, W, L]),
            (u, "DestroyWindow"): (wintypes.BOOL, [H]),
            (u, "GetMessageW"): (wintypes.BOOL, [ctypes.POINTER(wintypes.MSG), H, U, U]),
            (u, "TranslateMessage"): (wintypes.BOOL, [ctypes.POINTER(wintypes.MSG)]),
            (u, "DispatchMessageW"): (LRESULT, [ctypes.POINTER(wintypes.MSG)]),
            (u, "PostMessageW"): (wintypes.BOOL, [H, U, W, L]),
            (u, "PostQuitMessage"): (None, [ctypes.c_int]),
            (u, "RegisterWindowMessageW"): (U, [wintypes.LPCWSTR]),
            (u, "CreatePopupMenu"): (wintypes.HMENU, []),
            (u, "AppendMenuW"): (wintypes.BOOL, [wintypes.HMENU, U, ctypes.c_size_t, wintypes.LPCWSTR]),
            (u, "SetMenuDefaultItem"): (wintypes.BOOL, [wintypes.HMENU, U, U]),
            (u, "TrackPopupMenu"): (wintypes.BOOL, [wintypes.HMENU, U, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                                    H, wintypes.LPVOID]),
            (u, "DestroyMenu"): (wintypes.BOOL, [wintypes.HMENU]),
            (u, "GetCursorPos"): (wintypes.BOOL, [ctypes.POINTER(wintypes.POINT)]),
            (u, "SetForegroundWindow"): (wintypes.BOOL, [H]),
            (u, "LoadImageW"): (wintypes.HANDLE, [wintypes.HINSTANCE, wintypes.LPCWSTR, U, ctypes.c_int,
                                                  ctypes.c_int, U]),
            (u, "LoadIconW"): (wintypes.HICON, [wintypes.HINSTANCE, wintypes.LPVOID]),
            (u, "DestroyIcon"): (wintypes.BOOL, [wintypes.HICON]),
            (u, "GetSystemMetrics"): (ctypes.c_int, [ctypes.c_int]),
            (u, "SetTimer"): (ctypes.c_size_t, [H, ctypes.c_size_t, U, wintypes.LPVOID]),
            (u, "KillTimer"): (wintypes.BOOL, [H, ctypes.c_size_t]),
            (s, "Shell_NotifyIconW"): (wintypes.BOOL, [wintypes.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]),
            (k, "GetModuleHandleW"): (wintypes.HMODULE, [wintypes.LPCWSTR]),
        }
        for (dll, name), (restype, argtypes) in protos.items():
            fn = getattr(dll, name)
            fn.restype, fn.argtypes = restype, argtypes
        return u, s, k

WM_NULL, WM_DESTROY, WM_CLOSE, WM_TIMER = 0x0000, 0x0002, 0x0010, 0x0113
WM_CONTEXTMENU, WM_LBUTTONUP, WM_RBUTTONUP = 0x007B, 0x0202, 0x0205
WM_APP = 0x8000
_WM_TRAY = WM_APP + 1  # the icon's mouse messages
_WM_ICON = WM_APP + 3  # it has another picture
_WM_REFRESH = WM_APP + 2  # new tooltip text
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP = 0x1, 0x2, 0x4
MF_STRING, MF_GRAYED, MF_CHECKED, MF_SEPARATOR = 0x0, 0x1, 0x8, 0x800
TPM_RIGHTBUTTON, TPM_NONOTIFY, TPM_RETURNCMD = 0x2, 0x80, 0x100
_RETRY_TIMER = 1
_CLASS_NAME = "DownstreamTrayWindow"

# Windows keeps a window class's procedure for the life of the process, so the class gets one
# shared procedure that finds the icon by its window, rather than a method of the first icon made
# (which would dangle after the icon is turned off and on again).
_icons: dict[int, "TrayIcon"] = {}
_shared_proc = None
_class_lock = threading.Lock()


def _dispatch(hwnd, msg, wparam, lparam):
    icon = _icons.get(hwnd)
    if icon is not None:
        return icon._wndproc(hwnd, msg, wparam, lparam)
    return _default_proc(hwnd, msg, wparam, lparam)


def _default_proc(hwnd, msg, wparam, lparam):
    return _DEF_PROC(hwnd, msg, wparam, lparam)


if IS_WINDOWS:
    _DEF_PROC = ctypes.WinDLL("user32").DefWindowProcW
    _DEF_PROC.restype = LRESULT
    _DEF_PROC.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]


def icon_file() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", "")) / "assets" / "downstream.ico"
    return Path(__file__).resolve().parent.parent / "assets" / "downstream.ico"


class TrayIcon:
    def __init__(self, tooltip: str, on_command: Callable[[str], None], icon: str = ""):
        """icon: an .ico file ("": the program's own)."""
        self._tip = tooltip
        self._icon_path = icon
        self._on_command = on_command
        # Written by the UI thread, read here when the menu opens (one dict swap, so no lock).
        self.state: dict = {}
        self._hwnd = None
        self._thread: threading.Thread | None = None
        self._ready = threading.Event()
        self.added = False  # the icon is currently showing
        self._retries = 0

    @property
    def running(self) -> bool:
        return self._hwnd is not None

    def start(self) -> bool:
        if not IS_WINDOWS:
            return False
        self._thread = threading.Thread(target=self._run, daemon=True, name="ds-tray")
        self._thread.start()
        self._ready.wait(5)
        return self.running

    def stop(self) -> None:
        if self._hwnd is not None:
            self._u.PostMessageW(self._hwnd, WM_CLOSE, 0, 0)
        if self._thread is not None:
            self._thread.join(3)
        self._thread = None

    def set_tooltip(self, text: str) -> None:
        text = text[:127]
        if text != self._tip:
            self._tip = text
            if self._hwnd is not None:
                self._u.PostMessageW(self._hwnd, _WM_REFRESH, 0, 0)

    def set_icon(self, path: str) -> None:
        if path != self._icon_path:
            self._icon_path = path
            if self._hwnd is not None:
                self._u.PostMessageW(self._hwnd, _WM_ICON, 0, 0)

    # ------------------------------------------------------------------ tray thread

    def _run(self):
        global _shared_proc
        try:
            self._u, self._s, k = _api()
            hinst = k.GetModuleHandleW(None)
            with _class_lock:
                if _shared_proc is None:
                    proc = WNDPROC(_dispatch)
                    wc = WNDCLASSEXW(cbSize=ctypes.sizeof(WNDCLASSEXW), lpfnWndProc=proc, hInstance=hinst,
                                     lpszClassName=_CLASS_NAME)
                    if not self._u.RegisterClassExW(ctypes.byref(wc)):
                        raise ctypes.WinError(ctypes.get_last_error())
                    _shared_proc = proc  # kept for the life of the process, as Windows expects
            self._taskbar_created = self._u.RegisterWindowMessageW("TaskbarCreated")
            self._hicon = self._load_icon()
            # A hidden top-level window (not message-only: those miss the TaskbarCreated broadcast).
            hwnd = self._u.CreateWindowExW(0, _CLASS_NAME, "Downstream tray", 0, 0, 0, 0, 0, None, None, hinst, None)
            if not hwnd:
                raise ctypes.WinError(ctypes.get_last_error())
            _icons[hwnd] = self
            self._hwnd = hwnd
            self._add()
        except Exception:
            log.exception("Could not create the tray icon")
            self._hwnd = None
            self._ready.set()
            return
        self._ready.set()
        msg = wintypes.MSG()
        while self._u.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            self._u.TranslateMessage(ctypes.byref(msg))
            self._u.DispatchMessageW(ctypes.byref(msg))
        _icons.pop(hwnd, None)
        if self._hicon:
            self._u.DestroyIcon(self._hicon)
        self._hwnd = None

    def _load_icon(self):
        size = self._u.GetSystemMetrics(49) or 16  # SM_CXSMICON: the tray's icon size at this DPI
        for path in (Path(self._icon_path) if self._icon_path else None, icon_file()):
            if path is not None and path.is_file():
                h = self._u.LoadImageW(None, str(path), 1, size, size, 0x10)  # IMAGE_ICON, LR_LOADFROMFILE
                if h:
                    return h
        return self._u.LoadIconW(None, ctypes.c_void_p(32512))  # IDI_APPLICATION

    def _data(self, flags: int) -> "NOTIFYICONDATAW":
        nid = NOTIFYICONDATAW(cbSize=ctypes.sizeof(NOTIFYICONDATAW), hWnd=self._hwnd, uID=1, uFlags=flags,
                              uCallbackMessage=_WM_TRAY, hIcon=self._hicon)
        nid.szTip = self._tip
        return nid

    def _add(self):
        self.added = bool(self._s.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._data(NIF_MESSAGE | NIF_ICON | NIF_TIP))))
        if self.added:
            self._u.KillTimer(self._hwnd, _RETRY_TIMER)
        elif self._retries < 60:
            # Right after sign-in Explorer may not be ready; try again every two seconds for two minutes.
            self._retries += 1
            self._u.SetTimer(self._hwnd, _RETRY_TIMER, 2000, None)
        else:
            self._u.KillTimer(self._hwnd, _RETRY_TIMER)

    def _wndproc(self, hwnd, msg, wparam, lparam):
        try:
            if msg == _WM_TRAY:
                event = lparam & 0xFFFF
                if event == WM_LBUTTONUP:
                    self._send("click")
                elif event in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self._menu(hwnd)
                return 0
            if msg == _WM_REFRESH:
                if self.added:
                    self._s.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self._data(NIF_TIP)))
                return 0
            if msg == _WM_ICON:
                old, self._hicon = self._hicon, self._load_icon()
                if self.added:
                    self._s.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self._data(NIF_ICON)))
                if old:
                    self._u.DestroyIcon(old)
                return 0
            if msg == WM_TIMER and wparam == _RETRY_TIMER:
                self._add()
                return 0
            if msg == self._taskbar_created:  # Explorer restarted: the old icon is gone
                self._retries = 0
                self._add()
                return 0
            if msg == WM_CLOSE:
                self._u.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                if self.added:
                    self._s.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._data(0)))
                    self.added = False
                self._u.PostQuitMessage(0)
                return 0
        except Exception:
            log.exception("Tray icon message %#x failed", msg)
        return _default_proc(hwnd, msg, wparam, lparam)

    def _menu(self, hwnd):
        st = self.state
        u = self._u
        menu = u.CreatePopupMenu()
        try:
            def item(cmd_id, text, enabled=True, checked=False):
                flags = MF_STRING | (0 if enabled else MF_GRAYED) | (MF_CHECKED if checked else 0)
                u.AppendMenuW(menu, flags, cmd_id, text)

            def separator():
                u.AppendMenuW(menu, MF_SEPARATOR, 0, None)

            item(1, tr("Open Downstream"))
            u.SetMenuDefaultItem(menu, 1, 0)
            item(2, tr("Add download…"))
            separator()
            item(3, tr("Pause all"), enabled=st.get("can_pause", True))
            item(4, tr("Resume all"), enabled=st.get("can_resume", True))
            item(5, tr("Stop the queue") if st.get("queue_running") else tr("Start the queue"))
            separator()
            if "browser" in st:  # only while the browser extension is part of the app
                item(6, tr("Take downloads from browsers"), checked=st["browser"])
                separator()
            item(7, tr("Quit Downstream"))
            # Without the foreground switch and the WM_NULL after, the menu won't close when
            # you click elsewhere (a long-standing notification-area quirk).
            u.SetForegroundWindow(hwnd)
            pt = wintypes.POINT()
            u.GetCursorPos(ctypes.byref(pt))
            chosen = u.TrackPopupMenu(menu, TPM_RIGHTBUTTON | TPM_NONOTIFY | TPM_RETURNCMD, pt.x, pt.y, 0, hwnd, None)
            u.PostMessageW(hwnd, WM_NULL, 0, 0)
        finally:
            u.DestroyMenu(menu)
        if chosen in _MENU:
            self._send(_MENU[chosen])

    def _send(self, command: str):
        try:
            self._on_command(command)
        except Exception:
            log.exception("Tray command %s failed", command)
