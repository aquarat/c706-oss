# SPDX-License-Identifier: GPL-3.0-or-later
"""Route waypoints (decision 261229-172445-73): GPX <wpt> with names and
<sym> / <type>, FIT course points (turns left out), the .c7r WPTS section
(round trip, names cut at a character, old files without it), conversion,
and Nav handing them to the map as app.route_marks. Synthetic places and
coordinates only."""

import struct

import test_route_helpers as H

from c706.route import c7r, convert as CV, fitcourse, gpx, store
from c706.route.nav import Nav

WPTS = """<wpt lat="52.6700000" lon="-0.7300000"><name>Caf&#233; &amp; cake</name>
<sym>Restaurant</sym></wpt>
<wpt lat="52.6710000" lon="-0.7200000"><name>Water tap</name><type>Drinking Water</type></wpt>
<wpt lat="52.6720000" lon="-0.7100000"/>
<wpt lat="bad" lon="1"><name>x</name></wpt>
"""


def _gpx_with_wpts(path, pts):
    t = H.gpx_text(pts)
    t = t.replace('<gpx version="1.1" creator="test">',
                  '<gpx version="1.1" creator="test">\n' + WPTS)
    with open(path, "w") as f:
        f.write(t)
    return path


def test_gpx_waypoints_in_any_chunks():
    pts = H.walk([(90, 500)])
    text = H.gpx_text(pts).replace("<trk>", WPTS + "<trk>")
    for chunk in (None, 1, 7, 64):
        got = []
        r = gpx.GpxReader(lambda a, b, c: None, lambda *w: got.append(w))
        data = text.encode()
        if chunk is None:
            r.feed(data)
        else:
            for i in range(0, len(data), chunk):
                r.feed(data[i:i + chunk])
        r.close()
        # names are not the route's name; character references decoded
        assert r.name == "Test route"
        assert got == [(526700000, -7300000, "Caf\u00e9 & cake", 4),
                       (526710000, -7200000, "Water tap", 3),
                       (526720000, -7100000, "", 0)]


def test_character_references():
    assert gpx._unescape("A &#38; B &#x263A; &amp;lt;") == "A & B \u263a &lt;"
    assert gpx._unescape("&#xZZ; &#55296;") == "&#xZZ; ?"


def test_wpt_kinds():
    assert gpx.wpt_kind("Drinking Water") == 3
    assert gpx.wpt_kind("Restroom") == 39
    assert gpx.wpt_kind("Summit") == 1
    assert gpx.wpt_kind("Flag, Blue") == 0
    assert gpx.wpt_kind(None) == 0


def _fit_with_course_points(cpts):
    """A FIT course: records along a line, then course points (message 32)."""
    out = bytearray()

    def defn(local, gnum, fields):
        b = bytearray([0x40 | local, 0, 0]) + struct.pack("<H", gnum) + bytes([len(fields)])
        for num, size, base in fields:
            b += bytes([num, size, base])
        return b

    out += defn(1, 31, [(5, 6, 0x07)])
    out += bytes([1]) + b"Loop\0\0"
    out += defn(2, 20, [(0, 4, 0x85), (1, 4, 0x85)])
    for i in range(5):
        la = int(round((526675000 + 1000 * i) * (2 ** 31) / 1800000000))
        lo = int(round(-6966000 * (2 ** 31) / 1800000000))
        out += bytes([2]) + struct.pack("<ii", la, lo)
    out += defn(3, 32, [(253, 4, 0x86), (2, 4, 0x85), (3, 4, 0x85), (5, 1, 0x00),
                        (6, 16, 0x07)])
    for la_e7, lo_e7, kind, name in cpts:
        nm = name.encode()[:15]
        nm = nm + b"\0" * (16 - len(nm))
        out += bytes([3]) + struct.pack("<Iii", 0, int(round(la_e7 * (2 ** 31) / 1800000000)),
                                        int(round(lo_e7 * (2 ** 31) / 1800000000)))
        out += bytes([kind]) + nm
    hdr = struct.pack("<BBHI4sH", 14, 0x20, 2132, len(out), b".FIT", 0)
    return hdr + bytes(out) + b"\0\0"


def test_fit_course_points(tmp_path):
    p = tmp_path / "c.fit"
    p.write_bytes(_fit_with_course_points([(526680000, -6966000, 4, "Cafe"),
                                           (526690000, -6966000, 6, "Left"),
                                           (526700000, -6966000, 3, "")]))
    got = []
    pts = []
    with open(p, "rb") as f:
        name = fitcourse.read_fit(f, lambda *a: pts.append(a), lambda *w: got.append(w))
    assert name == "Loop" and len(pts) == 5
    assert [(abs(a - b) <= 1, n, k) for (a, _lo, n, k), b in
            zip(got, (526680000, 526690000, 526700000))] == \
        [(True, "Cafe", 4), (True, "Left", 6), (True, "", 3)]
    # without a callback course points are skipped as before
    with open(p, "rb") as f:
        assert fitcourse.read_fit(f, lambda *a: None) == "Loop"
    # conversion keeps places, not turns
    c = CV.Converter(str(p))
    list(c.steps())
    assert [(w[3], w[4]) for w in c.rd.wpts] == [(4, "Cafe"), (3, "")]


def test_c7r_wpts_round_trip(tmp_path):
    rd = c7r.RouteData(2)
    rd.lat[1] = 10
    rd.dist[1] = 100
    rd.meta = {"name": "r"}
    long_name = "Caf\u00e9 " + "\u00e9" * 20            # 46 bytes of UTF-8
    rd.wpts = [(526700000, -7300000, c7r.WPT_NO_DIST, 4, "Cake stop"),
               (526710000, -7200000, 1234, 3, long_name)]
    path = str(tmp_path / "w.c7r")
    c7r.write(path, rd)
    assert open(path, "rb").read() == c7r.encode(rd)
    back = c7r.read(path)
    assert back.wpts[0] == (526700000, -7300000, c7r.WPT_NO_DIST, 4, "Cake stop")
    la, lo, d, t, name = back.wpts[1]
    assert (la, lo, d, t) == (526710000, -7200000, 1234, 3)
    assert len(name.encode()) <= c7r.WPT_NAME and long_name.startswith(name)
    assert name.endswith("\u00e9")                       # cut at a whole character
    # a file without waypoints has no WPTS section (old bytes unchanged)
    rd.wpts = []
    b = c7r.encode(rd)
    assert b"WPTS" not in b and struct.unpack_from("<H", b, 6)[0] == 2


def test_convert_and_nav_hand_waypoints_to_the_map(tmp_path):
    d = tmp_path / "c706" / "routes"
    d.mkdir(parents=True)
    pts = H.walk([(90, 1500), (0, 800)])
    _gpx_with_wpts(str(d / "loop.gpx"), pts)
    store.import_source(str(tmp_path), "loop.gpx")
    rid = "loop"
    app = H.StubApp(tmp_path)
    nav = Nav(app)
    app.nav = nav
    assert nav.load(rid)
    m = app.route_marks
    assert m is not None and len(m) == 3
    assert m.names == ["Caf\u00e9 & cake", "Water tap", ""]
    assert list(m.kind) == [4, 3, 0]
    from c706.maps import proj
    assert (m.x[1], m.y[1]) == proj.world(526710000, -7200000)
    nav.unload()
    assert app.route_marks is None and app.route is None
