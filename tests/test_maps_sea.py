# SPDX-License-Identifier: GPL-3.0-or-later
"""Sea areas (decision 261229-181500-97): the shapefile reader, sea pieces in
the builder (class 0, all-sea tiles, the parent rule, islands), the reader's
is_sea() for tiles left out, MapView drawing them, firmware without sea
support, country builds in parts, and the same reader under MicroPython."""

import json
import os
import struct
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "mappack"))
sys.path.insert(0, os.path.join(ROOT, "sim", "hostmods"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import build as B  # noqa: E402
import classes as C  # noqa: E402
import encode as E  # noqa: E402
import geom as G  # noqa: E402
import packwriter as W  # noqa: E402
import regions as RG  # noqa: E402
import sea as S  # noqa: E402
from c706.maps import style  # noqa: E402
from c706.maps.pack import Pack  # noqa: E402

DATA = os.path.join(ROOT, "tests", "data", "maps")
BRIGHTON = os.path.join(DATA, "brighton.c7m")
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))


# --- shapefile ---------------------------------------------------------------------

def _write_shp(path, records):
    """records: list of rings lists ((lon, lat) without the closing point)."""
    body = bytearray()
    for n, rings in enumerate(records, 1):
        pts = []
        parts = []
        for r in rings:
            parts.append(len(pts))
            pts += list(r) + [r[0]]
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        c = struct.pack("<i4dii", 5, min(xs), min(ys), max(xs), max(ys), len(parts), len(pts))
        c += struct.pack("<%di" % len(parts), *parts)
        c += b"".join(struct.pack("<2d", x, y) for x, y in pts)
        body += struct.pack(">ii", n, len(c) // 2) + c
    head = struct.pack(">i5ii", 9994, 0, 0, 0, 0, 0, (100 + len(body)) // 2)
    head += struct.pack("<ii4d4d", 1000, 5, 0, 0, 0, 0, 0, 0, 0, 0)
    with open(path, "wb") as f:
        f.write(head + body)


# outer rings clockwise (y up), holes counter-clockwise, as in the shapefiles
SEA_BOX = [(-3.0, 53.0), (3.0, 53.0), (3.0, 47.0), (-3.0, 47.0)]
ISLAND = [(-0.03, 49.97), (0.03, 49.97), (0.03, 50.03), (-0.03, 50.03)]
FAR = [(10.0, 11.0), (11.0, 11.0), (11.0, 10.0), (10.0, 10.0)]


def test_shapefile_reader_and_ring_grouping(tmp_path):
    p = str(tmp_path / "w.shp")
    _write_shp(p, [[SEA_BOX, ISLAND], [FAR]])
    recs = list(S.read_records(p))
    assert [r[0] for r in recs] == [1, 2]
    assert recs[0][1][0] == SEA_BOX                    # closing point dropped
    assert [r[0] for r in S.read_records(p, (-4, 46, 4, 54))] == [1]
    polys = S.polygons(recs[0][1])
    assert len(polys) == 1 and polys[0] == [SEA_BOX, ISLAND]
    # two outer rings: the hole goes to the one containing it
    other = [(5.0, 51.0), (6.0, 51.0), (6.0, 50.0), (5.0, 50.0)]
    polys = S.polygons([other, SEA_BOX, ISLAND])
    assert polys == [[other], [SEA_BOX, ISLAND]]
    feats = S.read_shp(p, (-4, 46, 4, 54))
    assert len(feats) == 1 and feats[0].cls == C.SEA_ID and len(feats[0].geom) == 2
    with pytest.raises(ValueError):
        bad = str(tmp_path / "bad.shp")
        with open(bad, "wb") as f:
            f.write(b"\0" * 100)
        list(S.read_records(bad))


def test_rects_cover():
    a = [[(0, 0), (60, 0), (60, 100), (0, 100)]]
    b = [[(50, 0), (100, 0), (100, 100), (50, 100)]]
    assert B._rects_cover([a, b], 0, 0, 100, 100)
    c = [[(70, 0), (100, 0), (100, 100), (70, 100)]]
    assert not B._rects_cover([a, c], 0, 0, 100, 100)      # a gap at 60..70
    tri = [[(0, 0), (100, 0), (0, 100)]]
    assert not B._rects_cover([tri, b], 0, 0, 100, 100)
    holed = [[(0, 0), (100, 0), (100, 100), (0, 100)], [(10, 10), (20, 10), (20, 20)]]
    assert not B._rects_cover([holed, a], 0, 0, 100, 100)


# --- builder ---------------------------------------------------------------------

BBOX = (-0.5, 49.6, 0.5, 50.4)


def _sea_feats(island=True):
    rings = [SEA_BOX] + ([ISLAND] if island else [])
    wr = [[G.lonlat_to_world(lon, lat) for lon, lat in r] for r in rings]
    return [B.Feature((2, 1), C.SEA_ID, C.AREA, {}, wr)]


def _road():
    # a primary road along the island (every level)
    pts = [G.lonlat_to_world(lon, 50.0) for lon in (-0.02, 0.0, 0.02)]
    return B.Feature((0, 7), C.CLASS_ID["primary"], C.LINE, {"highway": "primary"}, pts)


def _sea_pack(path, island=True):
    feats = _sea_feats(island) + [_road()]
    levels = B.build_levels(feats, bbox=BBOX, sea=True)
    meta = B.make_meta("t-sea", "Sea", "2026-12-29", "test", 1798416000,
                       C.default_enabled(), False, True)
    W.write_pack(path, levels, meta, BBOX, 1798416000, buffer=B.AREA_BUFFER)
    return levels


def test_sea_is_class_zero_and_ids_shift(tmp_path):
    levels = _sea_pack(str(tmp_path / "s.c7m"))
    z15 = levels[3][1]
    x, y = G.lonlat_to_world(0.0, 50.0)
    t = (int(x * (1 << 15)), int(y * (1 << 15)))
    groups = E.decode_tile(z15[t])
    assert [g[0] for g in groups] == [0, C.CLASS_ID["primary"] + 1]
    sea = groups[0][2]
    # the island is a hole in the sea polygon of its tile
    assert any(len(f) == 2 for f in sea)


def test_all_sea_tiles_and_parent_rule(tmp_path):
    levels = _sea_pack(str(tmp_path / "s.c7m"))
    st = B.sea_tile()
    assert E.decode_tile(st) == [(0, C.AREA, [[B.SEA_RECT]])]
    prev = None
    for lc, tiles in levels:
        z = lc["zoom"]
        lim = B.level_lim(z, BBOX)
        n = (lim[2] - lim[0] + 1) * (lim[3] - lim[1] + 1)
        pure = set(k for k, v in tiles.items() if v == st)
        if prev is None:
            # the first level stores every tile of the box
            assert len(tiles) == n
        else:
            pz, ptiles = prev
            d = z - pz
            for k in pure:
                assert ptiles.get((k[0] >> d, k[1] >> d)) != st
            if z >= 13:
                assert len(tiles) < n / 4                # most sea tiles left out
        prev = (z, tiles)


def test_old_firmware_styles_sea_as_water(tmp_path):
    p = str(tmp_path / "s.c7m")
    _sea_pack(p)
    pk = Pack(p)
    assert pk.classes[0] == "water" and pk.classes[1] == "land_residential"
    assert pk.meta["sea"]["class"] == 0 and pk.sea == B.sea_tile()
    assert "sea" in pk.meta["enabled"]
    tab = style.table(pk.classes, 15)
    water = pk.classes.index("water", 1)
    assert tab[0:8] == tab[8 * water:8 * water + 8]
    pk.close()


def test_pack_is_sea_and_tile_range(tmp_path):
    p = str(tmp_path / "s.c7m")
    levels = _sea_pack(p)
    pk = Pack(p)
    li = 3
    lim = B.level_lim(15, BBOX)
    stored = levels[li][1]
    x0, y0, x1, y1 = pk.tile_range(li)
    assert x0 <= lim[0] and y0 <= lim[1] and x1 >= lim[2] and y1 >= lim[3]
    reads = pk.reads
    nsea = 0
    for ty in range(lim[1], lim[3] + 1, 7):
        for tx in range(lim[0], lim[2] + 1, 7):
            if (tx, ty) in stored:
                continue
            assert pk.tile(li, tx, ty) is None
            assert pk.is_sea(li, tx, ty)
            nsea += 1
    assert nsea > 100
    # the all-sea payload is read once, then recognised by its offset
    assert pk.reads - reads <= 2
    # tiles beyond the box are not sea
    assert not pk.is_sea(li, lim[0] - 200, lim[1])
    pk.close()
    # a pack without sea metadata never answers sea
    q = Pack(os.path.join(DATA, "oakham.c7m"))
    assert q.sea is None and not q.is_sea(3, 0, 0)
    q.close()


def _render(path, lat, lon, zoom, sea=True, **kw):
    import c7map
    import gfx
    from c706.maps.view import MapView
    pk = Pack(path)
    if not sea:
        pk.sea = None              # firmware from before sea areas
    surf = gfx.Surface(320, 452)
    mv = MapView([pk], gfx, c7map)
    mv.render(surf, 0, 0, 320, 452, lat, lon, zoom, **kw)
    pk.close()
    return surf


def _px(surf, x, y):
    from PIL import Image
    import io
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, "a.png")
        surf.to_png(f)
        with open(f, "rb") as fh:
            im = Image.open(io.BytesIO(fh.read())).convert("RGB")
    return im.getpixel((x, y))


def _rgb(h):
    c = style._hex(h)
    return ((c >> 11) << 3, ((c >> 5) & 0x3F) << 2, (c & 0x1F) << 3)


def test_render_open_sea_island_and_old_firmware(tmp_path):
    p = str(tmp_path / "s.c7m")
    _sea_pack(p)
    water = _rgb(style.DAY["water"][0])
    bg = _rgb(style.DAY["background"])

    def near(a, b):
        return all(abs(a[i] - b[i]) <= 8 for i in range(3))

    # open sea at z15, far from the island: left-out tiles drawn as sea,
    # north up and heading up
    s = _render(p, 49.8, -0.3, 15)
    assert near(_px(s, 160, 100), water) and near(_px(s, 5, 5), water)
    s = _render(p, 49.8, -0.3, 15, heading=30.0)
    assert near(_px(s, 160, 100), water) and near(_px(s, 315, 447), water)
    # firmware without sea support: background there
    s = _render(p, 49.8, -0.3, 15, sea=False)
    assert near(_px(s, 160, 100), bg)
    # the island is land (background) inside the sea
    s = _render(p, 50.0, 0.0, 12)
    assert near(_px(s, 160, 100), bg)
    assert near(_px(s, 5, 5), water)
    s = _render(p, 50.0, -0.3, 9)
    assert near(_px(s, 120, 180), water)


def test_brighton_fixture():
    pk = Pack(BRIGHTON)
    assert pk.sea is not None and pk.flags_labels
    # offshore z15 tiles are left out and drawn from their all-sea parent
    assert pk.tile(3, 16371, 11005) is None and pk.is_sea(3, 16371, 11005)
    # a stored coastal tile is not "sea"
    assert pk.tile(3, 16371, 10997) is not None
    pk.close()
    water = _rgb(style.DAY["water"][0])
    s = _render(BRIGHTON, 50.775, -0.137, 15)
    px = _px(s, 160, 100)
    assert all(abs(px[i] - water[i]) <= 8 for i in range(3))


# --- country builds in parts -------------------------------------------------------

def test_parts_cover_each_tile_once_and_match_a_whole_build():
    feats = _sea_feats() + [_road()]
    bbox = (-1.3, 49.6, 1.3, 50.4)
    whole = B.build_levels(feats, bbox=bbox, sea=True)
    parts = RG.parts_for(bbox)
    assert len(parts) >= 2
    merged = [dict() for _ in whole]
    for x, y in parts:
        res = B.build_levels(feats, bbox=bbox, sea=True, part=(x, y, x, y))
        for i, (_lc, tiles) in enumerate(res):
            for k, v in tiles.items():
                assert k not in merged[i]
                merged[i][k] = v
    for i, (_lc, tiles) in enumerate(whole):
        assert set(merged[i]) == set(tiles)
        for k in tiles:
            # the same geometry; rings may start at another vertex
            assert _norm(merged[i][k]) == _norm(tiles[k]), k


def _norm(payload):
    out = []
    for cls, kind, feats in E.decode_tile(payload):
        if kind == C.AREA:
            feats = [[r[r.index(min(r)):] + r[:r.index(min(r))] for r in f] for f in feats]
        out.append((cls, kind, feats))
    return out


def test_region_plan(tmp_path):
    bbox = (-8.7, 49.8, 1.8, 60.9)
    parts, configs = RG.plan(bbox, str(tmp_path), "uk.osm.pbf")
    assert len(parts) == 135 and parts[0] == (121, 73) and parts[-1] == (129, 87)
    lon0, lat1 = RG.tile_lonlat(121, 73, 8)
    b = RG.part_bbox(121, 73)
    assert b[0] < lon0 and b[3] > lat1
    n = 0
    for c in configs:
        with open(c) as f:
            ex = json.load(f)["extracts"]
        assert 0 < len(ex) <= RG.BATCH
        n += len(ex)
    assert n == 135
    with open(os.path.join(str(tmp_path), "plan.json")) as f:
        assert json.load(f)["parts"][0] == [121, 73]


# --- MicroPython -------------------------------------------------------------------

MPY_SCRIPT = r'''
import sys
sys.path.insert(0, sys.argv[1])
from c706.maps.pack import Pack
p = Pack(sys.argv[2])
r = p.tile_range(3)
print(p.sea is not None, p.is_sea(3, 16371, 11005), p.is_sea(3, 16371, 10997),
      p.tile(3, 16371, 11005) is None, r[0] <= 16370 and r[3] >= 11005)
'''


@pytest.mark.skipif(not os.path.exists(MPY), reason="no MicroPython unix binary")
def test_is_sea_under_micropython(tmp_path):
    sp = str(tmp_path / "s.py")
    with open(sp, "w") as f:
        f.write(MPY_SCRIPT)
    out = subprocess.run([MPY, sp, os.path.join(ROOT, "src"), BRIGHTON], capture_output=True,
                         text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert out.stdout.split() == ["True", "True", "False", "True", "True"]
