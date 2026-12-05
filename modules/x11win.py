"""Tiny X11 window helper for the side apps' private screens (Xvnc).

xdotool crashes on servers without the XKEYBOARD extension (TightVNC's Xvnc has none), so window listing and
resizing on those screens go straight through libX11. Run as its own short process – libX11 ends the whole process
on a lost connection, which must never be the JARVIS core:

    python -I modules/x11win.py list :52              -> JSON [[window_id, title, mapped], ...] (top-level windows)
    python -I modules/x11win.py fit :52 <window_id>   -> moves the window to 0,0 and sizes it to the whole screen
"""
from __future__ import annotations

import ctypes
import ctypes.util
import json
import sys

_x = ctypes.cdll.LoadLibrary(ctypes.util.find_library("X11") or "libX11.so.6")
_x.XOpenDisplay.restype = ctypes.c_void_p
_x.XOpenDisplay.argtypes = [ctypes.c_char_p]
_x.XDefaultRootWindow.restype = ctypes.c_ulong
_x.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
_x.XQueryTree.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
                          ctypes.POINTER(ctypes.POINTER(ctypes.c_ulong)), ctypes.POINTER(ctypes.c_uint)]
_x.XFetchName.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(ctypes.c_char_p)]
_x.XFree.argtypes = [ctypes.c_void_p]
_x.XMoveResizeWindow.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.c_int, ctypes.c_int, ctypes.c_uint, ctypes.c_uint]
_x.XDisplayWidth.argtypes = _x.XDisplayHeight.argtypes = [ctypes.c_void_p, ctypes.c_int]
_x.XSync.argtypes = [ctypes.c_void_p, ctypes.c_int]
_x.XCloseDisplay.argtypes = [ctypes.c_void_p]


class _Attrs(ctypes.Structure):               # XWindowAttributes (only the leading fields up to map_state are read)
    _fields_ = [("x", ctypes.c_int), ("y", ctypes.c_int), ("width", ctypes.c_int), ("height", ctypes.c_int),
                ("border_width", ctypes.c_int), ("depth", ctypes.c_int), ("visual", ctypes.c_void_p),
                ("root", ctypes.c_ulong), ("class_", ctypes.c_int), ("bit_gravity", ctypes.c_int),
                ("win_gravity", ctypes.c_int), ("backing_store", ctypes.c_int), ("backing_planes", ctypes.c_ulong),
                ("backing_pixel", ctypes.c_ulong), ("save_under", ctypes.c_int), ("colormap", ctypes.c_ulong),
                ("map_installed", ctypes.c_int), ("map_state", ctypes.c_int), ("_rest", ctypes.c_byte * 64)]


_x.XGetWindowAttributes.argtypes = [ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_Attrs)]
_ERR = ctypes.CFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_void_p)
_ignore = _ERR(lambda d, e: 0)                # a window closing mid-query must not abort the helper
_x.XSetErrorHandler(_ignore)


def _open(display: str):
    d = _x.XOpenDisplay(display.encode())
    if not d:
        raise SystemExit(f"cannot open display {display}")
    return d


def windows(display: str) -> list[list]:
    d = _open(display)
    root, parent = ctypes.c_ulong(), ctypes.c_ulong()
    kids, n = ctypes.POINTER(ctypes.c_ulong)(), ctypes.c_uint()
    out = []
    if _x.XQueryTree(d, _x.XDefaultRootWindow(d), ctypes.byref(root), ctypes.byref(parent), ctypes.byref(kids), ctypes.byref(n)):
        for i in range(n.value):
            w = kids[i]
            name = ctypes.c_char_p()
            title = ""
            if _x.XFetchName(d, w, ctypes.byref(name)) and name.value:
                title = name.value.decode("utf-8", "replace")       # many toolkits put UTF-8 into WM_NAME
                _x.XFree(name)
            a = _Attrs()
            mapped = bool(_x.XGetWindowAttributes(d, w, ctypes.byref(a))) and a.map_state == 2   # IsViewable
            if title:
                out.append([hex(w), title, mapped])
        if kids:
            _x.XFree(kids)
    _x.XCloseDisplay(d)
    return out


def fit(display: str, wid: str) -> bool:
    d = _open(display)
    w, h = _x.XDisplayWidth(d, 0), _x.XDisplayHeight(d, 0)
    _x.XMoveResizeWindow(d, int(wid, 16), 0, 0, w, h)
    _x.XSync(d, 0)
    _x.XCloseDisplay(d)
    return True


if __name__ == "__main__":
    cmd, disp = sys.argv[1], sys.argv[2]
    print(json.dumps(windows(disp) if cmd == "list" else fit(disp, sys.argv[3])))
