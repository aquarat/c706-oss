# SPDX-License-Identifier: GPL-3.0-or-later
"""ctypes loader for the host build of the C drawing core (libc706gfx.so).

The library is the same C99 core that is compiled into the firmware
(firmware/cmodules/c706gfx/core/*.c). Path: $C706_GFXLIB, or
build/host/libc706gfx.so in the repository. When $C706_GFXLIB is not set and
the default library is missing or older than any core source, it is rebuilt
first: with tools/hostlib.sh when that exists, otherwise directly with gcc.

Exports LIB (the loaded CDLL, prototypes declared), the C struct types
C7Surface and C7Font, and REPO (repository root).
"""

import ctypes
import os
import subprocess
import sys
import tempfile

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CORE = os.path.join(REPO, "firmware", "cmodules", "c706gfx", "core")
DEFAULT_LIB = os.path.join(REPO, "build", "host", "libc706gfx.so")


class C7Surface(ctypes.Structure):
    """c7_surface_t"""

    _fields_ = [
        ("px", ctypes.POINTER(ctypes.c_uint16)),
        ("w", ctypes.c_int16),
        ("h", ctypes.c_int16),
        ("cx0", ctypes.c_int16),
        ("cy0", ctypes.c_int16),
        ("cx1", ctypes.c_int16),
        ("cy1", ctypes.c_int16),
    ]


class C7Font(ctypes.Structure):
    """c7_font_t"""

    _fields_ = [
        ("data", ctypes.c_void_p),
        ("len", ctypes.c_size_t),
        ("height", ctypes.c_uint16),
        ("ascent", ctypes.c_uint16),
        ("descent", ctypes.c_uint16),
        ("count", ctypes.c_uint16),
        ("flags", ctypes.c_uint16),
        ("glyphs", ctypes.c_void_p),
    ]


_S = ctypes.POINTER(C7Surface)
_F = ctypes.POINTER(C7Font)
_i = ctypes.c_int
_i32 = ctypes.c_int32
_u8 = ctypes.c_uint8
_u16 = ctypes.c_uint16
_p16 = ctypes.POINTER(ctypes.c_int16)
_pu16 = ctypes.POINTER(ctypes.c_uint16)
_p32 = ctypes.POINTER(ctypes.c_int32)
_pu8 = ctypes.POINTER(ctypes.c_uint8)

# name: (restype, argtypes)
PROTOTYPES = {
    "c7_surface_init": (None, [_S, _pu16, _i, _i]),
    "c7_set_clip": (None, [_S, _i, _i, _i, _i]),
    "c7_clear_clip": (None, [_S]),
    "c7_fill": (None, [_S, _u16]),
    "c7_fill_rect": (None, [_S, _i, _i, _i, _i, _u16]),
    "c7_blend_rect": (None, [_S, _i, _i, _i, _i, _u16, _u8]),
    "c7_rect": (None, [_S, _i, _i, _i, _i, _u16, _i]),
    "c7_hline": (None, [_S, _i, _i, _i, _u16]),
    "c7_vline": (None, [_S, _i, _i, _i, _u16]),
    "c7_line": (None, [_S, _i, _i, _i, _i, _u16, _i]),
    "c7_polyline": (None, [_S, _p16, _i, _u16, _i, _i]),
    "c7_fill_poly": (None, [_S, _p16, _i, _u16]),
    "c7_circle": (None, [_S, _i, _i, _i, _u16, _i]),
    "c7_blit": (None, [_S, _S, _i, _i, _i, _i, _i, _i]),
    "c7_font_parse": (_i, [_F, ctypes.c_void_p, ctypes.c_size_t]),
    "c7_text_width": (_i, [_F, ctypes.c_char_p, ctypes.c_size_t]),
    "c7_text": (_i, [_S, _F, ctypes.c_char_p, ctypes.c_size_t, _i, _i, _u16]),
    "c7_graph": (None, [_S, _i, _i, _i, _i, _p16, _pu8, _i, _pu16, _i, _i, _i, _i, _i]),
    "c7_pixel": (None, [_S, _i, _i, _u16]),
    "c7_blend_pixel": (None, [_S, _i, _i, _u16, _u8]),
    "c7_fill_round_rect": (None, [_S, _i, _i, _i, _i, _i, _u16]),
    "c7_round_rect": (None, [_S, _i, _i, _i, _i, _i, _u16, _i]),
    "c7_ring": (None, [_S, _i, _i, _i, _i, _u16]),
    "c7_line_fx": (None, [_S, _i32, _i32, _i32, _i32, _u16, _i32]),
    "c7_polyline_fx": (None, [_S, _p32, _i, _u16, _i32, _i]),
    "c7_fill_poly_fx": (None, [_S, _p32, _i, _u16]),
    "c7_hairline_fx": (None, [_S, _p32, _i, _u16]),
    "c7_font_find": (ctypes.c_void_p, [_F, ctypes.c_uint32]),
}


def _sources():
    out = []
    for name in sorted(os.listdir(CORE)):
        if name.endswith(".c") or name.endswith(".h"):
            out.append(os.path.join(CORE, name))
    return out


def _stale(lib):
    if not os.path.exists(lib):
        return True
    t = os.path.getmtime(lib)
    for p in _sources():
        if os.path.getmtime(p) > t:
            return True
    return False


def build(out=DEFAULT_LIB, extra_flags=()):
    """Build the host library from core/*.c with gcc (atomic replace)."""
    hostlib = os.path.join(REPO, "tools", "hostlib.sh")
    if out == DEFAULT_LIB and not extra_flags and os.path.exists(hostlib):
        subprocess.run(["sh", hostlib], check=True, cwd=REPO)
        return out
    os.makedirs(os.path.dirname(out), exist_ok=True)
    srcs = [p for p in _sources() if p.endswith(".c")]
    fd, tmp = tempfile.mkstemp(suffix=".so", dir=os.path.dirname(out))
    os.close(fd)
    try:
        cmd = ["gcc", "-std=c99", "-O2", "-Wall", "-Wextra", "-shared", "-fPIC"]
        cmd += list(extra_flags) + ["-o", tmp] + srcs
        subprocess.run(cmd, check=True)
        os.replace(tmp, out)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    return out


def _load():
    path = os.environ.get("C706_GFXLIB")
    if not path:
        path = DEFAULT_LIB
        if _stale(path):
            build(path)
    if not os.path.exists(path):
        raise ImportError("libc706gfx.so not found at %s (run tools/hostlib.sh)" % path)
    lib = ctypes.CDLL(path)
    for name, (res, args) in PROTOTYPES.items():
        fn = getattr(lib, name, None)
        if fn is None:
            continue
        fn.restype = res
        fn.argtypes = args
    return lib, path


LIB, LIB_PATH = _load()

if __name__ == "__main__":
    sys.stdout.write(LIB_PATH + "\n")
