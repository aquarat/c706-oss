# SPDX-License-Identifier: GPL-3.0-or-later
"""GPX / FIT -> .c7r conversion: distances, simplification within its
tolerance (climb starts and tops kept), elevation from the file or from a
DEM pack (or none), climbs in CLMB, META totals, errors, and the command
line tool tools/route.py."""

import os
import subprocess
import sys

import pytest

import test_route_helpers as H
import test_dem_pack as DP

from c706.dem.pack import DemPack, DemSet
from c706.route import c7r, convert as CV, geo


def test_gpx_with_elevation(tmp_path):
    path, pts, d = H.hilly_route(tmp_path)
    c = CV.Converter(path, created=H.T0)
    progress = list(c.steps())
    assert progress[-1] == 1.0 and all(0.0 <= p <= 1.0 for p in progress)
    rd = c.rd
    m = rd.meta
    assert m["name"] == "Test route" and m["source"] == "gpx" and m["elevation"] == "source"
    assert abs(m["distance_m"] - d[-1]) < 2 and m["created"] == H.T0
    assert abs(m["ascent_m"] - (180 + 96)) < 10 and m["cues_quality"] == "none"
    assert rd.n < len(pts) / 3                       # straight parts thinned
    assert rd.dist[-1] == int(d[-1] * 10 + 0.5) and rd.lat[0] == pts[0][0]
    # every original point lies within the tolerance of the simplified line
    L = geo.Local(pts[0][0], pts[0][1])
    xs = [(L.x(rd.lon[i]), L.y(rd.lat[i])) for i in range(rd.n)]
    worst = 0.0
    k = 0
    for la, lo in pts:
        px, py = L.x(lo), L.y(la)
        best = 1e9
        for j in range(max(0, k - 3), min(rd.n - 1, k + 40)):
            ax, ay = xs[j]
            bx, by = xs[j + 1]
            dx, dy = bx - ax, by - ay
            t = max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / (dx * dx + dy * dy or 1)))
            e = ((px - ax - t * dx) ** 2 + (py - ay - t * dy) ** 2) ** 0.5
            if e < best:
                best = e
                kk = j
        k = kk
        worst = max(worst, best)
    assert worst <= CV.TOLERANCE_M + 0.05
    # climbs: 3 km at 6 % and 1.2 km at 8 %, their ends are route points
    assert len(rd.climbs) == 2
    (a0, b0, g0, avg0, mx0, cat0), (a1, b1, g1, avg1, mx1, cat1) = rd.climbs
    assert abs(rd.dist[a0] / 10 - 2000) < 100 and abs(rd.dist[b0] / 10 - 5000) < 100
    assert abs(g0 / 10 - 180) < 6 and abs(avg0 - 60) <= 3 and cat0 == 2
    assert abs(avg1 - 80) <= 8 and abs(rd.dist[b1] / 10 - 7200) < 100   # smoothed corners


def test_gpx_without_elevation_uses_the_dem(tmp_path):
    out, _r = DP.make(tmp_path, H.gentle, bbox=(-0.72, 52.64, -0.55, 52.72))
    path, pts, d = H.hilly_route(tmp_path, with_ele=False)
    dem = DemSet([DemPack(out)])
    rd = CV.convert(path, str(tmp_path / "r.c7r"), dem)
    assert rd.meta["elevation"] == "dem" and rd.has_elevation()
    # elevations follow the terrain under the route (smoothed)
    errs = []
    for i in range(0, rd.n, 5):
        errs.append(abs(rd.elevation(i) - H.gentle(rd.lat[i] * 1e-7, rd.lon[i] * 1e-7)))
    assert sum(errs) / len(errs) < 3.0
    back = c7r.read(str(tmp_path / "r.c7r"))
    assert back.meta == rd.meta and list(back.ele) == list(rd.ele)


def test_no_elevation_anywhere(tmp_path):
    path, pts, d = H.hilly_route(tmp_path, with_ele=False)
    rd = CV.convert(path)
    assert rd.meta["elevation"] == "none" and not rd.has_elevation() and rd.climbs == []
    assert rd.meta["ascent_m"] == 0


def test_route_points_and_fit_course(tmp_path):
    import test_route_gpx as G
    pts = H.walk([(0, 3000)])
    p = H.write_gpx(str(tmp_path / "rte.gpx"), pts, kind="rte")
    assert CV.convert(p).n == 2                     # a straight line: two points
    fp = tmp_path / "c.fit"
    d = H.cumdist(pts)
    fp.write_bytes(G.fit_file([(la, lo, 50.0 + i * 0.1, d[i]) for i, (la, lo) in
                               enumerate(pts)], "FIT course"))
    rd = CV.convert(str(fp))
    assert rd.meta["name"] == "FIT course" and rd.meta["source"] == "fit"
    assert abs(rd.meta["distance_m"] - 3000) < 5 and rd.meta["elevation"] == "source"


def test_errors(tmp_path):
    p = tmp_path / "empty.gpx"
    p.write_text("<gpx></gpx>")
    with pytest.raises(CV.ConvertError, match="no route points"):
        CV.convert(str(p))
    p.write_text('<gpx><trk><trkseg><trkpt lat="1" lon="1"/><trkpt lat="1" lon="1.00001"/>'
                 '</trkseg></trk></gpx>')
    with pytest.raises(CV.ConvertError, match="shorter"):
        CV.convert(str(p))
    with pytest.raises(CV.ConvertError):
        CV.convert(str(tmp_path / "missing.gpx"))


def test_repeated_and_dense_points(tmp_path):
    pts = H.walk([(30, 2000)], spacing=0.4)          # 0.4 m apart: dropped to >= 1 m
    p = H.write_gpx(str(tmp_path / "dense.gpx"), pts + pts[-1:] * 5)
    c = CV.Converter(p)
    for _ in c.steps():
        pass
    assert c.raw_points < len(pts) / 2 and c.rd.n == 2


def test_tool_route_py(tmp_path):
    path, pts, d = H.hilly_route(tmp_path)
    out = str(tmp_path / "hills.c7r")
    r = subprocess.run([sys.executable, os.path.join(H.ROOT, "tools", "route.py"), "convert",
                        path, "-o", out], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "2 climbs" in r.stdout
    r = subprocess.run([sys.executable, os.path.join(H.ROOT, "tools", "route.py"), "info", out],
                       capture_output=True, text=True)
    assert r.returncode == 0 and "Climb 1" in r.stdout
