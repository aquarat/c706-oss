# SPDX-License-Identifier: GPL-3.0-or-later
"""Map labels (docs/design/map-labels.md): the builder's label sources,
abbreviations, anchors and the kind-2 group encoding; the C collector
c7map.labels (host build of core/c7map.c); the renderer ignoring label
groups; placement (cap, priority, hysteresis, keys, reserved boxes, the
route); and MapView with the test pack (stability while panning, canvas
reuse, packs without labels)."""

import os
import sys
from array import array

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "mappack"))
sys.path.insert(0, os.path.join(ROOT, "sim", "hostmods"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import c7map  # noqa: E402
import encode as E  # noqa: E402
import gfx  # noqa: E402
import labels as BL  # noqa: E402  (builder)
from c706.maps import labels as DL  # noqa: E402  (device)
from c706.maps.marks import Marks  # noqa: E402
from c706.maps.overlay import Path  # noqa: E402
from c706.maps.pack import Pack  # noqa: E402
from c706.maps.view import MapView  # noqa: E402

DATA = os.path.join(ROOT, "tests", "data", "maps")
PACK = os.path.join(DATA, "oakham.c7m")
OAKHAM = (52.6705, -0.7270)


# ---- builder ----------------------------------------------------------------------

@pytest.mark.parametrize("name,short", [
    ("High Street", "High St"), ("Park Road", "Park Rd"), ("Mill Lane", "Mill Ln"),
    ("Station Avenue", "Station Ave"), ("London Road North", "London Rd N"),
    ("Lane End", "Lane End"), ("Road", "Road"), ("The Crescent", "The Cres"),
    ("Hauptstraße", "Hauptstr."), ("Lange Straße", "Lange Str."), ("Broadway", "Broadway"),
    ("Street Lane", "Street Ln"),
])
def test_abbreviate(name, short):
    assert BL.abbreviate(name) == short


def test_clip_text_cuts_at_characters():
    s = "\u00e9" * 40               # 80 bytes of UTF-8
    t = BL.clip_text(s)
    assert len(t.encode()) <= BL.MAX_TEXT and t == "\u00e9" * (BL.MAX_TEXT // 2)
    assert BL.clip_text("  a   b ") == "a b"


def test_label_point_inside_a_concave_area():
    # a U shape: the centroid falls in the notch, the label point does not
    u = [(0, 0), (10, 0), (10, 10), (7, 10), (7, 3), (3, 3), (3, 10), (0, 10)]
    x, y = BL.label_point([u])
    assert BL._inside([u], x, y)
    sq = [(0, 0), (4, 0), (4, 4), (0, 4)]
    assert BL.label_point([sq]) == pytest.approx((2, 2))


def test_text_width_uses_the_device_font():
    from c706 import fonts
    f = fonts.get("ui14")
    for s in ("High St", "Oakham", "Caf\u00e9 \u25b2"):
        assert BL.text_width(s) == f.measure(s)


def test_anchors_middle_first_then_denser_with_zoom():
    # a straight road 0.0001 world units long: 25.6 px at z10, 3277 px at z17
    pts = [(0.5, 0.5), (0.5001, 0.5)]
    a = BL._anchors(pts, 10, 17, 60)
    assert a[0][2] == 12                          # 102 px >= 60 + 12 first at z12
    assert a[0][0] == pytest.approx(0.50005)      # the middle
    zs = [z for _x, _y, z in a]
    assert zs == sorted(zs)
    # neighbours at a zoom are at least SPACING_PX apart on the screen
    for z in range(12, 18):
        xs = sorted(x for x, _y, zz in a if zz <= z)
        for i in range(1, len(xs)):
            assert (xs[i] - xs[i - 1]) * 256 * (1 << z) >= BL.SPACING_PX - 1e-6
    assert BL._anchors(pts, 10, 11, 60) == []     # never long enough


def test_chains_join_ways_of_one_name():
    s = BL.Sources()
    s.way(1, {"highway": "residential", "name": "Mill Road"}, [(0.1, 0.1), (0.2, 0.1)])
    s.way(2, {"highway": "residential", "name": "Mill Road"}, [(0.2, 0.1), (0.3, 0.1)])
    s.way(3, {"highway": "residential", "name": "Mill Road"}, [(0.6, 0.1), (0.7, 0.1)])
    s.way(4, {"highway": "primary", "name": "Mill Road", "ref": "A1"}, [(0.3, 0.1), (0.4, 0.1)])
    s.way(5, {"highway": "service", "name": "Back Lane"}, [(0.0, 0.0), (0.1, 0.0)])
    s.way(6, {"waterway": "river", "name": "Gwash"}, [(0.0, 0.2), (0.1, 0.2)])
    items = s.finish()
    roads = [it for it in items if it.text == "Mill Rd"]
    assert len(roads) == 2                         # joined 1-2-4, and 3 apart
    joined = [it for it in roads if len(it.pts) == 4][0]
    assert joined.cls == "road_major" and joined.ref_text == "A1"
    assert [it.key for it in roads][0] == roads[1].key     # one key per name
    assert not [it for it in items if it.text == "Back Ln"]   # service roads: no label
    assert [it.cls for it in items if it.text == "Gwash"] == ["water_line"]


def test_pois_places_peaks():
    s = BL.Sources()
    s.node(1, {"amenity": "cafe", "name": "The Cup"}, 0.5, 0.5)
    s.node(2, {"amenity": "toilets", "access": "private"}, 0.5, 0.5)
    s.node(3, {"amenity": "drinking_water"}, 0.5, 0.5)
    s.node(4, {"amenity": "drinking_water", "drinking_water": "no"}, 0.5, 0.5)
    s.node(5, {"shop": "bicycle", "name": "Spokes"}, 0.5, 0.5)
    s.node(6, {"amenity": "pub", "name": "The Swan"}, 0.5, 0.5)
    s.node(7, {"place": "town", "name": "Oakham", "population": "11,000"}, 0.5, 0.5)
    s.node(8, {"place": "village", "name": "Egleton"}, 0.5, 0.5)
    s.node(9, {"natural": "peak", "name": "Hill", "ele": "294 m"}, 0.5, 0.5)
    s.node(10, {"natural": "peak", "ele": "100"}, 0.5, 0.5)           # unnamed: none
    s.node(12, {"natural": "volcano", "name": "Teide", "ele": "3715"}, 0.5, 0.5)
    s.area(11, {"amenity": "toilets", "building": "yes"},
           [[(0.1, 0.1), (0.2, 0.1), (0.2, 0.2), (0.1, 0.2)]])
    got = sorted((it.cls, it.text, it.value) for it in s.finish())
    assert got == [("peak", "Hill", 294), ("peak", "Teide", 3715),
                   ("place_town", "Oakham", None), ("place_village", "Egleton", None),
                   ("poi_bike_shop", "Spokes", None),
                   ("poi_cafe", "The Cup", None), ("poi_pub", "The Swan", None),
                   ("poi_toilets", "", None), ("poi_water", "", None)]


def test_group_round_trip_and_level_bands():
    s = BL.Sources()
    s.node(1, {"place": "village", "name": "Caf\u00e9ville"}, 0.50001, 0.50001)
    s.node(2, {"natural": "peak", "name": "Low", "ele": "-12"}, 0.50002, 0.50003)
    items = s.finish()
    z15 = {"zoom": 15, "zmin": 15, "zmax": 18}
    z8 = {"zoom": 8, "zmin": 0, "zmax": 10}
    per = BL.level_labels(items, z15)
    assert len(per) == 1
    tile, labs = list(per.items())[0]
    assert sorted(r[7] for r in labs) == ["Caf\u00e9ville", "Low"]
    g = BL.encode_group(labs)
    payload = E.encode_tile([(3, E.KIND_LINE, [[(0, 0), (10, 0)]]),
                             (BL.LABEL_CLASS, E.KIND_POINT, g)])
    groups = E.decode_tile(payload)
    assert groups[-1][0] == 255 and groups[-1][1] == E.KIND_POINT
    assert groups[-1][2] == labs                    # decoded = encoded
    assert BL.level_labels(items, z8) == {}         # villages from z12, peaks from 13


def test_tile_cap_keeps_low_zoom_labels():
    s = BL.Sources()
    for i in range(BL.TILE_CAP + 20):
        s.node(i, {"amenity": "pub", "name": "P%d" % i}, 0.5 + i * 1e-8, 0.5)
    s.node(9999, {"place": "village", "name": "V"}, 0.5, 0.5)
    per = BL.level_labels(s.finish(), {"zoom": 15, "zmin": 15, "zmax": 18})
    labs = list(per.values())[0]
    assert len(labs) == BL.TILE_CAP
    assert "V" in [r[7] for r in labs]              # zmin 15 kept, pubs (16) dropped


# ---- C collector and the renderer ------------------------------------------------------

def _labelled_tile(labs):
    return E.encode_tile([(15, E.KIND_LINE, [[(0, 2048), (4096, 2048)]]),
                          (BL.LABEL_CLASS, E.KIND_POINT, BL.encode_group(labs))])


LABS = [(BL.CLASS_ID["place_town"], 10, 5, 7, 1024, 1024, None, "Town"),
        (BL.CLASS_ID["peak"], 13, 50, 8, 3000, 500, -12, "Hill"),
        (BL.CLASS_ID["road_minor"], 15, 100, 9, 2048, 3000, None, "Mill Rd"),
        (BL.CLASS_ID["poi_pub"], 16, 60, 10, 4095, 4095, None, "Caf\u00e9")]


def _collect(tile, zoom, rect=(0, 0, 1 << 20, 1 << 20), scale=65536, c=16384, s=0,
             org=(0, 0)):
    out = array("i", [0] * (c7map.LREC * 16))
    n = c7map.labels([tile], array("i", org), scale, c, s, zoom, rect[0], rect[1], rect[2],
                     rect[3], out, 0)
    recs = []
    for i in range(n):
        r = out[c7map.LREC * i:c7map.LREC * (i + 1)]
        recs.append((r[0], r[1], r[2], r[3], r[4], None if r[5] == c7map.NO_VALUE else r[5],
                     r[6], bytes(tile[r[7]:r[7] + r[8]]).decode("utf-8", "replace")))
    return recs


def test_collector_reads_what_the_builder_wrote():
    tile = _labelled_tile(LABS)
    got = _collect(tile, 18)
    assert [(g[0], g[1], g[2], g[3], g[4], g[5], g[7]) for g in got] == \
        [(r[4], r[5], r[0], r[2], r[3], r[6], r[7]) for r in LABS]
    assert [g[7] for g in _collect(tile, 13)] == ["Town", "Hill"]      # zoom gate
    assert [g[7] for g in _collect(tile, 15, (0, 0, 2049, 2049))] == ["Town"]   # culled
    # 256 px tile at origin (100, 50), turned 90 degrees clockwise: (u, v) ->
    # (100 - v / 16, 50 + u / 16)
    got = _collect(tile, 10, scale=4096, c=0, s=16384, org=(100 * 256, 50 * 256))
    assert (got[0][0], got[0][1]) == (100 - 64, 50 + 64)


def test_collector_capacity_and_append():
    tile = _labelled_tile(LABS)
    out = array("i", [0] * (c7map.LREC * 3))
    n = c7map.labels([tile, None, tile], array("i", [0] * 6), 65536, 16384, 0, 18, 0, 0,
                     1 << 20, 1 << 20, out, 0)
    assert n == 3                                  # full: stops
    assert out[c7map.LREC * 2 + 6] == 0
    out = array("i", [0] * (c7map.LREC * 16))
    n = c7map.labels([tile], array("i", [0, 0]), 65536, 16384, 0, 18, 0, 0, 1 << 20, 1 << 20,
                     out, 2)
    assert n == 6
    with pytest.raises(ValueError):
        c7map.labels([tile], array("i", [0, 0]), 65536, 16384, 0, 18, 0, 0, 1, 1, out, 99)


def test_collector_survives_bad_payloads():
    import random
    tile = _labelled_tile(LABS)
    assert _collect(tile[:-3], 18) == []             # truncated: nothing
    assert _collect(b"", 18) == [] and _collect(b"\x02\x00", 18) == []
    # an unknown label group version adds nothing
    g = bytearray(BL.encode_group(LABS))
    i = g.index(BL.LVERSION, 4)                      # body's first byte after the header
    g[i] = 2
    t2 = E.encode_tile([(BL.LABEL_CLASS, E.KIND_POINT, bytes(g))])
    assert _collect(t2, 18) == []
    # reserved flags stop the walk (a newer layout)
    labs = list(LABS)
    labs[1] = labs[1][:1] + (13 | 0,) + labs[1][2:]
    g = bytearray(BL.encode_group(labs))
    body = g[g.index(BL.LVERSION, 4):]
    off = len(g) - len(body) + 1
    # second record's zflags: skip the first record
    first = BL.encode_group(LABS[:1])
    rec1 = len(first) - (first.index(BL.LVERSION, 4) + 1)
    g[off + rec1 + 1] |= 0x20
    t3 = E.encode_tile([(BL.LABEL_CLASS, E.KIND_POINT, bytes(g))])
    assert [r[7] for r in _collect(t3, 18)] == ["Town"]
    rnd = random.Random(7)
    for _ in range(300):
        b = bytearray(tile)
        for _k in range(rnd.randint(1, 6)):
            b[rnd.randrange(len(b))] = rnd.randrange(256)
        _collect(bytes(b), 18)                        # never crashes, never overreads


def test_renderer_ignores_label_groups():
    plain = E.encode_tile([(15, E.KIND_LINE, [[(0, 2048), (4096, 2048)]])])
    st = bytearray()
    for _ in range(21):
        st += bytes([0xFF, 0xFF, 0, 0, 16, 0, 0, 0])
    a = gfx.Surface(64, 64)
    b = gfx.Surface(64, 64)
    ra = c7map.render(a, plain, bytes(st), 0, 0, 1024)
    rb = c7map.render(b, _labelled_tile(LABS), bytes(st), 0, 0, 1024)
    assert ra == rb == 1 and c7map.stats()[6] == 0
    assert bytes(a.buffer()) == bytes(b.buffer())


# ---- placement -------------------------------------------------------------------------

class _Font:
    height = 20

    def measure(self, s):
        return 8 * len(s)


def _lab():
    lb = DL.Labeller(c7map, lambda name: _Font())
    return lb


def _item(tier, prio, key, x, y, cls="road_minor", text=None):
    if text is None:
        text = "Name %d" % key           # one text per key (texts are deduplicated)
    return (tier, prio, key, x, y, DL.CLASS_STYLE[cls], None, text)


def test_place_cap_priority_and_keys():
    lb = _lab()
    lb.begin()
    for i in range(20):
        lb.items.append(_item(5, i, i, 20 + 60 * (i % 5), 20 + 40 * (i // 5)))
    lb.items.append(_item(1, 0, 100, 150, 200, "place_town", "Town"))
    lb.items.append(_item(5, 0, 3, 150, 300))       # key 3 again: one per view
    lb.items.append(_item(5, 0, 200, 150, 400, text="Name 4"))   # text again: one
    placed = lb.place((0, 0, 320, 452), [], 8)
    assert len(placed) == 8
    keys = [p[1] for p in placed]
    assert keys[0] == 100                            # the town first
    assert len(set(keys)) == 8
    texts = [o[3] for _b, _k, ops in placed for o in ops if o[0] == 1]
    assert len(set(texts)) == 8 and 200 in keys and 4 not in keys   # the better "Name 4"
    assert lb.place((0, 0, 320, 452), [], 0) == []
    lb.kept = {}
    assert len(lb.place((0, 0, 320, 452), [], 4)) == 4


def test_place_keeps_last_labels_first():
    lb = _lab()
    lb.begin()
    for i in range(12):
        lb.items.append(_item(5, 10 + i, i, 40 + 70 * (i % 4), 40 + 60 * (i // 4)))
    first = [p[1] for p in lb.place((0, 0, 320, 452), [], 4)]
    assert first == [0, 1, 2, 3]
    # a new, slightly more important label of the same tier appears: the
    # placed ones stay (no flicker); a higher tier still wins
    lb.items.append(_item(5, 0, 50, 160, 400))
    again = [p[1] for p in lb.place((0, 0, 320, 452), [], 4)]
    assert sorted(again) == first
    lb.items.append(_item(1, 0, 60, 160, 300, "place_town", "Town"))
    third = [p[1] for p in lb.place((0, 0, 320, 452), [], 4)]
    assert third[0] == 60 and len(third) == 4


def test_place_respects_view_reserved_and_overlaps():
    lb = _lab()
    lb.begin()
    lb.items.append(_item(1, 0, 1, 2, 100, "place_town", "Town"))   # off the left edge
    lb.items.append(_item(5, 1, 2, 100, 100))                # under a button
    lb.items.append(_item(5, 2, 3, 200, 100))
    lb.items.append(_item(5, 3, 4, 205, 104))                # overlaps key 3
    placed = lb.place((0, 0, 320, 452), [(80, 80, 140, 120)], 8)
    boxes = dict((p[1], p[0]) for p in placed)
    assert 1 not in boxes and 3 in boxes
    # 2 and 4 find room above or below (road labels may sit beside the road)
    for k in (2, 4):
        if k in boxes:
            b = boxes[k]
            assert not (b[0] < 140 and 80 < b[2] and b[1] < 120 and 80 < b[3])
    bs = [p[0] for p in placed]
    for i in range(len(bs)):
        for j in range(i + 1, len(bs)):
            assert not DL._hit(bs[i], bs[j])


def test_route_mask_moves_road_labels_off_the_route():
    lb = _lab()
    lb.mask = DL.RouteMask(320, 452)
    lb.mask.segment(0, 200, 320, 200, 5)             # the route along y = 200
    lb.begin()
    lb.items.append(_item(5, 0, 1, 160, 200))        # a road under the route
    lb.items.append(_item(1, 0, 2, 60, 200, "place_village", "Village"))
    placed = lb.place((0, 0, 320, 452), [], 8)
    boxes = dict((p[1], p[0]) for p in placed)
    b = boxes[1]
    assert b[3] <= 195 or b[1] >= 205                # beside the line
    assert not lb.mask.hits(b)
    assert 2 in boxes and not lb.mask.hits(boxes[2])


def test_poi_layouts():
    lb = _lab()
    lb.begin()
    lb.items.append((2, 0, 1, 300, 100, DL.CLASS_STYLE["poi_water"], None, ""))
    lb.items.append((4, 0, 2, 300, 200, DL.CLASS_STYLE["poi_cafe"], None, "Cup"))
    lb.items.append((3, 0, 3, 50, 300, DL.CLASS_STYLE["peak"], 294, "Hill"))
    placed = dict((p[1], p) for p in lb.place((0, 0, 320, 452), [], 8))
    assert placed[1][0] == (290, 90, 311, 111)       # disc only
    assert placed[2][0][2] <= 311                    # name to the left at the edge
    ops = [o for o in placed[3][2] if o[0] == 1]
    assert ops[0][3] == "Hill 294 m"
    lb.imperial = True
    lb.kept = {}
    placed = dict((p[1], p) for p in lb.place((0, 0, 320, 452), [], 8))
    assert [o for o in placed[3][2] if o[0] == 1][0][3] == "Hill 965 ft"


# ---- MapView -----------------------------------------------------------------------------

need_pack = pytest.mark.skipif(not os.path.exists(PACK), reason="test pack missing")


def _mv(**kw):
    p = Pack(PACK)
    return p, MapView([p], gfx, c7map, canvas_margin=48, **kw)


@need_pack
def test_view_places_at_most_the_cap():
    p, mv = _mv()
    s = gfx.Surface(320, 452)
    for z in (13, 15, 16, 17):
        for cap in (8, 4):
            mv.render(s, 0, 0, 320, 452, OAKHAM[0], OAKHAM[1], z, heading=30.0, labels=cap)
            assert 0 < mv.labels_placed <= cap
            for box, _k, _ops in mv._lab.placed:
                # inside the view (canvas coordinates: margin 48)
                assert 48 <= box[0] and box[2] <= 48 + 320 and 48 <= box[1] and \
                    box[3] <= 48 + 452
    mv.render(s, 0, 0, 320, 452, OAKHAM[0], OAKHAM[1], 15, labels=0)
    assert mv.labels_placed == 0
    p.close()


@need_pack
def test_labels_off_draws_exactly_as_before():
    p, mv = _mv()
    a = gfx.Surface(320, 452)
    mv.render(a, 0, 0, 320, 452, OAKHAM[0], OAKHAM[1], 15, heading=30.0)
    p2 = Pack(PACK)
    mv2 = MapView([p2], gfx, c7map, canvas_margin=48)
    b = gfx.Surface(320, 452)
    mv2.render(b, 0, 0, 320, 452, OAKHAM[0], OAKHAM[1], 15, heading=30.0, labels=8)
    c = gfx.Surface(320, 452)
    mv2.render(c, 0, 0, 320, 452, OAKHAM[0], OAKHAM[1], 15, heading=30.0, labels=0)
    assert bytes(a.buffer()) == bytes(c.buffer())
    assert bytes(a.buffer()) != bytes(b.buffer())
    p.close()
    p2.close()


@need_pack
def test_labels_ride_with_the_canvas_and_stay_while_panning():
    p, mv = _mv()
    s = gfx.Surface(320, 452)
    lat, lon = OAKHAM
    mv.render(s, 0, 0, 320, 452, lat, lon, 16, heading=30.0, labels=8)
    first = set(k for _b, k, _o in mv._lab.placed)
    t = mv.label_us
    # a small move: the canvas is reused, no label pass
    mv.render(s, 0, 0, 320, 452, lat + 0.00005, lon, 16, heading=30.0, labels=8)
    assert mv.reused and mv.label_us == t
    # moved past the margin: a new pass, most labels the same
    mv.render(s, 0, 0, 320, 452, lat + 0.0012, lon + 0.0008, 16, heading=30.0, labels=8)
    assert not mv.reused
    second = set(k for _b, k, _o in mv._lab.placed)
    assert len(first & second) >= len(first) - 3
    # the same view twice: the same labels in the same places
    mv.invalidate()
    a = [(b, k) for b, k, _o in mv._lab.placed]
    mv.render(s, 0, 0, 320, 452, lat + 0.0012, lon + 0.0008, 16, heading=30.0, labels=8)
    assert [(b, k) for b, k, _o in mv._lab.placed] == a
    # a pan frame copies the snapshot (labels included) and allocates no labels
    assert mv.begin_pan()
    mv.pan_frame(s, 10, 5)
    p.close()


@need_pack
def test_labels_keep_clear_of_reserved_rects_and_the_route():
    p, mv = _mv()
    s = gfx.Surface(320, 452)
    mv.reserve = ((0, 0, 320, 120),)
    route = Path([(52.6620, -0.7450), (52.6705, -0.7270), (52.6830, -0.7010)])
    mv.render(s, 0, 0, 320, 452, OAKHAM[0], OAKHAM[1], 15, route=route, labels=8)
    assert mv.labels_placed > 0
    for box, _k, _o in mv._lab.placed:
        assert box[1] >= 48 + 120                    # below the reserved band
        assert not mv._lab.mask.hits(box)
    assert mv._lab.mask.any
    p.close()


@need_pack
def test_route_marks_are_drawn_over_the_route_with_names():
    p, mv = _mv()
    s = gfx.Surface(320, 452)
    m = Marks()
    m.add(526707000, -7270000 + 25000, 4, "Cafe stop")
    m.add(526710000, -7300000, 3, "")
    route = Path([(52.6700, -0.7400), (52.6705, -0.7262), (52.6710, -0.7150)])
    mv.render(s, 0, 0, 320, 452, OAKHAM[0], OAKHAM[1], 16, route=route, marks=m, labels=8)
    names = [o[3] for _b, _k, ops in mv._lab.placed for o in ops if o[0] == 1]
    assert "Cafe stop" in names
    assert mv._lab.placed[0][1] < 0                  # waypoint names come first
    # the marker sits over the route: the route colour is under its edge
    x, y = mv._mark_points(m, mv._world_box(0, 0, 320, 452, 160, 226,
                                            *_centre(), mv._last[9], 16384, 0, 8),
                           160, 226, _centre()[0], _centre()[1], mv._last[9], 16384, 0)[0][1:]
    assert s.pixel(x, y - 11) != s.pixel(x, y)      # edge ring vs disc
    p.close()


def _centre():
    from c706.maps import proj
    return proj.world(OAKHAM[0], OAKHAM[1])


@need_pack
def test_pack_without_labels_draws_as_before(tmp_path):
    pytest.importorskip("osmium")
    import build as B
    out = str(tmp_path / "t.c7m")
    B.main([os.path.join(DATA, "tiny.osm"), "-o", out, "--id", "t", "--name", "T",
            "--built", "1798416000", "--no-labels"])
    p = Pack(out)
    assert not p.flags_labels and "labels" not in p.meta
    mv = MapView([p], gfx, c7map, canvas_margin=48)
    a = gfx.Surface(320, 452)
    mv.render(a, 0, 0, 320, 452, 52.005, 0.008, 16, labels=8)
    assert mv.labels_placed == 0 and mv._lab.collected == 0
    mv2 = MapView([p], gfx, c7map, canvas_margin=48)
    b = gfx.Surface(320, 452)
    mv2.render(b, 0, 0, 320, 452, 52.005, 0.008, 16, labels=0)
    assert bytes(a.buffer()) == bytes(b.buffer())
    p.close()


# ---- user POIs ---------------------------------------------------------------------------


def test_userpois_file(tmp_path):
    from c706.maps import userpois as U
    root = str(tmp_path)
    assert U.load(root) == [] and U.load(None) == []
    pois = U.validate({"version": 1, "pois": [
        {"lat": 526700000, "lon": -7300000, "name": "x" * 60, "kind": 300},
        {"lat": True, "lon": 0}, "junk",
        {"lat": 1, "lon": 2, "id": "y" * 100}]})
    assert pois == [{"lat": 526700000, "lon": -7300000, "name": "x" * U.NAME_MAX, "kind": 0},
                    {"lat": 1, "lon": 2, "name": "", "kind": 0}]
    U.save(root, pois)
    assert U.load(root) == pois
    with pytest.raises(ValueError):
        U.validate({"version": 1})
    big = {"version": 1, "pois": [{"lat": i, "lon": i} for i in range(U.MAX_POIS + 5)]}
    assert len(U.validate(big)) == U.MAX_POIS
    assert U.marks([]) is None and len(U.marks(pois)) == 2


@need_pack
def test_user_pois_drawn_by_the_label_pass():
    from c706.maps import userpois as U
    p, mv = _mv()
    s = gfx.Surface(320, 452)
    m = U.marks([{"lat": 526707000, "lon": -7245000, "name": "My bench", "kind": 0}])
    mv.render(s, 0, 0, 320, 452, OAKHAM[0], OAKHAM[1], 16, labels=8, pois=m)
    names = [o[3] for _b, _k, ops in mv._lab.placed for o in ops if o[0] == 1]
    assert "My bench" in names
    # in the canvas only: a reused frame does no label work and still shows it
    t = mv.label_us
    mv.render(s, 0, 0, 320, 452, OAKHAM[0] + 0.00003, OAKHAM[1], 16, labels=8, pois=m)
    assert mv.reused and mv.label_us == t
    p.close()



def test_one_label_per_text_even_under_different_keys():
    """The London pack at Brighton z14 placed "A23" three times: road numbers
    of chains with different names (or none) carry different keys. A road
    with two anchors in view, and two chains sharing a ref, give one label
    each; the choice is the same on every pass and follows the kept label."""
    s = BL.Sources()
    # "London Road" (ref A23) with two anchors in view, "Preston Road" with the
    # same ref, and a ref-only stretch of the A23: three keys, one text at z13
    s.way(1, {"highway": "primary", "name": "London Road", "ref": "A23"},
          [(0.5, 0.5), (0.50003, 0.5)])
    s.way(5, {"highway": "primary", "name": "London Road", "ref": "A23"},
          [(0.50005, 0.50001), (0.50008, 0.50001)])         # not joined: a second anchor
    s.way(2, {"highway": "primary", "name": "Preston Road", "ref": "A23"},
          [(0.5, 0.50003), (0.50008, 0.50003)])
    s.way(3, {"highway": "primary", "ref": "A23"}, [(0.5, 0.50006), (0.50008, 0.50006)])
    s.way(4, {"highway": "primary", "ref": "A2010"}, [(0.5, 0.50009), (0.50008, 0.50009)])
    items = s.finish()
    per = BL.level_labels(items, {"zoom": 13, "zmin": 13, "zmax": 14})
    assert len(per) == 1
    labs = list(per.values())[0]
    a23 = [r for r in labs if r[7] == "A23"]
    assert len(a23) >= 4 and len(set(r[3] for r in a23)) == 3      # 3 keys, one text

    class P:
        meta = {"labels": {"v": 1, "classes": list(BL.CLASSES)}}
    tile = E.encode_tile([(BL.LABEL_CLASS, E.KIND_POINT, BL.encode_group(labs))])
    lb = DL.Labeller(c7map)
    # the tile drawn 1024 px wide at z14: every anchor lands in the view
    lb.begin()
    lb.collect(0, P(), [tile], array("i", [0, 0]), 16384, 16384, 0, 14,
               (0, 0, 1024, 1024))
    assert [it[7] for it in lb.items].count("A23") == len(a23)
    texts = [o[5] for _b, _k, ops in lb.place((0, 0, 1024, 1024), [], 8)
             for o in ops if o[0] == 3]
    assert sorted(texts) == ["A2010", "A23"]
    first = [(b, k) for b, k, _o in lb.placed]
    for _ in range(3):
        lb.place((0, 0, 1024, 1024), [], 8)
        assert [(b, k) for b, k, _o in lb.placed] == first


def test_symbols_take_at_most_half_the_slots():
    """Trafalgar Square z15 on the London pack: London, six cycling symbols
    and one street. Owner: "Cap them at 4" (decision 261229-180439-96): pack
    POI symbols take at most half the cap, streets get the rest; route
    waypoints and the rider's POIs are not counted."""
    def trafalgar():
        lb = _lab()
        lb.begin()
        lb.items.append(_item(1, 0, 1, 160, 226, "place_city", "London"))
        k = 10
        for cls, n in (("poi_water", 3), ("poi_toilets", 13), ("poi_bike_shop", 2),
                       ("poi_bike_repair", 2), ("poi_cafe", 40)):
            for j in range(n):
                x = 30 + (k * 37) % 260
                y = 20 + (k * 53) % 410
                lb.items.append((DL.CLASS_STYLE[cls][0], j, k, x, y, DL.CLASS_STYLE[cls], None,
                                 ""))
                k += 1
        for j in range(9):
            lb.items.append(_item(3, j, 200 + j, 60 + (j % 3) * 100, 60 + j * 45, "road_major",
                                  "Street %d" % j))
        return lb

    def symbols(placed):
        return [p for p in placed if any(o[0] == 0 for o in p[2])]

    lb = trafalgar()
    placed = lb.place((0, 0, 320, 452), [], 8)
    syms = symbols(placed)
    assert len(placed) == 8 and len(syms) == 4
    kinds = [o[3][5] for p in syms for o in p[2] if o[0] == 0]
    assert all(kinds.count(x) <= DL.POI_PER_KIND for x in kinds)
    assert "London" in [o[3] for p in placed for o in p[2] if o[0] == 1]
    first = [(b, k) for b, k, _o in placed]
    for _ in range(3):                                   # the same every pass
        assert [(b, k) for b, k, _o in lb.place((0, 0, 320, 452), [], 8)] == first
    lb = trafalgar()
    assert len(symbols(lb.place((0, 0, 320, 452), [], 4))) == 2          # "Fewer"
    # no names at all: still at most 4 symbols, the rest stays empty
    lb = _lab()
    lb.begin()
    for j in range(10):
        lb.items.append((2, j, j, 30 + 28 * j, 100 + 30 * (j % 3),
                         DL.CLASS_STYLE["poi_water" if j % 2 else "poi_toilets"], None, ""))
    assert len(lb.place((0, 0, 320, 452), [], 8)) == 4
    # the rider's own POIs and route waypoint names are not symbols here
    lb = trafalgar()
    for j in range(3):
        lb.items.append((1, 0, -1000 - j, 40 + 100 * j, 420, DL.user_style(4), None, "Mine"))
    placed = lb.place((0, 0, 320, 452), [], 8)
    mine = [p for p in placed if p[1] <= -1000]
    assert len(mine) == 3 and len(symbols(placed)) - len(mine) <= 4
