# SPDX-License-Identifier: GPL-3.0-or-later
"""Host twin of the device's native `gfx` module, backed by libc706gfx.so.

Same API and the same C code as firmware/cmodules/c706gfx/mod_gfx.c
(docs/design/architecture.md, "Native module gfx"; docs/design/gfx.md).
Host-only extras: Surface.to_png(path), Surface._cs (the C7Surface struct),
Font._cf (the C7Font struct).
"""

import ctypes
import operator

try:
    import _c7lib
except ImportError:
    # Imported as sim.hostmods.gfx: still use the one top-level _c7lib, so
    # every host module shares the same ctypes struct classes.
    import os
    import sys

    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
    import _c7lib

LIB = _c7lib.LIB
C7Font = _c7lib.C7Font
C7Surface = _c7lib.C7Surface

NO_DATA = -32768

_LIM = 1 << 20      # coordinates are clamped to +-2**20, as on the device
_byref = ctypes.byref


def _n(v):
    v = operator.index(v)
    if v < -_LIM:
        return -_LIM
    if v > _LIM:
        return _LIM
    return v


def _col(v):
    return operator.index(v) & 0xFFFF


def _u8(v):
    v = operator.index(v)
    return 0 if v < 0 else (255 if v > 255 else v)


def _words(obj, what, ctype):
    """Copy a 16-bit buffer (array 'h'/'H', or bytes-like with an even length)."""
    mv = memoryview(obj)
    if mv.format in ("h", "H", "<h", "<H"):
        pass
    elif mv.format in ("B", "b", "c"):
        if mv.nbytes & 1:
            raise ValueError("%s: odd byte length" % what)
    else:
        raise TypeError("%s: expected array('h'), array('H') or bytes" % what)
    n = mv.nbytes // 2
    return (ctype * n).from_buffer_copy(mv.cast("B")), n


def _bytes(obj, what):
    mv = memoryview(obj)
    if mv.format not in ("B", "b", "c"):
        raise TypeError("%s: expected bytes, bytearray or array('B')" % what)
    n = mv.nbytes
    return (ctypes.c_uint8 * n).from_buffer_copy(mv.cast("B")), n


def rgb(r, g, b, /):
    r = operator.index(r) & 0xFF
    g = operator.index(g) & 0xFF
    b = operator.index(b) & 0xFF
    return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)


class Font:
    """A .c7f font. data: bytes-like (kept, not re-read)."""

    def __init__(self, data, /):
        self._data = bytes(memoryview(data).cast("B"))
        self._cbuf = ctypes.create_string_buffer(self._data, len(self._data))
        self._cf = C7Font()
        rc = LIB.c7_font_parse(_byref(self._cf), self._cbuf, len(self._data))
        if rc != 0:
            raise ValueError("invalid font data (%d)" % rc)

    @property
    def height(self):
        return self._cf.height

    @property
    def ascent(self):
        return self._cf.ascent

    @property
    def descent(self):
        return self._cf.descent

    def measure(self, s, /):
        b = s.encode("utf-8") if isinstance(s, str) else bytes(s)
        return LIB.c7_text_width(_byref(self._cf), b, len(b))


class Surface:
    """RGB565 framebuffer (native little-endian uint16, row-major)."""

    def __init__(self, w, h, /):
        w = operator.index(w)
        h = operator.index(h)
        if w <= 0 or h <= 0 or w > 32767 or h > 32767:
            raise ValueError("bad surface size")
        self._w = w
        self._h = h
        self._buf = (ctypes.c_uint16 * (w * h))()
        self._cs = C7Surface()
        LIB.c7_surface_init(_byref(self._cs), self._buf, w, h)
        self._s = _byref(self._cs)

    def _ok(self):
        if self._buf is None:
            raise ValueError("Surface is deinitialised")
        return self._s

    @property
    def width(self):
        return self._w

    @property
    def height(self):
        return self._h

    def deinit(self):
        self._buf = None
        self._cs.px = None

    def buffer(self):
        self._ok()
        return memoryview(self._buf).cast("B")

    # Methods the device binding takes positionally only are positional-only
    # here too (the "/"), so the simulator rejects calls the device would.

    def fill(self, c, /):
        LIB.c7_fill(self._ok(), _col(c))

    def fill_rect(self, x, y, w, h, c, /):
        LIB.c7_fill_rect(self._ok(), _n(x), _n(y), _n(w), _n(h), _col(c))

    def blend_rect(self, x, y, w, h, c, alpha, /):
        LIB.c7_blend_rect(self._ok(), _n(x), _n(y), _n(w), _n(h), _col(c), _u8(alpha))

    def rect(self, x, y, w, h, c, t=1):
        LIB.c7_rect(self._ok(), _n(x), _n(y), _n(w), _n(h), _col(c), _n(t))

    def hline(self, x, y, w, c, /):
        LIB.c7_hline(self._ok(), _n(x), _n(y), _n(w), _col(c))

    def vline(self, x, y, h, c, /):
        LIB.c7_vline(self._ok(), _n(x), _n(y), _n(h), _col(c))

    def line(self, x0, y0, x1, y1, c, width=1):
        LIB.c7_line(self._ok(), _n(x0), _n(y0), _n(x1), _n(y1), _col(c), _u8(width))

    def polyline(self, xy, c, width=1, closed=False):
        s = self._ok()
        arr, n = _words(xy, "xy", ctypes.c_int16)
        if n & 1:
            raise ValueError("xy: odd number of values")
        LIB.c7_polyline(s, arr, n // 2, _col(c), _u8(width), 1 if closed else 0)

    def fill_poly(self, xy, c, /):
        s = self._ok()
        arr, n = _words(xy, "xy", ctypes.c_int16)
        if n & 1:
            raise ValueError("xy: odd number of values")
        LIB.c7_fill_poly(s, arr, n // 2, _col(c))

    def circle(self, x, y, r, c, fill=False):
        LIB.c7_circle(self._ok(), _n(x), _n(y), _n(r), _col(c), 1 if fill else 0)

    def blit(self, src, x, y, sx=0, sy=0, w=-1, h=-1):
        if not isinstance(src, Surface):
            raise TypeError("src: expected a gfx.Surface")
        LIB.c7_blit(self._ok(), src._ok(), _n(x), _n(y), _n(sx), _n(sy), _n(w), _n(h))

    def text(self, font, s, x, y, c, /):
        if not isinstance(font, Font):
            raise TypeError("font: expected a gfx.Font")
        b = s.encode("utf-8") if isinstance(s, str) else bytes(s)
        return LIB.c7_text(self._ok(), _byref(font._cf), b, len(b), _n(x), _n(y), _col(c))

    def graph(self, x, y, w, h, values, zones, palette, head, vmin, vmax, mode, /):
        s = self._ok()
        vals, n = _words(values, "values", ctypes.c_int16)
        if zones is None:
            zb = None
        else:
            zb, nz = _bytes(zones, "zones")
            if nz < n:
                raise ValueError("zones: shorter than values")
        pal, npal = _words(palette, "palette", ctypes.c_uint16)
        LIB.c7_graph(s, _n(x), _n(y), _n(w), _n(h), vals, zb, n, pal, npal,
                     _n(head), _n(vmin), _n(vmax), _n(mode))

    def set_clip(self, x, y, w, h, /):
        LIB.c7_set_clip(self._ok(), _n(x), _n(y), _n(w), _n(h))

    def clear_clip(self):
        LIB.c7_clear_clip(self._ok())

    # Additions beyond architecture.md (also in mod_gfx.c).

    def pixel(self, x, y, c=None, /):
        """Set pixel (x, y) to c (clipped), or return its colour if c is None."""
        s = self._ok()
        x = _n(x)
        y = _n(y)
        if c is None:
            if 0 <= x < self._w and 0 <= y < self._h:
                return self._buf[y * self._w + x]
            raise IndexError("pixel outside the surface")
        LIB.c7_pixel(s, x, y, _col(c))
        return None

    def fill_round_rect(self, x, y, w, h, r, c, /):
        LIB.c7_fill_round_rect(self._ok(), _n(x), _n(y), _n(w), _n(h), _n(r), _col(c))

    def round_rect(self, x, y, w, h, r, c, t=1, /):
        LIB.c7_round_rect(self._ok(), _n(x), _n(y), _n(w), _n(h), _n(r), _col(c), _n(t))

    def ring(self, x, y, r, t, c, /):
        LIB.c7_ring(self._ok(), _n(x), _n(y), _n(r), _n(t), _col(c))

    # Host only.

    def to_png(self, path):
        from PIL import Image

        self._ok()
        img = Image.frombuffer("RGB", (self._w, self._h), bytes(self._buf), "raw", "BGR;16", 0, 1)
        img.save(path)
        return img
