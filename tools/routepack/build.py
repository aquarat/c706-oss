# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a routing pack (.c7n) from an OpenStreetMap extract.

    .venv/bin/python tools/routepack/build.py greater-london-latest.osm.pbf -o gb-london.c7n \
        --id gb-london --name "Greater London" [--dem london.c7d] [--zoom 16] [--walk tagged|all|none] \
        [--bbox minlon,minlat,maxlon,maxlat] [--version 2026-12-30] [--built UNIX] \
        [--stats stats.json] [--min-piece 200] [--entry region.json --url gb-london.c7n] \
        [--country gb] [--margin neighbour.osm.pbf ...] [--no-surface-guess]

--country (default: the id up to its first "-") chooses the speed defaults
of countries.py. --margin adds the neighbouring countries' ways near the
country's own (margin.py cuts them out of their extracts), so a trip across
a border is found in one pack (decision 261230-230000-190). The surface
guess (decision 261230-230000-188) marks residential, unclassified and
tertiary roads with no surface tag as "probably unpaved" where most of the
tagged ones of their kind around them are unpaved.

    # a country cut into parts by tools/mappack/regions.py plan (the same
    # extracts the map pack is built from), read one part at a time:
    .venv/bin/python tools/routepack/build.py --parts work/gb -o gb.c7n --id gb \
        --name "United Kingdom" [--dem gb.c7d] ...

Pipeline (docs/design/routing.md, "Builder"): read cycle route relations,
tagged nodes, ferries and highway ways (pyosmium), classify ways by tags
(tags.py), mark tow paths, cut the ways into edges at junctions, drop small
unconnected pieces, mark the pieces that only steps or a ferry join to the
rest, look up node elevations in a DEM pack, group nodes into tiles and
write them (netwriter.py). Only read_osm() needs pyosmium; build_graph() and
write_tiles() take the Raw object, so tests build packs from hand-made data
(Raw.add_way).
"""

import argparse
import json
import math
import os
import sys
import time
from array import array

_HERE = os.path.dirname(os.path.abspath(__file__))
_SRC = os.path.join(os.path.dirname(os.path.dirname(_HERE)), "src")
for _p in (_HERE, _SRC):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import tags as T  # noqa: E402
import countries as CT  # noqa: E402
import netwriter as W  # noqa: E402
from c706.routing import fmt as F  # noqa: E402

WORLD = 1 << 29
EARTH = 40075016.686
MAX_SEG_M = 5000.0            # longer runs between junctions get a node
MAX_GAP_M = 1000.0            # two points of a way further apart get points between them
                              # (ferry lines): an edge stays under fmt.MAX_LEN_DM and
                              # within the tiles a cross-tile entry can name
SIMPLIFY_M = 1.5              # Douglas-Peucker tolerance for edge shapes
CANAL_CELL = 512              # Z21 units (24 m in London): tow path grid
TOWPATH_SHARE = 0.6           # of a path's points beside a canal
MIN_COMP_NODES = 200          # unconnected pieces smaller than both are dropped
MIN_COMP_M = 5000.0
TOOL = "c706-routepack 3"      # 3: country speed rules, surface guess, margins
ZOOM = 16                     # tile zoom (docs/design/routing.md, "Tile size")
# surface guess (decision 261230-230000-188)
GUESS_CLASSES = (F.CLS_TERTIARY, F.CLS_UNCLASSIFIED, F.CLS_RESIDENTIAL)
GUESS_ZOOMS = (11, 8)         # the cell around a road (about 20 km, then 150 km), then the pack
GUESS_MIN_KM = 20.0           # tagged km of the class a cell needs to be believed
GUESS_SHARE = 0.5             # unpaved share of the tagged km above which untagged = "probably"
# margin (decision 261230-230000-190): a neighbour's way is kept when its
# first point lies in a cell of this zoom that holds, or touches one that
# holds, a point of the country's own ways (zoom 12: about 6 km at 50 deg)
MARGIN_ZOOM = 12


def world_xy(lon, lat):
    x = (lon + 180.0) / 360.0
    s = math.sin(math.radians(max(-85.05112878, min(85.05112878, lat))))
    y = 0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)
    return int(math.floor(x * WORLD + 0.5)), int(math.floor(y * WORLD + 0.5))


def lonlat(x, y):
    lon = x * 360.0 / WORLD - 180.0
    n = math.pi * (1 - 2.0 * y / WORLD)
    return lon, math.degrees(math.atan(math.sinh(n)))


def metres_per_unit(y):
    """Ground metres per Z21 unit at world y."""
    return EARTH / WORLD / math.cosh(math.pi * (1 - 2.0 * y / WORLD))


class Raw:
    """The ways kept from the extract, in flat arrays."""

    def __init__(self):
        self.off = array("I", [0])     # way w: points off[w] .. off[w + 1]
        self.attr = array("H")
        self.name = array("I")         # index into names
        self.ids = array("q")          # OSM node id per point
        self.xs = array("i")           # Z21 world units
        self.ys = array("i")
        self.names = [""]
        self._name_id = {"": 0}
        self.traffic_tagged = bytearray()   # per way: a speed / lane tag set its level
        self.node_flags = {}           # OSM node id -> tags.NODE_*
        self.canal = set()             # grid cells beside canals
        self.towpath_cand = []         # way indices that may be tow paths
        self.bounds = None
        self.source = ""
        self.ferries = 0               # ferry ways kept
        self.way_ids = None            # array('q') of OSM way ids, when margins follow
        self.margin_ways = 0           # ways taken from neighbours' extracts
        self._made = -(1 << 40)        # ids of points made by add_way: below every OSM id
                                       # and clear of build_graph's own keys (-1, -2, ...)

    def add_way(self, ids, pts, attr, name="", traffic_tagged=False, way_id=0):
        """ids: OSM node ids; pts: [(x, y)] world units; attr: fmt attr word."""
        if len(ids) < 2:
            return -1
        if self.way_ids is not None:
            self.way_ids.append(way_id)
        # a ferry line may have its points tens of km apart
        for i in range(len(pts) - 1):
            x0, y0 = pts[i]
            x1, y1 = pts[i + 1]
            if (abs(x1 - x0) + abs(y1 - y0)) * metres_per_unit(y0) > MAX_GAP_M:
                ids, pts = self._fill(ids, pts)
                break
        self.traffic_tagged.append(1 if traffic_tagged else 0)
        n = self._name_id.get(name)
        if n is None:
            n = len(self.names)
            self.names.append(name)
            self._name_id[name] = n
        self.ids.extend(ids)
        for x, y in pts:
            self.xs.append(x)
            self.ys.append(y)
        self.off.append(len(self.ids))
        self.attr.append(attr)
        self.name.append(n)
        return len(self.attr) - 1

    def _fill(self, ids, pts):
        """ids and pts with points put between those more than MAX_GAP_M
        apart (ids of their own, below zero)."""
        oi = [ids[0]]
        op = [pts[0]]
        for i in range(1, len(pts)):
            x0, y0 = pts[i - 1]
            x1, y1 = pts[i]
            d = math.hypot(x1 - x0, y1 - y0) * metres_per_unit((y0 + y1) // 2)
            n = int(d // MAX_GAP_M)
            for k in range(1, n + 1):
                self._made -= 1
                oi.append(self._made)
                op.append((x0 + (x1 - x0) * k // (n + 1), y0 + (y1 - y0) * k // (n + 1)))
            oi.append(ids[i])
            op.append(pts[i])
        return oi, op

    def add_canal(self, pts):
        cells = self.canal
        for i in range(len(pts) - 1):
            x0, y0 = pts[i]
            x1, y1 = pts[i + 1]
            n = int(max(abs(x1 - x0), abs(y1 - y0)) // (CANAL_CELL // 2)) + 1
            for k in range(n + 1):
                cx = (x0 + (x1 - x0) * k // n) // CANAL_CELL
                cy = (y0 + (y1 - y0) * k // n) // CANAL_CELL
                for dx in (-1, 0, 1):
                    for dy in (-1, 0, 1):
                        cells.add(((cx + dx) << 32) | (cy + dy))

    def mark_towpaths(self):
        """Paths that run beside a canal for most of their length."""
        n = 0
        cells = self.canal
        if not cells:
            return 0
        for w in self.towpath_cand:
            a, b = self.off[w], self.off[w + 1]
            hit = tot = 0
            for i in range(a, b):
                tot += 1
                if ((self.xs[i] // CANAL_CELL) << 32 | (self.ys[i] // CANAL_CELL)) in cells:
                    hit += 1
                if i + 1 < b:
                    tot += 1
                    mx = (self.xs[i] + self.xs[i + 1]) // 2
                    my = (self.ys[i] + self.ys[i + 1]) // 2
                    if ((mx // CANAL_CELL) << 32 | (my // CANAL_CELL)) in cells:
                        hit += 1
            if hit >= TOWPATH_SHARE * tot:
                self.attr[w] |= F.A_TOWPATH
                n += 1
        return n

    def way_m(self, w):
        xs, ys = self.xs, self.ys
        a, b = self.off[w], self.off[w + 1]
        ln = 0.0
        for i in range(a + 1, b):
            ln += math.hypot(xs[i] - xs[i - 1], ys[i] - ys[i - 1])
        return ln * metres_per_unit(ys[a])

    def mark_surface_guess(self, classes=GUESS_CLASSES, zooms=GUESS_ZOOMS,
                           min_km=GUESS_MIN_KM, share=GUESS_SHARE):
        """Set A_SURF_GUESS on the roads of `classes` that have no surface
        tag (ASSUMED, stored paved) where most of the tagged length of their
        class is unpaved: in the zooms[0] cell around the road's first point
        when that cell holds min_km of tagged road of the class, else in the
        zooms[1] cell, else in the whole pack. -> statistics (km)."""
        pav = {}                       # (zoom, cx, cy, cls) -> [paved m, unpaved m]
        cand = []
        for w in range(len(self.attr)):
            a = self.attr[w]
            cls = a & F.CLS_MASK
            if cls not in classes:
                continue
            surf = (a >> F.SURF_SHIFT) & 3
            x = self.xs[self.off[w]]
            y = self.ys[self.off[w]]
            if a & T.ASSUMED:
                if surf == F.SURF_PAVED:
                    cand.append(w)
                continue
            m = self.way_m(w)
            j = 1 if surf in (F.SURF_GRAVEL, F.SURF_OFFROAD) else 0
            for z in zooms:
                k = (z, x >> (29 - z), y >> (29 - z), cls)
                v = pav.get(k)
                if v is None:
                    v = pav[k] = [0.0, 0.0]
                v[j] += m
            k = (0, 0, 0, cls)
            v = pav.get(k)
            if v is None:
                v = pav[k] = [0.0, 0.0]
            v[j] += m
        lim = min_km * 1000.0
        st = {"candidates_km": {}, "guessed_km": {}, "by_level": {}}
        for w in cand:
            a = self.attr[w]
            cls = a & F.CLS_MASK
            x = self.xs[self.off[w]]
            y = self.ys[self.off[w]]
            got = None
            lvl = "none"
            for z in zooms:
                v = pav.get((z, x >> (29 - z), y >> (29 - z), cls))
                if v is not None and v[0] + v[1] >= lim:
                    got = v
                    lvl = "z%d" % z
                    break
            if got is None:
                v = pav.get((0, 0, 0, cls))
                if v is not None and v[0] + v[1] >= lim:
                    got = v
                    lvl = "pack"
            m = self.way_m(w) / 1000.0
            name = F.CLS_NAMES[cls]
            st["candidates_km"][name] = st["candidates_km"].get(name, 0.0) + m
            if got is not None and got[1] > share * (got[0] + got[1]):
                self.attr[w] = a | F.A_SURF_GUESS
                st["guessed_km"][name] = st["guessed_km"].get(name, 0.0) + m
                key = name + "|" + lvl
                st["by_level"][key] = st["by_level"].get(key, 0.0) + m
        tot = {}
        for (z, cx, cy, cls), v in pav.items():
            if z == 0:
                tot[F.CLS_NAMES[cls]] = [round(v[0] / 1000.0, 1), round(v[1] / 1000.0, 1)]
        st["tagged_paved_unpaved_km"] = tot
        for k in ("candidates_km", "guessed_km", "by_level"):
            st[k] = dict((n, round(v, 1)) for n, v in st[k].items())
        return st

    def own_cells(self, zoom=MARGIN_ZOOM):
        """Cells (zoom) that hold or touch a point of the ways read so far."""
        sh = 29 - zoom
        cells = set()
        xs, ys, off = self.xs, self.ys, self.off
        for w in range(len(self.attr)):
            a, b = off[w], off[w + 1]
            step = 1 if b - a < 16 else 4
            for i in range(a, b, step):
                cells.add(((xs[i] >> sh) << 32) | (ys[i] >> sh))
            cells.add(((xs[b - 1] >> sh) << 32) | (ys[b - 1] >> sh))
        out = set()
        for c in cells:
            cx = c >> 32
            cy = c & 0xFFFFFFFF
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    out.add(((cx + dx) << 32) | (cy + dy))
        return out


# --- input ---------------------------------------------------------------------

def read_osm(path, bbox=None, log=None, walk_ways=T.WALK_TAGGED, steps=True, raw=None,
             owner=None, rules=None, margin=None):
    """-> Raw. bbox (min lon, min lat, max lon, max lat) keeps the parts of
    ways inside it. raw: add to this Raw (a country read in parts). owner:
    (x, y, zoom) of a web-mercator tile; only ways whose first node lies in
    it are taken, so a way that several overlapping extracts hold is read
    once (read_parts). rules: countries.Rules for traffic levels. margin:
    (cells, ids) to read a neighbour's extract into raw: only ways whose
    first point lies in one of the cells (Raw.own_cells) and whose OSM id is
    not in the sorted list ids (the country's own ways) are taken."""
    import osmium
    from bisect import bisect_left

    if raw is None:
        raw = Raw()
    routes = set()
    for rel in osmium.FileProcessor(path, osmium.osm.RELATION):
        t = rel.tags
        if t.get("type") != "route" or t.get("route") != "bicycle":
            continue
        for m in rel.members:
            if m.type == "w":
                routes.add(m.ref)
    if log:
        log("cycle route relations: %d ways" % len(routes))
    nf = raw.node_flags
    fp = osmium.FileProcessor(path, osmium.osm.NODE).with_filter(
        osmium.filter.KeyFilter("highway", "barrier", "crossing"))
    for nd in fp:
        f = T.node_flags(dict(nd.tags))
        if f:
            nf[nd.id] = f
    if log:
        log("tagged nodes: %d" % len(nf))
    # the nodes of the ferries that take bicycles: footways and piers that
    # touch one are kept as walked ways, so the ferry can be reached
    ferry_nodes = set()
    fp = osmium.FileProcessor(path, osmium.osm.WAY).with_filter(osmium.filter.KeyFilter("route"))
    for obj in fp:
        if T.classify_ferry(dict(obj.tags)) is not None:
            for n in obj.nodes:
                ferry_nodes.add(n.ref)

    fp = osmium.FileProcessor(path).with_locations().with_filter(
        osmium.filter.EntityFilter(osmium.osm.WAY)).with_filter(
        osmium.filter.KeyFilter("highway", "waterway", "route", "man_made"))
    hdr = fp.header
    bounds = None
    try:
        box = hdr.box()
        if box.valid():
            bounds = (box.bottom_left.lon, box.bottom_left.lat, box.top_right.lon,
                      box.top_right.lat)
    except Exception:
        bounds = None
    if owner is None and margin is None:
        raw.bounds = bounds
    stamp = ""
    try:
        stamp = hdr.get("osmosis_replication_timestamp", "")
    except Exception:
        stamp = ""
    own = None
    if owner is not None:
        n = 1 << owner[2]
        own = (owner[0] * WORLD // n, owner[1] * WORLD // n,
               (owner[0] + 1) * WORLD // n, (owner[1] + 1) * WORLD // n)
    if margin is not None:
        mcells, mids = margin
        msh = 29 - MARGIN_ZOOM
        nids = len(mids)
    for obj in fp:
        if margin is not None:
            i = bisect_left(mids, obj.id)
            if i < nids and mids[i] == obj.id:
                continue                   # the country's own extract has it
            try:
                n0 = obj.nodes[0]
                x0, y0 = world_xy(n0.lon, n0.lat)
            except (osmium.InvalidLocationError, IndexError):
                continue
            if (((x0 >> msh) << 32) | (y0 >> msh)) not in mcells:
                continue
        tags = dict(obj.tags)
        hw = tags.get("highway")
        canal = hw is None and tags.get("waterway") == "canal"
        way = None
        if canal:
            pass
        elif hw is not None:
            way = T.classify(tags, obj.id in routes, walk_ways, steps, rules)
        elif tags.get("route") == "ferry":
            way = T.classify_ferry(tags)
        if way is None and not canal:
            if not ferry_nodes:
                continue
            way = T.classify_connector(tags)
            if way is None:
                continue
            for n in obj.nodes:
                if n.ref in ferry_nodes:
                    break
            else:
                continue
        ids = []
        pts = []
        try:
            first = True
            for n in obj.nodes:
                if first and own is not None and not canal:
                    first = False
                    x, y = world_xy(n.lon, n.lat)
                    if not (own[0] <= x < own[2] and own[1] <= y < own[3]):
                        break
                if bbox is not None and not (bbox[0] <= n.lon <= bbox[2] and
                                             bbox[1] <= n.lat <= bbox[3]):
                    if len(ids) >= 2:
                        _keep(raw, tags, way, ids, pts, canal, obj.id, margin is not None)
                    ids = []
                    pts = []
                    continue
                ids.append(n.ref)
                pts.append(world_xy(n.lon, n.lat))
        except osmium.InvalidLocationError:
            continue
        if len(ids) >= 2:
            _keep(raw, tags, way, ids, pts, canal, obj.id, margin is not None)
    if margin is not None:
        return raw
    if bbox is not None:
        raw.bounds = tuple(bbox)
    src = os.path.basename(path)
    if stamp:
        src += " (" + stamp + ")"
    if owner is None:
        raw.source = src
        n = raw.mark_towpaths()
        if log:
            log("ways kept: %d, %d points; ferries: %d; tow paths by canal: %d" %
                (len(raw.attr), len(raw.ids), raw.ferries, n))
    elif stamp and not raw.source:
        raw.source = "(" + stamp + ")"
    return raw


def read_parts(d, log=None, walk_ways=T.WALK_TAGGED, steps=True, rules=None):
    """-> Raw from the part extracts of a tools/mappack/regions.py plan in
    directory d (plan.json, part-X-Y.osm.pbf): one part in memory at a time.
    Each part's extract reaches a margin beyond its tile and holds its ways
    whole (osmium extract -s smart), so a way is taken from the part whose
    tile holds its first node, and from no other."""
    with open(os.path.join(d, "plan.json")) as f:
        pl = json.load(f)
    raw = Raw()
    z = pl["zoom"]
    done = 0
    for x, y in pl["parts"]:
        path = os.path.join(d, "part-%d-%d.osm.pbf" % (x, y))
        done += 1
        if not os.path.exists(path):
            continue
        read_osm(path, None, None, walk_ways, steps, raw, (x, y, z), rules)
        if log:
            log("part %d/%d (%d, %d): %d ways so far" % (done, len(pl["parts"]), x, y,
                                                         len(raw.attr)))
    raw.bounds = tuple(pl["bbox"])
    raw.source = os.path.basename(pl.get("pbf", "")) + (" " + raw.source if raw.source else "")
    n = raw.mark_towpaths()
    if log:
        log("ways kept: %d, %d points; ferries: %d; tow paths by canal: %d" %
            (len(raw.attr), len(raw.ids), raw.ferries, n))
    return raw


def _keep(raw, tags, way, ids, pts, canal, way_id=0, margin=False):
    if canal:
        if not margin:
            raw.add_canal(pts)
        return
    attr = way.attr
    cls = attr & F.CLS_MASK
    if cls in T.TOWPATH_CLASSES and not attr & F.A_TOWPATH:
        if T.towpath_by_name(tags):
            attr |= F.A_TOWPATH
    w = raw.add_way(ids, pts, attr, way.name, way.traffic_tagged, way_id)
    if margin and w >= 0:
        raw.margin_ways += 1
    if cls == F.CLS_FERRY and w >= 0:
        raw.ferries += 1
    if cls in T.TOWPATH_CLASSES and not attr & F.A_TOWPATH:
        raw.towpath_cand.append(w)


# --- graph ---------------------------------------------------------------------

class Graph:
    """Nodes and undirected edges. Edge e runs from node eu[e] to ev[e] along
    raw points ea[e] .. eb[e] (inclusive); eattr's FWD / BACK bits are for
    that direction."""

    def __init__(self, raw):
        self.raw = raw
        self.nx = array("i")
        self.ny = array("i")
        self.nflags = bytearray()
        self.nelev = None
        self.eu = array("I")
        self.ev = array("I")
        self.elen = array("H")         # dm
        self.eattr = array("H")
        self.ename = array("I")
        self.ea = array("I")
        self.eb = array("I")
        self.elimited = None           # per edge: 1 = only steps or a ferry join it (A_LIMITED)
        self.dropped_nodes = 0
        self.dropped_edges = 0
        self.limited_edges = 0


def build_graph(raw, log=None, min_nodes=MIN_COMP_NODES, min_m=MIN_COMP_M):
    ids, xs, ys, off = raw.ids, raw.xs, raw.ys, raw.off
    nways = len(raw.attr)
    use = {}
    for nid in ids:
        use[nid] = use.get(nid, 0) + 1
    flags = raw.node_flags
    g = Graph(raw)
    index = {}                         # node key -> dense index
    serial = [0]

    def node(i, private):
        nid = ids[i]
        if private:
            serial[0] -= 1
            key = serial[0]
        else:
            key = nid
        k = index.get(key)
        if k is None:
            k = len(g.nx)
            index[key] = k
            g.nx.append(xs[i])
            g.ny.append(ys[i])
            g.nflags.append(flags.get(nid, 0) & 3)
        return k

    for w in range(nways):
        a, b = off[w], off[w + 1]
        mpu = metres_per_unit(ys[a])
        cuts = [a]
        acc = 0.0
        last = a
        for i in range(a + 1, b):
            acc += math.hypot(xs[i] - xs[i - 1], ys[i] - ys[i - 1]) * mpu
            nid = ids[i]
            if i == b - 1 or use[nid] >= 2 or nid in flags:
                # a loop back to the piece's first node gets a node half way
                if nid == ids[last] and i - last >= 2:
                    cuts.append((last + i) // 2)
                elif nid == ids[last]:
                    last = i
                    acc = 0.0
                    cuts[-1] = i
                    continue
                cuts.append(i)
                last = i
                acc = 0.0
            elif acc > MAX_SEG_M:
                cuts.append(i)
                last = i
                acc = 0.0
        cuts = sorted(set(cuts))
        attr = raw.attr[w]
        name = raw.name[w]
        for c in range(len(cuts) - 1):
            i0, i1 = cuts[c], cuts[c + 1]
            ln = 0.0
            for i in range(i0 + 1, i1 + 1):
                ln += math.hypot(xs[i] - xs[i - 1], ys[i] - ys[i - 1])
            dm = int(ln * mpu * 10 + 0.5)
            if dm <= 0:
                dm = 1
            if dm > F.MAX_LEN_DM:
                dm = F.MAX_LEN_DM
            u = node(i0, flags.get(ids[i0], 0) & T.NODE_BLOCK)
            v = node(i1, flags.get(ids[i1], 0) & T.NODE_BLOCK)
            if u == v:
                continue
            g.eu.append(u)
            g.ev.append(v)
            g.elen.append(dm)
            g.eattr.append(attr)
            g.ename.append(name)
            g.ea.append(i0)
            g.eb.append(i1)
    del use
    _prune(g, min_nodes, min_m, log)
    if log:
        log("graph: %d nodes, %d edges (dropped %d nodes, %d edges in small pieces; "
            "%d edges reached only by steps or a ferry)" %
            (len(g.nx), len(g.eu), g.dropped_nodes, g.dropped_edges, g.limited_edges))
    return g


CARRIED = (F.CLS_STEPS, F.CLS_FERRY)     # classes only used when the rider allows them


def _components(n, eu, ev, eattr, carried=True):
    """Strongly connected pieces of the graph (one-way and walked
    directions counted; iterative Tarjan). carried=False leaves the steps
    and ferries out. -> (piece of each node, number of pieces)."""
    ne = len(eu)
    use = bytearray(ne)
    for e in range(ne):
        if carried or (eattr[e] & F.CLS_MASK) not in CARRIED:
            use[e] = 1
    # arcs in CSR form
    start = array("I", [0]) * (n + 2)
    for e in range(ne):
        if not use[e]:
            continue
        a = eattr[e]
        if a & F.A_FWD:
            start[eu[e] + 2] += 1
        if a & F.A_BACK:
            start[ev[e] + 2] += 1
    for i in range(2, n + 2):
        start[i] += start[i - 1]
    arcs = array("I", [0]) * start[n + 1]
    for e in range(ne):
        if not use[e]:
            continue
        a = eattr[e]
        if a & F.A_FWD:
            arcs[start[eu[e] + 1]] = ev[e]
            start[eu[e] + 1] += 1
        if a & F.A_BACK:
            arcs[start[ev[e] + 1]] = eu[e]
            start[ev[e] + 1] += 1
    NONE = 0xFFFFFFFF
    index = array("I", [NONE]) * n
    low = array("I", [0]) * n
    comp = array("I", [NONE]) * n
    on = bytearray(n)
    pos = array("I", [0]) * n
    stack = []
    ncomp = 0
    counter = 0
    for root in range(n):
        if index[root] != NONE:
            continue
        work = [root]
        index[root] = low[root] = counter
        counter += 1
        pos[root] = start[root]
        stack.append(root)
        on[root] = 1
        while work:
            v = work[-1]
            i = pos[v]
            if i < start[v + 1]:
                pos[v] = i + 1
                w = arcs[i]
                if index[w] == NONE:
                    index[w] = low[w] = counter
                    counter += 1
                    pos[w] = start[w]
                    stack.append(w)
                    on[w] = 1
                    work.append(w)
                elif on[w] and index[w] < low[v]:
                    low[v] = index[w]
            else:
                work.pop()
                if work and low[v] < low[work[-1]]:
                    low[work[-1]] = low[v]
                if low[v] == index[v]:
                    while True:
                        w = stack.pop()
                        on[w] = 0
                        comp[w] = ncomp
                        if w == v:
                            break
                    ncomp += 1
    return comp, ncomp


def _small(g, comp, ncomp, min_nodes, min_m, carried=True):
    """bytearray per piece: 1 = fewer than min_nodes nodes and less than
    min_m metres of way."""
    size = array("I", [0]) * ncomp
    length = array("Q", [0]) * ncomp
    for i in range(len(g.nx)):
        size[comp[i]] += 1
    eu, ev, eattr = g.eu, g.ev, g.eattr
    for e in range(len(eu)):
        if not carried and (eattr[e] & F.CLS_MASK) in CARRIED:
            continue
        c = comp[eu[e]]
        if c == comp[ev[e]]:
            length[c] += g.elen[e]
    lim = int(min_m * 10)
    out = bytearray(ncomp)
    for c in range(ncomp):
        if size[c] < min_nodes and length[c] < lim:
            out[c] = 1
    return out


def _prune(g, min_nodes, min_m, log):
    """Drop the parts a rider cannot both reach and leave: strongly connected
    pieces (one-way and walked directions counted) with fewer than min_nodes
    nodes and less than min_m metres of way. A destination snapped there
    could not be routed to; with them gone it snaps to the nearest way that
    can. Islands keep their own networks (they are large pieces).

    Then mark what only steps or a ferry join to the rest (g.elimited, the
    pack's A_LIMITED bit): the pieces that are that small once steps and
    ferries are left out (a foot tunnel between two stairs, a footbridge
    deck, a jetty). With "Allow steps and ferries" off the search cannot
    enter them, so snapping passes them over."""
    n = len(g.nx)
    g.elimited = bytearray(len(g.eu))
    if min_nodes <= 0 or n == 0:
        return
    eu, ev = g.eu, g.ev
    ne = len(eu)
    comp, ncomp = _components(n, eu, ev, g.eattr)
    drop = _small(g, comp, ncomp, min_nodes, min_m)
    if 1 in drop:
        remap = array("i", [-1]) * n
        nx, ny, nf = array("i"), array("i"), bytearray()
        for i in range(n):
            if drop[comp[i]]:
                continue
            remap[i] = len(nx)
            nx.append(g.nx[i])
            ny.append(g.ny[i])
            nf.append(g.nflags[i])
        g.dropped_nodes = n - len(nx)
        keep = [e for e in range(ne) if remap[eu[e]] >= 0 and remap[ev[e]] >= 0]
        g.dropped_edges = ne - len(keep)
        g.nx, g.ny, g.nflags = nx, ny, nf
        g.eu = array("I", (remap[eu[e]] for e in keep))
        g.ev = array("I", (remap[ev[e]] for e in keep))
        for nm in ("elen", "eattr", "ename", "ea", "eb"):
            old = getattr(g, nm)
            setattr(g, nm, array(old.typecode, (old[e] for e in keep)))
    del comp, drop
    eu, ev, eattr = g.eu, g.ev, g.eattr
    ne = len(eu)
    lim = bytearray(ne)
    carried = False
    for e in range(ne):
        if (eattr[e] & F.CLS_MASK) in CARRIED:
            carried = True
            break
    if carried:
        comp, ncomp = _components(len(g.nx), eu, ev, eattr, carried=False)
        small = _small(g, comp, ncomp, min_nodes, min_m, carried=False)
        for e in range(ne):
            if (eattr[e] & F.CLS_MASK) in CARRIED:
                continue
            if small[comp[eu[e]]] or small[comp[ev[e]]]:
                lim[e] = 1
                g.limited_edges += 1
    g.elimited = lim


ELEV_CELL_SHIFT = 16          # Z21 units: about one DEM tile (64 samples of 3") across


def add_elevation(g, dem, log=None):
    """Node elevations (whole metres) from a c706.dem DemSet / DemPack.
    The nodes are looked up cell by cell (rows of ELEV_CELL_SHIFT cells, west
    to east), not in graph order, so the reader's small tile cache serves
    nearly every lookup: graph order jumps about the country and decoded a
    DEM tile for most nodes."""
    n = len(g.nx)
    nx, ny = g.nx, g.ny
    cell = array("I", bytes(4 * n))
    for i in range(n):
        cell[i] = ((ny[i] >> ELEV_CELL_SHIFT) << 14) | (nx[i] >> ELEV_CELL_SHIFT)
    out = array("h", bytes(2 * n))
    miss = 0
    for i in sorted(range(n), key=cell.__getitem__):
        lon, lat = lonlat(nx[i], ny[i])
        v = dem.elevation(lat, lon)
        if v is None:
            miss += 1
            out[i] = F.NO_ELEV
        else:
            out[i] = max(-32767, min(32767, int(math.floor(v + 0.5))))
    g.nelev = out
    if log:
        log("elevation: %d nodes without DEM data" % miss)
    return miss


# --- tiles ---------------------------------------------------------------------

def _varint(out, v):
    while v >= 0x80:
        out.append((v & 0x7F) | 0x80)
        v >>= 7
    out.append(v)


def _zz(v):
    return (v << 1) if v >= 0 else ((-v << 1) - 1)


def simplify(xs, ys, a, b, tol):
    """Indices kept by Douglas-Peucker on points a..b (inclusive)."""
    if b - a < 2:
        return [a, b]
    keep = [a, b]
    stack = [(a, b)]
    t2 = tol * tol
    while stack:
        i0, i1 = stack.pop()
        if i1 - i0 < 2:
            continue
        x0, y0 = xs[i0], ys[i0]
        dx, dy = xs[i1] - x0, ys[i1] - y0
        d2 = dx * dx + dy * dy
        best = -1.0
        bi = -1
        for i in range(i0 + 1, i1):
            px, py = xs[i] - x0, ys[i] - y0
            if d2 == 0:
                d = px * px + py * py
            else:
                t = (px * dx + py * dy) / d2
                if t < 0:
                    d = px * px + py * py
                elif t > 1:
                    d = (px - dx) ** 2 + (py - dy) ** 2
                else:
                    c = px * dy - py * dx
                    d = c * c / d2
            if d > best:
                best = d
                bi = i
        if best > t2:
            keep.append(bi)
            stack.append((i0, bi))
            stack.append((bi, i1))
    keep.sort()
    return keep


def write_tiles(g, zoom=ZOOM):
    """-> ({(tx, ty): (graph bytes, shape bytes)}, stats)."""
    import struct

    raw = g.raw
    xs, ys = raw.xs, raw.ys
    ts = F.tile_shift(zoom)
    us = F.unit_shift(zoom)
    n = len(g.nx)
    elev = g.nelev
    limited = g.elimited
    tiles = {}
    for i in range(n):
        tiles.setdefault((g.nx[i] >> ts, g.ny[i] >> ts), []).append(i)
    local = array("H", [0]) * n
    for key, nodes in tiles.items():
        ox, oy = key[0] << ts, key[1] << ts
        nodes.sort(key=lambda i: (g.ny[i] - oy, g.nx[i] - ox, i))
        if len(nodes) > F.MAX_NODES:
            raise ValueError("tile %r has %d nodes: use a higher --zoom" % (key, len(nodes)))
        for k, i in enumerate(nodes):
            local[i] = k
    adj = [None] * n
    eu, ev = g.eu, g.ev
    for e in range(len(eu)):
        for nd, code in ((eu[e], e << 1), (ev[e], (e << 1) | 1)):
            if adj[nd] is None:
                adj[nd] = [code]
            else:
                adj[nd].append(code)
    out = {}
    stats = {"nodes": n, "edges": len(eu), "records": 0, "ext": 0, "shapes": 0,
             "graph_bytes": 0, "shape_bytes": 0, "name_bytes": 0, "max_nodes": 0,
             "max_graph": 0, "max_degree": 0, "points": 0}
    pk = struct.pack
    for key in sorted(tiles):
        nodes = tiles[key]
        ox, oy = key[0] << ts, key[1] << ts
        nrec = bytearray()
        erec = bytearray()
        xrec = bytearray()
        ext = {}
        shape_id = {}
        shapes = []
        names = {}
        name_list = []
        ne = 0
        for i in nodes:
            fl = g.nflags[i]
            lx = ((g.nx[i] - ox) >> us) | (F.NODE_SIGNAL if fl & T.NODE_SIGNAL else 0)
            ly = ((g.ny[i] - oy) >> us) | (F.NODE_BARRIER if fl & T.NODE_SLOW else 0)
            nrec += pk("<HHHh", lx, ly, ne, elev[i] if elev is not None else F.NO_ELEV)
            recs = adj[i] or []
            if len(recs) > F.MAX_DEGREE:
                raise ValueError("node with %d edges in tile %r" % (len(recs), key))
            stats["max_degree"] = max(stats["max_degree"], len(recs))
            rows = []
            for code in recs:
                e = code >> 1
                t = ev[e] if not code & 1 else eu[e]
                tkey = (g.nx[t] >> ts, g.ny[t] >> ts)
                rows.append((tkey != key, tkey, local[t], e, code & 1, t))
            rows.sort()
            for is_ext, tkey, tl, e, rev, t in rows:
                attr = g.eattr[e] & ~T.ASSUMED       # bit 15 in the pack: A_LIMITED
                if limited is not None and limited[e]:
                    attr |= F.A_LIMITED
                if rev:
                    f = attr & F.A_FWD
                    bk = attr & F.A_BACK
                    attr &= ~(F.A_FWD | F.A_BACK)
                    if f:
                        attr |= F.A_BACK
                    if bk:
                        attr |= F.A_FWD
                if is_ext:
                    xi = ext.get(t)
                    if xi is None:
                        xi = len(ext)
                        ext[t] = xi
                        tox, toy = tkey[0] << ts, tkey[1] << ts
                        tf = g.nflags[t]
                        dx, dy = tkey[0] - key[0], tkey[1] - key[1]
                        if not (-128 <= dx <= 127 and -128 <= dy <= 127):
                            raise ValueError("edge spans too many tiles")
                        xrec += pk("<bbHHHhH", dx, dy, tl,
                                   ((g.nx[t] - tox) >> us) |
                                   (F.NODE_SIGNAL if tf & T.NODE_SIGNAL else 0),
                                   ((g.ny[t] - toy) >> us) |
                                   (F.NODE_BARRIER if tf & T.NODE_SLOW else 0),
                                   elev[t] if elev is not None else F.NO_ELEV, 0)
                    target = F.TARGET_EXT | xi
                    sid = None
                else:
                    target = tl
                    sid = shape_id.get(e)
                if sid is not None:
                    sref = sid | F.SHAPE_REV
                else:
                    sid = len(shapes)
                    if not is_ext:
                        shape_id[e] = sid
                    nm = raw.names[g.ename[e]]
                    ni = 0
                    if nm:
                        ni = names.get(nm)
                        if ni is None:
                            name_list.append(nm)
                            ni = len(name_list)
                            names[nm] = ni
                    a, b = g.ea[e], g.eb[e]
                    tol = SIMPLIFY_M / metres_per_unit(ys[a])
                    kept = simplify(xs, ys, a, b, tol)
                    if rev:
                        kept.reverse()
                    body = bytearray()
                    _varint(body, ni)
                    _varint(body, len(kept) - 2)
                    cx, cy = (g.nx[i] - ox) >> us, (g.ny[i] - oy) >> us
                    for k in kept[1:-1]:
                        px, py = (xs[k] - ox) >> us, (ys[k] - oy) >> us
                        _varint(body, _zz(px - cx))
                        _varint(body, _zz(py - cy))
                        cx, cy = px, py
                    stats["points"] += len(kept) - 2
                    shapes.append(body)
                    sref = sid
                erec += pk("<HHHH", target, g.elen[e], attr, sref)
                ne += 1
        if ne > F.MAX_EDGES or len(shapes) > 0x7FFF or len(ext) > 0x7FFF:
            raise ValueError("tile %r too large: use a higher --zoom" % (key,))
        nrec += pk("<HHHh", 0, 0, ne, F.NO_ELEV)        # sentinel
        graph = pk("<BBHHH", F.TILE_VERSION, 1 if elev is not None else 0, len(nodes), ne,
                   len(ext)) + nrec + erec + xrec
        sb = bytearray()
        _varint(sb, len(name_list))
        for nm in name_list:
            b = nm.encode("utf-8")
            _varint(sb, len(b))
            sb += b
        stats["name_bytes"] += len(sb)
        _varint(sb, len(shapes))
        for body in shapes:
            _varint(sb, len(body))
            sb += body
        out[key] = (bytes(graph), bytes(sb))
        stats["records"] += ne
        stats["ext"] += len(ext)
        stats["shapes"] += len(shapes)
        stats["graph_bytes"] += len(graph)
        stats["shape_bytes"] += len(sb)
        stats["max_nodes"] = max(stats["max_nodes"], len(nodes))
        stats["max_graph"] = max(stats["max_graph"], len(graph))
    stats["tiles"] = len(out)
    return out, stats


# --- statistics -----------------------------------------------------------------

def survey(g):
    """km of way by class, traffic level and surface (tagged / assumed)."""
    by = {}
    for e in range(len(g.eu)):
        a = g.eattr[e]
        cls = F.CLS_NAMES[a & F.CLS_MASK]
        surf = F.SURF_NAMES[(a >> F.SURF_SHIFT) & 3]
        bit = ""
        if a & F.A_TOWPATH:
            bit = "guess" if (a & F.CLS_MASK) <= F.CLS_SERVICE else "towpath"
        key = (cls, F.TRAFFIC_NAMES[(a >> F.TRAFFIC_SHIFT) & 3], surf,
               "assumed" if a & T.ASSUMED else "tagged", bit)
        by[key] = by.get(key, 0) + g.elen[e]
    return dict(("|".join(k), v / 10000.0) for k, v in by.items())


def survey_traffic(raw):
    """km of road by class and traffic level, split by whether a speed limit
    or lane count decided the level or the class default did (before the
    small pieces are dropped)."""
    by = {}
    xs, ys, off = raw.xs, raw.ys, raw.off
    for w in range(len(raw.attr)):
        a = raw.attr[w]
        cls = a & F.CLS_MASK
        if cls > F.CLS_TERTIARY:
            continue
        ln = 0.0
        for i in range(off[w] + 1, off[w + 1]):
            ln += math.hypot(xs[i] - xs[i - 1], ys[i] - ys[i - 1])
        key = "%s|%s|%s" % (F.CLS_NAMES[cls], F.TRAFFIC_NAMES[(a >> F.TRAFFIC_SHIFT) & 3],
                            "tagged" if raw.traffic_tagged[w] else "default")
        by[key] = by.get(key, 0.0) + ln * metres_per_unit(ys[off[w]]) / 1000.0
    return by


def build(src, out, pack_id, name, zoom=ZOOM, dem_path=None, bbox=None, version=None,
          built=None, log=None, raw=None, walk_ways=T.WALK_TAGGED,
          min_nodes=MIN_COMP_NODES, min_m=MIN_COMP_M, dem=None, steps=True, parts=None,
          country=None, margins=(), surface_guess=True):
    """Build a pack; returns the statistics. raw: a Raw to use instead of
    reading `src`; parts: a regions.py plan directory to read instead of
    `src`; dem: an object with elevation(lat, lon) instead of dem_path.
    country: countries.py code (default: pack_id up to its first "-").
    margins: neighbours' extracts to take the ways near the country's own
    from. surface_guess: mark roads probably unpaved (FLAG_SURF_GUESS)."""
    t0 = time.time()
    dem_notice = None
    cc = (country or CT.country_of(pack_id)).lower()
    if cc not in CT.COUNTRIES:
        cc = CT.DEFAULT
    rules = CT.rules(cc)
    if raw is None and parts:
        raw = read_parts(parts, log, walk_ways, steps, rules)
    elif raw is None:
        if margins:
            raw = Raw()
            raw.way_ids = array("q")
        raw = read_osm(src, bbox, log, walk_ways, steps, raw, None, rules)
    margin_stats = []
    if margins:
        ids = sorted(set(raw.way_ids)) if raw.way_ids is not None else []
        cells = raw.own_cells()
        for mp in margins:
            n0 = len(raw.attr)
            read_osm(mp, bbox, None, walk_ways, steps, raw, None, rules, (cells, ids))
            margin_stats.append({"file": os.path.basename(mp), "ways": len(raw.attr) - n0})
            if log:
                log("margin %s: %d ways" % (os.path.basename(mp), len(raw.attr) - n0))
        del ids
        del cells
    guess = None
    if surface_guess:
        guess = raw.mark_surface_guess()
        if log:
            log("surface guess: %s km of %s km" % (guess["guessed_km"], guess["candidates_km"]))
    t1 = time.time()
    g = build_graph(raw, log, min_nodes, min_m)
    if dem_path:
        from c706.dem.pack import DemPack
        pack = DemPack(dem_path, cache_tiles=64)
        dem_notice = pack.meta.get("attribution")
        add_elevation(g, pack, log)
        pack.close()
    elif dem is not None:
        add_elevation(g, dem, log)
    t2 = time.time()
    tiles, stats = write_tiles(g, zoom)
    built = int(built if built is not None else time.time())
    if version is None:
        version = time.strftime("%Y-%m-%d", time.gmtime(built))
    bounds = raw.bounds
    if bounds is None:
        lo0, la1 = lonlat(min(g.nx), min(g.ny))
        lo1, la0 = lonlat(max(g.nx), max(g.ny))
        bounds = (lo0, la0, lo1, la1)
    meta = {"attribution": "\u00a9 OpenStreetMap contributors", "licence": "ODbL-1.0",
            "licence_url": "https://www.openstreetmap.org/copyright",
            "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(built)),
            "id": pack_id, "name": name, "source": raw.source, "tool": TOOL,
            "version": version, "zoom": zoom, "elevation": 1 if g.nelev is not None else 0,
            "nodes": stats["nodes"], "edges": stats["edges"], "country": cc}
    if dem_notice and g.nelev is not None:
        # the node heights' source (packs.md, "Data licences")
        meta["elevation_attribution"] = dem_notice
    if margins:
        meta["margin"] = [m["file"] for m in margin_stats]
    flags = F.FLAG_ELEV if g.nelev is not None else 0
    if surface_guess:
        flags |= F.FLAG_SURF_GUESS
    ws = W.write_pack(out, tiles, meta, bounds, built, zoom, flags)
    stats.update(ws)
    stats["read_s"] = round(t1 - t0, 2)
    stats["graph_s"] = round(t2 - t1, 2)
    stats["write_s"] = round(time.time() - t2, 2)
    stats["dropped_nodes"] = g.dropped_nodes
    stats["limited_edges"] = g.limited_edges
    stats["ferries"] = raw.ferries
    stats["version"] = version
    stats["elevation"] = meta["elevation"]
    stats["built"] = meta["built"]
    stats["bounds"] = [round(v, 6) for v in bounds]
    stats["km"] = survey(g)
    stats["traffic_km"] = survey_traffic(raw)
    stats["country"] = cc
    stats["surface_guess"] = guess
    stats["margins"] = margin_stats
    stats["margin_ways"] = raw.margin_ways
    return stats


def sha256_file(path):
    import hashlib
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def add_entry(entry_path, pack_path, url, stats):
    """Add / replace the "net" object of a region's catalogue entry JSON
    (the mkcatalog input that tools/mappack/build.py --entry writes, as
    tools/dem/build.py adds "dem"); the file is made when it is missing."""
    e = {}
    if os.path.exists(entry_path):
        with open(entry_path) as f:
            e = json.load(f)
    e["net"] = {"format": F.VERSION, "version": stats["version"], "size": stats["size"],
                "sha256": sha256_file(pack_path), "url": url or os.path.basename(pack_path),
                "built": stats["built"], "elevation": 1 if stats.get("elevation") else 0}
    with open(entry_path + ".tmp", "w") as f:
        json.dump(e, f, sort_keys=True, indent=1)
        f.write("\n")
    os.replace(entry_path + ".tmp", entry_path)
    return e


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("src", nargs="?", help="OSM extract (.osm.pbf, .osm)")
    ap.add_argument("--parts", help="directory of a tools/mappack/regions.py plan "
                    "(plan.json and its part extracts), read instead of src")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--id", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--zoom", type=int, default=ZOOM)
    ap.add_argument("--walk", default=T.WALK_TAGGED, choices=(T.WALK_ALL, T.WALK_TAGGED, T.WALK_NONE))
    ap.add_argument("--dem")
    ap.add_argument("--bbox")
    ap.add_argument("--version")
    ap.add_argument("--built", type=int)
    ap.add_argument("--stats")
    ap.add_argument("--entry", help="region entry JSON to add the net object to")
    ap.add_argument("--url", help="URL of the pack for --entry (default: file name)")
    ap.add_argument("--no-steps", action="store_true",
                    help="leave flights of steps out (comparisons only)")
    ap.add_argument("--min-piece", type=int, default=MIN_COMP_NODES,
                    help="unconnected pieces with fewer nodes are dropped (0: keep all)")
    ap.add_argument("--country", help="speed defaults of countries.py (default: the id's "
                    "first part)")
    ap.add_argument("--margin", action="append", default=[],
                    help="a neighbour's extract (cut by margin.py) to take the ways near "
                    "the country's own from; repeatable")
    ap.add_argument("--no-surface-guess", action="store_true",
                    help="no probably-unpaved roads (comparisons)")
    a = ap.parse_args(argv)
    if (a.src is None) == (a.parts is None):
        ap.error("give an OSM extract or --parts DIR")
    bbox = None
    if a.bbox:
        bbox = tuple(float(v) for v in a.bbox.split(","))

    def log(s):
        sys.stderr.write(s + "\n")

    t0 = time.time()
    st = build(a.src, a.out, a.id, a.name, a.zoom, a.dem, bbox, a.version, a.built, log,
               walk_ways=a.walk, min_nodes=a.min_piece, steps=not a.no_steps, parts=a.parts,
               country=a.country, margins=a.margin, surface_guess=not a.no_surface_guess)
    st["total_s"] = round(time.time() - t0, 2)
    log("%s: %d bytes, %d tiles, %d nodes, %d edges; graph %d, shapes %d (names %d), "
        "directory %d bytes; %.1f s" %
        (a.out, st["size"], st["tiles"], st["nodes"], st["edges"], st["graph_bytes"],
         st["shape_bytes"], st["name_bytes"], st["dir_bytes"], st["total_s"]))
    if a.stats:
        with open(a.stats, "w") as f:
            json.dump(st, f, indent=1, sort_keys=True)
    if a.entry:
        add_entry(a.entry, a.out, a.url, st)
    return 0


if __name__ == "__main__":
    sys.exit(main())
