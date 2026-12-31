# SPDX-License-Identifier: GPL-3.0-or-later
"""Map rendering through the host build of core/c7map.c: golden views of the
test pack (tests/golden/maps/*.png), robustness against bad payloads,
overlays, and canvas reuse when panning.

After an intended rendering change (here or in the gfx core), regenerate with

    .venv/bin/python tests/test_maps_render.py --update

and look at the new PNGs before committing them.
"""

import os
import random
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
from c706.maps import style  # noqa: E402
from c706.maps.overlay import Path  # noqa: E402
from c706.maps.pack import Pack  # noqa: E402
from c706.maps.view import MapView  # noqa: E402

DATA = os.path.join(ROOT, "tests", "data", "maps")
GOLDEN = os.path.join(ROOT, "tests", "golden", "maps")
PACK = os.path.join(DATA, "oakham.c7m")
BRIGHTON = os.path.join(DATA, "brighton.c7m")
W, H = 320, 452
OAKHAM = (52.6705, -0.7270)

ROUTE = [(52.6620, -0.7450), (52.6660, -0.7360), (52.6700, -0.7300), (52.6712, -0.7262),
         (52.6740, -0.7200), (52.6790, -0.7120), (52.6830, -0.7010)]
TRACK = [(52.6650, -0.7420), (52.6680, -0.7330), (52.6698, -0.7285), (52.6705, -0.7270)]


def _marks():
    from c706.maps.marks import Marks
    m = Marks()
    m.add(526740000, -7200000, 4, "Cake stop")
    m.add(526790000, -7120000, 3, "")
    return m


def _view(lat, lon, zoom, pack_path=PACK, **kw):
    pack = Pack(pack_path)
    surf = gfx.Surface(W, H)
    mv = MapView([pack], gfx, c7map)
    mv.render(surf, 0, 0, W, H, lat, lon, zoom, **kw)
    pack.close()
    return surf


VIEWS = {
    "oakham_z15_day": lambda: _view(OAKHAM[0], OAKHAM[1], 15),
    "oakham_z13_heading_night": lambda: _view(52.6650, -0.7150, 13, heading=35.0,
                                              theme="night", route=Path(ROUTE),
                                              track=Path(TRACK)),
    "oakham_z17_overzoom_route": lambda: _view(OAKHAM[0], OAKHAM[1], 17.4, heading=60.0,
                                               heading_up=False, route=ROUTE, track=TRACK),
    "oakham_z11_overview": lambda: _view(52.66, -0.70, 11),
    # labels (docs/design/map-labels.md): street, place and POI names, a
    # route with a waypoint, north up and heading up, day and night
    "oakham_z16_labels_heading": lambda: _view(OAKHAM[0], OAKHAM[1], 16, heading=40.0,
                                               labels=8),
    "oakham_z15_labels_night_route": lambda: _view(OAKHAM[0], OAKHAM[1], 15, heading=35.0,
                                                   theme="night", route=Path(ROUTE),
                                                   track=Path(TRACK), labels=8,
                                                   marks=_marks()),
    "oakham_z12_labels_overview": lambda: _view(52.66, -0.70, 12, labels=8),
    # sea areas (decision 261229-181500-97): the coast with the pier, the
    # open sea drawn from left-out tiles, heading up at night
    "brighton_z15_sea_labels": lambda: _view(50.8170, -0.1365, 15, pack_path=BRIGHTON,
                                             labels=8),
    "brighton_z13_sea_heading_night": lambda: _view(50.795, -0.137, 13, pack_path=BRIGHTON,
                                                    heading=20.0, theme="night"),
    "brighton_z16_offshore": lambda: _view(50.770, -0.140, 16, pack_path=BRIGHTON,
                                           heading=15.0),
}


@pytest.mark.parametrize("name", sorted(VIEWS))
def test_golden(name, tmp_path):
    from PIL import Image
    path = os.path.join(GOLDEN, name + ".png")
    if not os.path.exists(path):
        pytest.skip("no golden %s (run with --update)" % name)
    got = str(tmp_path / (name + ".png"))
    VIEWS[name]().to_png(got)
    a = Image.open(got).convert("RGB")
    b = Image.open(path).convert("RGB")
    assert a.size == b.size
    ra = a.tobytes()
    rb = b.tobytes()
    diff = sum(1 for i in range(0, len(ra), 3) if ra[i:i + 3] != rb[i:i + 3])
    assert diff == 0, "%d pixels differ from %s" % (diff, path)


def _style(n=21, w8=16):
    st = bytearray()
    for i in range(n):
        st += bytes([0xFF, 0xFF, 0, 0, w8, 0, 0, 0])
    return bytes(st)


def _blank():
    s = gfx.Surface(64, 64)
    s.fill(0)
    return s


def _lit(s):
    return sum(1 for i in range(0, len(s.buffer()), 2) if s.buffer()[i] or s.buffer()[i + 1])


def test_single_tile_draws_and_scales():
    tile = E.encode_tile([(0, E.KIND_LINE, [[(0, 2048), (4096, 2048)]]),
                          (1, E.KIND_AREA, [[[(0, 0), (1024, 0), (1024, 1024), (0, 1024)]]])])
    s = _blank()
    # 4096 units -> 64 px: scale_q16 = 64 / 4096 * 65536 = 1024
    rc = c7map.render(s, tile, _style(), 0, 0, 1024)
    assert rc == 2
    assert s.pixel(32, 32) != 0          # the line across the middle
    assert s.pixel(8, 8) != 0            # the area in the top-left 16x16
    assert s.pixel(40, 8) == 0
    st = c7map.stats()
    assert st[1] == 2 and st[6] == 0


def test_hidden_class_and_rotation():
    tile = E.encode_tile([(2, E.KIND_LINE, [[(0, 2048), (4096, 2048)]])])
    st = bytearray(_style())
    st[2 * 8 + 4] = 0                    # class 2 width 0: not drawn
    s = _blank()
    c7map.render(s, tile, bytes(st), 0, 0, 1024)
    assert _lit(s) == 0
    # rotate 90 degrees about the tile origin placed at the surface's top-right
    s = _blank()
    c7map.render(s, tile, _style(), 64 * 256, 0, 1024, 0, 16384)
    assert s.pixel(32, 32) != 0 and s.pixel(32, 5) != 0 and s.pixel(5, 32) == 0


def test_corrupt_payloads_do_not_crash():
    good = E.encode_tile([(0, E.KIND_LINE, [[(i * 40, (i * 97) % 4096) for i in range(100)]]),
                          (1, E.KIND_AREA, [[[(0, 0), (4096, 0), (2048, 4096)],
                                            [(1000, 500), (3000, 500), (2048, 3000)]]])])
    s = _blank()
    assert c7map.render(s, good, _style(), 0, 0, 1024) == 2
    for cut in range(1, len(good)):
        rc = c7map.render(s, good[:cut], _style(), 0, 0, 1024)
        assert rc == -2 or rc >= 0
    rnd = random.Random(3)
    for _ in range(300):
        junk = bytes([1]) + bytes(rnd.randrange(256) for _ in range(rnd.randrange(1, 200)))
        c7map.render(s, junk, _style(), rnd.randrange(-9999, 9999), 0, rnd.choice([16, 1024, 99999]))
    assert c7map.render(s, None, _style(), 0, 0, 1024) == 0
    with pytest.raises(ValueError):
        c7map.render(s, good, b"\0" * 7, 0, 0, 1024)


def test_far_coordinates_and_huge_scale():
    tile = E.encode_tile([(0, E.KIND_LINE, [[(-100, -100), (4196, 4196)]]),
                          (1, E.KIND_AREA, [[[(0, 0), (4096, 0), (4096, 4096)]]])])
    s = _blank()
    # tile origin far off-surface, huge over-zoom: clipped, no overflow
    c7map.render(s, tile, _style(), -2000000 * 256, -2000000 * 256, 1 << 22)
    c7map.render(s, tile, _style(), 30 * 256, 30 * 256, 1 << 22)
    assert s.pixel(40, 40) != 0


def test_overlay_polyline_far_points():
    s = _blank()
    pts = array("i", [-(1 << 28), 0, 1 << 28, 0, 0, 1 << 28])
    n = c7map.polyline(s, pts, 0, 3, 0, 0, 32 * 256, 32 * 256, 1 << 24, 16384, 0, 0xFFFF, 512)
    assert n >= 1
    assert s.pixel(32, 32) != 0 and s.pixel(5, 32) != 0
    with pytest.raises(ValueError):
        c7map.polyline(s, pts, 2, 5, 0, 0, 0, 0, 1 << 24, 16384, 0, 0xFFFF, 512)


def test_style_table_widths_grow_with_zoom():
    names = ["minor", "motorway", "water", "unknown"]
    t12 = style.table(names, 12)
    t17 = style.table(names, 17)
    assert len(t12) == 32
    assert t17[4] > t12[4] and t17[8 + 4] > t12[8 + 4]
    assert t12[8 + 5] == 0 and t17[8 + 5] > t17[8 + 4]     # motorway casing from z14
    assert style.table(names, 10)[4] == 0                    # minor hidden below z12
    assert t12[24 + 4] > 0                                   # unknown class drawn
    assert style.table(names, 12, "night") != t12


def test_canvas_reuse_on_small_pan():
    pack = Pack(PACK)
    surf = gfx.Surface(W, H)
    mv = MapView([pack], gfx, c7map, canvas_margin=48)
    mv.render(surf, 0, 0, W, H, OAKHAM[0], OAKHAM[1], 15)
    assert not mv.reused
    first = bytes(surf.buffer())
    loads = pack.loaded_bytes
    mv.render(surf, 0, 0, W, H, OAKHAM[0] + 0.0001, OAKHAM[1] + 0.0001, 15)
    assert mv.reused and pack.loaded_bytes == loads
    assert bytes(surf.buffer()) != first
    mv.render(surf, 0, 0, W, H, OAKHAM[0] + 0.01, OAKHAM[1], 15)       # far: redraw
    assert not mv.reused
    mv.render(surf, 0, 0, W, H, OAKHAM[0] + 0.01, OAKHAM[1], 16)       # zoom change
    assert not mv.reused
    # a reused frame equals a fresh render up to the half-pixel snap of the blit
    mv.render(surf, 0, 0, W, H, OAKHAM[0], OAKHAM[1], 15)
    lat, lon = OAKHAM[0] + 0.00005, OAKHAM[1] - 0.00007
    mv.render(surf, 0, 0, W, H, lat, lon, 15)
    assert mv.reused
    fresh = gfx.Surface(W, H)
    MapView([pack], gfx, c7map).render(fresh, 0, 0, W, H, lat, lon, 15)
    a = surf.buffer()
    b = fresh.buffer()
    same = sum(1 for i in range(0, len(a), 2) if a[i] == b[i] and a[i + 1] == b[i + 1])
    assert same > 0.75 * W * H         # anti-aliased edges move by up to half a pixel
    pack.close()


def test_view_with_no_pack_data_draws_background():
    pack = Pack(PACK)
    surf = gfx.Surface(W, H)
    mv = MapView([pack], gfx, c7map)
    assert mv.render(surf, 0, 0, W, H, 10.0, 10.0, 15) == 0
    bg = style.colour("day", "background")
    assert surf.pixel(5, 5) == bg
    pack.close()


def test_render_respects_rectangle():
    pack = Pack(PACK)
    surf = gfx.Surface(W, 480)
    surf.fill(0x1234)
    mv = MapView([pack], gfx, c7map)
    mv.render(surf, 0, 28, W, H, OAKHAM[0], OAKHAM[1], 15, route=ROUTE)
    assert surf.pixel(100, 27) == 0x1234 and surf.pixel(100, 28) != 0x1234
    pack.close()


if __name__ == "__main__":
    if "--update" not in sys.argv:
        sys.stderr.write("usage: tests/test_maps_render.py --update\n")
        sys.exit(2)
    os.makedirs(GOLDEN, exist_ok=True)
    for name, fn in sorted(VIEWS.items()):
        out = os.path.join(GOLDEN, name + ".png")
        fn().to_png(out)
        sys.stdout.write("wrote %s\n" % out)
