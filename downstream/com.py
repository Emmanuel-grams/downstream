"""Just enough COM for ctypes: GUIDs, calling interface methods by vtable index, apartments."""

from __future__ import annotations

import ctypes
import uuid

from .winapi import IS_WINDOWS

if IS_WINDOWS:
    from ctypes import wintypes

    class GUID(ctypes.Structure):
        _fields_ = [("Data1", wintypes.DWORD), ("Data2", wintypes.WORD), ("Data3", wintypes.WORD),
                    ("Data4", ctypes.c_ubyte * 8)]

    def guid(text: str) -> "GUID":
        u = uuid.UUID(text)
        return GUID(u.time_low, u.time_mid, u.time_hi_version, (ctypes.c_ubyte * 8).from_buffer_copy(u.bytes[8:]))

    W = ctypes.c_wchar_p
    WBUF = ctypes.POINTER(ctypes.c_wchar)


class ComPtr:
    """A COM interface pointer, released when the with-block ends."""

    def __init__(self, ptr):
        self.ptr = ptr

    def call(self, index: int, argtypes: tuple, *args, restype=None):
        vtable = ctypes.cast(self.ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
        fn = ctypes.WINFUNCTYPE(restype or ctypes.HRESULT, ctypes.c_void_p, *argtypes)(vtable[index])
        return fn(self.ptr, *args)  # an HRESULT failure raises OSError (winerror = the HRESULT)

    def query(self, iid: str) -> "ComPtr":
        out = ctypes.c_void_p()
        self.call(0, (ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)), ctypes.byref(guid(iid)),
                  ctypes.byref(out))
        return ComPtr(out)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        if self.ptr:
            self.call(2, (), restype=ctypes.c_ulong)  # Release
            self.ptr = None


class Apartment:
    """CoInitialize for the duration of a block, balanced only if this call did it."""

    def __enter__(self):
        hr = ctypes.windll.ole32.CoInitializeEx(None, 0x2)  # COINIT_APARTMENTTHREADED
        self._balance = hr in (0, 1)  # S_OK, S_FALSE; RPC_E_CHANGED_MODE means someone else owns it
        return self

    def __exit__(self, *exc):
        if self._balance:
            ctypes.windll.ole32.CoUninitialize()


def create_instance(clsid: str, iid: str) -> ComPtr:
    ptr = ctypes.c_void_p()
    hr = ctypes.windll.ole32.CoCreateInstance(ctypes.byref(guid(clsid)), None, 1,  # CLSCTX_INPROC_SERVER
                                              ctypes.byref(guid(iid)), ctypes.byref(ptr))
    if hr < 0:
        raise OSError(None, f"Windows could not create a COM object (error {hr & 0xFFFFFFFF:#010x})", None, hr)
    return ComPtr(ptr)
