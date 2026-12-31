# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for the navigation core: run by
tests/test_build_mpunix.py under the unix port (plain asserts, no pytest;
32-bit floats), over the port's native `c7route` module. A destination is
found on the Oakham pack, previewed, followed along the found route with
its cues and arrival, a detour off the route recomputes it, a place outside
every pack gets a straight line, the destination is kept over a restart
and offered, names are cut at a character, banners use the rider's units
(c706.route.guide, c706.route.computed, c706.routing.line)."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")
try:
    import c7route
except ImportError:                     # CPython: the host twin
    sys.path.append(_root + "/sim/hostmods")
    import c7route

import os  # noqa: E402

from c706 import compat  # noqa: E402
from c706.compat import ManualClock  # noqa: E402
from c706.route.nav import Nav  # noqa: E402
from c706.routing import line as LN  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402

WORK = "build/mpy-nav"
PACK = _root + "/tests/data/routing/oakham.c7n"
HOME = (526830000, -7400000)
PARK = (526600000, -7200000)


class Ride:
    state = "running"

    def get(self, k):
        return None


class Settings:
    def __init__(self):
        self.v = {"climb_auto": False, "climb_size": "all"}

    def get(self, k):
        return self.v[k]


class App:
    def __init__(self, root):
        self.root = root
        self.clock = ManualClock(utc=1767261600, ticks=1000)
        self.tel = Telemetry(self.clock)
        self.ride = Ride()
        self.settings = Settings()
        self.route = None
        self.route_marks = None
        self.detour = None
        self.pages = []
        self.pages_doc = {"pages": []}
        self.page_index = 0
        self.stack = []
        self.popup = None
        self.powered_off = False
        self.alerts = []

    def alert(self, key, title, text="", kind="alert", persistent=False, sound=None):
        self.alerts.append((key, title, text, sound))

    def clear_alert(self, key):
        pass

    def notify(self, title, text="", timeout_ms=6000):
        pass

    def set_page(self, i):
        self.page_index = i


def _root_dir(name, pack=True):
    root = WORK + "/" + name
    compat.makedirs(root + "/c706/maps")
    for d in ("/c706/routes/nav.json", "/c706/maps/oakham.c7n"):
        try:
            os.remove(root + d)
        except OSError:
            pass
    if pack:
        src = open(PACK, "rb")
        dst = open(root + "/c706/maps/oakham.c7n", "wb")
        while True:
            b = src.read(8192)
            if not b:
                break
            dst.write(b)
        src.close()
        dst.close()
    return root


def _fix(app, la, lo, speed=6.0):
    app.tel.put("lat", la / 1e7)
    app.tel.put("lon", lo / 1e7)
    app.tel.put("speed", speed)


def _step(app, nav, la, lo, speed=6.0, n=1):
    for _ in range(n):
        _fix(app, la, lo, speed)
        nav.step()
        app.clock.advance(1000)


def _ride(app, nav, line, d0, d1, v=6.0):
    d = d0
    la = lo = None
    while d <= d1:
        x, y = line.point_at(d)
        la, lo = LN.lat_e7(y), LN.lon_e7(x)
        _step(app, nav, la, lo, v)
        d += v
    return la, lo


def test_destination_preview_follow_arrive():
    app = App(_root_dir("follow"))
    app.nav = nav = Nav(app)
    g = nav.guide
    _fix(app, HOME[0], HOME[1])
    assert g.goto(PARK[0], PARK[1], "Park") == "preview"
    plan = g.plan
    assert not plan.crow and 3800 < plan.dist_m < 4300
    assert plan.summary.profile is not None and len(plan.route.cues) >= 4
    assert g.go() and g.state == "following" and nav.active.computed
    ar = nav.active
    assert app.route is ar.path and len(ar.path) == ar.n
    # the float32 line agrees with the edges' lengths to 1 %
    assert abs(ar.total - plan.summary.length_m) < 0.01 * ar.total
    _ride(app, nav, ar.line, 0.0, 800.0)
    assert ar.matcher.state == "on" and abs(ar.matcher.along - 800) < 20
    tel = app.tel
    assert abs(tel.get("route_left") - (ar.total - ar.matcher.along)) < 1
    assert tel.get("route_off") < 15 and tel.get("route_next") is not None
    assert tel.get("route_turn") and tel.get("dest_dist") > 1000
    assert tel.get("route_eta") is not None
    assert [a for a in app.alerts if a[0] == "turn"]
    _ride(app, nav, ar.line, 806.0, ar.total - 2.0)
    assert ("nav_arrived", "Arrived", "Park", "nav_arrive") in app.alerts
    assert g.state == "idle" and nav.active is None and app.route is None


def test_leaving_the_route_recomputes_it():
    app = App(_root_dir("reroute"))
    app.nav = nav = Nav(app)
    g = nav.guide
    _fix(app, HOME[0], HOME[1])
    g.goto(PARK[0], PARK[1], "Park")
    g.go()
    ar = nav.active
    _ride(app, nav, ar.line, 0.0, 600.0)
    # about 120 m to the left of the route at 700 m
    x, y = ar.line.point_at(700.0)
    x2, y2 = ar.line.point_at(730.0)
    nrm = c7route.norm(x2 - x, y2 - y) or 1
    la = LN.lat_e7(y + (x2 - x) * 2650 // nrm)
    lo = LN.lon_e7(x - (y2 - y) * 2650 // nrm)
    n0 = g.searches
    _step(app, nav, la, lo, 6.0, n=18)
    assert g.searches == n0 + 1 and nav.active is not ar and g.state == "following"
    assert [a for a in app.alerts if a[1] == "Route updated"]


def test_straight_line_and_restart():
    root = _root_dir("crow", pack=False)
    app = App(root)
    app.nav = nav = Nav(app)
    g = nav.guide
    _fix(app, HOME[0], HOME[1])
    assert g.goto(PARK[0], PARK[1], "Park") == "preview" and g.plan.crow
    g.go()
    _step(app, nav, HOME[0], HOME[1])
    left = app.tel.get("route_left")
    assert 2850 < left < 2950 and 140 < app.tel.get("dest_bearing") < 160
    assert app.detour is not None and len(app.detour) == 2
    # the same storage again: the destination is kept and offered, and
    # followed again only when the rider says so (decision 261230-161200-156)
    app2 = App(root)
    app2.nav = Nav(app2)
    g2 = app2.nav.guide
    said = []
    g2.listeners.append(lambda e, gd: said.append(e))
    assert g2.state == "idle" and g2.kept.name == "Park" and g2.recent[0]["name"] == "Park"
    _step(app2, app2.nav, HOME[0], HOME[1])
    assert g2.state == "idle" and said == ["offer"]
    assert g2.resume()
    assert g2.state == "crow" and g2.dest.name == "Park" and g2.kept is None
    g2.stop()
    assert g2.state == "idle"


def test_path_extend_is_point_by_point():
    """overlay.Path.extend_world (block-wise array copies) against
    append_world, across block borders and from a path already begun."""
    from array import array
    from c706.maps.overlay import Path, BLOCK
    for first, more in ((0, 5), (0, BLOCK), (300, BLOCK + 40), (BLOCK - 1, 2 * BLOCK + 3)):
        a = Path()
        b = Path()
        vals = array("i", [0] * (2 * more))
        for i in range(first):
            a.append_world(1000 + i, -i)
            b.append_world(1000 + i, -i)
        for i in range(more):
            vals[2 * i] = 7 * i - 300
            vals[2 * i + 1] = 100000 + i * i
            b.append_world(vals[2 * i], vals[2 * i + 1])
        a.extend_world(vals)
        assert len(a) == len(b) == first + more
        assert len(a.pts.blocks) == len(b.pts.blocks)
        for k in range(len(a.pts.blocks)):
            assert a.pts.blocks[k] == b.pts.blocks[k], (first, more, k)
    # a path with thinned copies takes the points one by one
    a = Path()
    a.append_world(0, 0)
    a.append_world(5000, 0)
    a.thinned(14)
    a.extend_world(array("i", [9000, 0, 9000, 4000]))
    assert len(a) == 4 and a.pts[-2] == 9000 and a.pts[-1] == 4000


def test_names_times_and_banner_distances():
    """The review fixes that depend on string and float behaviour (fable
    review 261230 nav-6, nav-7, nav-11): UTF-8 cut at a character, a damaged
    time, feet and miles."""
    from c706.route import guide as G
    assert compat.clip_text("abcdef", 4, 80) == "abcd"
    e = "\u6771"                                   # three bytes
    assert compat.clip_text(e * 48, 48, 80) == e * 26
    assert compat.clip_text("ab" + e * 3, 48, 6) == "ab" + e
    assert compat.clip_text("\u00e9" * 5, 48, 5) == "\u00e9" * 2
    assert G.clip_name(e * 48) == e * 26 and len(G.clip_name(e * 48).encode()) == 78
    assert G.clip_name(None) == "" and G.clip_name("A" * 60) == "A" * 48
    assert G._time("x") == 0 and G._time(-5) == 0 and G._time(None) == 0
    assert G._time(1798588800) == 1798588800 and G._time(True) == 0
    assert G.dist_text(100.0, True) == "350 ft" and G.dist_text(300.0, True) == "1000 ft"
    assert G.dist_text(5000.0, True) == "3.1 mi" and G.dist_text(104.0) == "100 m"


def test_navigation_log_lines():
    """c706.route.navlog under MicroPython: the "nav: ..." lines of a
    destination, an off-route episode with its re-route, and a cancel, built
    with the port's string formatting and 32-bit floats; no name in them."""
    from c706.route import navlog
    app = App(_root_dir("navlog"))
    app.nav = nav = Nav(app)
    g = nav.guide
    lines = []
    lg = navlog.attach(app, lines.append)
    assert lg is not None and navlog.attach(app) is lg and g.log is lg
    _fix(app, HOME[0], HOME[1])
    assert g.goto(PARK[0], PARK[1], "Heron Yard", False, "map") == "preview"
    assert lines[0] == "nav: destination set by a long tap on the map"
    assert lines[1] == "nav: search started"
    st = g.last_stats
    assert lines[2] == "nav: search finished in 0 ms, %d settled, %d KB, 4 km" % (
        st["settled"], navlog.used_kb(st)), lines[2]
    assert lines[3] == "nav: preview ready: route, 4 km" and len(lines) == 4
    g.go()
    assert lines[4] == "nav: go from the preview, following the route"
    ar = nav.active
    _ride(app, nav, ar.line, 0.0, 600.0)
    assert len(lines) == 5
    x, y = ar.line.point_at(700.0)
    x2, y2 = ar.line.point_at(730.0)
    nrm = c7route.norm(x2 - x, y2 - y) or 1
    la = LN.lat_e7(y + (x2 - x) * 2650 // nrm)
    lo = LN.lon_e7(x - (y2 - y) * 2650 // nrm)
    _step(app, nav, la, lo, 6.0, n=18)
    assert lines[5] == "nav: off the route to the destination"
    assert lines[6].startswith("nav: re-route 1 found in 0 ms, ") and \
        lines[6].endswith(" km, next not before 20 s"), lines[6]
    g.cancel("phone")
    assert lines[7] == "nav: guidance stopped by the phone"
    assert lines[8].startswith("nav: off-route episode over after ")
    assert len(lines) == 9 and g.listener_error is None
    for ln in lines:
        assert "Heron" not in ln and len(ln) <= 100
    # the cap
    lg.n = navlog.CAP
    g.goto(PARK[0], PARK[1], "Heron Yard", False, "phone")
    assert lines[9] == "nav: %d lines logged, no more until the next ride starts" % navlog.CAP
    assert len(lines) == 10 and lg.skipped == 4      # set, started, finished, preview
    lg.ride("start", None)
    assert lines[10] == "nav: 4 lines were not logged" and lg.n == 1
