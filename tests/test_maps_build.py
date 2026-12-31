# SPDX-License-Identifier: GPL-3.0-or-later
"""Pack builder: clipping edges, simplification, tiling, line merging,
classification, and an end-to-end build of a hand-made .osm file."""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "mappack"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import build as B  # noqa: E402
import classes as C  # noqa: E402
import encode as E  # noqa: E402
import geom as G  # noqa: E402

DATA = os.path.join(ROOT, "tests", "data", "maps")


# --- clipping -------------------------------------------------------------------

def test_clip_line_inside_outside_and_crossing():
    assert G.clip_line([(1, 1), (5, 5)], 0, 0, 10, 10) == [[(1, 1), (5, 5)]]
    assert G.clip_line([(-5, -5), (-1, 20)], 0, 0, 10, 10) == []
    pieces = G.clip_line([(-5, 5), (15, 5)], 0, 0, 10, 10)
    assert pieces == [[(0.0, 5.0), (10.0, 5.0)]]


def test_clip_line_leaves_and_reenters():
    pts = [(2, 2), (20, 2), (20, 8), (2, 8)]
    pieces = G.clip_line(pts, 0, 0, 10, 10)
    assert pieces == [[(2, 2), (10.0, 2.0)], [(10.0, 8.0), (2, 8)]]


def test_clip_line_on_edges_and_corner():
    # along the boundary: kept (both neighbours get it)
    assert G.clip_line([(0, 0), (0, 10)], 0, 0, 10, 10) == [[(0, 0), (0, 10)]]
    # touches only a corner: a degenerate piece is allowed, never more than one point pair
    pieces = G.clip_line([(-5, 5), (5, -5)], 0, 0, 10, 10)
    assert all(len(p) == 2 for p in pieces)
    # a vertex exactly on the edge does not split the line
    assert G.clip_line([(5, 5), (10, 5), (5, 8)], 0, 0, 10, 10) == [[(5, 5), (10, 5), (5, 8)]]


def test_clip_polygon_edges_and_holes():
    sq = [(-5, -5), (15, -5), (15, 15), (-5, 15)]
    hole = [(2, 2), (4, 2), (4, 4), (2, 4)]
    out = G.clip_polygon([sq, hole], 0, 0, 10, 10)
    assert sorted(out[0]) == sorted([(0, 0), (10, 0), (10, 10), (0, 10)])
    assert out[1] == hole
    # a hole outside the rectangle is dropped; a polygon outside gives None
    assert len(G.clip_polygon([sq, [(20, 20), (30, 20), (30, 30)]], 0, 0, 10, 10)) == 1
    assert G.clip_polygon([[(20, 20), (30, 20), (30, 30)]], 0, 0, 10, 10) is None
    # a triangle cut by one edge
    tri = G.clip_ring([(5, 5), (15, 5), (5, 9)], 0, 0, 10, 10)
    assert (10.0, 5.0) in tri and (10.0, 7.0) in tri


def test_simplify_keeps_shape_within_tolerance():
    pts = [(0, 0), (1, 0.1), (2, -0.1), (3, 5), (4, 6), (5, 7.05), (6, 8)]
    s = G.simplify(pts, 0.5)
    assert s[0] == pts[0] and s[-1] == pts[-1]
    assert (3, 5) in s
    for p in pts:
        d = min(G._seg_dist2(p[0], p[1], s[i][0], s[i][1], s[i + 1][0], s[i + 1][1])
                for i in range(len(s) - 1))
        assert d <= 0.25 + 1e-9
    ring = [(0, 0), (5, 0.01), (10, 0), (10, 10), (5, 10.01), (0, 10)]
    assert len(G.simplify_ring(ring, 0.1)) == 4


def test_quantise_and_collinear():
    q = G.quantise([(100.4, 200.6), (100.49, 200.51), (110.5, 200.5)], 100, 200, False)
    assert q == [(0, 1), (11, 1)]
    assert G.drop_collinear([(0, 0), (5, 0), (10, 0), (10, 5)], False) == [(0, 0), (10, 0), (10, 5)]


# --- tiling -----------------------------------------------------------------------

def _collect(geom, kind, buf):
    out = {}
    bb = G.bbox(geom if kind == C.LINE else geom[0])
    tr = B._tile_range(bb, buf)
    B._distribute(geom, kind, tr[0], tr[1], tr[2], tr[3], buf,
                  lambda tx, ty, g: out.setdefault((tx, ty), []).append(g))
    return out


def test_line_split_across_tiles_meets_exactly():
    e = G.EXTENT
    line = [(0.5 * e, 0.3 * e), (3.5 * e, 2.7 * e)]
    out = _collect(line, C.LINE, 0)
    assert len(out) >= 4
    # every piece endpoint on a tile edge is shared by the neighbour's piece
    ends = {}
    for (tx, ty), pieces in out.items():
        for p in pieces:
            for pt in (p[0], p[-1]):
                ends[pt] = ends.get(pt, 0) + 1
    inner = [pt for pt, n in ends.items() if pt not in (line[0], line[-1])]
    assert inner and all(ends[pt] == 2 for pt in inner)


def test_area_split_across_tiles_with_buffer():
    e = G.EXTENT
    sq = [[(0.5 * e, 0.5 * e), (2.5 * e, 0.5 * e), (2.5 * e, 1.5 * e), (0.5 * e, 1.5 * e)]]
    out = _collect(sq, C.AREA, B.AREA_BUFFER)
    assert sorted(out) == [(0, 0), (1, 0), (2, 0), (0, 1), (1, 1), (2, 1)] or \
        set(out) == {(0, 0), (1, 0), (2, 0), (0, 1), (1, 1), (2, 1)}
    ring = out[(1, 0)][0][0]
    xs = [p[0] for p in ring]
    assert min(xs) == e - B.AREA_BUFFER and max(xs) == 2 * e + B.AREA_BUFFER


def test_merge_lines():
    a = [(0, 0), (1, 0)]
    b = [(2, 0), (1, 0)]            # reversed, joins a at (1, 0)
    c = [(2, 0), (3, 0)]
    d = [(1, 0), (1, 5)]            # makes (1, 0) a junction of three: no merge there
    assert B.merge_lines([a, b, c]) == [[(0, 0), (1, 0), (2, 0), (3, 0)]]
    merged = B.merge_lines([a, b, c, d])
    assert len(merged) == 3
    assert sum(len(m) for m in merged) == 7


def test_split_limits():
    long_line = [(i, 0) for i in range(5000)]
    parts = B._split_line(long_line)
    assert all(len(p) <= B.MAX_POINTS for p in parts)
    assert parts[0][-1] == parts[1][0]
    big = [[(int(2048 + 2000 * __import__("math").cos(t / 500.0)),
             int(2048 + 2000 * __import__("math").sin(t / 500.0))) for t in range(3142)]]
    pieces = B._split_area(big, -8, -8, 4104, 4104)
    assert len(pieces) > 1 and all(B._area_points(p) <= B.MAX_POINTS for p in pieces)


# --- classification ------------------------------------------------------------------

def test_classify():
    en = C.default_enabled()
    cid = C.CLASS_ID
    assert C.classify({"highway": "residential"}, C.LINE, en) == cid["minor"]
    assert C.classify({"highway": "motorway_link"}, C.LINE, en) == cid["motorway"]
    assert C.classify({"highway": "footway", "bicycle": "designated"}, C.LINE, en) == cid["cycleway"]
    assert C.classify({"highway": "footway"}, C.LINE, en) == cid["path"]
    assert C.classify({"highway": "proposed"}, C.LINE, en) is None
    assert C.classify({"highway": "pedestrian", "area": "yes"}, C.LINE, en) is None
    assert C.classify({"natural": "water"}, C.AREA, en) == cid["water"]
    assert C.classify({"building": "yes"}, C.AREA, en) is None            # optional class
    assert C.classify({"building": "yes"}, C.AREA, C.default_enabled(["building"])) == cid["building"]
    assert C.classify({"landuse": "forest"}, C.LINE, en) is None


def test_class_order_keeps_casing_run_adjacent():
    names = [c["name"] for c in C.CLASSES]
    run = ["service", "minor", "tertiary", "secondary", "primary", "trunk", "motorway"]
    i = names.index("service")
    assert names[i:i + len(run)] == run


# --- whole pipeline ------------------------------------------------------------------

def _feat(fid, name, geom):
    cls = C.CLASS_ID[name]
    return B.Feature((0, fid), cls, C.CLASSES[cls]["kind"], {}, geom)


def test_build_level_synthetic():
    lon0, lat0 = G.lonlat_to_world(0.0, 52.0)
    lon1, lat1 = G.lonlat_to_world(0.01, 52.0)
    road = _feat(1, "primary", [(lon0, lat0), (lon1, lat1)])
    tiny = _feat(2, "water", [[(lon0, lat0), (lon0 + 1e-9, lat0), (lon0, lat0 + 1e-9)]])
    tiles = B.build_level([road, tiny], C.LEVELS[3])
    assert tiles
    classes = set()
    for data in tiles.values():
        for cls, kind, feats in E.decode_tile(data):
            classes.add(cls)
            for f in feats:
                assert all(-B.AREA_BUFFER <= v <= 4096 + B.AREA_BUFFER for p in f for v in p)
    assert classes == {C.CLASS_ID["primary"]}          # the tiny lake is dropped


def test_build_is_deterministic():
    lon0, lat0 = G.lonlat_to_world(0.0, 52.0)
    feats = [_feat(i, "minor", [(lon0 + i * 1e-6, lat0), (lon0 + i * 1e-6 + 3e-5, lat0 + 2e-5)])
             for i in range(30)]
    a = B.build_level(feats, C.LEVELS[3])
    b = B.build_level(list(reversed(feats)), C.LEVELS[3])
    assert a == b


def test_build_tiny_osm(tmp_path):
    pytest.importorskip("osmium")
    out = str(tmp_path / "tiny.c7m")
    entry = str(tmp_path / "tiny.json")
    rc = B.main([os.path.join(DATA, "tiny.osm"), "-o", out, "--id", "tiny", "--name", "Tiny",
                 "--version", "2026-12-27", "--built", "1798416000", "--entry", entry,
                 "--url", "tiny.c7m"])
    assert rc == 0
    # Conformance vector for other builder implementations (docs/design/maps.md):
    # the same input and arguments give exactly these bytes. After an intended
    # builder change, regenerate tests/data/maps/tiny.c7m with the command in
    # tests/data/maps/README.md.
    assert open(out, "rb").read() == open(os.path.join(DATA, "tiny.c7m"), "rb").read()
    from c706.maps.pack import Pack
    p = Pack(out)
    assert p.bounds == pytest.approx((0.0, 52.0, 0.016, 52.01))
    li = [lev.zoom for lev in p.levels].index(15)
    found = {}
    lev = p.levels[li]
    for y in range(lev.y0, lev.y1 + 1):
        for x in range(lev.x0, lev.x1 + 1):
            t = p.tile(li, x, y)
            if t:
                for cls, kind, feats in E.decode_tile(t):
                    if kind == E.KIND_POINT:
                        for lab in feats:
                            found.setdefault("labels", []).append(lab)
                        continue
                    found.setdefault(p.classes[cls], []).extend(feats)
    assert set(found) == {"primary", "cycleway", "water", "wood", "labels"}
    names = p.meta["labels"]["classes"]
    got = sorted((names[lab[0]], lab[7]) for lab in found["labels"])
    # road names abbreviated, the lake, the peak, the POIs (the drinking
    # water unnamed, the toilets from a building outline)
    assert got == [("peak", "Tiny Hill"), ("place_village", "Tinyton"),
                   ("poi_cafe", "The Cup"), ("poi_toilets", ""), ("poi_water", ""),
                   ("road_major", "Mill Rd"), ("water_area", "Tiny Mere")]
    assert [lab[6] for lab in found["labels"] if names[lab[0]] == "peak"] == [75]
    assert p.flags_labels and p.header.flags & 2
    # the wood keeps its clearing (two rings) somewhere
    assert any(len(f) == 2 for f in found["wood"])
    p.close()
    import json
    e = json.load(open(entry))
    assert e["id"] == "tiny" and e["size"] == os.path.getsize(out) and len(e["sha256"]) == 64
    assert e["labels"] == 1
