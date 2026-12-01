"""Whether this PC runs on its battery, and whether its internet connection is metered, as Windows says."""

from __future__ import annotations

import ctypes
import logging
import threading

from .winapi import IS_WINDOWS

log = logging.getLogger(__name__)

# What a connection costs (NLM_CONNECTION_COST): a fixed allowance, by the byte, over its limit, roaming.
METERED = 0x2 | 0x4 | 0x10000 | 0x40000

_local = threading.local()


def battery() -> tuple[bool, int | None]:
    """(it runs on its battery, how full that is in percent: None if there's none, or it can't be told)."""
    if not IS_WINDOWS:
        return False, None

    class Status(ctypes.Structure):
        _fields_ = [("ac", ctypes.c_ubyte), ("flag", ctypes.c_ubyte), ("percent", ctypes.c_ubyte),
                    ("saver", ctypes.c_ubyte), ("life", ctypes.c_ulong), ("full", ctypes.c_ulong)]

    s = Status()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(s)):
        return False, None
    if s.flag & 128 or s.percent > 100:  # (no battery, or unknown)
        return s.ac == 0, None
    return s.ac == 0, s.percent


def metered() -> bool:
    """The internet connection is metered. (False where that can't be told.)"""
    if not IS_WINDOWS:
        return False
    from . import com

    if getattr(_local, "apartment", None) is None:  # one for this thread, for as long as it runs
        _local.apartment = com.Apartment().__enter__()
    try:
        with com.create_instance("{DCB00C01-570F-4A9B-8D69-199FDBA5723B}", "{DCB00000-570F-4A9B-8D69-199FDBA5723B}") as nlm, \
                nlm.query("{DCB00008-570F-4A9B-8D69-199FDBA5723B}") as costs:
            cost = ctypes.c_ulong()
            costs.call(3, (ctypes.POINTER(ctypes.c_ulong), ctypes.c_void_p), ctypes.byref(cost), None)
            return bool(cost.value & METERED)
    except OSError as e:
        log.debug("The connection's cost: %s", e)
        return False
