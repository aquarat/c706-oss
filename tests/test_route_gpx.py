# SPDX-License-Identifier: GPL-3.0-or-later
"""Route readers: GPX (streamed in chunks of any size, attribute forms,
namespaces, comments, CDATA, route vs track points, UTF-8 split across
chunks) and FIT courses (definitions, both byte orders, compressed
timestamps, developer fields), and exact decimal coordinates."""

import struct

import pytest

import test_route_helpers as H

from c706.route import fitcourse, geo, gpx


def parse(text, chunk=None):
    pts = []

    def on(a, b, c):
        if a is None:
            pts.clear()
        else:
            pts.append((a, b, c))
    r = gpx.GpxReader(on)
    data = text.encode() if isinstance(text, str) else text
    if chunk is None:
        r.feed(data)
    else:
        for i in range(0, len(data), chunk):
            r.feed(data[i:i + chunk])
    r.close()
    return r, pts


def test_parse_e7_exact():
    assert geo.parse_e7("52.6675") == 526675000
    assert geo.parse_e7("-0.72012344") == -7201234
    assert geo.parse_e7("-0.72012345") == -7201235
    assert geo.parse_e7("+0.5") == 5000000
    assert geo.parse_e7("12") == 120000000
    assert geo.parse_e7("-0.00000004") == 0
    assert geo.parse_e7("1e-3") == 10000
    with pytest.raises(ValueError):
        geo.parse_e7("12.3x")
    assert geo.parse_e7(".5") == 5000000
    assert geo.parse_e7("5.") == 50000000


@pytest.mark.parametrize("text", ["", " ", "-", "+", ".", "-."])
def test_parse_e7_refuses_an_empty_coordinate(text):
    """External review 261230 finding 16b: no number is no position, not 0."""
    with pytest.raises(ValueError):
        geo.parse_e7(text)


SAMPLE = """<?xml version="1.0"?>
<!-- a comment with <trkpt lat="9" lon="9"/> inside -->
<gpx:gpx xmlns:gpx="http://www.topografix.com/GPX/1/1">
<gpx:metadata><gpx:name><![CDATA[Ride & <fun>]]></gpx:name></gpx:metadata>
<gpx:wpt lat="1" lon="1"><gpx:name>Waypoint</gpx:name></gpx:wpt>
<gpx:trk><gpx:name>ignored</gpx:name><gpx:trkseg>
<gpx:trkpt lon='-0.6966' lat='52.6675'><gpx:ele>101.5</gpx:ele><gpx:time>x</gpx:time></gpx:trkpt>
<gpx:trkpt
   lat="52.6676"  lon = "-0.6965" ><gpx:ele> 102 </gpx:ele></gpx:trkpt>
<gpx:trkpt lat="52.6677" lon="-0.6964"/>
</gpx:trkseg></gpx:trk></gpx:gpx>
"""


@pytest.mark.parametrize("chunk", [None, 1, 2, 3, 7, 64])
def test_gpx_any_chunking(chunk):
    r, pts = parse(SAMPLE, chunk)
    assert pts == [(526675000, -6966000, 101.5), (526676000, -6965000, 102.0),
                   (526677000, -6964000, None)]
    assert r.name == "Ride & <fun>" and r.kind == "trk" and r.errors == 0


def test_track_points_win_over_route_points():
    t = ('<gpx><rte><rtept lat="1" lon="1"/><rtept lat="2" lon="2"/></rte>'
         '<trk><trkseg><trkpt lat="3" lon="3"/></trkseg></trk>'
         '<rte><rtept lat="4" lon="4"/></rte></gpx>')
    r, pts = parse(t)
    assert pts == [(30000000, 30000000, None)] and r.kind == "trk"
    r, pts = parse('<gpx><rte><name>R</name><rtept lat="1" lon="2"/></rte></gpx>')
    assert pts == [(10000000, 20000000, None)] and r.kind == "rte" and r.name == "R"


def test_utf8_split_across_chunks():
    t = '<gpx><trk><name>Col de l\u2019\u00c9pine \U0001F6B2</name><trkseg><trkpt lat="1" lon="1"/></trkseg></trk></gpx>'
    for chunk in (1, 2, 3, 5):
        r, pts = parse(t.encode("utf-8"), chunk)
        assert r.name == "Col de l\u2019\u00c9pine \U0001F6B2" and len(pts) == 1


def test_bad_points_are_counted_not_fatal():
    r, pts = parse('<gpx><trk><trkseg><trkpt lat="x" lon="1"/><trkpt lat="95" lon="1"/>'
                   '<trkpt lat="1" lon="1"><ele>high</ele></trkpt></trkseg></trk></gpx>')
    assert pts == [(10000000, 10000000, None)] and r.errors == 3


def test_generated_route_round_trips():
    pts = H.walk([(45, 500), ("arc", 45, 90, 100)])
    r, got = parse(H.gpx_text(pts, [100.0 + i for i in range(len(pts))]), 100)
    assert [(a, b) for a, b, c in got] == pts and got[-1][2] == 100.0 + len(pts) - 1


# ---- FIT --------------------------------------------------------------------------

def fit_file(points, name="Course", big=False, dev=False, compressed=False):
    """A FIT course: file_id, course (name), records (lat, lon, alt, dist)."""
    e = ">" if big else "<"
    out = bytearray()

    def defn(local, gnum, fields, devf=()):
        hdr = 0x40 | local | (0x20 if devf else 0)
        b = bytearray([hdr, 0, 1 if big else 0]) + struct.pack(e + "H", gnum) + bytes([len(fields)])
        for num, size, base in fields:
            b += bytes([num, size, base])
        if devf:
            b += bytes([len(devf)])
            for num, size, idx in devf:
                b += bytes([num, size, idx])
        return b

    out += defn(0, 0, [(0, 1, 0x00)])
    out += bytes([0, 6])                       # file_id: type course
    nm = name.encode() + b"\0"
    out += defn(1, 31, [(5, len(nm), 0x07)])
    out += bytes([1]) + nm
    rec = [(253, 4, 0x86), (0, 4, 0x85), (1, 4, 0x85), (2, 2, 0x84), (5, 4, 0x86)]
    out += defn(2, 20, rec, [(0, 3, 0)] if dev else ())
    out += defn(3, 21, [(0, 1, 0x00), (1, 1, 0x00)])     # an event message: skipped
    out += bytes([3, 0, 0])
    for i, (la, lo, alt, dist) in enumerate(points):
        sc_la = int(round(la * (2 ** 31) / 1800000000))
        sc_lo = int(round(lo * (2 ** 31) / 1800000000))
        a = 0xFFFF if alt is None else int(round((alt + 500) * 5))
        body = struct.pack(e + "IiiHI", 1000 + i, sc_la, sc_lo, a, int(dist * 100))
        if compressed and i > 0:
            out += bytes([0x80 | (2 << 5) | (i & 31)]) + body
        else:
            out += bytes([2]) + body
        if dev:
            out += b"\x01\x02\x03"
    hdr = struct.pack("<BBHI4sH", 14, 0x20, 2132, len(out), b".FIT", 0)
    return hdr + bytes(out) + b"\0\0"


@pytest.mark.parametrize("big,dev,comp", [(False, False, False), (True, False, False),
                                          (False, True, True)])
def test_fit_course(tmp_path, big, dev, comp):
    pts = [(526675000, -6966000, 101.2, 0.0), (526676000, -6965000, None, 13.7),
           (-339000000, 1844000000 - 3600000000, 5.0, 20.0)]
    p = tmp_path / "c.fit"
    p.write_bytes(fit_file(pts, "Hill loop", big, dev, comp))
    got = []
    with open(p, "rb") as f:
        name = fitcourse.read_fit(f, lambda a, b, c, d: got.append((a, b, c, d)))
    assert name == "Hill loop"
    assert len(got) == 3
    for (la, lo, alt, dist), (ga, gb, gc, gd) in zip(pts, got):
        assert abs(ga - la) <= 1 and abs(gb - lo) <= 1
        assert (gc is None) == (alt is None) and (alt is None or abs(gc - alt) < 0.11)
        assert abs(gd - dist) < 0.01


def test_fit_errors(tmp_path):
    p = tmp_path / "x.fit"
    p.write_bytes(b"not a fit file at all")
    with open(p, "rb") as f, pytest.raises(fitcourse.FitError):
        fitcourse.read_fit(f, lambda *a: None)
    b = fit_file([(1, 1, 1.0, 0.0)] * 3)
    p.write_bytes(b[:len(b) - 12])
    with open(p, "rb") as f, pytest.raises(fitcourse.FitError, match="truncated"):
        fitcourse.read_fit(f, lambda *a: None)
