# SPDX-License-Identifier: GPL-3.0-or-later
"""Reference implementation of the `c7route` module in plain Python: the
same API as sim/hostmods/c7route.py (and the device's planned native
module), the same integer arithmetic, no memory cap and no speed. The tests
check the C core against it, and tests/mpy runs c706.routing.router over it
under the MicroPython unix port (which has no c7route yet).

Runs on MicroPython 1.29 and CPython 3.11+.
"""

import heapq
import struct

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

_HEAD = 8
_NODE = 8
_EDGE = 8
_EXT = 12
_FWD = 0x1000
_NO_ELEV = -32768


def norm(dx, dy):
    a = abs(dx)
    b = abs(dy)
    if a < b:
        a, b = b, a
    n = a
    t = (a * 15136 + b * 6269) >> 14
    if t > n:
        n = t
    t = ((a + b) * 11585) >> 14
    if t > n:
        n = t
    return n if n < 0xFFFFFFFF else 0xFFFFFFFF


def tile_check(g):
    if g is None or len(g) < _HEAD or g[0] != 1:
        return ERR_DATA
    nn, ne, nx = struct.unpack_from("<HHH", g, 2)
    if nn > 0x7FFF or nx > 0x7FFF or _HEAD + (nn + 1) * _NODE + ne * _EDGE + nx * _EXT > len(g):
        return ERR_DATA
    prev = 0
    for i in range(nn + 1):
        fe = struct.unpack_from("<H", g, _HEAD + i * _NODE + 4)[0]
        if fe < prev or fe > ne or fe - prev > 31:
            return ERR_DATA
        prev = fe
    if prev != ne:
        return ERR_DATA
    eb = _HEAD + (nn + 1) * _NODE
    for i in range(ne):
        t = struct.unpack_from("<H", g, eb + i * _EDGE)[0]
        if t & 0x8000:
            if (t & 0x7FFF) >= nx:
                return ERR_DATA
        elif t >= nn:
            return ERR_DATA
    return 0


class Router:
    def __init__(self, mem_bytes, cache_bytes, max_tiles, heap_pct, zoom):
        if zoom < 10 or zoom > 16:
            raise ValueError("c7route: memory too small")
        self.ts = 29 - zoom
        self.us = 14 - zoom if zoom < 14 else 0
        self.tiles = {}
        self.table = None
        self._cancel = False
        self._clear()

    def _clear(self):
        self.lab = {}            # (tx, ty, node) -> [g, parent key, k, closed]
        self.heap = []
        self.seq = 0
        self.targets = {}
        self.best = None
        self.best_key = None
        self._need = None
        self.st = {"settled": 0, "labelled": 0, "pushes": 0, "heap_peak": 0, "tiles_put": 0,
                   "bytes_put": 0, "tiles_seen": 0, "cache_peak": 0, "evictions": 0,
                   "label_cap": 0, "heap_cap": 0, "tile_cap": 0}

    def close(self):
        self.tiles = None
        self.lab = None
        self.heap = None

    def set_costs(self, table, signal_dm, barrier_dm, climb_dm):
        if len(table) != COSTS:
            raise ValueError("cost table length")
        self.table = table
        self.signal_dm = signal_dm
        self.barrier_dm = barrier_dm
        self.climb_dm = climb_dm

    def begin(self, hx, hy, h_q16, keep_cache=True):
        if not keep_cache:
            self.tiles = {}
        self._cancel = False
        self._clear()
        self.hx = hx
        self.hy = hy
        self.h_q16 = h_q16
        self._h_first = None
        self._h_near = None

    def _h(self, x, y):
        h = (norm(x - self.hx, y - self.hy) * self.h_q16) >> 16
        return h if h < 0x7FFFFFFF else 0x7FFFFFFF

    def _world(self, tx, ty, px, py):
        return ((tx << self.ts) + ((px & 0x7FFF) << self.us),
                (ty << self.ts) + ((py & 0x7FFF) << self.us))

    def _push(self, f, key):
        self.seq += 1
        heapq.heappush(self.heap, (f, self.seq, key))
        self.st["pushes"] += 1
        if len(self.heap) > self.st["heap_peak"]:
            self.st["heap_peak"] = len(self.heap)

    def add_source(self, tx, ty, node, g0):
        g = self.tiles.get((tx, ty))
        if g is None or node < 0 or node >= struct.unpack_from("<H", g, 2)[0]:
            return ERR_ARGS
        key = (tx, ty, node)
        old = self.lab.get(key)
        if old is not None and old[0] <= g0:
            return 0
        self.lab[key] = [g0, None, 0, False]
        self.st["labelled"] = len(self.lab)
        px, py = struct.unpack_from("<HH", g, _HEAD + node * _NODE)
        x, y = self._world(tx, ty, px, py)
        self._push(g0 + self._h(x, y), key)
        return 0

    def add_target(self, tx, ty, node, cost):
        if len(self.targets) >= MAXTARGETS:
            return ERR_ARGS
        key = (tx, ty, node)
        old = self.targets.get(key)
        if old is None or cost < old:
            self.targets[key] = cost
        return 0

    def cancel(self):
        self._cancel = True

    def run(self, max_pops):
        pops = 0
        lab = self.lab
        heap = self.heap
        table = self.table
        up = struct.unpack_from
        while pops < max_pops:
            if self._cancel:
                return ERR_CANCEL
            if not heap:
                return DONE if self.best_key is not None else NO_ROUTE
            f, _s, key = heap[0]
            if self.best_key is not None and f >= self.best:
                return DONE
            l = lab[key]
            if l[3]:
                heapq.heappop(heap)
                continue
            tx, ty, node = key
            g = self.tiles.get((tx, ty))
            if g is None:
                self._need = (tx, ty)
                return NEED_TILE
            heapq.heappop(heap)
            l[3] = True
            self.st["settled"] += 1
            pops += 1
            g0 = l[0]
            if self._h_near is None or f - g0 < self._h_near:
                self._h_near = f - g0
                if self._h_first is None:
                    self._h_first = self._h_near
            tc = self.targets.get(key)
            if tc is not None and (self.best is None or g0 + tc < self.best):
                self.best = g0 + tc
                self.best_key = key
            nn, ne = up("<HH", g, 2)
            nb = _HEAD + node * _NODE
            e0, elev0 = up("<Hh", g, nb + 4)
            e1 = up("<H", g, nb + _NODE + 4)[0]
            eb = _HEAD + (nn + 1) * _NODE
            xb = eb + ne * _EDGE
            for k in range(e1 - e0):
                tg, ln, attr = up("<HHH", g, eb + (e0 + k) * _EDGE)
                if not attr & _FWD:
                    continue
                fac = table[attr & 0xFFF]
                if fac == 0:
                    continue
                cost = (ln * fac) >> 6
                if cost == 0:
                    cost = 1
                if tg & 0x8000:
                    dx, dy, n2, px, py, elev1 = up("<bbHHHh", g, xb + (tg & 0x7FFF) * _EXT)
                    key2 = (tx + dx, ty + dy, n2)
                else:
                    px, py, _fe, elev1 = up("<HHHh", g, _HEAD + tg * _NODE)
                    key2 = (tx, ty, tg)
                if px & 0x8000:
                    cost += self.signal_dm
                if py & 0x8000:
                    cost += self.barrier_dm
                if self.climb_dm and elev1 > elev0 and elev0 != _NO_ELEV:
                    cost += (elev1 - elev0) * self.climb_dm
                g2 = g0 + cost
                l2 = lab.get(key2)
                if l2 is not None and (l2[3] or l2[0] <= g2):
                    continue
                lab[key2] = [g2, key, k, False]
                self.st["labelled"] = len(lab)
                x, y = self._world(key2[0], key2[1], px, py)
                self._push(g2 + self._h(x, y), key2)
        return MORE

    def need(self):
        return self._need if self._need is not None else (0, 0)

    def tile_put(self, tx, ty, payload):
        if tile_check(payload) != 0:
            return ERR_DATA
        if (tx, ty) not in self.tiles:
            self.tiles[(tx, ty)] = bytes(payload)
            self.st["tiles_put"] += 1
            self.st["bytes_put"] += len(payload)
            self.st["tiles_seen"] = len(self.tiles)
        return 0

    def tile_cached(self, tx, ty):
        return (tx, ty) in self.tiles

    def cost(self):
        return self.best if self.best is not None else 0xFFFFFFFF

    def path(self, out):
        if self.best_key is None:
            return 0
        keys = []
        ks = []
        key = self.best_key
        k = -1
        while key is not None:
            keys.append(key)
            ks.append(k)
            l = self.lab[key]
            k = l[2]
            key = l[1]
        n = len(keys)
        if 4 * n > len(out):
            return -n
        for i in range(n):
            key = keys[n - 1 - i]
            out[4 * i] = key[0]
            out[4 * i + 1] = key[1]
            out[4 * i + 2] = key[2]
            out[4 * i + 3] = ks[n - 1 - i]
        return n

    def settled(self):
        return self.st["settled"]

    def progress(self):
        if not self._h_first:
            return 100 if self.best_key is not None else 0
        return 100 - self._h_near * 100 // self._h_first

    def stats(self):
        return dict(self.st)


# --- shapes ---------------------------------------------------------------------

def _varint(b, pos):
    v = 0
    sh = 0
    while True:
        c = b[pos]
        pos += 1
        v |= (c & 0x7F) << sh
        if c < 0x80:
            return v, pos
        sh += 7


def _unzz(v):
    return -(v >> 1) - 1 if v & 1 else v >> 1


def _shapes_start(shp):
    """(number of shapes, position of the first)."""
    n, pos = _varint(shp, 0)
    for _ in range(n):
        ln, pos = _varint(shp, pos)
        pos += ln
    return _varint(shp, pos)


def _edge_node(g, e):
    nn = struct.unpack_from("<H", g, 2)[0]
    lo = 0
    hi = nn
    while lo + 1 < hi:
        mid = (lo + hi) >> 1
        if struct.unpack_from("<H", g, _HEAD + mid * _NODE + 4)[0] <= e:
            lo = mid
        else:
            hi = mid
    return lo


def _ends(g, node, e, tile_units):
    nn, ne = struct.unpack_from("<HH", g, 2)
    px, py = struct.unpack_from("<HH", g, _HEAD + node * _NODE)
    tg = struct.unpack_from("<H", g, _HEAD + (nn + 1) * _NODE + e * _EDGE)[0]
    if tg & 0x8000:
        dx, dy, _n, qx, qy = struct.unpack_from(
            "<bbHHH", g, _HEAD + (nn + 1) * _NODE + ne * _EDGE + (tg & 0x7FFF) * _EXT)
        return (px & 0x7FFF, py & 0x7FFF, (qx & 0x7FFF) + dx * tile_units,
                (qy & 0x7FFF) + dy * tile_units)
    qx, qy = struct.unpack_from("<HH", g, _HEAD + tg * _NODE)
    return (px & 0x7FFF, py & 0x7FFF, qx & 0x7FFF, qy & 0x7FFF)


def _body(shp, sid):
    n, pos = _shapes_start(shp)
    if sid >= n:
        return None
    for _ in range(sid):
        ln, pos = _varint(shp, pos)
        pos += ln
    ln, pos = _varint(shp, pos)
    return pos


def shape(g, shp, edge, tile_units, out):
    if tile_check(g) != 0:
        return ERR_DATA, 0
    nn, ne = struct.unpack_from("<HH", g, 2)
    if edge < 0 or edge >= ne:
        return ERR_ARGS, 0
    sref = struct.unpack_from("<H", g, _HEAD + (nn + 1) * _NODE + edge * _EDGE + 6)[0]
    ends = _ends(g, _edge_node(g, edge), edge, tile_units)
    pos = _body(shp, sref & 0x7FFF)
    if pos is None:
        return ERR_DATA, 0
    name, pos = _varint(shp, pos)
    npts, pos = _varint(shp, pos)
    total = npts + 2
    if 2 * total > len(out):
        return -100 - total, name
    rev = sref & 0x8000
    out[0] = ends[0]
    out[1] = ends[1]
    out[2 * (total - 1)] = ends[2]
    out[2 * (total - 1) + 1] = ends[3]
    cx = ends[2] if rev else ends[0]
    cy = ends[3] if rev else ends[1]
    for i in range(npts):
        v, pos = _varint(shp, pos)
        cx += _unzz(v)
        v, pos = _varint(shp, pos)
        cy += _unzz(v)
        at = npts - i if rev else i + 1
        out[2 * at] = cx
        out[2 * at + 1] = cy
    return total, name


def snap(g, shp, px, py, tile_units, table=None, skip=0):
    if tile_check(g) != 0:
        raise ValueError("c7route.snap: %d" % ERR_DATA)
    nn, ne = struct.unpack_from("<HH", g, 2)
    _n, pos = _shapes_start(shp)
    eb = _HEAD + (nn + 1) * _NODE
    best = None
    node = 0
    for e in range(ne):
        while node + 1 < nn and struct.unpack_from("<H", g, _HEAD + (node + 1) * _NODE + 4)[0] <= e:
            node += 1
        attr, sref = struct.unpack_from("<HH", g, eb + e * _EDGE + 4)
        if sref & 0x8000:
            continue
        ln, pos = _varint(shp, pos)
        p = pos
        pos += ln
        if attr & skip or (table is not None and table[attr & 0xFFF] == 0):
            continue
        ends = _ends(g, node, e, tile_units)
        _name, p = _varint(shp, p)
        npts, p = _varint(shp, p)
        ax = ends[0]
        ay = ends[1]
        total = 0
        at = 0
        d2best = None
        qx = qy = 0
        for i in range(npts + 1):
            if i < npts:
                v, p = _varint(shp, p)
                bx = ax + _unzz(v)
                v, p = _varint(shp, p)
                by = ay + _unzz(v)
            else:
                bx = ends[2]
                by = ends[3]
            dx = bx - ax
            dy = by - ay
            seg2 = dx * dx + dy * dy
            seglen = norm(dx, dy)
            t = (px - ax) * dx + (py - ay) * dy
            if seg2 == 0 or t <= 0:
                cx, cy, t = ax, ay, 0
            elif t >= seg2:
                cx, cy, t = bx, by, seg2
            else:
                # truncating division, as in C
                cx = ax + _tdiv(dx * t, seg2)
                cy = ay + _tdiv(dy * t, seg2)
            d2 = (px - cx) * (px - cx) + (py - cy) * (py - cy)
            if d2best is None or d2 < d2best:
                d2best = d2
                at = total + (seglen * t // seg2 if seg2 else 0)
                qx, qy = cx, cy
            total += seglen
            ax, ay = bx, by
        along = at * 65536 // total if total > 0 else 0
        if best is None or d2best < best[2]:
            best = (e, along, d2best if d2best < 0x7FFFFFFF else 0x7FFFFFFF, qx, qy)
    return best


def _tdiv(a, b):
    q = abs(a) // abs(b)
    return -q if (a < 0) != (b < 0) else q


# --- the found route's geometry and junctions (c7route_trace) --------------------

TREC = 10
NO_ANGLE = 0x7FFF
_CLS_SERVICE = 7
_CLS_PUSH = 13
_ROUNDABOUT = 0x4000


def bearing(dx, dy):
    ax = abs(dx)
    ay = abs(dy)
    lo = ax if ax < ay else ay
    hi = ay if ax < ay else ax
    if hi == 0:
        return 0
    z = (lo << 12) // hi
    a = (45 * 256 * z + ((4004 * z * (4096 - z)) >> 12)) >> 12
    a = (a + 128) >> 8
    if ax >= ay:
        a = 90 - a
    if dy <= 0:
        a = a if dx >= 0 else 360 - a
    else:
        a = 180 - a if dx >= 0 else 180 + a
    return a - 360 if a >= 360 else a


def _turn(a, b):
    d = b - a
    while d > 180:
        d -= 360
    while d <= -180:
        d += 360
    return d


def _reach(p, at, n, step, reach):
    """Bearing over the first `reach` units of the n points from p[at]
    (step 2 forwards, -2 backwards); -1 without length."""
    acc = 0
    x0 = x = p[at]
    y0 = y = p[at + 1]
    for i in range(1, n):
        nx = p[at + i * step]
        ny = p[at + i * step + 1]
        seg = norm(nx - x, ny - y)
        if seg > 0 and acc + seg >= reach:
            t = reach - acc
            x += _tdiv((nx - x) * t, seg)
            y += _tdiv((ny - y) * t, seg)
            break
        acc += seg
        x = nx
        y = ny
    if x == x0 and y == y0:
        return -1
    return bearing(x - x0, y - y0)


def _edge_world(g, shp, node, e, ox, oy, us, tile_units):
    """World points [x, y, ...] of edge e from its node, and its name index."""
    nn = struct.unpack_from("<H", g, 2)[0]
    sref = struct.unpack_from("<H", g, _HEAD + (nn + 1) * _NODE + e * _EDGE + 6)[0]
    ends = _ends(g, node, e, tile_units)
    pos = _body(shp, sref & 0x7FFF)
    if pos is None:
        return None, 0
    name, pos = _varint(shp, pos)
    npts, pos = _varint(shp, pos)
    out = [0] * (2 * (npts + 2))
    k = 1 << us
    out[0] = ox + ends[0] * k
    out[1] = oy + ends[1] * k
    out[-2] = ox + ends[2] * k
    out[-1] = oy + ends[3] * k
    rev = sref & 0x8000
    cx = ends[2] if rev else ends[0]
    cy = ends[3] if rev else ends[1]
    for i in range(npts):
        v, pos = _varint(shp, pos)
        cx += _unzz(v)
        v, pos = _varint(shp, pos)
        cy += _unzz(v)
        at = npts - i if rev else i + 1
        out[2 * at] = ox + cx * k
        out[2 * at + 1] = oy + cy * k
    return out, name


def trace(g, shp, path, npath, i0, ox, oy, us, tile_units, table, reach, pts, npts, recs):
    """c7route_trace in Python. -> (nodes written, points now in pts), or
    (a negative error, npts)."""
    if tile_check(g) != 0:
        return ERR_DATA, npts
    if npts < 1 or 2 * npts > len(pts) or len(recs) < TREC * npath or i0 < 0 or i0 >= npath:
        return ERR_ARGS, npts
    nn, ne = struct.unpack_from("<HH", g, 2)
    eb = _HEAD + (nn + 1) * _NODE
    xb = eb + ne * _EDGE
    tx = path[4 * i0]
    ty = path[4 * i0 + 1]
    done = 0
    np = npts
    for i in range(i0, npath):
        if path[4 * i] != tx or path[4 * i + 1] != ty:
            break
        node = path[4 * i + 2]
        k = path[4 * i + 3]
        if node >= nn:
            return ERR_DATA, npts
        e0, elev = struct.unpack_from("<Hh", g, _HEAD + node * _NODE + 4)
        e1 = struct.unpack_from("<H", g, _HEAD + (node + 1) * _NODE + 4)[0]
        r = TREC * i
        recs[r] = elev
        recs[r + 4] = np - 1
        if k < 0:
            recs[r + 1] = -1
            recs[r + 2] = recs[r + 3] = recs[r + 6] = recs[r + 9] = 0
            recs[r + 5] = recs[r + 7] = recs[r + 8] = NO_ANGLE
            done += 1
            break
        e = e0 + k
        if e >= e1:
            return ERR_DATA, npts
        _tg, ln, attr, _s = struct.unpack_from("<HHHH", g, eb + e * _EDGE)
        cls = attr & 15
        w, name = _edge_world(g, shp, node, e, ox, oy, us, tile_units)
        if w is None:
            return ERR_DATA, npts
        n = len(w) // 2
        if 2 * (np - 1 + n) > len(pts):
            break
        for j in range(2 * n):
            pts[2 * (np - 1) + j] = w[j]
        b_in = _reach(pts, 2 * (np - 1), np, -2, reach) if np >= 2 else -1
        if b_in >= 0:
            b_in = b_in - 180 if b_in >= 180 else b_in + 180
        b_out = _reach(pts, 2 * (np - 1), n, 2, reach)
        on_drive = cls == _CLS_SERVICE or (i > 0 and (recs[r - TREC + 1] & 15) == _CLS_SERVICE)
        other = 0
        leave = 0
        best_dev = NO_ANGLE
        best_side = NO_ANGLE
        if not attr & _ROUNDABOUT and cls < _CLS_PUSH:
            leave += 1
        for j in range(e0, e1):
            tg, _l, oattr, _s = struct.unpack_from("<HHHH", g, eb + j * _EDGE)
            ocls = oattr & 15
            if j == e or not oattr & _FWD or ocls >= _CLS_PUSH:
                continue
            if table is not None and table[oattr & 0xFFF] == 0:
                continue
            if i > 0:
                px, py, pn = path[4 * i - 4], path[4 * i - 3], path[4 * i - 2]
                if tg & 0x8000:
                    dx, dy, xn = struct.unpack_from("<bbH", g, xb + (tg & 0x7FFF) * _EXT)
                    if tx + dx == px and ty + dy == py and xn == pn:
                        continue
                elif px == tx and py == ty and tg == pn:
                    continue
            if ocls == _CLS_SERVICE and not on_drive:
                continue
            if not oattr & _ROUNDABOUT:
                leave += 1
            other += 1
            ow, _nm = _edge_world(g, shp, node, j, ox, oy, us, tile_units)
            if ow is None:
                return ERR_DATA, npts
            m = len(ow) // 2
            if m > 64:                     # TRACE_SCRATCH: the two ends give the direction
                ow = ow[:2] + ow[-2:]
                m = 2
            b = _reach(ow, 0, m, 2, reach)
            if b < 0:
                continue
            if b_in >= 0:
                d = _turn(b_in, b)
                if best_dev == NO_ANGLE or abs(d) < abs(best_dev):
                    best_dev = d
            if b_out >= 0:
                d = _turn(b_out, b)
                if best_side == NO_ANGLE or abs(d) < abs(best_side):
                    best_side = d
        recs[r + 1] = attr
        recs[r + 2] = ln
        recs[r + 3] = name
        recs[r + 5] = _turn(b_in, b_out) if b_in >= 0 and b_out >= 0 else NO_ANGLE
        recs[r + 6] = other
        recs[r + 7] = best_dev
        recs[r + 8] = best_side
        recs[r + 9] = leave
        np += n - 1
        done += 1
    return done, np


def name(shp, index):
    """Name `index` (from 1) of a shape payload; '' for 0."""
    if index <= 0:
        return ""
    n, pos = _varint(shp, 0)
    if index > n:
        raise ValueError("c7route.name: %d" % ERR_ARGS)
    for i in range(1, n + 1):
        ln, pos = _varint(shp, pos)
        if i == index:
            return bytes(shp[pos:pos + ln]).decode("utf-8")
        pos += ln
    return ""
