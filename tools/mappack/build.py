# SPDX-License-Identifier: GPL-3.0-or-later
"""Build a region pack (.c7m) from an OpenStreetMap PBF extract.

    .venv/bin/python tools/mappack/build.py rutland-latest.osm.pbf -o gb-rutland.c7m \
        --id gb-rutland --name Rutland [--with building,land_farm] [--deflate] \
        [--entry gb-rutland.json --url https://maps.example/c706/v1/gb-rutland.c7m] \
        [--bbox minlon,minlat,maxlon,maxlat] [--sea water_polygons.shp] [--no-labels]

Pipeline (docs/design/maps.md, "Builder"): read features (pyosmium), classify
by tags (classes.py), then per stored level: project to level units,
filter by size, simplify (Douglas-Peucker), clip into tiles, quantise,
merge touching line pieces, encode (encode.py) and write (packwriter.py).
Labels (labels.py; --no-labels leaves them out): place names, peaks, named
water, road names and refs, cycling POIs, as a kind-2 group last in each
tile payload. Only read_osm() needs pyosmium; build_levels() takes plain
feature tuples.

--sea water_polygons.shp adds sea areas (sea.py, decision 261229-181500-97):
class 0, all-sea tiles as one rectangle, left out above the first level
under an all-sea parent. Country-sized packs are built in parts by
regions.py (part=, a zoom-8 tile range).
"""

import argparse
import json
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import classes as C  # noqa: E402
import encode as E  # noqa: E402
import geom as G  # noqa: E402
import labels as L  # noqa: E402
import packwriter as W  # noqa: E402

EXTENT = G.EXTENT
AREA_BUFFER = 8          # tile units areas extend past their tile (hides seams)
MAX_POINTS = 2000        # per feature (areas: all rings plus 2 per hole)
FILTER_KEYS = ("highway", "railway", "service", "waterway")


class Feature:
    __slots__ = ("fid", "cls", "kind", "tags", "geom")

    def __init__(self, fid, cls, kind, tags, geom):
        self.fid = fid          # sort key: (0, way id) lines, (1, area id) areas
        self.cls = cls
        self.kind = kind
        self.tags = tags        # subset used by LEVEL_FILTERS
        self.geom = geom        # line: [(x, y)], area: [[(x, y)], ...] in world [0, 1)


# --- input ---------------------------------------------------------------------

def read_osm(path, enabled, labels=None):
    """-> (features, bounds or None, source description). labels: a
    labels.Sources that collects label sources on the way (None: no labels)."""
    import osmium

    feats = []
    fp = osmium.FileProcessor(path).with_locations().with_areas()
    hdr = fp.header
    bounds = None
    try:
        box = hdr.box()
        if box.valid():
            bounds = (box.bottom_left.lon, box.bottom_left.lat, box.top_right.lon,
                      box.top_right.lat)
    except Exception:
        bounds = None
    stamp = ""
    try:
        stamp = hdr.get("osmosis_replication_timestamp", "")
    except Exception:
        stamp = ""
    for obj in fp:
        if obj.is_node():
            if labels is None or not len(obj.tags):
                continue
            try:
                x, y = G.lonlat_to_world(obj.location.lon, obj.location.lat)
            except osmium.InvalidLocationError:
                continue
            labels.node(obj.id, dict(obj.tags), x, y)
        elif obj.is_way():
            tags = dict(obj.tags)
            if not tags:
                continue
            cls = C.classify(tags, C.LINE, enabled)
            lab = labels is not None and ("highway" in tags or "waterway" in tags)
            if cls is None and not lab:
                continue
            pts = []
            try:
                for n in obj.nodes:
                    pts.append(G.lonlat_to_world(n.lon, n.lat))
            except osmium.InvalidLocationError:
                continue
            if len(pts) < 2:
                continue
            if lab:
                labels.way(obj.id, tags, pts)
            if cls is not None:
                feats.append(Feature((0, obj.id), cls, C.LINE, _subset(tags), pts))
        elif obj.is_area():
            tags = dict(obj.tags)
            if labels is not None and tags:
                outer = None
                for o in obj.outer_rings():
                    outer = o
                    break
                if outer is not None:
                    rings = [_ring(outer)] + [_ring(i) for i in obj.inner_rings(outer)]
                    if len(rings[0]) >= 3:
                        labels.area(obj.id, tags, rings)
            cls = C.classify(tags, C.AREA, enabled)
            if cls is None:
                continue
            for outer in obj.outer_rings():
                rings = [_ring(outer)]
                for inner in obj.inner_rings(outer):
                    rings.append(_ring(inner))
                if len(rings[0]) >= 3:
                    feats.append(Feature((1, obj.id), cls, C.AREA, _subset(tags), rings))
    src = os.path.basename(path)
    if stamp:
        src += " (" + stamp + ")"
    return feats, bounds, src


def _ring(r):
    pts = [G.lonlat_to_world(n.lon, n.lat) for n in r]
    if len(pts) > 1 and pts[0] == pts[-1]:
        pts.pop()
    return pts


def _subset(tags):
    return dict((k, tags[k]) for k in FILTER_KEYS if k in tags)


# --- tiling ----------------------------------------------------------------------

def _is_full(poly, x0, y0, x1, y1):
    """True when the clipped polygon is the whole box (one ring, no holes)."""
    if len(poly) != 1:
        return False
    return abs(G.ring_area(poly[0])) >= (x1 - x0) * (y1 - y0) * (1 - 1e-9)


def _distribute(geom, kind, tx0, ty0, tx1, ty1, buf, emit, full=None):
    """Clip geom (level units) into every tile of the range, splitting the range
    in halves so each point is clipped O(log tiles) times. full (areas, sea):
    called with a tile range instead of emitting pieces when the clipped
    polygon covers that whole range."""
    if tx0 == tx1 and ty0 == ty1:
        x0 = tx0 * EXTENT - buf
        y0 = ty0 * EXTENT - buf
        x1 = (tx0 + 1) * EXTENT + buf
        y1 = (ty0 + 1) * EXTENT + buf
        if kind == C.LINE:
            for piece in G.clip_line(geom, x0, y0, x1, y1):
                emit(tx0, ty0, piece)
        else:
            poly = G.clip_polygon(geom, x0, y0, x1, y1)
            if poly:
                if full is not None and _is_full(poly, x0, y0, x1, y1):
                    full(tx0, ty0, tx0, ty0)
                else:
                    emit(tx0, ty0, poly)
        return
    if tx1 - tx0 >= ty1 - ty0:
        mid = (tx0 + tx1) // 2
        halves = ((tx0, ty0, mid, ty1), (mid + 1, ty0, tx1, ty1))
    else:
        mid = (ty0 + ty1) // 2
        halves = ((tx0, ty0, tx1, mid), (tx0, mid + 1, tx1, ty1))
    for a0, b0, a1, b1 in halves:
        x0 = a0 * EXTENT - buf
        y0 = b0 * EXTENT - buf
        x1 = (a1 + 1) * EXTENT + buf
        y1 = (b1 + 1) * EXTENT + buf
        if kind == C.LINE:
            for piece in G.clip_line(geom, x0, y0, x1, y1):
                _distribute(piece, kind, a0, b0, a1, b1, buf, emit)
        else:
            poly = G.clip_polygon(geom, x0, y0, x1, y1)
            if poly:
                if full is not None and _is_full(poly, x0, y0, x1, y1):
                    full(a0, b0, a1, b1)
                else:
                    _distribute(poly, kind, a0, b0, a1, b1, buf, emit, full)


def _tile_range(bb, buf):
    return (int((bb[0] - buf) // EXTENT), int((bb[1] - buf) // EXTENT),
            int((bb[2] + buf) // EXTENT), int((bb[3] + buf) // EXTENT))


def merge_lines(pieces):
    """Join line pieces that meet end to end where exactly two ends meet."""
    pieces = [list(p) for p in pieces if len(p) >= 2]
    ends = {}
    for i, p in enumerate(pieces):
        for e in (p[0], p[-1]):
            ends.setdefault(e, []).append(i)
    used = [False] * len(pieces)
    out = []
    for i in range(len(pieces)):
        if used[i]:
            continue
        used[i] = True
        cur = pieces[i]
        for forward in (True, False):
            while True:
                pt = cur[-1] if forward else cur[0]
                lst = ends[pt]
                if len(lst) != 2:
                    break
                cand = [k for k in lst if not used[k]]
                if len(cand) != 1:
                    break
                q = pieces[cand[0]]
                used[cand[0]] = True
                if forward:
                    cur = cur + (q[1:] if q[0] == pt else q[::-1][1:])
                else:
                    cur = (q[:-1] if q[-1] == pt else q[::-1][:-1]) + cur
        out.append(cur)
    return out


def _split_line(pts):
    out = []
    i = 0
    while i < len(pts) - 1:
        out.append(pts[i:i + MAX_POINTS])
        i += MAX_POINTS - 1
    return out


def _area_points(rings):
    return len(rings[0]) + (1 if len(rings) > 1 else 0) + sum(len(r) + 2 for r in rings[1:])


def _split_area(rings, x0, y0, x1, y1, depth=0):
    """Quarter a too-big area (tile-local units) until each piece fits."""
    if _area_points(rings) <= MAX_POINTS or depth > 8:
        return [rings]
    mx = (x0 + x1) / 2.0
    my = (y0 + y1) / 2.0
    out = []
    for a, b, c, d in ((x0, y0, mx, my), (mx, y0, x1, my), (x0, my, mx, y1), (mx, my, x1, y1)):
        p = G.clip_polygon([[(float(u), float(v)) for u, v in r] for r in rings], a, b, c, d)
        if p:
            q = [G.quantise(r, 0, 0, True) for r in p]
            q = [r for r in q if len(r) >= 3]
            if q:
                out.extend(_split_area(q, a, b, c, d, depth + 1))
    return out


# --- sea --------------------------------------------------------------------------

SEA_RECT = [(-AREA_BUFFER, -AREA_BUFFER), (EXTENT + AREA_BUFFER, -AREA_BUFFER),
            (EXTENT + AREA_BUFFER, EXTENT + AREA_BUFFER), (-AREA_BUFFER, EXTENT + AREA_BUFFER)]


def sea_tile():
    """The payload of a tile that is all sea: one rectangle of class 0."""
    return E.encode_tile([(0, C.AREA, [[SEA_RECT]])])


class SeaState:
    """Which tiles of each built level are all sea (no other geometry, no
    labels). A level above the first writes an all-sea tile only when its
    parent tile (previous level) is not all sea; the device fills the rest
    from the parent (decision 261229-181500-97)."""

    def __init__(self):
        self.prev = None          # (zoom, x0, y0, w, h, bytearray) of the last level


def _rects_cover(polys, x0, y0, x1, y1):
    """True when the pieces are all axis-aligned rectangles (one ring each)
    and together cover the box (the split sea pieces overlap slightly)."""
    rects = []
    for p in polys:
        if len(p) != 1:
            return False
        b = G.bbox(p[0])
        if abs(abs(G.ring_area(p[0])) - (b[2] - b[0]) * (b[3] - b[1])) > 1e-6 * EXTENT * EXTENT:
            return False
        rects.append(b)
    xs = sorted(set([x0, x1] + [min(max(r[0], x0), x1) for r in rects] +
                    [min(max(r[2], x0), x1) for r in rects]))
    ys = sorted(set([y0, y1] + [min(max(r[1], y0), y1) for r in rects] +
                    [min(max(r[3], y0), y1) for r in rects]))
    for i in range(len(xs) - 1):
        cx = (xs[i] + xs[i + 1]) / 2.0
        for j in range(len(ys) - 1):
            cy = (ys[j] + ys[j + 1]) / 2.0
            if not any(r[0] <= cx <= r[2] and r[1] <= cy <= r[3] for r in rects):
                return False
    return True


def level_lim(z, bbox=None, part=None):
    """Tile range (x0, y0, x1, y1, inclusive) of level z written for a lon/lat
    bbox and / or a part (a z8 tile range, PART_ZOOM), or None for all."""
    lim = None
    if bbox is not None:
        ax, ay = G.lonlat_to_world(bbox[0], bbox[3])
        bx, by = G.lonlat_to_world(bbox[2], bbox[1])
        n = 1 << z
        lim = (int(ax * n), int(ay * n), int(bx * n), int(by * n))
    if part is not None:
        d = z - PART_ZOOM
        if d >= 0:
            pl = (part[0] << d, part[1] << d, ((part[2] + 1) << d) - 1, ((part[3] + 1) << d) - 1)
        else:
            pl = (part[0] >> -d, part[1] >> -d, part[2] >> -d, part[3] >> -d)
        if lim is None:
            lim = pl
        else:
            lim = (max(lim[0], pl[0]), max(lim[1], pl[1]), min(lim[2], pl[2]),
                   min(lim[3], pl[3]))
    return lim


PART_ZOOM = 8


def build_level(feats, lcfg, bbox=None, labels=None, sea=None, part=None):
    """-> {(tx, ty): payload bytes} for one stored level. bbox (lon/lat
    min_lon, min_lat, max_lon, max_lat) limits the tiles written; part (a
    PART_ZOOM tile range) too. labels: label items (labels.Sources.finish())
    or None. sea: a SeaState when the features include sea areas (class
    SEA_ID); class ids are then shifted up by one and sea is class 0."""
    z = lcfg["zoom"]
    world = float((1 << z) * EXTENT)
    tol = lcfg["tol"]
    min_area = lcfg["min_area"] * 256.0      # px^2 -> units^2 (16 units per px)
    min_len = lcfg["min_len"] * 16.0
    per_tile = {}                             # (tx, ty) -> {cls: [(fid, geom)]}
    lim = level_lim(z, bbox, part)
    if sea is not None and lim is None:
        b = feature_bounds(feats)
        lim = level_lim(z, b)
    shift = 1 if sea is not None else 0
    grid = None
    if sea is not None:
        gw = lim[2] - lim[0] + 1
        gh = lim[3] - lim[1] + 1
        grid = bytearray(gw * gh)             # 1: tile all sea

        def full(a0, b0, a1, b1):
            a0 = max(a0, lim[0])
            b0 = max(b0, lim[1])
            a1 = min(a1, lim[2])
            b1 = min(b1, lim[3])
            if a1 < a0 or b1 < b0:
                return
            row = b"\x01" * (a1 - a0 + 1)
            for ty in range(b0, b1 + 1):
                o = (ty - lim[1]) * gw + a0 - lim[0]
                grid[o:o + len(row)] = row

    def emit_for(cls, fid):
        def emit(tx, ty, g):
            if lim and not (lim[0] <= tx <= lim[2] and lim[1] <= ty <= lim[3]):
                return
            per_tile.setdefault((tx, ty), {}).setdefault(cls, []).append((fid, g))
        return emit

    def rng(tr):
        if lim is None or (sea is None and part is None):
            return tr
        return (max(tr[0], lim[0]), max(tr[1], lim[1]), min(tr[2], lim[2]), min(tr[3], lim[3]))

    for f in sorted(feats, key=lambda f: (f.cls, f.fid)):
        if f.cls == C.SEA_ID:
            if sea is None:
                continue
            rings = []
            for i, r in enumerate(f.geom):
                rr = [(x * world, y * world) for x, y in r]
                # the outer ring is never dropped by size (split pieces
                # must tile the sea); islands (holes) under min_area are
                if i > 0 and abs(G.ring_area(rr)) < min_area:
                    continue
                rr = G.simplify_ring(rr, tol)
                if len(rr) >= 3:
                    rings.append(rr)
                elif i == 0:
                    break
            if not rings or len(rings[0]) < 3:
                continue
            tr = rng(_tile_range(G.bbox(rings[0]), AREA_BUFFER))
            if tr[2] < tr[0] or tr[3] < tr[1]:
                continue
            _distribute(rings, C.AREA, tr[0], tr[1], tr[2], tr[3], AREA_BUFFER,
                        emit_for(f.cls, f.fid), full)
            continue
        cdef = C.CLASSES[f.cls]
        if z not in cdef["levels"]:
            continue
        flt = C.LEVEL_FILTERS.get((cdef["name"], z))
        if flt is not None and not flt(f.tags):
            continue
        if f.kind == C.LINE:
            pts = [(x * world, y * world) for x, y in f.geom]
            if G.line_length(pts) < min_len:
                continue
            pts = G.simplify(pts, tol)
            if len(pts) < 2:
                continue
            tr = rng(_tile_range(G.bbox(pts), 0))
            if tr[2] < tr[0] or tr[3] < tr[1]:
                continue
            _distribute(pts, C.LINE, tr[0], tr[1], tr[2], tr[3], 0, emit_for(f.cls, f.fid))
        else:
            scale = C.AREA_SCALE.get((cdef["name"], z), 1.0)
            rings = []
            for i, r in enumerate(f.geom):
                rr = [(x * world, y * world) for x, y in r]
                if abs(G.ring_area(rr)) < min_area * (scale if i == 0 else 1.0):
                    if i == 0:
                        break
                    continue
                rr = G.simplify_ring(rr, tol)
                if len(rr) >= 3:
                    rings.append(rr)
                elif i == 0:
                    break
            if not rings or len(rings[0]) < 3:
                continue
            tr = rng(_tile_range(G.bbox(rings[0]), AREA_BUFFER))
            if tr[2] < tr[0] or tr[3] < tr[1]:
                continue
            _distribute(rings, C.AREA, tr[0], tr[1], tr[2], tr[3], AREA_BUFFER,
                        emit_for(f.cls, f.fid))

    if grid is not None:
        # tiles covered only by several (overlapping) rectangular sea pieces
        for (tx, ty), bycls in per_tile.items():
            pieces = bycls.get(C.SEA_ID)
            if pieces and len(pieces) > 1:
                x0 = tx * EXTENT - AREA_BUFFER
                y0 = ty * EXTENT - AREA_BUFFER
                if _rects_cover([g for _f, g in pieces], x0, y0, x0 + EXTENT + 2 * AREA_BUFFER,
                                y0 + EXTENT + 2 * AREA_BUFFER):
                    full(tx, ty, tx, ty)

    lab = L.level_labels(labels, lcfg, lim) if labels else {}
    for t in lab:
        per_tile.setdefault(t, {})
    tiles = {}
    pure = None
    if grid is not None:
        pure = bytearray(grid)                # all sea and nothing else
    for (tx, ty), bycls in per_tile.items():
        ox = tx * EXTENT
        oy = ty * EXTENT
        groups = []
        is_full = False
        if grid is not None:
            gi = (ty - lim[1]) * gw + tx - lim[0]
            is_full = grid[gi] == 1
            if is_full:
                bycls.pop(C.SEA_ID, None)
                if bycls or (tx, ty) in lab:
                    pure[gi] = 0
                    groups.append((0, C.AREA, [[SEA_RECT]]))
                else:
                    continue                  # written below with the other all-sea tiles
        for cls in sorted(bycls):
            kind = C.AREA if cls == C.SEA_ID else C.CLASSES[cls]["kind"]
            items = sorted(bycls[cls], key=lambda it: it[0])
            out = []
            if kind == C.LINE:
                pieces = []
                for _fid, g in items:
                    q = G.quantise(g, ox, oy, False)
                    if len(q) >= 2:
                        pieces.append(q)
                for p in merge_lines(pieces):
                    p = G.drop_collinear(p, False)
                    if len(p) >= 2:
                        out.extend(_split_line(p))
            else:
                for _fid, g in items:
                    rings = []
                    for r in g:
                        q = G.drop_collinear(G.quantise(r, ox, oy, True), True)
                        if len(q) >= 3:
                            rings.append(q)
                        elif not rings:
                            break
                    if rings:
                        out.extend(_split_area(rings, -AREA_BUFFER, -AREA_BUFFER,
                                               EXTENT + AREA_BUFFER, EXTENT + AREA_BUFFER))
            if out:
                groups.append((cls + shift, kind, out))
        if (tx, ty) in lab:
            groups.append((L.LABEL_CLASS, E.KIND_POINT, L.encode_group(lab[(tx, ty)])))
        payload = E.encode_tile(groups)
        if payload:
            tiles[(tx, ty)] = payload
    if grid is not None:
        _sea_tiles(tiles, pure, lim, gw, gh, z, sea)
    return tiles


def _sea_tiles(tiles, pure, lim, gw, gh, z, sea):
    """Add the all-sea tiles a level writes: every one on the first level, on
    the others those whose parent tile is not all sea."""
    st = sea_tile()
    prev = sea.prev
    for j in range(gh):
        o = j * gw
        i = pure.find(1, o, o + gw)
        while i >= 0:
            tx = lim[0] + i - o
            ty = lim[1] + j
            keep = True
            if prev is not None:
                pz, px0, py0, pw, ph, pgrid = prev
                d = z - pz
                ux = (tx >> d) - px0
                uy = (ty >> d) - py0
                if 0 <= ux < pw and 0 <= uy < ph and pgrid[uy * pw + ux] == 1:
                    keep = False
            if keep:
                tiles[(tx, ty)] = st
            i = pure.find(1, i + 1, o + gw)
    sea.prev = (z, lim[0], lim[1], gw, gh, pure)


def build_levels(feats, levels=None, log=None, bbox=None, labels=None, sea=False, part=None):
    """-> [(level cfg, tiles)]. sea: the features include sea areas (class
    SEA_ID): sea is class 0 and all-sea tiles follow the parent rule."""
    levels = levels or C.LEVELS
    res = []
    st = SeaState() if sea else None
    for lcfg in levels:
        t0 = time.time()
        tiles = build_level(feats, lcfg, bbox, labels, st, part)
        if log:
            log("level z%d: %d tiles, %d bytes, %.1f s" % (
                lcfg["zoom"], len(tiles), sum(len(v) for v in tiles.values()), time.time() - t0))
        res.append((lcfg, tiles))
    return res


def feature_bounds(feats):
    xs = []
    ys = []
    for f in feats:
        g = f.geom if f.kind == C.LINE else f.geom[0]
        b = G.bbox(g)
        xs += [b[0], b[2]]
        ys += [b[1], b[3]]
    lon0, lat1 = G.world_to_lonlat(min(xs), min(ys))
    lon1, lat0 = G.world_to_lonlat(max(xs), max(ys))
    return (lon0, lat0, lon1, lat1)


def make_meta(region_id, name, version, source, built, enabled, labels=False, sea=False):
    classes = [[c["name"], c["kind"]] for c in C.CLASSES]
    if sea:
        classes = [[C.SEA["meta_name"], C.SEA["kind"]]] + classes
    m = {
        "id": region_id,
        "name": name,
        "version": version,
        "built": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(built)),
        "source": source,
        "attribution": "\u00a9 OpenStreetMap contributors",
        "licence": "ODbL-1.0",
        "licence_url": "https://www.openstreetmap.org/copyright",
        "tool": "c706-mappack 1",
        "classes": classes,
        "enabled": sorted(set(enabled) | (set(["sea"]) if sea else set())),
    }
    if labels:
        m["labels"] = {"v": L.LVERSION, "classes": list(L.CLASSES)}
    if sea:
        m["sea"] = {"v": 1, "class": 0, "tile": sea_tile().hex()}
    return m


def catalog_entry(region_id, name, version, bounds, stats, path, url, built_iso, labels):
    entry = {
        "id": region_id, "name": name, "version": version,
        "bounds": [round(v, 6) for v in bounds], "size": stats["size"],
        "sha256": W.sha256_file(path), "format": 1, "url": url or os.path.basename(path),
        "built": built_iso,
    }
    if labels:
        entry["labels"] = L.LVERSION
    return entry


def sea_source(path):
    """Short description of the sea polygon input for the metadata."""
    d = os.path.dirname(os.path.abspath(path))
    when = time.strftime("%Y-%m-%d", time.gmtime(os.path.getmtime(path)))
    return "%s/%s (%s)" % (os.path.basename(d), os.path.basename(path), when)


def parse_box(text):
    return tuple(float(v) for v in text.split(",")) if text else None


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("pbf")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--id", required=True)
    ap.add_argument("--name", required=True)
    ap.add_argument("--version", default=time.strftime("%Y-%m-%d", time.gmtime()))
    ap.add_argument("--with", dest="extra", default="",
                    help="optional classes to add, comma separated (building, land_farm)")
    ap.add_argument("--deflate", action="store_true", help="raw-deflate tiles that shrink")
    ap.add_argument("--entry", help="write a catalogue entry (JSON) here")
    ap.add_argument("--url", default="", help="download URL for the catalogue entry")
    ap.add_argument("--bbox", help="min_lon,min_lat,max_lon,max_lat: only tiles touching it")
    ap.add_argument("--built", type=int, help="build time (unix s; default now), for "
                    "reproducible output")
    ap.add_argument("--no-labels", action="store_true",
                    help="leave out place, road, water, peak and POI labels")
    ap.add_argument("--sea", help="water_polygons.shp (osmdata.openstreetmap.de "
                    "water-polygons-split-4326): add sea areas")
    a = ap.parse_args(argv)
    bbox = parse_box(a.bbox)
    extra = [e for e in a.extra.split(",") if e]
    for e in extra:
        if e not in C.CLASS_ID:
            ap.error("unknown class " + e)
    enabled = C.default_enabled(extra)
    t0 = time.time()
    srcs = None if a.no_labels else L.Sources()
    feats, bounds, source = read_osm(a.pbf, enabled, srcs)
    items = srcs.finish() if srcs is not None else None
    print("read %d features%s in %.1f s" % (
        len(feats), (", %d label sources" % len(items)) if items is not None else "",
        time.time() - t0))
    if bbox is not None:
        bounds = bbox
    elif bounds is None:
        bounds = feature_bounds(feats)
    if a.sea:
        import sea as S
        t1 = time.time()
        sf = S.read_shp(a.sea, (bounds[0] - 0.01, bounds[1] - 0.01, bounds[2] + 0.01,
                                bounds[3] + 0.01))
        print("read %d sea polygons in %.1f s" % (len(sf), time.time() - t1))
        feats += sf
        source += "; " + sea_source(a.sea)
        if bbox is None:
            bbox = bounds
    levels = build_levels(feats, log=print, bbox=bbox, labels=items, sea=bool(a.sea))
    built = a.built if a.built is not None else int(time.time())
    meta = make_meta(a.id, a.name, a.version, source, built, enabled, items is not None,
                     bool(a.sea))
    stats = W.write_pack(a.out, levels, meta, bounds, built, deflate=a.deflate,
                         buffer=AREA_BUFFER, labels=items is not None)
    print("wrote %s: %d bytes (tiles raw %d, stored %d, %d deduplicated)" % (
        a.out, stats["size"], stats["raw_bytes"], stats["stored_bytes"], stats["dedup_tiles"]))
    if a.entry:
        entry = catalog_entry(a.id, a.name, a.version, bounds, stats, a.out, a.url,
                              meta["built"], items is not None)
        with open(a.entry, "w") as f:
            json.dump(entry, f, indent=1, sort_keys=True)
            f.write("\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
