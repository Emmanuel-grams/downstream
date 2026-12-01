"""Links and files dropped on the window (from a browser, or Explorer), through Windows' OLE drag and drop.

Tk knows nothing of it, so the window is registered as a drop target here, by hand. Windows calls the target's methods on the
window's own thread, in the middle of Tk's work: they must not call Tk, and only note what came. The window looks (take()).
"""

from __future__ import annotations

import collections
import ctypes
import logging
import os
import re

from ..winapi import IS_WINDOWS

log = logging.getLogger(__name__)

CF_UNICODETEXT, CF_HDROP = 13, 15
COPY, LINK = 1, 4
MOST = 4 * 1024 * 1024  # bytes of text that are looked at
MOST_FILES = 500
FILES = (".url", ".txt", ".metalink", ".meta4")

if IS_WINDOWS:
    from ctypes import wintypes

    from .. import com

    class FORMATETC(ctypes.Structure):
        _fields_ = [("cfFormat", ctypes.c_ushort), ("ptd", ctypes.c_void_p), ("dwAspect", wintypes.DWORD),
                    ("lindex", wintypes.LONG), ("tymed", wintypes.DWORD)]

    class STGMEDIUM(ctypes.Structure):
        _fields_ = [("tymed", wintypes.DWORD), ("hGlobal", ctypes.c_void_p), ("pUnkForRelease", ctypes.c_void_p)]

    _HR = ctypes.c_long
    _QI = ctypes.WINFUNCTYPE(_HR, ctypes.c_void_p, ctypes.POINTER(com.GUID), ctypes.POINTER(ctypes.c_void_p))
    _COUNT = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
    # POINTL is passed by value: two 32-bit numbers in one register.
    _ENTER = ctypes.WINFUNCTYPE(_HR, ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_longlong,
                                ctypes.POINTER(wintypes.DWORD))
    _OVER = ctypes.WINFUNCTYPE(_HR, ctypes.c_void_p, wintypes.DWORD, ctypes.c_longlong, ctypes.POINTER(wintypes.DWORD))
    _LEAVE = ctypes.WINFUNCTYPE(_HR, ctypes.c_void_p)

    class _Table(ctypes.Structure):
        _fields_ = [("QueryInterface", _QI), ("AddRef", _COUNT), ("Release", _COUNT), ("DragEnter", _ENTER), ("DragOver", _OVER),
                    ("DragLeave", _LEAVE), ("Drop", _ENTER)]

    class _Object(ctypes.Structure):
        _fields_ = [("table", ctypes.POINTER(_Table))]

    _ours = (bytes(com.guid("{00000000-0000-0000-C000-000000000046}")), bytes(com.guid("{00000122-0000-0000-C000-000000000046}")))


def links_in(text: str) -> list[str]:
    """The addresses in what was dropped, in order, once each."""
    from .dialogs import downloadable

    found = []
    for piece in re.split(r"[\s<>\"]+", text):
        piece = piece.strip().rstrip("\0")
        if piece and downloadable(piece) and piece not in found:
            found.append(piece)
    return found


def link_in_file(path: str) -> str:
    """A .url file's address."""
    try:
        with open(path, "rb") as f:
            data = f.read(64 * 1024)
    except OSError:
        return ""
    m = re.search(rb"(?im)^\s*URL\s*=\s*(\S+)", data)
    return m.group(1).decode("utf-8", "replace") if m else ""


class DropTarget:
    """The window's. events: ("enter", whether it can be taken), ("leave",), ("links", [address]), ("files", [path])."""

    def __init__(self, hwnd: int):
        self.hwnd, self.events = hwnd, collections.deque(maxlen=50)
        self.registered = False
        self._takes = False
        if not IS_WINDOWS:
            return
        ole = ctypes.windll.ole32
        ole.OleInitialize.argtypes = [ctypes.c_void_p]
        ole.RegisterDragDrop.argtypes = [wintypes.HWND, ctypes.c_void_p]
        ole.RevokeDragDrop.argtypes = [wintypes.HWND]
        ole.ReleaseStgMedium.argtypes = [ctypes.c_void_p]
        user = ctypes.windll.user32
        user.RegisterClipboardFormatW.argtypes = [wintypes.LPCWSTR]
        self._url_w = user.RegisterClipboardFormatW("UniformResourceLocatorW")
        self._table = _Table(_QI(self._query), _COUNT(lambda this: 1), _COUNT(lambda this: 1), _ENTER(self._enter),
                             _OVER(self._over), _LEAVE(self._leave), _ENTER(self._drop))
        self._object = _Object(ctypes.pointer(self._table))
        hr = ole.OleInitialize(None)
        if hr not in (0, 1):
            log.info("Drag and drop isn't available (%#x)", hr & 0xFFFFFFFF)
            return
        hr = ole.RegisterDragDrop(hwnd, ctypes.byref(self._object))
        self.registered = hr == 0
        if not self.registered:
            log.info("The window couldn't be made a drop target (%#x)", hr & 0xFFFFFFFF)

    def take(self):
        """What has happened since the last look."""
        while self.events:
            try:
                yield self.events.popleft()
            except IndexError:
                return

    def close(self) -> None:
        if self.registered:
            self.registered = False
            ctypes.windll.ole32.RevokeDragDrop(self.hwnd)

    # ---- what Windows calls (never an exception, and no Tk)

    def _query(self, this, iid, out):
        if bytes(iid.contents) in _ours:
            out[0] = this
            return 0
        out[0] = None
        return ctypes.c_long(0x80004002).value  # E_NOINTERFACE

    def _effect(self, effect) -> None:
        allowed = effect[0]
        effect[0] = (COPY if allowed & COPY else LINK if allowed & LINK else 0) if self._takes else 0

    def _enter(self, this, data, keys, point, effect):
        try:
            self._takes = any(_has(data, f) for f in (self._url_w, CF_UNICODETEXT, CF_HDROP))
            self._effect(effect)
            self.events.append(("enter", self._takes))
        except Exception:  # noqa: BLE001 - nothing may reach Windows
            effect[0] = 0
        return 0

    def _over(self, this, keys, point, effect):
        self._effect(effect)
        return 0

    def _leave(self, this):
        self.events.append(("leave",))
        return 0

    def _drop(self, this, data, keys, point, effect):
        try:
            self._effect(effect)
            self.events.append(("leave",))
            files = _files(data)
            links = [] if files else links_in(_text(data, self._url_w)) or links_in(_text(data, CF_UNICODETEXT))
            self.events.append(("files", files) if files else ("links", links))
        except Exception:  # noqa: BLE001
            log.exception("What was dropped couldn't be read")
            effect[0] = 0
        return 0


def _has(data, kind: int) -> bool:
    f = FORMATETC(kind, None, 1, -1, 1)
    return com.ComPtr(data).call(5, (ctypes.c_void_p,), ctypes.byref(f), restype=ctypes.c_long) == 0


def _bytes(data, kind: int) -> bytes:
    """What's dropped, in one of its formats (b"" if it hasn't that one)."""
    f, medium = FORMATETC(kind, None, 1, -1, 1), STGMEDIUM()
    if not data or com.ComPtr(data).call(3, (ctypes.c_void_p, ctypes.c_void_p), ctypes.byref(f), ctypes.byref(medium),
                                         restype=ctypes.c_long) != 0:
        return b""
    k = ctypes.windll.kernel32
    k.GlobalLock.argtypes, k.GlobalLock.restype = [ctypes.c_void_p], ctypes.c_void_p
    k.GlobalSize.argtypes, k.GlobalSize.restype = [ctypes.c_void_p], ctypes.c_size_t
    k.GlobalUnlock.argtypes = [ctypes.c_void_p]
    try:
        at = k.GlobalLock(medium.hGlobal) if medium.tymed == 1 else None
        if not at:
            return b""
        try:
            return ctypes.string_at(at, min(MOST, k.GlobalSize(medium.hGlobal)))
        finally:
            k.GlobalUnlock(medium.hGlobal)
    finally:
        ctypes.windll.ole32.ReleaseStgMedium(ctypes.byref(medium))


def _text(data, kind: int) -> str:
    return _bytes(data, kind).decode("utf-16-le", "ignore").split("\0", 1)[0]


def _files(data) -> list[str]:
    raw = _bytes(data, CF_HDROP)
    if len(raw) < 20:
        return []
    start, wide = int.from_bytes(raw[:4], "little"), int.from_bytes(raw[16:20], "little")
    names = raw[start:].decode("utf-16-le" if wide else "mbcs", "ignore").split("\0\0", 1)[0].split("\0")
    return [os.path.normpath(n) for n in names if n][:MOST_FILES]
