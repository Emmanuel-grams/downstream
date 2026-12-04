"""Desktop and Start menu shortcuts.

Windows .lnk files are written through the shell's own COM interfaces (IShellLinkW, IPersistFile,
IPropertyStore) with ctypes, rather than by starting PowerShell, which security software tends to
distrust in an unsigned program. The shortcut carries Downstream's AppUserModelID, so a window
started from it groups with a taskbar pin.
"""

from __future__ import annotations

import ctypes
import os
import sys
from pathlib import Path

from . import APP_ID, APP_NAME
from .com import Apartment as _Apartment
from .com import ComPtr as _Com
from .com import create_instance
from .winapi import IS_WINDOWS, launch_target

custom_icon = ""  # an icon of its own colours, for the shortcuts made from now on (see ui/appicon.py)
PLACES = ("desktop", "start_menu")
DESCRIPTION = "Download manager"

_FOLDER_IDS = {
    "desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",  # FOLDERID_Desktop (follows OneDrive redirection)
    "start_menu": "{A77F5D77-2E2B-44C3-A6A2-ABA601054A51}",  # FOLDERID_Programs
    "pinned": "{9E3995AB-1F9C-4F13-B827-48B24B6C7174}",  # FOLDERID_UserPinned
}

if IS_WINDOWS:
    from ctypes import wintypes

    from .com import GUID as _GUID
    from .com import WBUF as _WBUF
    from .com import W as _W
    from .com import guid as _guid

    class _PROPERTYKEY(ctypes.Structure):
        _fields_ = [("fmtid", _GUID), ("pid", wintypes.DWORD)]

    class _PROPVARIANT(ctypes.Structure):
        # vt, three reserved words, then the 16-byte value union (only a string pointer is used here)
        _fields_ = [("vt", wintypes.WORD), ("r1", wintypes.WORD), ("r2", wintypes.WORD), ("r3", wintypes.WORD),
                    ("value", ctypes.c_void_p), ("extra", ctypes.c_void_p)]

    _CLSID_SHELL_LINK = "{00021401-0000-0000-C000-000000000046}"
    _IID_SHELL_LINK_W = "{000214F9-0000-0000-C000-000000000046}"
    _IID_PERSIST_FILE = "{0000010B-0000-0000-C000-000000000046}"
    _IID_PROPERTY_STORE = "{886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99}"
    _PKEY_APP_USER_MODEL_ID = ("{9F4C2855-9F79-4B39-A8D0-E1D42DE1D5F3}", 5)


def _shell_link() -> _Com:
    return create_instance(_CLSID_SHELL_LINK, _IID_SHELL_LINK_W)


# --------------------------------------------------------------------------- low level

def set_text(store: _Com, key: tuple[str, int], text: str) -> None:
    """Set a text property (IPropertyStore) and save it."""
    fmtid, pid = key
    name = _PROPERTYKEY(_guid(fmtid), pid)
    buf = ctypes.create_unicode_buffer(text)
    value = _PROPVARIANT(vt=31)  # VT_LPWSTR
    value.value = ctypes.addressof(buf)
    # IPropertyStore: SetValue 6, Commit 7
    store.call(6, (ctypes.POINTER(_PROPERTYKEY), ctypes.POINTER(_PROPVARIANT)), ctypes.byref(name), ctypes.byref(value))
    store.call(7, ())


def write_shortcut(path: Path, target: str, arguments: str = "", workdir: str = "", icon: str = "",
                   description: str = "", app_id: str = "") -> None:
    if not IS_WINDOWS:
        raise OSError("Shortcuts are only supported on Windows")
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _Apartment(), _shell_link() as link:
        # IShellLinkW: SetPath 20, SetArguments 11, SetWorkingDirectory 9, SetDescription 7, SetIconLocation 17
        link.call(20, (_W,), target)
        link.call(11, (_W,), arguments)
        link.call(9, (_W,), workdir)
        link.call(7, (_W,), description[:259])
        if icon:
            link.call(17, (_W, ctypes.c_int), icon, 0)
        if app_id:
            try:
                with link.query(_IID_PROPERTY_STORE) as store:
                    set_text(store, _PKEY_APP_USER_MODEL_ID, app_id)
            except OSError:
                pass  # the shortcut still works; it just won't group with a pinned taskbar icon
        with link.query(_IID_PERSIST_FILE) as file:
            file.call(6, (_W, wintypes.BOOL), str(path), True)  # IPersistFile::Save


def read_shortcut(path: Path) -> tuple[str, str] | None:
    """(target, arguments) of a .lnk file, or None if it can't be read."""
    if not IS_WINDOWS or not Path(path).is_file():
        return None
    try:
        with _Apartment(), _shell_link() as link:
            with link.query(_IID_PERSIST_FILE) as file:
                file.call(5, (_W, wintypes.DWORD), str(path), 0)  # IPersistFile::Load, STGM_READ
            target = ctypes.create_unicode_buffer(32768)
            link.call(3, (_WBUF, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD), target, len(target), None, 0)
            args = ctypes.create_unicode_buffer(32768)
            link.call(10, (_WBUF, ctypes.c_int), args, len(args))
            return target.value, args.value
    except OSError:
        return None


def set_icon(path: Path, icon: str) -> bool:
    """Change a shortcut's icon, and nothing else about it. False if it has that one already."""
    with _Apartment(), _shell_link() as link:
        with link.query(_IID_PERSIST_FILE) as file:
            file.call(5, (_W, wintypes.DWORD), str(path), 0)  # Load, STGM_READ
            now, index = ctypes.create_unicode_buffer(32768), ctypes.c_int()
            link.call(16, (_WBUF, ctypes.c_int, ctypes.POINTER(ctypes.c_int)), now, len(now), ctypes.byref(index))  # GetIconLocation
            if now.value and _same(now.value, icon) and not index.value:
                return False
            link.call(17, (_W, ctypes.c_int), icon, 0)
            file.call(6, (_W, wintypes.BOOL), str(path), True)  # Save
    return True


# --------------------------------------------------------------------------- Downstream's own shortcuts

def folder(place: str) -> Path:
    if not IS_WINDOWS:
        raise OSError("Shortcuts are only supported on Windows")
    out = ctypes.c_wchar_p()
    hr = ctypes.windll.shell32.SHGetKnownFolderPath(ctypes.byref(_guid(_FOLDER_IDS[place])), 0, None,
                                                   ctypes.byref(out))
    try:
        if hr != 0 or not out.value:
            raise OSError(f"Windows didn't say where the {place.replace('_', ' ')} folder is")
        return Path(out.value)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(out)


def shortcut_path(place: str) -> Path:
    return folder(place) / f"{APP_NAME}.lnk"


def _ours() -> tuple[str, str]:
    exe, args = launch_target()
    return exe, " ".join(f'"{a}"' for a in args)


def _same(a: str, b: str) -> bool:
    return os.path.normcase(os.path.normpath(a)) == os.path.normcase(os.path.normpath(b))


def is_ours(path: Path) -> bool:
    """It starts this copy of Downstream."""
    found = read_shortcut(path)
    if not found:
        return False
    target, args = found
    want_target, want_args = _ours()
    return _same(target, want_target) and args.strip().replace('"', "") == want_args.replace('"', "")


_seen: dict[str, tuple[tuple, bool]] = {}  # (shortcuts read: the file's time and size, and what it should start, then)


def has_shortcut(place: str) -> bool:
    """True if the shortcut exists and starts this copy of Downstream (not one that was moved). A shortcut is read
    again only once it has changed (reading one goes through the Windows shell, a few dozen milliseconds)."""
    try:
        path = shortcut_path(place)
        found = path.stat()
        key = (found.st_mtime_ns, found.st_size, _ours())
        seen = _seen.get(str(path))
        if seen and seen[0] == key:
            return seen[1]
        ours = is_ours(path)
    except OSError:
        return False
    _seen[str(path)] = (key, ours)
    return ours


def look_ahead() -> None:
    """Read Downstream's own shortcuts now, off the window's thread, so has_shortcut knows them when Settings opens
    (reading them there held it up some 50 ms)."""
    for place in PLACES:
        try:
            has_shortcut(place)
        except Exception:  # noqa: BLE001 - only ever a head start
            pass


def our_links() -> list[Path]:
    """The shortcuts that start this copy: on the desktop, in the Start menu, and pinned to the taskbar or Start."""
    found = []
    for place in PLACES:
        try:
            found.append(shortcut_path(place))
        except OSError:
            pass
    try:
        for name in ("TaskBar", "StartMenu"):
            found += sorted((folder("pinned") / name).glob("*.lnk"))
    except OSError:
        pass
    return [p for p in found if is_ours(p)]


def usual_icon() -> str:
    """Where the program's own icon is."""
    if getattr(sys, "frozen", False):
        return _ours()[0]
    return str(Path(__file__).resolve().parent.parent / "assets" / "downstream.ico")


def set_shortcut(place: str, enabled: bool) -> None:
    path = shortcut_path(place)
    if enabled:
        exe, args = _ours()
        workdir = str(Path(exe).parent) if getattr(sys, "frozen", False) else str(Path(__file__).resolve().parent.parent)
        icon = custom_icon if custom_icon and os.path.isfile(custom_icon) else usual_icon()
        write_shortcut(path, exe, args, workdir, icon, DESCRIPTION, APP_ID)
    elif has_shortcut(place):
        path.unlink()  # only ever remove a shortcut that points at us
