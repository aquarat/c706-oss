# SPDX-License-Identifier: GPL-3.0-or-later
"""DEM packs: tools/dem/build.py on synthetic terrain (no downloaded data),
the device reader (bilinear lookups against the analytic terrain, across
tile, cell and latitude-band edges, no data outside the region, constant
tiles, the tile cache), header checks, the tiny committed fixture used by
the MicroPython gate, and the catalogue's "dem" object with the download
state machine."""

import json
import math
import os
import random
import struct

import pytest

import test_route_helpers as H

B = H.dem_build   # tools/dem/build.py (not "build": tools/mappack has one too)
from c706.dem import fmt
from c706.dem.pack import DemPack, DemSet

FIXTURE = os.path.join(H.DATA, "tiny.c7d")


def plane(lat, lon):
    return 100.0 + 1000.0 * (lat - 52.0) + 500.0 * (lon + 1.0)


def plane50(lat, lon):
    return 300.0 + 1000.0 * (lat - 50.0) + 500.0 * lon


def make(tmp, fn=H.terrain, cells=((52, -1),), bbox=(-0.76, 52.62, -0.62, 52.72), res=3,
         src_res=3, name="t.c7d"):
    src = {}
    for la, lo in cells:
        src[(la, lo)] = H.synth_source(la, lo, fn, src_res)
    out = os.path.join(str(tmp), name)
    r = B.build(src, out, bbox, res=res, pack_id="test", name="Test", version="1", built=1,
                log=lambda s: None, source_label="synthetic terrain")
    return out, r


def test_lookup_matches_the_terrain(tmp_path):
    out, r = make(tmp_path)
    p = DemPack(out)
    assert p.meta["source"] == "synthetic terrain" and p.header.lat_step == 300
    rng = random.Random(4)
    worst = 0.0
    for _ in range(400):
        lat = rng.uniform(52.62, 52.72)
        lon = rng.uniform(-0.76, -0.62)
        e = p.elevation(lat, lon)
        worst = max(worst, abs(e - H.terrain(lat, lon)))
    # 3" grid (90 m), 1 m steps: bilinear error of a smooth surface
    assert worst < 3.0, worst
    # integer 1e-7 degree input gives the same answer
    assert p.elevation(526700000, -6900000) == p.elevation(52.67, -0.69)
    assert p.covers(526700000, -6900000) and not p.covers(536700000, -6900000)


def test_plane_is_exact_across_tiles_and_cells(tmp_path):
    out, r = make(tmp_path, plane, cells=((52, -1), (52, 0), (51, -1), (51, 0)),
                  bbox=(-0.1, 51.9, 0.1, 52.1), res=3, src_res=3)
    p = DemPack(out)
    for lat, lon in ((52.0, 0.0), (52.0001, -0.0001), (51.99996, 0.00004),
                     (52.0, -0.0249), (51.97, 0.05), (52.05, -0.05)):
        assert abs(p.elevation(lat, lon) - plane(lat, lon)) < 0.75, (lat, lon)
    # no data outside the region (a tile far from the bbox) and outside the cells
    assert p.elevation(52.9, -0.9) is None and p.elevation(53.5, 0.0) is None
    assert r["const_tiles"] > 0


def test_latitude_band_edge(tmp_path):
    # Copernicus longitude spacing changes at 50 degrees (1x below, 1.5x above)
    out, r = make(tmp_path, plane50, cells=((49, 0), (50, 0)), bbox=(0.2, 49.9, 0.4, 50.1))
    p = DemPack(out)
    cells = sorted((c.lat, c.nx) for c in p.cells.values())
    assert cells == [(49, 1200), (50, 800)]
    for lat in (49.999, 50.0, 50.0002, 50.001):
        assert abs(p.elevation(lat, 0.3) - plane50(lat, 0.3)) < 0.75


def test_cache_and_constant_tiles(tmp_path):
    out, r = make(tmp_path, lambda la, lo: 42.0, bbox=(-0.8, 52.6, -0.6, 52.7))
    p = DemPack(out, cache_tiles=2)
    assert p.elevation(52.65, -0.7) == 42.0 and p.decodes == 0    # constant tiles: no inflate
    out, r = make(tmp_path, H.terrain, name="u.c7d")
    p = DemPack(out, cache_tiles=2)
    p.elevation(52.65, -0.70)
    n = p.decodes
    for _ in range(10):
        p.elevation(52.65, -0.70)
    assert p.decodes == n                                         # cached
    for lon in (-0.75, -0.70, -0.65):
        p.elevation(52.62, lon)
    assert len(p._cache) <= 2


def test_header_checks(tmp_path):
    out, r = make(tmp_path)
    b = bytearray(open(out, "rb").read())
    b[20] ^= 1
    bad = os.path.join(str(tmp_path), "bad.c7d")
    open(bad, "wb").write(bytes(b))
    with pytest.raises(fmt.FormatError, match="CRC"):
        DemPack(bad)
    open(bad, "wb").write(b"C7MP" + bytes(60))
    with pytest.raises(fmt.FormatError):
        DemPack(bad)


def test_demset_and_open_dir(tmp_path):
    make(tmp_path, plane, name="a.c7d")
    make(tmp_path, lambda la, lo: 7.0, cells=((40, 2),), bbox=(2.4, 40.2, 2.6, 40.4), name="b.c7d")
    s = DemSet.open_dir(str(tmp_path))
    assert len(s) == 2
    assert abs(s.elevation(52.65, -0.7) - plane(52.65, -0.7)) < 0.75
    assert s.elevation(40.3, 2.5) == 7.0 and s.elevation(0.0, 0.0) is None
    assert s.attribution() == "synthetic terrain"
    s.close()


def test_predictor_round_trip():
    from array import array
    rng = random.Random(1)
    t = 8
    v = [int(100 + 30 * math.sin(i * 0.3) + rng.randint(-3, 3)) for i in range(t * t)]
    r = fmt.predict_encode(v, t)
    a = array("h", r)
    fmt.predict_decode(a, t)
    assert list(a) == v


def test_committed_fixture(tmp_path):
    """tests/data/route/tiny.c7d: a 0.05 x 0.05 degree synthetic pack for the
    MicroPython gate (tests/mpy/test_route_flow.py); rebuilt here."""
    out, r = make(tmp_path, H.terrain, bbox=(-0.72, 52.64, -0.67, 52.69), name="tiny.c7d")
    if os.environ.get("C706_UPDATE_GOLDEN") == "1" or not os.path.exists(FIXTURE):
        os.makedirs(H.DATA, exist_ok=True)
        with open(FIXTURE, "wb") as f, open(out, "rb") as g:
            f.write(g.read())
    # the same content, not the same bytes: deflate output differs between
    # zlib builds (zlib 1.2 on the CI runners, zlib-ng on Fedora)
    from c706.dem.pack import DemPack
    a, b = DemPack(FIXTURE), DemPack(out)
    try:
        assert a.meta == b.meta and a.bounds == b.bounds and a.tile == b.tile
        assert sorted(a.cells) == sorted(b.cells)
        n = 0
        for i in range(126):                 # a 0.0004 degree grid: every 3" sample
            lat = 52.64 + i * 0.0004
            for j in range(126):
                lon = -0.72 + j * 0.0004
                assert a.elevation(lat, lon) == b.elevation(lat, lon), (lat, lon)
                n += 1
        assert n == 126 * 126
    finally:
        a.close()
        b.close()
    assert os.path.getsize(FIXTURE) < 16 * 1024


# ---- catalogue ------------------------------------------------------------------

def test_catalogue_dem_entry_and_download(tmp_path):
    import hashlib
    from c706.dem import catalog as DC
    from c706.maps import catalog
    out, r = make(tmp_path)
    data = open(out, "rb").read()
    sha = hashlib.sha256(data).hexdigest()
    cat = catalog.parse(json.dumps({"catalog": 1, "regions": [
        {"id": "gb-test", "name": "Test", "version": "1", "bounds": [-0.8, 52.6, -0.6, 52.8],
         "size": 10, "sha256": "0" * 64, "url": "gb-test.c7m",
         "dem": {"format": 1, "version": "2", "res_arcsec": 3, "size": len(data),
                 "sha256": sha, "url": "gb-test.c7d"}},
        {"id": "gb-bad", "name": "Bad", "version": "1", "bounds": [0, 0, 1, 1], "size": 1,
         "sha256": "1" * 64, "url": "x.c7m", "dem": {"version": "1"}},
        {"id": "gb-future", "name": "F", "version": "1", "bounds": [0, 0, 1, 1], "size": 1,
         "sha256": "2" * 64, "url": "y.c7m", "dem": {"format": 9, "version": "1", "size": 1,
                                                    "sha256": "3" * 64, "url": "y.c7d"}}]}),
        base_url="https://maps.example.org/v1/catalog.json")
    reg = cat.get("gb-test")
    assert reg.dem is not None and reg.dem.url == "https://maps.example.org/v1/gb-test.c7d"
    assert reg.dem.filename() == "gb-test.c7d" and reg.dem.res == 3
    assert cat.get("gb-bad").dem is None and cat.get("gb-future").dem is None
    d = str(tmp_path / "maps")
    assert [e.id for e in DC.updates(cat, DC.installed(d))] == ["gb-test"]
    assert DC.updates(cat, {}, map_have={}) == []
    dl = catalog.RegionDownload(reg.dem, d)
    dl.begin(200, {})
    dl.write(data[:1000])
    dl.abort()
    dl = catalog.RegionDownload(reg.dem, d)
    assert dl.request_headers() == {"Range": "bytes=1000-"}
    dl.begin(206, {"Content-Range": "bytes 1000-%d/%d" % (len(data) - 1, len(data))})
    dl.write(data[1000:])
    path = dl.finish()
    assert path.endswith("/gb-test.c7d")
    assert DC.installed(d)["test"][1] == "1"
    p = DemPack(path)
    assert p.elevation(52.67, -0.69) is not None


def test_recover_finishes_a_dem_swap(tmp_path):
    from c706.maps import catalog
    d = str(tmp_path)
    open(os.path.join(d, "r.c7d.part"), "wb").write(b"x")
    open(os.path.join(d, "r.c7d.state"), "w").write(json.dumps({"verified": True}))
    assert catalog.recover(d) == ["r"]
    assert os.path.exists(os.path.join(d, "r.c7d"))


def test_tile_entry_layout(tmp_path):
    out, r = make(tmp_path)
    p = DemPack(out)
    h = p.header
    raw = open(out, "rb").read()
    n = (len(raw) - h.tile_off)
    assert h.tile_off % 4 == 0 and h.cell_off % 4 == 0 and n > 0
    off, ln = struct.unpack_from("<II", raw, h.tile_off)
    assert ln == 0 and struct.unpack("<i", struct.pack("<I", off))[0] == fmt.NO_DATA
