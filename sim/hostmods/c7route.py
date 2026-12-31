# SPDX-License-Identifier: GPL-3.0-or-later
"""Host twin of the device's planned native `c7route` module: the same
functions over core/c7route.c in libc706gfx.so via ctypes. API in
docs/design/routing.md, "Native module c7route".

A Router owns one block of memory (the device: a c7rt.Buffer in PSRAM) that
holds the tile cache, the label table and the heap; its size is the hard
cap of a search.
"""

import ctypes
import os

MORE = 0
DONE = 1
NEED_TILE = 2
NO_ROUTE = -1
CAP = -2
ERR_ARGS = -3
ERR_DATA = -4
ERR_CANCEL = -5
COSTS = 4096
FACTOR_ONE = 64
MAXTARGETS = 64
STATS = ("settled", "labelled", "pushes", "heap_peak", "tiles_put", "bytes_put",
         "tiles_seen", "cache_peak", "evictions", "label_cap", "heap_cap", "tile_cap")
TREC = 10                     # ints per node record of trace()
NO_ANGLE = 0x7FFF
LABEL_BYTES = 12
HEAP_BYTES = 8
TILE_BYTES = 16 + 6           # table entry, hash and order slots per tile
GUARD = 64

_lib = None


def _load():
    global _lib
    if _lib is not None:
        return _lib
    lib = None
    try:
        import _c7lib
        lib = getattr(_c7lib, "LIB", None)
    except ImportError:
        lib = None
    if lib is None:
        path = os.environ.get("C706_GFXLIB")
        if not path:
            top = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
            path = os.path.join(top, "build", "host", "libc706gfx.so")
        lib = ctypes.CDLL(path)
    vp = ctypes.c_void_p
    u32 = ctypes.c_uint32
    i32 = ctypes.c_int32
    ci = ctypes.c_int
    lib.c7route_init.argtypes = [vp, u32, u32, u32, u32, ci]
    lib.c7route_init.restype = vp
    lib.c7route_set_costs.argtypes = [vp, vp, u32, u32, u32]
    lib.c7route_set_costs.restype = None
    lib.c7route_set_cancel.argtypes = [vp, vp]
    lib.c7route_set_cancel.restype = None
    lib.c7route_begin.argtypes = [vp, i32, i32, u32, ci]
    lib.c7route_begin.restype = ci
    lib.c7route_add_source.argtypes = [vp, ci, ci, ci, u32]
    lib.c7route_add_source.restype = ci
    lib.c7route_add_target.argtypes = [vp, ci, ci, ci, u32]
    lib.c7route_add_target.restype = ci
    lib.c7route_run.argtypes = [vp, u32]
    lib.c7route_run.restype = ci
    lib.c7route_need.argtypes = [vp, ctypes.POINTER(ci), ctypes.POINTER(ci)]
    lib.c7route_need.restype = None
    lib.c7route_tile_put.argtypes = [vp, ci, ci, ctypes.c_char_p, u32]
    lib.c7route_tile_put.restype = ci
    lib.c7route_tile_cached.argtypes = [vp, ci, ci]
    lib.c7route_tile_cached.restype = ci
    lib.c7route_cost.argtypes = [vp]
    lib.c7route_cost.restype = u32
    lib.c7route_path.argtypes = [vp, vp, ci]
    lib.c7route_path.restype = ci
    lib.c7route_get_stats.argtypes = [vp, vp]
    lib.c7route_get_stats.restype = None
    lib.c7route_progress.argtypes = [vp]
    lib.c7route_progress.restype = ci
    lib.c7route_norm.argtypes = [i32, i32]
    lib.c7route_norm.restype = u32
    lib.c7route_tile_check.argtypes = [ctypes.c_char_p, u32]
    lib.c7route_tile_check.restype = ci
    lib.c7route_shape.argtypes = [ctypes.c_char_p, u32, ctypes.c_char_p, u32, ci, i32, vp, ci,
                                  ctypes.POINTER(ci)]
    lib.c7route_shape.restype = ci
    lib.c7route_snap.argtypes = [ctypes.c_char_p, u32, ctypes.c_char_p, u32, i32, i32, i32, vp,
                                 u32, vp]
    lib.c7route_snap.restype = ci
    lib.c7route_bearing.argtypes = [i32, i32]
    lib.c7route_bearing.restype = ci
    lib.c7route_trace.argtypes = [ctypes.c_char_p, u32, ctypes.c_char_p, u32, vp, ci, ci, i32,
                                  i32, ci, i32, vp, i32, vp, ci, ctypes.POINTER(ci), vp, ci]
    lib.c7route_trace.restype = ci
    lib.c7route_name.argtypes = [ctypes.c_char_p, u32, ci, ctypes.POINTER(u32),
                                 ctypes.POINTER(u32)]
    lib.c7route_name.restype = ci
    _lib = lib
    return lib


def _addr(buf):
    """Address of a writable buffer (bytearray, array)."""
    return ctypes.addressof(ctypes.c_char.from_buffer(buf))


class Router:
    """One search context in `mem_bytes` of memory."""

    def __init__(self, mem_bytes, cache_bytes, max_tiles, heap_pct, zoom):
        lib = _load()
        self.mem_bytes = mem_bytes
        self.cache_bytes = cache_bytes
        # guard bytes after the block: guard_ok() says the core stayed inside it
        self._mem = ctypes.create_string_buffer(mem_bytes + GUARD)
        ctypes.memset(ctypes.addressof(self._mem) + mem_bytes, 0xA5, GUARD)
        self._c = lib.c7route_init(ctypes.addressof(self._mem), mem_bytes, cache_bytes,
                                   max_tiles, heap_pct, zoom)
        if not self._c:
            self._mem = None
            raise ValueError("c7route: memory too small")
        self._table = None
        self._cancel = ctypes.c_int(0)
        lib.c7route_set_cancel(self._c, ctypes.addressof(self._cancel))
        self._stats = (ctypes.c_uint32 * len(STATS))()

    def close(self):
        """Give the memory back."""
        self._c = None
        self._mem = None
        self._table = None

    def closed(self):
        return self._mem is None

    def guard_ok(self):
        """True while nothing was written past the block (host only)."""
        g = self._mem.raw[self.mem_bytes:self.mem_bytes + GUARD]
        return g == b"\xa5" * GUARD

    def _ctx(self):
        if not self._c:
            raise ValueError("c7route: closed")
        return self._c

    def set_costs(self, table, signal_dm, barrier_dm, climb_dm):
        """table: array('H') of COSTS factors (kept referenced)."""
        if len(table) != COSTS:
            raise ValueError("cost table length")
        self._table = table
        _lib.c7route_set_costs(self._ctx(), _addr(table), signal_dm, barrier_dm, climb_dm)

    def begin(self, hx, hy, h_q16, keep_cache=True):
        self._cancel.value = 0
        rc = _lib.c7route_begin(self._ctx(), hx, hy, h_q16, 1 if keep_cache else 0)
        if rc != 0:
            raise ValueError("c7route.begin: %d" % rc)

    def add_source(self, tx, ty, node, g0):
        return _lib.c7route_add_source(self._ctx(), tx, ty, node, g0)

    def add_target(self, tx, ty, node, cost):
        return _lib.c7route_add_target(self._ctx(), tx, ty, node, cost)

    def run(self, max_pops):
        return _lib.c7route_run(self._ctx(), max_pops)

    def cancel(self):
        self._cancel.value = 1

    def need(self):
        tx = ctypes.c_int()
        ty = ctypes.c_int()
        _lib.c7route_need(self._ctx(), ctypes.byref(tx), ctypes.byref(ty))
        return tx.value, ty.value

    def tile_put(self, tx, ty, payload):
        return _lib.c7route_tile_put(self._ctx(), tx, ty, bytes(payload), len(payload))

    def tile_cached(self, tx, ty):
        return bool(_lib.c7route_tile_cached(self._ctx(), tx, ty))

    def cost(self):
        return _lib.c7route_cost(self._ctx())

    def path(self, out):
        """out: array('i'), 4 ints per node. -> nodes written, or minus the
        number needed."""
        return _lib.c7route_path(self._ctx(), _addr(out), len(out) // 4)

    def progress(self):
        """0..100: how much of the way to the aim point the search has covered."""
        return _lib.c7route_progress(self._ctx())

    def settled(self):
        """Labels closed so far (the first counter of stats())."""
        _lib.c7route_get_stats(self._ctx(), ctypes.addressof(self._stats))
        return self._stats[0]

    def stats(self):
        """dict of the counters in STATS."""
        _lib.c7route_get_stats(self._ctx(), ctypes.addressof(self._stats))
        return dict(zip(STATS, self._stats))


def norm(dx, dy):
    return _load().c7route_norm(dx, dy)


def tile_check(graph):
    return _load().c7route_tile_check(bytes(graph), len(graph))


def shape(graph, shp, edge, tile_units, out):
    """Polyline of an edge into out (array('i'), x, y pairs). -> (points,
    name index); points < 0 on an error (see c7route.h)."""
    name = ctypes.c_int(0)
    n = _load().c7route_shape(bytes(graph), len(graph), bytes(shp), len(shp), edge, tile_units,
                              _addr(out), len(out) // 2, ctypes.byref(name))
    return n, name.value


def snap(graph, shp, px, py, tile_units, table=None, skip=0):
    """-> (edge, fraction/65536, squared distance, x, y) of the nearest edge,
    or None. Edges with factor 0 in table, or with any attr bit of `skip`,
    are passed over."""
    out = (ctypes.c_int32 * 5)()
    rc = _load().c7route_snap(bytes(graph), len(graph), bytes(shp), len(shp), px, py,
                              tile_units, _addr(table) if table is not None else None,
                              skip, ctypes.addressof(out))
    if rc < 0:
        raise ValueError("c7route.snap: %d" % rc)
    if rc == 0:
        return None
    return out[0], out[1], out[2], out[3], out[4]


def bearing(dx, dy):
    """Compass bearing (0..359) of a world vector (x east, y south)."""
    return _load().c7route_bearing(dx, dy)


def trace(graph, shp, path, npath, i0, ox, oy, unit_shift, tile_units, table, reach, pts,
          npts, recs):
    """The nodes path[i0 ..] that lie in this tile: their records into recs
    (TREC ints at TREC * i) and the points of the edges taken appended to
    pts (array('i'), world x, y; npts points held on entry). -> (nodes
    written, points now held); nodes < 0 on an error, 0 when pts is full
    (c7route.h)."""
    n = ctypes.c_int(npts)
    rc = _load().c7route_trace(bytes(graph), len(graph), bytes(shp), len(shp), _addr(path),
                               npath, i0, ox, oy, unit_shift, tile_units,
                               _addr(table) if table is not None else None, reach,
                               _addr(pts), len(pts) // 2, ctypes.byref(n), _addr(recs),
                               len(recs) // TREC)
    return rc, n.value


def name(shp, index):
    """Name `index` (from 1) of a tile's shape payload; '' for 0."""
    if index <= 0:
        return ""
    off = ctypes.c_uint32()
    ln = ctypes.c_uint32()
    rc = _load().c7route_name(bytes(shp), len(shp), index, ctypes.byref(off), ctypes.byref(ln))
    if rc != 0:
        raise ValueError("c7route.name: %d" % rc)
    return bytes(shp[off.value:off.value + ln.value]).decode("utf-8")
