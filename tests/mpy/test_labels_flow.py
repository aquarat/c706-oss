# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for map labels and route waypoints: run by
tests/test_build_mpunix.py under the unix port (plain asserts, no pytest;
built-in gfx and c7map). The label pass reads the test pack's label groups
through c7map.labels, places at most the cap and draws into the canvas; the
.c7r WPTS section and GPX waypoints parse as on CPython."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")
if sys.implementation.name != "micropython" and _root + "/sim/hostmods" not in sys.path:
    sys.path.append(_root + "/sim/hostmods")

from c706.route import c7r, gpx  # noqa: E402

PACK = _root + "/tests/data/maps/oakham.c7m"


def test_label_pass_on_the_test_pack():
    import gfx
    import c7map
    from c706.maps.marks import Marks
    from c706.maps.pack import Pack
    from c706.maps.view import MapView
    p = Pack(PACK)
    assert p.flags_labels
    mv = MapView([p], gfx, c7map, canvas_margin=48)
    s = gfx.Surface(320, 452)
    m = Marks()
    m.add(526707000, -7245000, 4, "Caf\u00e9 stop")
    for z, cap in ((13, 8), (15, 8), (16, 4), (17, 8)):
        mv.render(s, 0, 0, 320, 452, 526705000, -7270000, z, heading=30.0, labels=cap,
                  marks=m)
        assert 0 < mv.labels_placed <= cap, (z, mv.labels_placed)
        assert mv._lab.collected > 0
    mv.render(s, 0, 0, 320, 452, 526705000, -7270000, 15, labels=0)
    assert mv.labels_placed == 0
    p.close()


def test_c7r_waypoints():
    rd = c7r.RouteData(2)
    rd.lat[1] = 10
    rd.dist[1] = 100
    rd.meta = {"name": "r"}
    rd.wpts = [(526700000, -7300000, c7r.WPT_NO_DIST, 4, "Caf\u00e9 " + "\u00e9" * 20)]
    b = c7r.encode(rd)
    path = "build/mpy-labels.c7r"
    try:
        import os
        os.mkdir("build")
    except OSError:
        pass
    f = open(path, "wb")
    f.write(b)
    f.close()
    back = c7r.read(path)
    name = back.wpts[0][4]
    assert len(name.encode()) <= c7r.WPT_NAME and name.startswith("Caf\u00e9 \u00e9")
    assert back.wpts[0][:4] == (526700000, -7300000, c7r.WPT_NO_DIST, 4)


def test_gpx_waypoints():
    got = []
    r = gpx.GpxReader(lambda a, b, c: None, lambda *w: got.append(w))
    r.feed(b'<gpx><wpt lat="52.67" lon="-0.73"><name>Caf&#233;</name><sym>Water</sym>'
           b'</wpt><trk><trkseg><trkpt lat="52.6" lon="-0.7"/></trkseg></trk></gpx>')
    r.close()
    assert got == [(526700000, -7300000, "Caf\u00e9", 3)]
