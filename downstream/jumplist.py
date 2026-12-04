"""The taskbar icon's right-click list (Windows' jump list): Add download, Pause all, Resume all."""

from __future__ import annotations

import ctypes
import logging
import os

from . import APP_ID, shortcuts
from .com import Apartment, create_instance
from .winapi import IS_WINDOWS

log = logging.getLogger(__name__)

_CLSID_LIST = "{77F10CF0-3DB5-4966-B520-B7C54FD35ED6}"  # DestinationList
_IID_LIST = "{6332DEBF-87B5-4670-90C0-5E57B408A49E}"  # ICustomDestinationList
_CLSID_COLLECTION = "{2D3468C1-36A7-43B6-AC24-D3F02FD9607A}"  # EnumerableObjectCollection
_IID_COLLECTION = "{5632B1A4-E38A-400A-928A-D4CD63230295}"  # IObjectCollection
_IID_ARRAY = "{92CA9DCD-5622-4BBA-A805-5E9F541BD8C9}"  # IObjectArray
_PKEY_TITLE = ("{F29F85E0-4FF9-1068-AB91-08002B27B3D9}", 2)


def _left_alone(app_id: str) -> bool:
    """Downstream's own list is the real copy's: one tried out away from the real thing (DOWNSTREAM_TEST_REGISTRY, as
    in install.py) doesn't change it."""
    return app_id == APP_ID and bool(os.environ.get("DOWNSTREAM_TEST_REGISTRY"))


def set_tasks(exe: str, tasks: list[tuple[str, str]], app_id: str = APP_ID) -> bool:
    """tasks: (what it says, the argument it starts Downstream with). False if Windows wouldn't have it (or it's
    left alone)."""
    if not IS_WINDOWS or _left_alone(app_id):
        return False
    from .com import GUID, W, guid

    try:
        with Apartment(), create_instance(_CLSID_LIST, _IID_LIST) as jump, \
                create_instance(_CLSID_COLLECTION, _IID_COLLECTION) as collection:
            # ICustomDestinationList: SetAppID 3, BeginList 4, AddUserTasks 7, CommitList 8
            jump.call(3, (W,), app_id)
            slots, removed = ctypes.c_uint(), ctypes.c_void_p()
            jump.call(4, (ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)),
                      ctypes.byref(slots), ctypes.byref(guid(_IID_ARRAY)), ctypes.byref(removed))
            _release(removed)
            for title, argument in tasks:
                with shortcuts._shell_link() as link:
                    link.call(20, (W,), exe)  # IShellLinkW: SetPath 20, SetArguments 11, SetIconLocation 17
                    link.call(11, (W,), argument)
                    own = shortcuts.custom_icon
                    link.call(17, (W, ctypes.c_int), own if own and os.path.isfile(own) else exe, 0)
                    with link.query(shortcuts._IID_PROPERTY_STORE) as store:
                        shortcuts.set_text(store, _PKEY_TITLE, title)
                    collection.call(5, (ctypes.c_void_p,), link.ptr)  # IObjectCollection: AddObject 5
            with collection.query(_IID_ARRAY) as array:
                jump.call(7, (ctypes.c_void_p,), array.ptr)
            jump.call(8, ())
    except OSError as e:
        log.info("No taskbar list: %s", e)
        return False
    return True


def clear(app_id: str = APP_ID) -> None:
    if not IS_WINDOWS or _left_alone(app_id):
        return
    from .com import W

    try:
        with Apartment(), create_instance(_CLSID_LIST, _IID_LIST) as jump:
            jump.call(10, (W,), app_id)  # DeleteList
    except OSError:
        pass


def _release(pointer: ctypes.c_void_p) -> None:
    from .com import ComPtr

    if pointer:
        with ComPtr(pointer):
            pass
