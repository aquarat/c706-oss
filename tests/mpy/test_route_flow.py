# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for routes, climbs and DEM packs: run by
tests/test_build_mpunix.py under the unix port (plain asserts, no pytest;
32-bit floats). The .c7r encoder gives the same bytes as on CPython (the
committed fixture), a generated GPX converts with its climb, progress
follows it, and the committed synthetic DEM pack answers as on CPython."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")

import os  # noqa: E402

from c706 import compat  # noqa: E402
from c706.route import c7r, convert, matcher, profile, climbs  # noqa: E402

WORK = "build/mpy-route"
DATA = _root + "/tests/data/route"


def _tiny():
    rd = c7r.RouteData(4)
    pts = [(526675000, -6966000, 0, 120.0), (526676000, -6965000, 1371, 121.4),
           (526680000, -6960000, 7542, None), (526690000, -6950000, 22000, 130.2)]
    for i in range(4):
        la, lo, d, e = pts[i]
        rd.lat[i] = la
        rd.lon[i] = lo
        rd.dist[i] = d
        rd.ele[i] = c7r.ele_enc(e)
    rd.surf[1] = 1
    rd.flags[2] = 4
    rd.climbs = [(0, 3, 102, 46, 61, 0)]
    rd.meta = {"name": "Tiny \u00e9 route, \"q\"", "source": "gpx", "distance_m": 2200,
               "ascent_m": 10, "descent_m": 0, "bbox": [526675000, -6966000, 526690000, -6950000],
               "cues_quality": "none", "elevation": "source", "created": 1767261600}
    return rd


def _gpx(path):
    # 6 km north: 2 km flat, 2 km at 6 %, 2 km flat; a point every 10 m
    f = open(path, "w")
    f.write('<?xml version="1.0"?><gpx><trk><name>North</name><trkseg>\n')
    for i in range(601):
        d = i * 10
        e = 100.0 + (0 if d < 2000 else (min(d, 4000) - 2000) * 0.06)
        lat = 526000000 + int(d / 0.0111319491)
        f.write('<trkpt lat="%d.%07d" lon="-0.7000000"><ele>%.1f</ele></trkpt>\n' % (
            lat // 10000000, lat % 10000000, e))
    f.write("</trkseg></trk></gpx>\n")
    f.close()


def test_c7r_bytes_match_cpython():
    b = c7r.encode(_tiny())
    f = open(DATA + "/tiny.c7r", "rb")
    ref = f.read()
    f.close()
    assert b == ref, (len(b), len(ref))


def test_convert_match_and_climb():
    compat.makedirs(WORK)
    src = WORK + "/north.gpx"
    _gpx(src)
    rd = convert.convert(src, WORK + "/north.c7r")
    assert rd.meta["name"] == "North" and abs(rd.meta["distance_m"] - 6000) < 3
    assert len(rd.climbs) == 1 and abs(rd.climbs[0][2] / 10.0 - 120) < 6
    back = c7r.read(WORK + "/north.c7r")
    assert back.n == rd.n and back.dist[back.n - 1] == rd.dist[rd.n - 1]
    m = matcher.Matcher(back.lat, back.lon, back.dist)
    for k in range(0, 3000, 8):
        lat = 526000000 + int(k / 0.0111319491)
        m.update(lat, -7000000, 0.0, 8.0, 5.0)
    assert m.state == "on" and abs(m.along - 2992) < 15
    os.remove(src)
    os.remove(WORK + "/north.c7r")


def test_profile_and_climbs_on_float32():
    from array import array
    e = array("f", [100.0 + (0 if i < 100 else min(i - 100, 150) * 20 * 0.07) for i in range(400)])
    cl = climbs.detect(profile.smooth_road(e, 20.0, "track"), 20.0)
    assert len(cl) == 1 and abs(cl[0].gain - 210) < 8 and cl[0].cat == 2


def test_dem_fixture():
    from c706.dem.pack import DemPack
    p = DemPack(DATA + "/tiny.c7d")
    v = p.elevation(526650000, -6950000)
    assert abs(v - 286.0) < 0.01, v
    assert abs(p.elevation(526800000, -7000000) - 221.0) < 0.01
    assert p.elevation(527500000, -6950000) is None
    p.close()


def test_one_import_queue():
    # decision 261229-092757-59: a USB copy and an upload in one queue, one
    # at a time, one notice when it runs dry (MicroPython asyncio)
    import asyncio
    from c706.route import store
    from c706.route.nav import Nav

    class App:
        def __init__(self, root):
            self.root = root
            self.notes = []

        def notify(self, title, text):
            self.notes.append((title, text))

    root = WORK + "/q"
    d = store.routes_dir(root)
    compat.makedirs(d)
    for n in compat.listdir(d):
        os.remove(d + "/" + n)
    _gpx(d + "/usb.gpx")
    _gpx(WORK + "/up.part")
    app = App(root)
    nav = Nav(app)

    async def body():
        assert nav.start_import()
        job = nav.start_import_file(WORK + "/up.part", "Up load.gpx")
        assert nav.busy() and nav.queued == ["Up load.gpx"] and nav.pending() == []
        while nav.busy():
            await asyncio.sleep(0)
        return job
    job = asyncio.run(body())
    assert job.state == "done" and len(nav.imported) == 2, (job.state, job.err)
    assert app.notes == [("Routes loaded", "2 new")], app.notes
    assert sorted(compat.listdir(d))[:2] == ["Up load.gpx", "index.json"]
    for e in store.load_index(root)["routes"]:
        store.delete(root, e["id"])
