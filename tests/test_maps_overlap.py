# SPDX-License-Identifier: GPL-3.0-or-later
"""Several map packs in one view, and packs opened lazily (decision
261230-230000-191): the areas of every pack are drawn before any pack's
lines, so a neighbour's sea does not cover a road; a pack's cache and
directories are made when a view meets its box and given back when no view
has met it for a while."""

import os

import pytest

import test_maps_sea as TS
from test_maps_sea import B, C, G, W, style

from c706.maps import view as V
from c706.maps.pack import Pack

DATA = os.path.join(TS.ROOT, "tests", "data", "maps")
OAKHAM = os.path.join(DATA, "oakham.c7m")
BRIGHTON = os.path.join(DATA, "brighton.c7m")


def _land_pack(path):
    """The road of test_maps_sea, in a pack with no sea (the country)."""
    levels = B.build_levels([TS._road()], bbox=TS.BBOX, sea=False)
    meta = B.make_meta("t-land", "Land", "2026-12-29", "test", 1798416000,
                       C.default_enabled(), False, False)
    W.write_pack(path, levels, meta, TS.BBOX, 1798416000, buffer=B.AREA_BUFFER)


def _sea_only_pack(path):
    """Sea over the whole box and nothing else (the neighbour's pack there)."""
    levels = B.build_levels(TS._sea_feats(island=False), bbox=TS.BBOX, sea=True)
    meta = B.make_meta("t-nb", "Neighbour", "2026-12-29", "test", 1798416000,
                       C.default_enabled(), False, True)
    W.write_pack(path, levels, meta, TS.BBOX, 1798416000, buffer=B.AREA_BUFFER)


def _render(packs, lat, lon, zoom):
    import c7map
    import gfx
    surf = gfx.Surface(320, 452)
    mv = V.MapView(packs, gfx, c7map)
    mv.render(surf, 0, 0, 320, 452, lat, lon, zoom)
    return mv, surf


def _column(surf, x):
    from PIL import Image
    import io
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        f = os.path.join(d, "a.png")
        surf.to_png(f)
        with open(f, "rb") as fh:
            im = Image.open(io.BytesIO(fh.read())).convert("RGB")
    return [im.getpixel((x, y)) for y in range(im.size[1])]


def _near(a, b):
    return all(abs(a[i] - b[i]) <= 8 for i in range(3))


@pytest.mark.parametrize("order", ["land first", "sea first"])
def test_a_neighbours_sea_does_not_cover_the_road(tmp_path, order):
    land = str(tmp_path / "land.c7m")
    nb = str(tmp_path / "nb.c7m")
    _land_pack(land)
    _sea_only_pack(nb)
    packs = [Pack(land, lazy=True), Pack(nb, lazy=True)]
    if order == "sea first":
        packs.reverse()
    road = TS._rgb(style.DAY["primary"][0])
    water = TS._rgb(style.DAY["water"][0])
    mv, surf = _render(packs, 50.0, 0.0, 15)
    col = _column(surf, 40)                     # (the position arrow is at x = 160)
    assert any(_near(p, road) for p in col), "the road is drawn"
    assert any(_near(p, water) for p in col), "the sea is drawn round it"
    for p in packs:
        p.close()


def test_one_pass_with_one_pack_and_two_with_two(tmp_path, monkeypatch):
    land = str(tmp_path / "land.c7m")
    nb = str(tmp_path / "nb.c7m")
    _land_pack(land)
    _sea_only_pack(nb)
    layers = []
    real = style.table

    def table(classes, zoom, theme="day", layer=None):
        layers.append(layer)
        return real(classes, zoom, theme, layer)
    monkeypatch.setattr(V.style, "table", table)
    a = Pack(land, lazy=True)
    _render([a], 50.0, 0.0, 15)
    assert layers == [None]
    del layers[:]
    b = Pack(nb, lazy=True)
    _render([a, b], 50.0, 0.0, 15)
    assert sorted(layers) == sorted(["areas", "areas", "lines", "lines"])
    # the area layer hides lines, the line layer hides areas
    pc = a.classes
    t = real(pc, 15, "day", "areas")
    i = pc.index("primary")
    assert t[8 * i + 4] == 0 and real(pc, 15, "day", "lines")[8 * i + 4] > 0
    a.close()
    b.close()


def test_packs_open_lazily_and_are_given_back_out_of_view():
    oak = Pack(OAKHAM, lazy=True)
    bri = Pack(BRIGHTON, lazy=True)
    assert not oak.loaded and not bri.loaded and oak.f is None and oak.bounds
    import c7map
    import gfx
    surf = gfx.Surface(320, 452)
    mv = V.MapView([oak, bri], gfx, c7map)
    mv.render(surf, 0, 0, 320, 452, 52.67, -0.73, 15)
    assert oak.loaded and not bri.loaded and mv.tiles_drawn > 0
    for i in range(V.RELEASE_RENDERS + 2):
        mv.render(surf, 0, 0, 320, 452, 50.775, -0.137, 15 if i % 2 else 14)
    assert bri.loaded and not oak.loaded and oak.f is None and oak.cached_bytes() == 0
    # back again: made again
    n = oak.loads
    mv.render(surf, 0, 0, 320, 452, 52.67, -0.73, 15)
    assert oak.loaded and oak.loads == n + 1 and mv.tiles_drawn > 0
    oak.close()
    bri.close()


def test_nothing_is_given_back_while_a_batch_is_on_the_worker(monkeypatch):
    oak = Pack(OAKHAM, lazy=True)
    oak.ensure()
    oak.used = -100

    class Busy:
        def busy(self):
            return True
    mv = V.MapView([oak], None, Busy())
    assert mv.release_idle() == 0 and oak.loaded
    mv.c7 = None
    assert mv.release_idle() == 1 and not oak.loaded
    oak.close()


def test_a_pack_that_does_not_fit_is_left_out_of_the_render(monkeypatch):
    from c706.maps import pack as PK
    oak = Pack(OAKHAM, lazy=True)
    bri = Pack(BRIGHTON, lazy=True)
    bri.ensure()
    bri.used = -100

    calls = []
    base = PK.Arena

    class Short(base):
        def __init__(self, size, buf=None):
            calls.append(size)
            if len(calls) == 1:
                raise MemoryError("PSRAM full")
            base.__init__(self, size, buf)
    monkeypatch.setattr(PK, "Arena", Short)
    import c7map
    import gfx
    mv = V.MapView([oak, bri], gfx, c7map)
    surf = gfx.Surface(320, 452)
    mv.render(surf, 0, 0, 320, 452, 52.67, -0.73, 15)
    # the first try failed: Brighton (not in view) was given back and Oakham made
    assert oak.loaded and not bri.loaded and len(calls) == 2 and mv.tiles_drawn > 0
    oak.close()
    bri.close()
