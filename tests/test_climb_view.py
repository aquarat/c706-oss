# SPDX-License-Identifier: GPL-3.0-or-later
"""Route profile and climb fields: modes per cell size on every layout,
goldens (tests/golden/route/) for the profile (full, graph, text, day and
night, no route) and the climb field (on a climb, before one, the live climb
without a route, none), redraw only on change, the page and editor wiring,
and the time to draw a full profile."""

import time

import pytest

import test_route_helpers as H
from test_route_store import drive, loaded

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)

from c706.ui import layouts  # noqa: E402
from c706.ui import route_view as RV  # noqa: E402

RECTS = {
    "full": layouts.cells("1")[0],        # 320 x 448
    "half": layouts.cells("2")[0],        # 320 x 223 (full mode too)
    "graph": layouts.cells("6")[0],       # 159 x 148
    "strip": layouts.map_cells(1)[0],     # map strip, full width
    "text": layouts.cells("10")[0],       # 159 x 88
}


def render(app, rect, sid):
    import gfx
    surf = gfx.Surface(320, 480)
    surf.fill(0x0841)
    v = RV.make(app, {"src": sid}, rect)
    v.poll()
    v.draw(surf)
    return surf, v


def at(tmp_path, dist, theme="day", units="metric"):
    app, nav = loaded(tmp_path)
    app.theme = __import__("c706.ui.theme", fromlist=["get"]).get(theme)
    app.profile.units = units
    _p, pts, d = H.hilly_route(tmp_path, "x.gpx")
    app.tel.put("grade", 6.2)
    drive(app, nav, pts, d, dist)
    app.tel.put("grade", 6.2)
    return app, nav


def test_modes_on_every_layout():
    want = {"1": "full", "2": "full", "3": "graph", "4": "graph", "6": "graph",
            "8": "graph", "10": "text"}
    for name, m in want.items():
        for r in layouts.cells(name):
            assert RV.mode_for(r[2], r[3]) == m, (name, r)
    top, low_l, low_r = layouts.cells("3t")
    assert RV.mode_for(top[2], top[3]) == "full" and RV.mode_for(low_l[2], low_l[3]) == "graph"
    assert RV.mode_for(320, 96) == "graph" and RV.mode_for(106, 96) == "text"
    assert RV.mode_for(80, 40) is None and not RV.fits("climb", 89, 100)


@pytest.mark.parametrize("theme", ["day", "night"])
def test_profile_goldens(tmp_path, theme):
    app, nav = at(tmp_path, 3000, theme)
    for name, rect in RECTS.items():
        surf, v = render(app, rect, "route_profile")
        H.check_golden("profile_%s_%s" % (name, theme), surf, rect)
    assert v.text.endswith("km")


@pytest.mark.parametrize("theme", ["day", "night"])
def test_climb_goldens_on_a_climb(tmp_path, theme):
    app, nav = at(tmp_path, 3000, theme)
    for name, rect in RECTS.items():
        surf, v = render(app, rect, "climb")
        H.check_golden("climb_on_%s_%s" % (name, theme), surf, rect)
    assert v.text == "Climb 1/2"


def test_climb_next_imperial_and_none(tmp_path):
    app, nav = at(tmp_path, 1000, units="imperial")
    surf, v = render(app, RECTS["full"], "climb")
    H.check_golden("climb_next_full_day_imperial", surf, RECTS["full"])
    assert v.text.startswith("Next climb in")
    drive(app, nav, *H.hilly_route(tmp_path, "y.gpx")[1:], 11000, start=1008)
    surf, v = render(app, RECTS["graph"], "climb")
    assert v.text == "No more climbs"


def test_live_climb_and_no_route(tmp_path):
    app = H.StubApp(tmp_path)
    from c706.route.nav import Nav
    app.nav = Nav(app)
    for name, rect in (("full", RECTS["full"]), ("text", RECTS["text"])):
        surf, v = render(app, rect, "route_profile")
        H.check_golden("profile_noroute_%s" % name, surf, rect)
    lv = app.nav.live
    f = H.profile_fn([(500, 0), (1500, 7)])
    d = 0.0
    while d < 1500:
        lv.feed(d, f(d))
        d += 7.0
    app.tel.put("grade", 7.0)
    assert lv.on
    surf, v = render(app, RECTS["full"], "climb")
    H.check_golden("climb_live_full_day", surf, RECTS["full"])
    assert v.text == "Climbing"
    app.nav.live.reset()
    surf, v = render(app, RECTS["graph"], "climb")
    assert v.text == "No climb"


def test_redraw_only_on_change(tmp_path):
    app, nav = at(tmp_path, 3000)
    import gfx
    surf = gfx.Surface(320, 480)
    v = RV.make(app, {"src": "route_profile"}, RECTS["full"])
    c = RV.make(app, {"src": "climb"}, RECTS["half"])
    for x in (v, c):
        assert x.poll()
        x.draw(surf)
        assert not x.poll()
    nav.tick()                                   # same position: nothing changed
    assert not v.poll() and not c.poll()
    _p, pts, d = H.hilly_route(tmp_path, "z.gpx")
    drive(app, nav, pts, d, 3100, start=3008)
    assert v.poll() and c.poll()


def test_inside_data_page_and_editor(tmp_path):
    from c706.ui.pages.data import make_cell
    app, nav = at(tmp_path, 3000)
    assert isinstance(make_cell(app, {"src": "route_profile"}, RECTS["full"]), RV.ProfileView)
    assert isinstance(make_cell(app, {"src": "climb"}, RECTS["full"]), RV.ClimbView)
    from c706.telemetry.sources import SOURCES
    for sid in ("route_profile", "climb", "asc_to_go", "climb_to_top", "climb_asc_to_top"):
        assert SOURCES[sid].category == "Navigation"


def test_profile_render_time(tmp_path):
    app, nav = at(tmp_path, 3000)
    import gfx
    surf = gfx.Surface(320, 480)
    v = RV.make(app, {"src": "route_profile"}, RECTS["full"])
    n = 20
    t0 = time.perf_counter()
    for _ in range(n):
        v.draw(surf)
    ms = (time.perf_counter() - t0) * 1000 / n
    assert ms < 50, ms
    print("profile full draw: %.2f ms (CPython)" % ms)
