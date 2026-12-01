"""Keys that work in any program (RegisterHotKey), to add the link that was copied.

Windows gives them to a thread of their own here, which only says that they were pressed.
"""

from __future__ import annotations

import ctypes
import logging
import threading
from typing import Callable

from .winapi import IS_WINDOWS

log = logging.getLogger(__name__)

_MODIFIERS = {"Alt": 1, "Ctrl": 2, "Shift": 4}
_NO_REPEAT = 0x4000
_KEYS = {"Up": 0x26, "Down": 0x28, "Left": 0x25, "Right": 0x27, "Home": 0x24, "End": 0x23, "PageUp": 0x21, "PageDown": 0x22,
         "Insert": 0x2D, "Ins": 0x2D, "Delete": 0x2E, "Space": 0x20, "Enter": 0x0D, "Backspace": 0x08}


def key_code(key: str) -> int:
    """Windows' number for a key as Downstream writes it (0 if it has none)."""
    if key in _KEYS:
        return _KEYS[key]
    if len(key) > 1 and key[0] == "F" and key[1:].isdigit() and 1 <= int(key[1:]) <= 12:
        return 0x6F + int(key[1:])
    if len(key) != 1:
        return 0
    if key.isascii() and key.isalnum():
        return ord(key.upper())
    if not IS_WINDOWS:
        return 0
    found = ctypes.windll.user32.VkKeyScanW(ctypes.c_wchar(key)) & 0xFFFF
    return found & 0xFF if found != 0xFFFF and not found >> 8 else 0  # (only keys typed without Shift)


class Hotkey(threading.Thread):
    """keys: as in the keyboard shortcuts' window, "Ctrl+Alt+D". ok: whether Windows gave them to us."""

    def __init__(self, keys: str, pressed: Callable[[], None]):
        super().__init__(daemon=True, name="ds-hotkey")
        from .ui.keys import split

        modifiers, key = split(keys)
        self.keys, self.pressed = keys, pressed
        self._flags, self._code = sum(_MODIFIERS[m] for m in modifiers), key_code(key)
        self.ok = False
        self._ready = threading.Event()
        self._id = 0

    def begin(self) -> bool:
        if not IS_WINDOWS or not self._code:
            return False
        self.start()
        self._ready.wait(3.0)
        return self.ok

    def run(self) -> None:
        from ctypes import wintypes

        user = ctypes.windll.user32
        user.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
        user.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT, wintypes.UINT]
        self._id = ctypes.windll.kernel32.GetCurrentThreadId()
        message = wintypes.MSG()
        user.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)  # (the thread has its message queue from here on)
        self.ok = bool(user.RegisterHotKey(None, 1, self._flags | _NO_REPEAT, self._code))
        self._ready.set()
        if not self.ok:
            log.info("The keys %s are another program's", self.keys)
            return
        try:
            while user.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == 0x0312:  # WM_HOTKEY
                    try:
                        self.pressed()
                    except Exception:  # noqa: BLE001 - the next press may go better
                        log.exception("The keys for any program")
        finally:
            user.UnregisterHotKey(None, 1)

    def stop(self) -> None:
        if self._id and self.is_alive():
            ctypes.windll.user32.PostThreadMessageW(self._id, 0x0012, 0, 0)  # WM_QUIT
            self.join(2.0)
