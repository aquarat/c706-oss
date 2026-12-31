# SPDX-License-Identifier: GPL-3.0-or-later
"""Route search driver: snapping, the search loop and the route's geometry
(docs/design/routing.md, "Search").

The search itself is the native `c7route` module (firmware/cmodules/c706gfx/
core/c7route.c: mod_c7route.c on the device and the unix port,
sim/hostmods/c7route.py on the host). It never reads a file: this driver
hands it the tile it asks for, one read each, and its block of memory is
the hard cap. Out of memory is RouteError("too_long"); nothing of a failed
search is kept. The found route's points and what lies at each junction
(c7route.trace) are built in C too, one call per run of nodes in a tile.

    r = Router(NetPack(path), c7route)          # a block of MEM_BYTES
    r.set_prefs(prefs)               # or Router(..., prefs=prefs): one cost table made
    a = r.snap(*proj.world(lat1, lon1))
    b = r.snap(*proj.world(lat2, lon2))
    route = r.route(a, b)            # or: for pct in r.find(a, [(b, 0)]): ...
    r.close()                        # gives the memory back

A destination is better given by dest_targets(x, y) and find(): when the
nearest way is only walked or avoided and the search cannot reach it (a
memorial terrace above its car park, joined to it by steps), the search
goes again to the nearest way that can be ridden; when only avoided ways
lead there, once more with the surface settings eased (decision
261230-230000-189).

Runs on MicroPython 1.29 and CPython 3.11+.
"""

import math
from array import array

from c706.maps import proj
from c706.routing import fmt as F
from c706.routing import pack as P
from c706.routing import profile

EARTH_M = 40075016.686
SNAP_NEAR_M = 250.0            # look into the next tile within this of the edge
SNAP_FACTOR = 4 * profile.ONE  # the first and last edge cost at most this
POPS = 2000                    # labels closed per search step
HEAP_PCT = 15                  # heap entries per 100 label slots (measured peak: 3-10)
MEM_BYTES = 3 * 512 * 1024     # the search's block: 1.5 MiB (decision 261230-114000-115)
CACHE_SHARE = (5, 8)           # of the block for tile payloads (a search holds about
                               # twice the bytes of tiles as of labels)
# The heuristic is weighted: a search closes far fewer labels and its route
# costs at most the weight times the cheapest (measured: 1-3 % more, 10 % at
# worst). A search that runs out of memory is tried once more with the
# second weight.
EPSILONS = (1.5, 2.5)
LAT_MARGIN = 0.3               # degrees the heuristic's scale allows for
PATH_NODES = 2048              # path buffer, grown when a route has more
SHAPE_PTS = 256
ROUTE_PTS = 4096               # point buffer of a route's geometry, grown likewise
REACH_M = 15.0                 # a way's direction at a junction is taken over this
# destinations (decision 261230-230000-189): when the nearest way to a
# destination costs more than RIDE_MAX (walked, carried, or a setting's
# None), the nearest way at or under it within DEST_WALK_M is offered as a
# second target, its distance to the first costed as walked
RIDE_MAX = 4 * profile.ONE
DEST_WALK_M = 200.0


class RouteError(Exception):
    """reason: 'too_long' (the memory cap), 'no_route' (not reachable),
    'no_road' (nothing to snap to), 'data' (a bad tile), 'cancelled'."""

    def __init__(self, reason, detail=""):
        super().__init__(reason)
        self.reason = reason
        self.detail = detail


class Snap:
    """A point on an edge. The edge record is `edge` in tile (tx, ty), from
    its node to (ttx, tty, tnode); frac is the share of it before the point."""

    def __init__(self):
        self.tx = self.ty = self.edge = self.node = 0
        self.ttx = self.tty = self.tnode = 0
        self.frac = 0.0
        self.x = self.y = 0            # Z21 world units
        self.dist_m = 0.0              # from the asked position
        self.attr = 0
        self.len_dm = 0
        self.name = ""


class Route:
    """A found route: `pts` are world (x, y) pairs; edge i has attr e_attr[i],
    length e_len[i] dm and name e_name[i], and starts at point e_pt[i];
    node_d / node_e are the distance (dm) and elevation (m, or None) at each
    graph node passed. Edge 0 is the piece of the edge the start was
    snapped to, the last edge the piece of the destination's; edge i + 1
    leaves graph node i, whose junction record is recs[TREC * i ..]
    (c7route.trace: turn angle, other exits; c706.routing.cues reads it).
    end_turn / end_exits: the turn onto the last piece and the edges at
    that node."""

    def __init__(self):
        self.pts = array("i")
        self.e_attr = array("H")
        self.e_len = array("I")
        self.e_pt = array("I")
        self.e_name = []
        self.node_d = array("I")
        self.node_e = []
        self.recs = None
        self.nodes = 0                 # graph nodes passed (records in recs)
        self.end_turn = None
        self.end_exits = 0
        self.cost = 0
        self.length_dm = 0
        self.stats = None
        self.join = None               # index of the target reached (re-join)
        self.epsilon = 1.0             # heuristic weight the search used
        self.tries = 1

    def length_m(self):
        return self.length_dm / 10.0


def metres_per_unit(y):
    """Ground metres per Z21 unit at world y."""
    lat = proj.latlon(0, y)[0]
    return EARTH_M / proj.WORLD * math.cos(lat * math.pi / 180.0)


class Router:
    def __init__(self, pack, c7route, mem_bytes=MEM_BYTES, cache_bytes=None,
                 max_tiles=None, heap_pct=HEAP_PCT, prefs=None):
        self.pack = pack
        self.mod = c7route
        if cache_bytes is None:
            cache_bytes = (mem_bytes * CACHE_SHARE[0] // CACHE_SHARE[1]) & ~3
        if max_tiles is None:
            max_tiles = min(60000, max(64, cache_bytes // 512))
        self.mem_bytes = mem_bytes
        self.cache_bytes = cache_bytes
        self.r = c7route.Router(mem_bytes, cache_bytes, max_tiles, heap_pct, pack.zoom)
        self.table = None
        self.prefs = None
        self.guess = bool(getattr(pack, "surf_guess", False))
        self._ride = None              # (table, the table with what costs > RIDE_MAX at 0)
        self.relax = False             # find(): ease the surface settings after too_long
        self.alt = None                # find(): (Snap, extra) to try when the target fails
        self.src_alt = None            # find(): a start to try when the search fails
        self.relaxed = False           # the last route was found with them eased
        self.epsilons = EPSILONS
        self.epsilon = EPSILONS[0]
        self.tries = 0
        self.progress = 0              # 0..100 of the running search (find())
        self.result = None             # the Route of the last find()
        self._tiles = {}               # (tx, ty) -> [graph, shape, names, age]
        self._age = 0
        self._buf = array("i", bytearray(8 * SHAPE_PTS))
        self._path = array("i", bytearray(16 * PATH_NODES))
        self._pts = array("i", bytearray(8 * ROUTE_PTS))
        # the rider's preferences at once when they are known: profile.table()
        # keeps one table, so the default's here and the rider's in a later
        # set_prefs() made two tables per search, about 0.8 s on the device
        # (independent review 261230, finding nav-10)
        self.set_prefs(profile.DEFAULT if prefs is None else prefs)

    def close(self):
        """Release the search memory and the tiles held."""
        if self.r is not None:
            self.r.close()
            self.r = None
        self._tiles = {}
        self._path = None
        self._buf = None
        self._pts = None

    def set_prefs(self, prefs, climb_dm=profile.CLIMB_DM):
        self.prefs = profile.check(prefs)
        self.climb_dm = climb_dm
        self.table = profile.table(self.prefs, self.guess)
        self.r.set_costs(self.table, profile.SIGNAL_DM, profile.BARRIER_DM, climb_dm)

    def _ride_table(self):
        """The cost table with every factor above RIDE_MAX set to 0 (the
        snap passes such ways over)."""
        rt = self._ride
        if rt is not None and rt[0] is self.table:
            return rt[1]
        t = array("H", self.table)
        for i in range(len(t)):
            if t[i] > RIDE_MAX:
                t[i] = 0
        self._ride = (self.table, t)
        return t

    def start(self, x, y):
        """The search's start at world (x, y): the nearest way, as snap();
        when that way costs more than RIDE_MAX (a pedestrian square whose
        outline is not joined to the streets) the nearest way that does not,
        within DEST_WALK_M, is kept in self.src_alt for find() to start from
        when the search fails. None when nothing is near."""
        self.src_alt = None
        s = self.snap(x, y)
        if s is None or self.table[s.attr & F.COST_MASK] <= RIDE_MAX:
            return s
        r = self.snap(x, y, table=self._ride_table())
        if r is not None and r.dist_m <= DEST_WALK_M:
            r.gap_m = math.sqrt((r.x - s.x) ** 2 + (r.y - s.y) ** 2) * metres_per_unit(s.y)
            self.src_alt = r
        return s

    def dest_targets(self, x, y):
        """Targets for find() to reach world (x, y): [(nearest Snap, 0)], or
        [] when nothing is near. When that way costs more than RIDE_MAX
        (walked, or a setting's None) the nearest way that does not, within
        DEST_WALK_M, is kept in self.alt with the walk between them as its
        extra cost (Snap.gap_m: that walk): find() goes there when the
        nearest way cannot be reached in the memory. self.relax: no such way
        and the nearest is avoided (find() eases the surface settings)."""
        self.relax = False
        self.alt = None
        d = self.snap(x, y)
        if d is None:
            return []
        out = [(d, 0)]
        if self.table[d.attr & F.COST_MASK] <= RIDE_MAX:
            return out
        r = self.snap(x, y, table=self._ride_table())
        if r is not None and r.dist_m <= DEST_WALK_M:
            r.gap_m = math.sqrt((r.x - d.x) ** 2 + (r.y - d.y) ** 2) * metres_per_unit(d.y)
            self.alt = (r, int(r.gap_m * 10 * profile.F_PUSH))
            return out
        self.relax = self.table[d.attr & F.COST_MASK] >= int(profile.AVOID * profile.ONE)
        return out

    # --- tiles ---------------------------------------------------------------

    def _tile(self, tx, ty):
        """[graph, shape, names or None, age] of a tile, or None. Two tiles
        are kept (snapping and geometry walk from tile to tile)."""
        key = (tx, ty)
        t = self._tiles.get(key)
        self._age += 1
        if t is None:
            d = self.pack.tile(tx, ty)
            if d is None:
                return None
            if len(self._tiles) >= 2:
                old = None
                for k in self._tiles:
                    if old is None or self._tiles[k][3] < self._tiles[old][3]:
                        old = k
                del self._tiles[old]
            t = [d[0], d[1], None, 0]
            self._tiles[key] = t
        t[3] = self._age
        return t

    def _name(self, t, ni):
        """Name ni of tile entry t (decoded once per tile and name)."""
        if ni <= 0:
            return ""
        d = t[2]
        if d is None:
            d = t[2] = {}
        s = d.get(ni)
        if s is None:
            s = d[ni] = self.mod.name(t[1], ni)
        return s

    def _put(self, tx, ty):
        """Make sure the search holds tile (tx, ty)."""
        if self.r.tile_cached(tx, ty):
            return
        t = self._tiles.get((tx, ty))
        g = t[0] if t is not None else self.pack.graph(tx, ty)
        if g is None:
            raise RouteError("data", "missing tile")
        rc = self.r.tile_put(tx, ty, g)
        if rc == self.mod.CAP:
            raise RouteError("too_long", "tile cache")
        if rc != 0:
            raise RouteError("data", "tile %d/%d" % (tx, ty))

    # --- snapping ------------------------------------------------------------

    def snap(self, x, y, near_m=SNAP_NEAR_M, wide=True, table=None):
        """The nearest point on the network to world (x, y), or None when
        the pack has nothing within two tiles of it. near_m: how close to
        its tile's edge the point must be for the next tile to be read too;
        wide=False stops there (a point known to lie on the network, as a
        re-join target: one tile read, not the nine around it). table: a
        cost table whose 0 factors are passed over (default the search's)."""
        pk = self.pack
        ts = pk.tile_shift
        us = pk.unit_shift
        tu = pk.tile_units
        tx = x >> ts
        ty = y >> ts
        px = (x - (tx << ts)) >> us
        py = (y - (ty << ts)) >> us
        mpl = metres_per_unit(y) * (1 << us)       # metres per local unit
        near = int(near_m / mpl)
        best = None
        # without steps and ferries the search cannot enter what only they
        # join to the network: such ways are passed over
        skip = 0 if self.prefs.get("steps") else F.A_LIMITED
        # the tile and the neighbours the point is near; then all neighbours;
        # then the ring two tiles out (a point in a large park or field)
        for reach in ((0, 1, 2) if wide else (0,)):
            n = 1 if reach < 2 else 2
            for dy in range(-n, n + 1):
                for dx in range(-n, n + 1):
                    if reach == 0:
                        if (dx < 0 and px > near) or (dx > 0 and px < tu - near):
                            continue
                        if (dy < 0 and py > near) or (dy > 0 and py < tu - near):
                            continue
                    elif reach == 2 and abs(dx) < 2 and abs(dy) < 2:
                        continue
                    t = self._tile(tx + dx, ty + dy)
                    if t is None:
                        continue
                    s = self.mod.snap(t[0], t[1], px - dx * tu, py - dy * tu, tu,
                                      self.table if table is None else table, skip)
                    if s is not None and (best is None or s[2] < best[0]):
                        best = (s[2], tx + dx, ty + dy, s)
            if best is not None:
                break
        if best is None:
            return None
        d2, sx, sy, s = best
        t = self._tile(sx, sy)
        g = t[0]
        rec = P.edge(g, s[0])
        out = Snap()
        out.tx = sx
        out.ty = sy
        out.edge = s[0]
        out.node = P.edge_node(g, s[0])
        tg = P.target(g, sx, sy, rec[0])
        out.ttx, out.tty, out.tnode = tg[0], tg[1], tg[2]
        out.frac = s[1] / 65536.0
        out.x = (sx << ts) + (s[3] << us)
        out.y = (sy << ts) + (s[4] << us)
        out.dist_m = math.sqrt(d2) * mpl
        out.attr = rec[2]
        out.len_dm = rec[1]
        n, ni = self.mod.shape(g, t[1], s[0], tu, self._buf)
        out.name = self._name(t, ni) if n > 0 else ""
        return out

    def _part(self, s, share):
        """Cost (dm) of `share` of a snapped edge."""
        f = self.table[s.attr & F.COST_MASK]
        if f > SNAP_FACTOR:
            f = SNAP_FACTOR
        return int(s.len_dm * share * f / profile.ONE)

    # --- search --------------------------------------------------------------

    def h_q16(self, y0, y1):
        """Heuristic scale: cost per world unit * 65536, never above the
        cheapest real cost in the latitude band of the search."""
        la = max(abs(proj.latlon(0, y0)[0]), abs(proj.latlon(0, y1)[0])) + LAT_MARGIN
        dm = 10.0 * EARTH_M / proj.WORLD * math.cos(la * math.pi / 180.0)
        return int(dm * self.epsilon * 65536.0)

    def find(self, src, targets, aim=None, keep_cache=True, pops=POPS):
        """Generator: search from Snap `src` to the cheapest of `targets`,
        a list of (Snap, extra cost in dm). Yields the labels closed so far
        after every tile read and every `pops` labels; afterwards self.result
        is the Route. Raises RouteError; 'too_long' only after every weight
        in self.epsilons ran out of memory. aim: world (x, y) the heuristic
        points at (default: the first target).

        After dest_targets() (decision 261230-230000-189): when the search
        fails (out of memory, or no way) and self.alt holds the nearest way
        that can be ridden, it is searched again with that as a target too
        (and from self.src_alt, after start(), when the start is a walked
        way that may not be joined to the streets);
        when it runs out of memory and self.relax is set, once more with
        gravel and off-road eased from None to Less."""
        self.tries = 0
        self.relaxed = False
        last = len(self.epsilons) - 1
        err = None
        for i in range(last + 1):
            self.epsilon = self.epsilons[i]
            self.tries += 1
            try:
                for v in self._find(src, targets, aim, keep_cache, pops):
                    yield v
                self._found(targets)
                return
            except RouteError as e:
                err = e
                if e.reason != "too_long":
                    break
        alt = getattr(self, "alt", None)
        salt = getattr(self, "src_alt", None)
        if err.reason not in ("too_long", "no_route") or \
                (alt is None and salt is None and (err.reason == "no_route" or not self.relax)):
            raise err
        if alt is not None or salt is not None:
            # the place is reached on foot from the nearest road, or the
            # start is (a square not joined to the streets)
            if alt is not None:
                targets = list(targets) + [alt]
            if salt is not None:
                src = salt
            self.tries += 1
            try:
                for v in self._find(src, targets, aim, keep_cache, pops):
                    yield v
                self._found(targets, src)
                return
            except RouteError as e:
                if e.reason != "too_long" or not self.relax:
                    raise
        # only ways the settings avoid lead to the destination: once more
        # with gravel and off-road eased from None to Less; the preview
        # still counts them against the rider's settings ("Uses 3.6 km of
        # gravel"), as a strong avoid that found no way round would
        eased = dict(self.prefs)
        for k in ("gravel", "offroad"):
            if eased[k] == profile.NONE:
                eased[k] = profile.LESS
        self.tries += 1
        self.r.set_costs(profile.table(eased, self.guess, False), profile.SIGNAL_DM,
                         profile.BARRIER_DM, self.climb_dm)
        try:
            for v in self._find(src, targets, aim, keep_cache, pops):
                yield v
        finally:
            self.r.set_costs(self.table, profile.SIGNAL_DM, profile.BARRIER_DM, self.climb_dm)
        self.relaxed = True
        self._found(targets, src)

    def _found(self, targets, src=None):
        rt = self.result
        rt.start_gap_m = getattr(src, "gap_m", 0.0) if src is not None else 0.0
        rt.epsilon = self.epsilon
        rt.tries = self.tries
        rt.surf_guess = self.guess
        rt.relaxed = self.relaxed
        j = rt.join if rt.join is not None else 0
        rt.end_gap_m = getattr(targets[j][0], "gap_m", 0.0) if 0 <= j < len(targets) else 0.0

    def _find(self, src, targets, aim, keep_cache, pops):
        r = self.r
        mod = self.mod
        self.result = None
        if src is None or not targets:
            raise RouteError("no_road")
        if aim is None:
            aim = (targets[0][0].x, targets[0][0].y)
        # one edge holds both ends: ride along it when the direction allows
        direct = None
        for i in range(len(targets)):
            d = targets[i][0]
            if d.tx == src.tx and d.ty == src.ty and d.edge == src.edge:
                ok = (d.frac >= src.frac and src.attr & F.A_FWD) or \
                     (d.frac <= src.frac and src.attr & F.A_BACK)
                if ok:
                    c = self._part(src, abs(d.frac - src.frac)) + targets[i][1]
                    if direct is None or c < direct[0]:
                        direct = (c, i)
        r.begin(aim[0], aim[1], self.h_q16(src.y, aim[1]), keep_cache)
        try:
            n = 0
            if src.attr & F.A_FWD:
                self._put(src.ttx, src.tty)
                self._check(r.add_source(src.ttx, src.tty, src.tnode,
                                         self._part(src, 1.0 - src.frac)))
                n += 1
            if src.attr & F.A_BACK:
                self._put(src.tx, src.ty)
                self._check(r.add_source(src.tx, src.ty, src.node,
                                         self._part(src, src.frac)))
                n += 1
            if n == 0:
                raise RouteError("no_route")
            for d, extra in targets:
                if d.attr & F.A_FWD:
                    self._check(r.add_target(d.tx, d.ty, d.node,
                                             self._part(d, d.frac) + extra))
                if d.attr & F.A_BACK:
                    self._check(r.add_target(d.ttx, d.tty, d.tnode,
                                             self._part(d, 1.0 - d.frac) + extra))
            while True:
                rc = r.run(pops)
                if rc == mod.NEED_TILE:
                    tx, ty = r.need()
                    self._put(tx, ty)
                    self.progress = r.progress()
                    yield r.settled()
                elif rc == mod.MORE:
                    self.progress = r.progress()
                    yield r.settled()
                elif rc == mod.DONE:
                    break
                elif rc == mod.NO_ROUTE:
                    if direct is not None:
                        break
                    raise RouteError("no_route")
                else:
                    self._check(rc)
        except RouteError:
            self._tiles = {}
            raise
        st = r.stats()
        if direct is not None and (rc != mod.DONE or direct[0] <= r.cost()):
            route = self._direct(src, targets[direct[1]][0], direct)
        else:
            route = self._build(src, targets)
        route.stats = st
        self.result = route

    def route(self, src, dst, keep_cache=True):
        """Search to completion. -> Route."""
        for _ in self.find(src, [(dst, 0)], None, keep_cache):
            pass
        return self.result

    def _check(self, rc):
        mod = self.mod
        if rc == 0:
            return
        if rc == mod.CAP:
            raise RouteError("too_long")
        if rc == mod.ERR_CANCEL:
            raise RouteError("cancelled")
        raise RouteError("data", "c7route %d" % rc)

    # --- geometry ------------------------------------------------------------

    def _edge_pts(self, tx, ty, e):
        """(world points [x, y, ...] of edge record e, name index, tile)."""
        t = self._tile(tx, ty)
        if t is None:
            raise RouteError("data", "missing tile")
        pk = self.pack
        n, ni = self.mod.shape(t[0], t[1], e, pk.tile_units, self._buf)
        if n < -100:
            self._buf = array("i", bytearray(8 * (-n - 100)))
            n, ni = self.mod.shape(t[0], t[1], e, pk.tile_units, self._buf)
        if n < 2:
            raise RouteError("data", "shape")
        ox = tx << pk.tile_shift
        oy = ty << pk.tile_shift
        us = pk.unit_shift
        b = self._buf
        out = []
        for i in range(n):
            out.append(ox + (b[2 * i] << us))
            out.append(oy + (b[2 * i + 1] << us))
        return out, ni, t

    def _cut(self, pts, frac):
        """Index of the segment of pts holding `frac` of its length."""
        norm = self.mod.norm
        n = len(pts) // 2
        total = 0
        for i in range(n - 1):
            total += norm(pts[2 * i + 2] - pts[2 * i], pts[2 * i + 3] - pts[2 * i + 1])
        want = total * frac
        acc = 0
        for i in range(n - 1):
            acc += norm(pts[2 * i + 2] - pts[2 * i], pts[2 * i + 3] - pts[2 * i + 1])
            if acc >= want:
                return i
        return n - 2

    def _snap_piece(self, s, f0, f1):
        """World points along a snapped edge from fraction f0 to f1 (either
        order), the two fractions' points included."""
        pts, _ni, _t = self._edge_pts(s.tx, s.ty, s.edge)
        lo = min(f0, f1)
        hi = max(f0, f1)
        a = self._cut(pts, lo)
        b = self._cut(pts, hi)
        out = []
        self._at(pts, lo, a, out)
        for i in range(a + 1, b + 1):
            out.append(pts[2 * i])
            out.append(pts[2 * i + 1])
        self._at(pts, hi, b, out)
        if f0 > f1:
            rev = []
            for i in range(len(out) // 2 - 1, -1, -1):
                rev.append(out[2 * i])
                rev.append(out[2 * i + 1])
            out = rev
        return out

    def _at(self, pts, frac, seg, out):
        """Append the point at `frac` of pts, which lies on segment seg."""
        norm = self.mod.norm
        n = len(pts) // 2
        total = 0
        before = 0
        for i in range(n - 1):
            d = norm(pts[2 * i + 2] - pts[2 * i], pts[2 * i + 3] - pts[2 * i + 1])
            if i < seg:
                before += d
            total += d
        d = norm(pts[2 * seg + 2] - pts[2 * seg], pts[2 * seg + 3] - pts[2 * seg + 1])
        t = 0.0
        if d > 0:
            t = (total * frac - before) / d
            t = 0.0 if t < 0 else (1.0 if t > 1 else t)
        # the offset alone goes through a float: added to the world coordinate
        # as a float, a 32-bit one (the device's) rounded the point to 16
        # units, about 0.5 m, which also kept the end from matching its node
        # (independent review 261230, finding c-6). floor: as int() of the sum.
        out.append(pts[2 * seg] + int(math.floor((pts[2 * seg + 2] - pts[2 * seg]) * t)))
        out.append(pts[2 * seg + 1] +
                   int(math.floor((pts[2 * seg + 3] - pts[2 * seg + 1]) * t)))

    def _add(self, route, pts, attr, len_dm, name):
        p = route.pts
        if len(p) >= 2 and len(pts) >= 2 and p[-2] == pts[0] and p[-1] == pts[1]:
            pts = pts[2:]
        route.e_pt.append(max(0, len(p) // 2 - 1))
        for v in pts:
            p.append(v)
        route.e_attr.append(attr)
        route.e_len.append(len_dm)
        route.e_name.append(name)
        route.length_dm += len_dm

    def _direct(self, src, dst, direct):
        route = Route()
        share = abs(dst.frac - src.frac)
        self._add(route, self._snap_piece(src, src.frac, dst.frac), src.attr,
                  int(src.len_dm * share), src.name)
        route.cost = direct[0]
        route.join = direct[1]
        route.node_d.append(0)
        route.node_e.append(None)
        return route

    def _ordinal(self, d, end):
        """Which of the edges at the search's last node is the destination's
        (Snap d, reached at its node when end is 0.0, at its target node
        when 1.0): the ordinal among that node's records, or -1."""
        if end == 0.0:
            t = self._tile(d.tx, d.ty)
            if t is None:
                return -1
            return d.edge - P.node(t[0], d.node)[2]
        t = self._tile(d.ttx, d.tty)
        if t is None:
            return -1
        g = t[0]
        e0 = P.node(g, d.tnode)[2]
        e1 = P.node(g, d.tnode + 1)[2]
        for e in range(e0, e1):
            rec = P.edge(g, e)
            if rec[1] == d.len_dm and (rec[2] & F.COST_MASK) == (d.attr & F.COST_MASK) and \
                    _same_target(P.target(g, d.ttx, d.tty, rec[0]), d.tx, d.ty, d.node):
                return e - e0
        return -1

    def _build(self, src, targets):
        r = self.r
        mod = self.mod
        pk = self.pack
        n = r.path(self._path)
        if n < 0:
            self._path = array("i", bytearray(16 * -n))
            n = r.path(self._path)
        if n <= 0:
            raise RouteError("data", "path")
        path = self._path
        route = Route()
        route.cost = r.cost()
        # the piece of the last edge: the cheapest target at the last node
        lx = path[4 * (n - 1)]
        ly = path[4 * (n - 1) + 1]
        ln = path[4 * (n - 1) + 2]
        best = None
        for i in range(len(targets)):
            d, extra = targets[i]
            if d.attr & F.A_FWD and d.tx == lx and d.ty == ly and d.node == ln:
                c = self._part(d, d.frac) + extra
                if best is None or c < best[0]:
                    best = (c, i, 0.0)
            if d.attr & F.A_BACK and d.ttx == lx and d.tty == ly and d.tnode == ln:
                c = self._part(d, 1.0 - d.frac) + extra
                if best is None or c < best[0]:
                    best = (c, i, 1.0)
        if best is None:
            raise RouteError("data", "target")
        d = targets[best[1]][0]
        # the last node's way out is the destination's edge: name it in the
        # path, so the trace sees that junction like any other
        k = self._ordinal(d, best[2])
        if k >= 0:
            path[4 * (n - 1) + 3] = k
        # the piece of the first edge
        if path[0] == src.ttx and path[1] == src.tty and path[2] == src.tnode and \
                src.attr & F.A_FWD:
            first = self._snap_piece(src, src.frac, 1.0)
            flen = int(src.len_dm * (1.0 - src.frac))
        else:
            first = self._snap_piece(src, src.frac, 0.0)
            flen = int(src.len_dm * src.frac)
        buf = self._pts
        np = len(first) // 2
        for i in range(2 * np):
            buf[i] = first[i]
        TREC = mod.TREC
        recs = array("i", bytearray(4 * TREC * n))
        ts = pk.tile_shift
        us = pk.unit_shift
        tu = pk.tile_units
        reach = int(REACH_M / metres_per_unit(src.y))
        e_attr = route.e_attr
        e_len = route.e_len
        e_pt = route.e_pt
        e_name = route.e_name
        node_d = route.node_d
        node_e = route.node_e
        e_attr.append(src.attr)
        e_len.append(flen)
        e_pt.append(0)
        e_name.append(src.name)
        total = flen
        i = 0
        while i < n:
            tx = path[4 * i]
            ty = path[4 * i + 1]
            t = self._tile(tx, ty)
            if t is None:
                raise RouteError("data", "missing tile")
            done, np2 = mod.trace(t[0], t[1], path, n, i, tx << ts, ty << ts, us, tu,
                                  self.table, reach, buf, np, recs)
            if done < 0:
                raise RouteError("data", "trace %d" % done)
            if done == 0:
                # no room for the next edge's points: a larger buffer
                nb = array("i", bytearray(8 * len(buf)))
                nb[0:2 * np] = buf[0:2 * np]
                self._pts = buf = nb
                continue
            np = np2
            k = TREC * i
            for j in range(i, i + done):
                node_d.append(total)
                v = recs[k]
                node_e.append(v if v != F.NO_ELEV else None)
                a = recs[k + 1]
                if a >= 0 and j < n - 1:
                    e_attr.append(a)
                    e_len.append(recs[k + 2])
                    e_pt.append(recs[k + 4])
                    e_name.append(self._name(t, recs[k + 3]))
                    total += recs[k + 2]
                k += TREC
            i += done
        route.recs = recs
        route.nodes = n
        # the last node's edge is ridden only as far as the destination: its
        # points go, the piece comes in their place
        np = recs[TREC * (n - 1) + 4] + 1
        last = self._snap_piece(d, best[2], d.frac)
        llen = int(d.len_dm * abs(d.frac - best[2]))
        # without the edge in the path (not found at the node): the turn
        # onto the last piece from the points
        if recs[TREC * (n - 1) + 1] < 0 and np >= 2 and len(last) >= 4:
            b_in = _reach_bearing(mod, buf, np - 1, -1, reach)
            b_out = _reach_bearing(mod, last, 0, 1, reach)
            if b_in is not None and b_out is not None:
                t = b_out - b_in
                while t > 180:
                    t -= 360
                while t <= -180:
                    t += 360
                route.end_turn = t
            t = self._tile(lx, ly)
            if t is not None:
                route.end_exits = P.node(t[0], ln + 1)[2] - P.node(t[0], ln)[2]
        e_attr.append(d.attr)
        e_len.append(llen)
        e_pt.append(np - 1)
        e_name.append(d.name)
        total += llen
        j = 0
        if len(last) >= 2 and last[0] == buf[2 * np - 2] and last[1] == buf[2 * np - 1]:
            j = 2
        need = np + (len(last) - j) // 2
        if 2 * need > len(buf):
            nb = array("i", bytearray(8 * need))
            nb[0:2 * np] = buf[0:2 * np]
            buf = nb
        while j < len(last):
            buf[2 * np] = last[j]
            buf[2 * np + 1] = last[j + 1]
            np += 1
            j += 2
        route.pts = buf[0:2 * np]
        route.length_dm = total
        route.join = best[1]
        return route


def _same_target(tg, tx, ty, node):
    return tg[0] == tx and tg[1] == ty and tg[2] == node


def _reach_bearing(mod, p, at, step, reach):
    """Compass bearing over the first `reach` world units of the points of p
    from point `at` (step 1 forwards, -1 backwards; p: x, y values), in the
    direction of travel. None without length."""
    n = len(p) // 2
    x0 = x = p[2 * at]
    y0 = y = p[2 * at + 1]
    acc = 0
    i = at + step
    while 0 <= i < n:
        nx = p[2 * i]
        ny = p[2 * i + 1]
        acc += mod.norm(nx - x, ny - y)
        x = nx
        y = ny
        if acc >= reach:
            break
        i += step
    if x == x0 and y == y0:
        return None
    if step < 0:
        return mod.bearing(x0 - x, y0 - y)
    return mod.bearing(x - x0, y - y0)
