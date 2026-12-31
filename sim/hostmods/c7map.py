# SPDX-License-Identifier: GPL-3.0-or-later
"""Host twin of the device's native `c7map` module (firmware/cmodules/c706gfx/
mod_c7map.c): the same functions over core/c7map.c in libc706gfx.so via
ctypes. API in docs/design/maps.md, "Native module c7map".

Surfaces are host gfx.Surface objects (they expose `._cs`, their
c7_surface_t); any object with a ctypes `_cs` structure works.

The raster worker API (post, busy, result, cancel, wait, job_info) runs the
job at once, as the unix port does: ASYNC is 0, busy() is never true.
"""

import ctypes
import os

STYLE_LEN = 8
MAXTILES = 32
LREC = 9
NO_VALUE = -2147483648
ASYNC = 0

_lib = None


def _load():
    global _lib
    if _lib is not None:
        return _lib
    lib = None
    try:
        import _c7lib
        lib = getattr(_c7lib, "lib", None) or getattr(_c7lib, "LIB", None)
        if lib is None and hasattr(_c7lib, "load"):
            lib = _c7lib.load()
    except ImportError:
        lib = None
    if lib is None:
        path = os.environ.get("C706_GFXLIB")
        if not path:
            top = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            path = os.path.join(top, "build", "host", "libc706gfx.so")
        lib = ctypes.CDLL(path)
    vp = ctypes.c_void_p
    i32 = ctypes.c_int32
    lib.c7map_render.argtypes = [vp, vp, vp, vp, ctypes.c_int, vp, ctypes.c_int, i32,
                                 ctypes.c_int, ctypes.c_int]
    lib.c7map_render.restype = ctypes.c_int
    lib.c7map_polyline.argtypes = [vp, vp, ctypes.c_int, i32, i32, i32, i32, i32,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_uint16, i32]
    lib.c7map_polyline.restype = ctypes.c_int
    lib.c7map_labels.argtypes = [vp, ctypes.c_uint32, i32, i32, i32, ctypes.c_int,
                                 ctypes.c_int, ctypes.c_int, i32, i32, i32, i32, ctypes.c_int,
                                 vp, ctypes.c_int]
    lib.c7map_labels.restype = ctypes.c_int
    lib.c7_fill_rect.argtypes = [vp, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                 ctypes.c_uint16]
    lib.c7_fill_rect.restype = None
    lib.c7map_last_stats.argtypes = []
    lib.c7map_last_stats.restype = ctypes.POINTER(ctypes.c_uint32 * 7)
    _lib = lib
    return lib


def _surf(s):
    cs = getattr(s, "_cs", None)
    if cs is None:
        raise TypeError("not a gfx.Surface")
    return ctypes.addressof(cs)


class _Buf:
    """Pointer to the bytes of a bytes-like object, kept alive with it."""

    def __init__(self, obj):
        self.obj = obj
        if isinstance(obj, bytes):
            self.keep = ctypes.c_char_p(obj)
            self.ptr = ctypes.cast(self.keep, ctypes.c_void_p).value
            self.len = len(obj)
            return
        mv = memoryview(obj).cast("B")
        self.len = mv.nbytes
        if self.len == 0:
            self.keep = None
            self.ptr = None
            return
        try:
            self.keep = (ctypes.c_char * self.len).from_buffer(mv)
        except TypeError:
            self.keep = (ctypes.c_char * self.len).from_buffer_copy(mv)
        self.ptr = ctypes.addressof(self.keep)


def _style(style):
    b = _Buf(style)
    if b.len % STYLE_LEN:
        raise ValueError("style length")
    return b, b.len // STYLE_LEN


def _check(rc):
    if rc == -1:
        raise ValueError("c7map arguments")
    return rc


def render(surface, tile, style, ox8, oy8, scale_q16, cos_q14=16384, sin_q14=0):
    """Draw one tile payload with its origin at (ox8, oy8) (1/256 px)."""
    return render_tiles(surface, [tile], _int_array([ox8, oy8]), style, scale_q16,
                        cos_q14, sin_q14)


def _int_array(vals):
    from array import array
    return array("i", vals)


def render_tiles(surface, tiles, origins, style, scale_q16, cos_q14, sin_q14):
    """Draw payloads class by class across all tiles; origins: array('i'), x8, y8 per tile."""
    lib = _load()
    n = len(tiles)
    if n > MAXTILES:
        raise ValueError("too many tiles")
    if len(origins) < 2 * n:
        raise ValueError("origins: array('i'), 2 per tile")
    bufs = []
    ptrs = (ctypes.c_void_p * max(n, 1))()
    lens = (ctypes.c_uint32 * max(n, 1))()
    for i in range(n):
        t = tiles[i]
        if t is None:
            continue
        b = _Buf(t)
        bufs.append(b)
        ptrs[i] = b.ptr
        lens[i] = b.len
    org = (ctypes.c_int32 * max(2 * n, 2))(*[int(v) for v in origins[:2 * n]])
    sb, ns = _style(style)
    rc = lib.c7map_render(_surf(surface), ctypes.addressof(ptrs), ctypes.addressof(lens),
                          ctypes.addressof(org), n, sb.ptr, ns, int(scale_q16),
                          int(cos_q14), int(sin_q14))
    return _check(rc)


def polyline(surface, pts, start, count, cx, cy, ox8, oy8, k_q24, cos_q14, sin_q14,
             colour, width8):
    """Overlay polyline; pts: array('i') of world x, y (Z21 units)."""
    lib = _load()
    if getattr(pts, "typecode", "i") != "i":
        raise ValueError("pts: array('i')")
    npts = len(pts) // 2
    if start < 0 or count < 0 or start + count > npts:
        raise ValueError("point range")
    if count < 2:
        return 0
    b = _Buf(pts)
    ptr = b.ptr + 8 * start
    return lib.c7map_polyline(_surf(surface), ptr, int(count), int(cx), int(cy), int(ox8),
                              int(oy8), int(k_q24), int(cos_q14), int(sin_q14),
                              int(colour) & 0xFFFF, int(width8))


def labels(tiles, origins, scale_q16, cos_q14, sin_q14, zoom, x0, y0, x1, y1, out, n):
    """Label records (LREC ints each) of the tiles' label groups appended to
    out (array('i')) from record n on; returns the new count."""
    lib = _load()
    nt = len(tiles)
    if nt > MAXTILES:
        raise ValueError("too many tiles")
    if len(origins) < 2 * nt:
        raise ValueError("origins: array('i'), 2 per tile")
    if getattr(out, "typecode", None) != "i":
        raise ValueError("out: array('i')")
    cap = len(out) // LREC
    if n < 0 or n > cap:
        raise ValueError("record count")
    ob = _Buf(out)
    for i in range(nt):
        if n >= cap:
            break
        t = tiles[i]
        if t is None:
            continue
        b = _Buf(t)
        if not b.len:
            continue
        rc = lib.c7map_labels(b.ptr, b.len, int(origins[2 * i]), int(origins[2 * i + 1]),
                              int(scale_q16), int(cos_q14), int(sin_q14), int(zoom), int(x0),
                              int(y0), int(x1), int(y1), i, ob.ptr + 4 * LREC * n,
                              cap - n)
        if rc > 0:
            n += rc
    return n


def stats():
    """(groups, features, points, lines_drawn, polys_drawn, culled, errors) of the last render."""
    p = _load().c7map_last_stats()
    return tuple(p.contents)


# -- raster worker (synchronous here) ---------------------------------------

_job = None          # (rc, us, core, features, points) of the finished job
_pending = False     # a result not collected yet


def post(surface, tiles, origins, style, scale_q16, cos_q14, sin_q14, fill=-1):
    """Render now (the device renders on its core-0 worker); collect with result()."""
    global _job, _pending
    import time
    if len(tiles) > MAXTILES:
        raise ValueError("too many tiles")
    t0 = time.perf_counter()
    if fill >= 0:
        cs = surface._cs
        _load().c7_fill_rect(_surf(surface), cs.cx0, cs.cy0, cs.cx1 - cs.cx0, cs.cy1 - cs.cy0,
                             int(fill) & 0xFFFF)
    rc = render_tiles(surface, tiles, origins, style, scale_q16, cos_q14, sin_q14)
    st = stats()
    _job = (rc, int((time.perf_counter() - t0) * 1000000), -1, st[1], st[2], -1)
    _pending = True


def busy():
    return False


def result():
    """The finished job's count, once; None when there is none to collect."""
    global _pending
    if not _pending:
        return None
    _pending = False
    return _job[0]


def cancel():
    pass


def wait(timeout_ms=-1):
    return True


def job_info():
    return _job if _job is not None else (0, 0, -1, 0, 0, -1)
