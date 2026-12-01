"""Progress on the taskbar icon (Windows' ITaskbarList3), as file copies show it."""

from __future__ import annotations

import ctypes
import logging

from .winapi import IS_WINDOWS

log = logging.getLogger(__name__)

NONE, UNKNOWN, NORMAL, ERROR, PAUSED = 0, 1, 2, 4, 8  # TBPF_…


class Taskbar:
    """For one window, on the thread it belongs to."""

    def __init__(self, window):
        self.window = window
        self._list = None
        self._gone = not IS_WINDOWS
        self._shown: tuple[int, int] | None = (NONE, 0)

    def show(self, state: int, fraction: float = 0.0) -> None:
        """What the icon shows (nothing is done if it shows that already)."""
        want = state, int(1000 * min(1.0, max(0.0, fraction))) if state in (NORMAL, ERROR, PAUSED) else 0
        if self._gone or want == self._shown:
            return
        try:
            self._set(*want)
            self._shown = want
        except OSError as e:
            log.info("No progress on the taskbar: %s", e)
            self._gone = True

    def _set(self, state: int, value: int) -> None:
        from ctypes import wintypes

        from .com import create_instance

        user32 = ctypes.WinDLL("user32")
        user32.GetAncestor.restype = wintypes.HWND
        user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
        hwnd = user32.GetAncestor(self.window.winfo_id(), 2)  # GA_ROOT
        if self._list is None:
            ctypes.windll.ole32.CoInitializeEx(None, 0x2)
            self._list = create_instance("{56FDF344-FD6D-11d0-958A-006097C9A090}", "{EA1AFB91-9E28-4B86-90E9-9E9F8A5EEFAF}")
            self._list.call(3, ())  # HrInit
        # SetProgressState 10, SetProgressValue 9
        self._list.call(10, (wintypes.HWND, ctypes.c_int), hwnd, state)
        if state in (NORMAL, ERROR, PAUSED):
            self._list.call(9, (wintypes.HWND, ctypes.c_ulonglong, ctypes.c_ulonglong), hwnd, value, 1000)

    def close(self) -> None:
        it, self._list, self._gone = self._list, None, True
        if it is not None:
            try:
                with it:
                    pass
            except OSError:
                pass


def progress(tasks) -> tuple[int, float]:
    """(state, how far) for the downloads that are running, taken together."""
    running = [t for t in tasks if t.is_running and not t.stopping]
    if not running:
        return NONE, 0.0
    sized = [t for t in running if t.size]
    if not sized:
        return UNKNOWN, 0.0
    waiting = all(t.retry_at is not None for t in running)
    total = sum(t.size for t in sized)
    return PAUSED if waiting else NORMAL, sum(min(t.downloaded, t.size) for t in sized) / total
