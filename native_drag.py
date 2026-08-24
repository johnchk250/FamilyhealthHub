"""Native OLE drag source: lets the desktop app drag real files out to other apps.

The web layer cannot do this (WebView2 strips files from HTML5 drags), so the
chip in the import form calls drag_file(path) through the pywebview bridge and
we run the same OLE drag loop a native file manager would.
"""
from __future__ import annotations

import ctypes
from ctypes import POINTER, Structure, byref, c_ulong, c_void_p, cast

ole32 = ctypes.OleDLL("ole32")
shell32 = ctypes.WinDLL("shell32")

DROPEFFECT_COPY = 1
DROPEFFECT_MOVE = 2
VTBL_RELEASE = 2


class GUID(Structure):
    _fields_ = [
        ("d1", c_ulong),
        ("d2", ctypes.c_ushort),
        ("d3", ctypes.c_ushort),
        ("d4", ctypes.c_ubyte * 8),
    ]


shell32.ILCreateFromPathW.argtypes = [ctypes.c_wchar_p]
shell32.ILCreateFromPathW.restype = c_void_p
shell32.ILClone.argtypes = [c_void_p]
shell32.ILClone.restype = c_void_p
shell32.ILFindLastID.argtypes = [c_void_p]
shell32.ILFindLastID.restype = c_void_p
shell32.ILRemoveLastID.argtypes = [c_void_p]
shell32.ILRemoveLastID.restype = c_void_p
shell32.SHCreateDataObject.argtypes = [c_void_p, ctypes.c_uint, POINTER(c_void_p), c_void_p, POINTER(GUID), POINTER(c_void_p)]
shell32.SHCreateDataObject.restype = ctypes.HRESULT
shell32.SHDoDragDrop.argtypes = [c_void_p, c_void_p, c_void_p, c_ulong, POINTER(c_ulong)]
shell32.SHDoDragDrop.restype = ctypes.HRESULT
shell32.ILFree.argtypes = [c_void_p]
shell32.ILFree.restype = None


def _guid(s: str) -> GUID:
    g = GUID()
    ole32.CLSIDFromString(ctypes.c_wchar_p(s), byref(g))
    return g


IID_IDataObject = _guid("{0000010E-0000-0000-C000-000000000046}")


def _com_release(ptr: c_void_p) -> None:
    if not ptr or not ptr.value:
        return
    vtbl = cast(ptr, POINTER(c_void_p)).contents
    fn_ptr = cast(vtbl, POINTER(c_void_p))[VTBL_RELEASE]
    proto = ctypes.WINFUNCTYPE(c_ulong, c_void_p)
    proto(fn_ptr)(ptr)


def ole_drag_file(path: str, hwnd: int | None = None) -> dict:
    p = str(path or "").strip()
    if not p:
        raise ValueError("No file to drag")
    init = ole32.OleInitialize(None)
    pidl = None
    parent_pidl = None
    pdo = c_void_p()
    try:
        pidl = shell32.ILCreateFromPathW(p)
        if not pidl:
            raise OSError(f"ILCreateFromPathW failed for {p!r}")
        parent_pidl = shell32.ILClone(pidl)
        if not parent_pidl or not shell32.ILRemoveLastID(parent_pidl):
            raise OSError("ILClone/ILRemoveLastID failed")
        child = shell32.ILFindLastID(pidl)
        if not child:
            raise OSError("ILFindLastID failed")
        apidl = (c_void_p * 1)()
        apidl[0] = child
        hr = shell32.SHCreateDataObject(parent_pidl, 1, apidl, None, byref(IID_IDataObject), byref(pdo))
        if hr != 0:
            raise OSError(f"SHCreateDataObject failed: 0x{hr & 0xFFFFFFFF:08X}")
        effect = c_ulong(0)
        shell32.SHDoDragDrop(
            c_void_p(hwnd) if hwnd else None,
            pdo,
            None,  # shell creates the drop source (Vista+)
            DROPEFFECT_COPY,  # copy only — never move/delete the source file
            byref(effect),
        )
        return {"ok": True, "effect": int(effect.value)}
    finally:
        _com_release(pdo)
        if parent_pidl:
            try:
                shell32.ILFree(parent_pidl)
            except OSError:
                pass
        if pidl:
            try:
                shell32.ILFree(pidl)
            except OSError:
                pass
        if init >= 0:
            ole32.OleUninitialize()
