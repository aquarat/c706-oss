# SPDX-License-Identifier: GPL-3.0-or-later
"""The chart scale of the climb and route profile fields (decision
261228-181031-01): the step order around the automatic scale, the windows a
fixed scale shows, the 2 s label, the D / E hold on the default climb page,
the page menu choice and pages.json."""

import pytest

import test_route_helpers as H
import test_ui_helpers as UH
from test_route_store import drive, loaded

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)

from c706 import config  # noqa: E402
from c706 import input as I  # noqa: E402
from c706.ui import layouts  # noqa: E402
from c706.ui import route_view as RV  # noqa: E402

FULL = layouts.cells("2")[0]
CS = config.CLIMB_SCALES


def test_step_order_around_auto():
    # the automatic scale shows 1.7 km now: it sits between 1 and 2 km
    assert RV.step_scale(RV.AUTO, CS, 1700, -1) == 1000
    assert RV.step_scale(RV.AUTO, CS, 1700, 1) == 2000
    assert RV.step_scale(1000, CS, 1700, 1) == RV.AUTO
    assert RV.step_scale(2000, CS, 1700, -1) == RV.AUTO
    assert RV.step_scale(500, CS, 1700, -1) == 500             # clamped
    assert RV.step_scale(10000, CS, 1700, 1) == 10000
    # equal length: auto first (zoom in reaches the fixed one after it)
    assert RV.step_scale(RV.AUTO, CS, 2000, 1) == 2000
    # unknown length (no route): auto is the longest
    assert RV.step_scale(RV.AUTO, CS, None, -1) == 10000
    assert RV.step_scale(10000, CS, None, 1) == RV.AUTO
    # a scale that is not in the list counts as auto
    assert RV.step_scale(1234, CS, 1700, 1) == 2000


def view(app, sid, scale=None):
    f = {"src": sid}
    if scale is not None:
        f["scale"] = scale
    return RV.make(app, f, FULL)


def test_fixed_windows(tmp_path):
    app, nav = loaded(tmp_path)
    _p, pts, d = H.hilly_route(tmp_path, "x.gpx")
    drive(app, nav, pts, d, 3000)
    ar = nav.active
    a = ar.matcher.along
    p = view(app, "route_profile")
    assert p.window(ar) == (0.0, ar.total)
    p.set_scale(5000)
    d0, d1 = p.window(ar)
    assert abs(d0 - (a - 500)) < 1e-6 and abs(d1 - (a + 4500)) < 1e-6
    p.set_scale(100000)                        # longer than the route: all of it
    assert p.window(ar) == (0.0, ar.total)
    assert view(app, "route_profile", 777).scale == RV.AUTO      # not a profile scale
    c = view(app, "climb", 2000)
    assert c.scale == 2000 and c.scale_label() == "2.0 km"
    assert c.auto_len() == pytest.approx(ar.tracker.to_top()[0])
    assert c.scale_options()[0] == (RV.AUTO, "To the top")


def test_climb_fixed_scale_shows_past_the_top_and_label(tmp_path):
    import gfx
    app, nav = loaded(tmp_path)
    _p, pts, d = H.hilly_route(tmp_path, "x.gpx")
    app.tel.put("grade", 6.2)
    drive(app, nav, pts, d, 3000)
    app.tel.put("grade", 6.2)
    c = view(app, "climb")
    surf = gfx.Surface(320, 480)
    assert c.poll()
    c.draw(surf)
    # to the top is about 2 km: out goes to 5 km, then 10 km
    assert c.zoom(1) and c.scale == 5000
    assert c.zoom(1) and c.scale == 10000
    assert not c.zoom(1) and c.scale == 10000          # the end: label only
    assert c.poll()
    surf.fill(0x0841)
    c.draw(surf)
    H.check_golden("climb_on_half_day_10km_label", surf, FULL)
    assert not c.poll()
    app.clock.advance(RV.SCALE_HINT_MS)                # the label goes
    assert c.poll()
    surf.fill(0x0841)
    c.draw(surf)
    H.check_golden("climb_on_half_day_10km", surf, FULL)
    # back in: 5 km, then the automatic scale (the rest of the climb)
    c.zoom(-1)
    assert c.zoom(-1) and c.scale == RV.AUTO


@pytest.fixture
def app(tmp_path):
    a = UH.make_app(tmp_path)
    UH.settle(a)
    return a


def frame(app, ms=100):
    app.clock.advance(ms)
    app.frame()


def press(app, k, raw, ms=10):
    app.on_key(k, raw)
    frame(app, ms)


def climb_index(app):
    for i in range(len(app.pages_doc["pages"])):
        if app.pages_doc["pages"][i]["fields"][:1] == [{"src": "climb"}]:
            return i
    return None


def test_default_climb_page_hold_keys(app):
    i = climb_index(app)
    assert i == 3
    app.set_page(i)
    frame(app)
    pg = app.page
    assert pg.scale_cells() == [0, 1]
    c, p = pg.cells
    # D hold: in (no route: auto is the longest, so the longest fixed scale)
    press(app, I.KEY_D, I.RAW_LONG)
    assert c.scale == 10000 and p.scale == 100000
    press(app, I.KEY_D, I.RAW_LONG)            # a repeat within 450 ms: no step
    assert c.scale == 10000
    app.clock.advance(500)
    press(app, I.KEY_D, I.RAW_LONG)
    assert c.scale == 5000 and p.scale == 50000
    press(app, I.KEY_D, I.RAW_LONG_RELEASE)
    assert app.page_index == i                 # holds do not change the page
    press(app, I.KEY_E, I.RAW_LONG)            # E hold: out
    press(app, I.KEY_E, I.RAW_LONG_RELEASE)
    assert c.scale == 10000 and p.scale == 100000
    press(app, I.KEY_D, I.RAW_CLICK)           # a click still pages
    assert app.page_index == i + 1
    f = config.load_pages(app.root)["pages"][i]["fields"]
    assert f == [{"src": "climb", "scale": 10000}, {"src": "route_profile", "scale": 100000}]
    # the scale comes back with the rebuilt page
    app.build_pages()
    assert app.pages[i].cells[0].scale == 10000
    # back to the automatic scale: removed from pages.json
    app.set_page(i)
    app.clock.advance(500)
    press(app, I.KEY_E, I.RAW_LONG)
    press(app, I.KEY_E, I.RAW_LONG_RELEASE)
    assert app.page.cells[0].scale == RV.AUTO
    app.set_page(0)
    assert config.load_pages(app.root)["pages"][i]["fields"][0] == {"src": "climb"}


def test_hold_elsewhere_and_menu(app):
    app.set_page(0)
    frame(app)
    press(app, I.KEY_D, I.RAW_LONG)
    press(app, I.KEY_D, I.RAW_LONG_RELEASE)
    assert app.page_index == 0                 # no chart: a hold does nothing
    i = climb_index(app)
    app.set_page(i)
    frame(app)
    items = dict((it.label, it) for it in app.page.menu_items())
    it = items["Climb scale"]
    assert [o[1] for o in it.options] == ["To the top", "500 m", "1.0 km", "2.0 km", "5.0 km",
                                          "10.0 km"]
    it.put(2000)
    assert it.get() == 2000 and app.page.cells[0].scale == 2000
    assert config.load_pages(app.root)["pages"][i]["fields"][0] == {"src": "climb", "scale": 2000}
    assert [o[1] for o in items["Profile scale"].options][0] == "Whole route"
