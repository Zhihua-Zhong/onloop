"""Windows DPAPI through ctypes: data encrypted to the current user's logon on this machine (CryptProtectData), with no
dependency. Used only for a sign-in token too big for the Credential Manager (secure_store.py). Windows only."""

from __future__ import annotations

import ctypes
import sys

if sys.platform == "win32":
    import ctypes.wintypes as wt

    class _Blob(ctypes.Structure):
        _fields_ = [("cbData", wt.DWORD), ("pbData", ctypes.POINTER(ctypes.c_ubyte))]

    _crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _UI_FORBIDDEN = 0x1


def _call(data: bytes, protect: bool) -> bytes:
    if sys.platform != "win32":
        raise OSError("DPAPI is Windows only")
    src = _Blob(len(data), (ctypes.c_ubyte * len(data)).from_buffer_copy(data))
    out = _Blob()
    fn = _crypt32.CryptProtectData if protect else _crypt32.CryptUnprotectData
    if not fn(ctypes.byref(src), None, None, None, None, _UI_FORBIDDEN, ctypes.byref(out)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return bytes(out.pbData[: out.cbData])
    finally:
        _kernel32.LocalFree(out.pbData)


def protect(data: bytes) -> bytes:
    return _call(data, True)


def unprotect(blob: bytes) -> bytes:
    return _call(blob, False)
