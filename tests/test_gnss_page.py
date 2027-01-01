# SPDX-License-Identifier: GPL-3.0-or-later
"""The GNSS page (c706.ui.pages.gnss, decision 261231-195): goldens of the
view (open sky with GST, urban canyon single band, searching, HDOP estimate,
stale, colour-vision palettes, heading up and imperial), the page on the app
(pages.json, the page editor, the page menu), header texts, the accuracy box,
redraw rules and allocation, and nothing drawn outside the page."""

import pytest

import test_gnss_helpers as H

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)

from c706 import config  # noqa: E402
from c706.devices import gnss as G  # noqa: E402
from c706.ui import layouts  # noqa: E402
from c706.ui import palette as PAL  # noqa: E402
from c706.ui import theme as T  # noqa: E402
from c706.ui.pages import gnss as P  # noqa: E402

RECT = (0, layouts.CONTENT_Y, layouts.SCREEN_W, layouts.CONTENT_H)


@pytest.fixture(autouse=True)
def standard_palette():
    yield
    PAL.select("standard")


def render(app, cfg=None, h=layouts.CONTENT_H):
    import gfx
    surf = gfx.Surface(320, 480)
    surf.fill(0x0841)
    v = P.GnssPageView(app, cfg or {"type": "gnss"}, layouts.CONTENT_Y, h)
    v.poll()
    v.draw(surf)
    return surf, v


@pytest.mark.parametrize("theme", ["day", "night"])
@pytest.mark.parametrize("scen", ["good", "poor", "nofix"])
def test_goldens(theme, scen):
    rig = H.scenario(scen)
    surf, v = render(H.StubApp(rig, theme))
    H.check_golden("page_%s_%s" % (scen, theme), surf, RECT)
    assert v.text == ("No fix" if scen == "nofix" else "3D")


def test_hdop_estimate_heading_up_imperial_golden():
    rig = H.Rig(fix_delay_s=24.0, gst=False)
    rig.step(40)
    app = H.StubApp(rig, "day", units="imperial")
    rig.tel.put("heading", 120.0)
    surf, v = render(app, {"type": "gnss", "orient": "heading"})
    assert rig.dev.acc_method == "HDOP" and v.heading_up
    t, a, b = v.acc_texts(rig.dev)
    assert t.endswith(" ft") and (a, b) == ("estimate", "HDOP x 3 m")
    H.check_golden("page_hdop_heading_imperial_day", surf, RECT)


@pytest.mark.parametrize("pal", ["contrast", "redgreen"])
def test_palette_goldens(pal):
    PAL.select(pal)
    rig = H.scenario("good")
    app = H.StubApp(rig, "day")
    app.theme = T.get("day", pal)
    surf, v = render(app)
    H.check_golden("page_good_day_%s" % pal, surf, RECT)
    app.theme = T.get("night", pal)
    surf, v = render(app)
    H.check_golden("page_good_night_%s" % pal, surf, RECT)


def test_stale_and_no_receiver():
    rig = H.scenario("good")
    app = H.StubApp(rig)
    rig.clock.advance(V_STALE() + 1000)
    surf, v = render(app)
    assert v.text == "No data"
    tx = v.head_texts(rig.dev)
    assert tx[2] == ("FIX FOR", "--")
    H.check_golden("page_stale_day", surf, RECT)
    surf, v = render(H.StubApp(None))
    assert v.text == "No GNSS"


def V_STALE():
    from c706.ui import gnss_view
    return gnss_view.STALE_MS


def test_header_texts():
    good = H.scenario("good")
    v = P.GnssPageView(H.StubApp(good), {"type": "gnss"}, 32, 448)
    v.poll()
    fix, sats, age, ttff = v.head_texts(good.dev)
    assert fix == ("FIX", "3D")
    assert sats == ("USED/VIEW", "%d/%d" % (good.dev.sats_used(), good.dev.sats_view))
    assert age[0] == "FIX FOR" and age[1].startswith("0:1")
    assert ttff[0] == "TTFF" and ttff[1].endswith(" s")
    nofix = H.scenario("nofix")
    v = P.GnssPageView(H.StubApp(nofix), {"type": "gnss"}, 32, 448)
    v.poll()
    t = v.head_texts(nofix.dev)
    assert t[0] == ("FIX", "No fix") and t[2][0] == "SEARCH" and t[3] == ("TTFF", "--")
    good.emu.loss = True
    good.step(3)
    v = P.GnssPageView(H.StubApp(good), {"type": "gnss"}, 32, 448)
    v.poll()
    assert v.head_texts(good.dev)[2] == ("FIX LOST", "0:02")
    assert P.mmss(None) == "--" and P.mmss(59) == "0:59" and P.mmss(3725) == "1h02"


def test_accuracy_texts_and_scale():
    rig = H.scenario("good")
    v = P.GnssPageView(H.StubApp(rig), {"type": "gnss"}, 32, 448)
    v.poll()
    t, a, b = v.acc_texts(rig.dev)
    assert rig.dev.acc_method == "GST"
    assert t.startswith("\u00b1") and t.endswith(" m") and (a, b) == ("receiver (GST)", "1 sigma")
    assert P.span_for(0.5, P.SPANS) == 1 and P.span_for(1.0, P.SPANS) == 2
    assert P.span_for(9.8, P.SPANS) == 20 and P.span_for(1e6, P.SPANS) == 5000
    nofix = H.scenario("nofix")
    v = P.GnssPageView(H.StubApp(nofix), {"type": "gnss"}, 32, 448)
    v.poll()
    assert v.acc_texts(nofix.dev) == ("\u00b1-- m", "no fix", "")


def test_ellipse_points_follow_the_orientation():
    rig = H.scenario("good")
    v = P.GnssPageView(H.StubApp(rig), {"type": "gnss"}, 32, 448)
    v._ellipse(100, 100, 40.0, 10.0, 90.0)        # major axis east-west
    xs = P._ell[0::2]
    ys = P._ell[1::2]
    assert max(xs) - min(xs) >= 78 and max(ys) - min(ys) <= 22
    v._ellipse(100, 100, 40.0, 10.0, 0.0)         # north-south
    xs = P._ell[0::2]
    ys = P._ell[1::2]
    assert max(ys) - min(ys) >= 78 and max(xs) - min(xs) <= 22


def test_redraw_rules_and_no_allocation_when_unchanged():
    import tracemalloc
    rig = H.scenario("good")
    app = H.StubApp(rig)
    surf, v = render(app)
    assert not v.poll()
    tracemalloc.start()
    a0 = tracemalloc.get_traced_memory()[0]
    for _ in range(50):
        rig.clock.advance(10)
        assert not v.poll()
    a1 = tracemalloc.get_traced_memory()[0]
    tracemalloc.stop()
    assert a1 - a0 < 512
    # a new second of the fix time: the header only
    rig.clock.advance(1000)
    assert v.poll() and v.head_only
    before = H.to_image(surf).crop((0, 32 + P.HDR_H, 320, 480)).tobytes()
    v.draw(surf)
    after = H.to_image(surf).crop((0, 32 + P.HDR_H, 320, 480)).tobytes()
    assert before == after and not v.head_only
    rig.step(1)                                   # a new epoch: everything
    assert v.poll() and not v.head_only


def test_draws_inside_the_page_at_every_height():
    import gfx
    rig = H.scenario("good")
    app = H.StubApp(rig)
    for h in (layouts.CONTENT_H, 420, 392, 360):
        surf = gfx.Surface(320, 480)
        surf.fill(0x1234)
        v = P.GnssPageView(app, {"type": "gnss"}, layouts.CONTENT_Y, h)
        v.poll()
        v.draw(surf)
        img = H.to_image(surf)
        px = img.load()
        ref = px[0, 0]
        for x in range(0, 320, 7):
            assert px[x, layouts.CONTENT_Y - 1] == ref, (h, x)
            if layouts.CONTENT_Y + h < 480:
                assert px[x, layouts.CONTENT_Y + h] == ref, (h, x)
        assert v.bs >= P.BOX_MIN
        # the three DOP lines fit on the full page and with the bars on
        if h == layouts.CONTENT_H:
            assert v.bs >= 70
        if h >= 392:
            assert v.right[3] >= P.PLOT_NEED, (h, v.right)


def test_dop_lines_with_the_bars_on(tmp_path):
    """The HR and power bars take about 44 px (as on the owner's unit): the
    charts give way and HDOP, PDOP and VDOP all show."""
    import test_ui_helpers as U
    app = U.make_app(tmp_path, pages={"version": 1, "pages": [{"type": "gnss"}]},
                     settings={"hr_bar": True, "power_bar": True})
    y, h = app.content_rect({"type": "gnss"})
    assert h < layouts.CONTENT_H
    rig = H.scenario("good")
    texts = []

    class Rec:
        def __init__(self, surf):
            self.s = surf

        def __getattr__(self, n):
            return getattr(self.s, n)

        def text(self, f, s, x, y, c):
            texts.append(s)
            return self.s.text(f, s, x, y, c)
    import gfx
    v = P.GnssPageView(H.StubApp(rig), {"type": "gnss"}, y, h)
    v.poll()
    v.draw(Rec(gfx.Surface(320, 480)))
    assert [t[:4] for t in texts if t[1:4] == "DOP"] == ["HDOP", "PDOP", "VDOP"]
    assert v.bars[3] >= 40


def test_systems_row_shows_switched_off_systems():
    rig = H.Rig(fix_delay_s=5.0)
    rig.emu.systems["GL"] = False                 # the receiver searches no GLONASS
    rig.step(12)
    rig.dev.systems = (1 << G.SYS_GPS) | (1 << G.SYS_GALILEO) | (1 << G.SYS_BEIDOU) | \
        (1 << G.SYS_QZSS)

    class Rec:
        def __init__(self, surf):
            self.s = surf
            self.texts = []

        def __getattr__(self, n):
            return getattr(self.s, n)

        def text(self, f, s, x, y, c):
            self.texts.append(s)
            return self.s.text(f, s, x, y, c)
    import gfx
    rec = Rec(gfx.Surface(320, 480))
    v = P.GnssPageView(H.StubApp(rig), {"type": "gnss"}, 32, 448)
    v.poll()
    v.draw(rec)
    assert "off" in rec.texts and "GLO" in rec.texts and "GPS" in rec.texts, rec.texts
    H.check_golden("page_glonass_off_day", rec.s, RECT)


# ---- on the app ------------------------------------------------------------------------

def _app(tmp_path, pages, theme=None):
    import test_ui_helpers as U
    return U.make_app(tmp_path, theme=theme, pages={"version": 1, "pages": pages})


def test_config_keeps_the_page_and_its_orientation():
    assert config.validate_page({"type": "gnss"}) == {"type": "gnss"}
    assert config.validate_page({"type": "gnss", "orient": "heading", "zoom": 3,
                                 "fields": [{"src": "speed"}]}) == \
        {"type": "gnss", "orient": "heading"}
    assert config.validate_page({"type": "gnss", "orient": "north"}) == {"type": "gnss"}
    assert config.validate_page({"type": "gnss", "bars": False}) == {"type": "gnss", "bars": False}
    assert config.new_page("gnss") == {"type": "gnss"}
    assert "gnss" in config.PAGE_TYPES
    # not among the default pages
    assert all(p["type"] != "gnss" for p in config.default_pages()["pages"])


def test_page_on_the_app_goldens(tmp_path):
    import test_ui_helpers as U
    for theme in ("day", "night"):
        app = _app(tmp_path / theme, [{"type": "gnss"}, {"type": "data", "layout": "1",
                                                          "fields": [{"src": "speed"}]}],
                   theme=theme)
        U.ride(app, 600)
        rig = H.scenario("good")
        app.gnss = rig.dev
        app.set_page(0)
        assert isinstance(app.page, P.GnssPage) and app.page.kind == "gnss"
        U.ride(app, 2, start=False)
        rig.dev.last_rx_ms = app.clock.ticks_ms()
        U.settle(app)
        U.check_golden("gnss_page_%s" % theme, app.hal.display.surface)
        assert app.page.view.text == "3D"


def test_page_editor_adds_the_page_and_sets_the_sky_plot(tmp_path):
    from c706.ui import pageedit
    app = _app(tmp_path, [{"type": "data", "layout": "1", "fields": [{"src": "speed"}]}])
    m = pageedit.add_page_menu(app)
    m.build()
    item = [it for it in m.items if it.label == "GNSS page"]
    assert len(item) == 1
    item[0].action(app)
    assert app.pages_doc["pages"][-1] == {"type": "gnss"}
    assert isinstance(app.pages[-1], P.GnssPage)
    assert pageedit.page_desc({"type": "gnss"}) == "GNSS"
    pm = pageedit.page_menu(app, 1)
    pm.build()
    sky = [it for it in pm.items if it.label == "Sky plot"]
    assert len(sky) == 1 and sky[0].get() == "north"
    sky[0].put("heading")
    assert app.pages_doc["pages"][1] == {"type": "gnss", "orient": "heading"}
    assert app.pages[1].view.heading_up
    sky[0].put("north")
    assert app.pages_doc["pages"][1] == {"type": "gnss"}
    # removed like any page
    rm = [it for it in pm.items if it.label.startswith("Remove")]
    assert rm


def test_page_menu_items(tmp_path):
    app = _app(tmp_path, [{"type": "gnss"}])
    app.set_page(0)
    labels = [it.label for it in app.page.menu_items()]
    assert labels[:2] == ["GNSS settings", "Edit this page"]
    from c706.ui import gnss_menu
    assert isinstance(app.page.menu_items()[0].action(app), gnss_menu.GnssMenu)


def _satellites(app):
    """Menu > GNSS > Satellites, opened as the rider does."""
    from c706.ui import gnss_menu, settings
    app.push(settings.main_menu(app))
    main = app.stack[-1]
    main.build()
    app.push([it for it in main.items if it.label == "GNSS"][0].action(app))
    m = app.stack[-1]
    assert isinstance(m, gnss_menu.GnssMenu)
    sat = m.items[0]
    assert sat.label == "Satellites" and sat.selectable()
    app.push(sat.action(app))
    return app.stack[-1]


def test_satellites_from_the_gnss_menu_golden(tmp_path):
    import test_ui_helpers as U
    from c706 import input as I
    # no GNSS page among the pages: the menu still shows the drawing
    for theme in ("day", "night"):
        app = _app(tmp_path / theme, [{"type": "data", "layout": "1", "fields": [{"src": "speed"}]}],
                   theme=theme)
        U.ride(app, 600)
        rig = H.scenario("good")
        app.gnss = rig.dev
        scr = _satellites(app)
        assert isinstance(scr, P.SatellitesScreen)
        assert app.status.title == "Satellites"
        U.ride(app, 2, start=False)
        rig.dev.last_rx_ms = app.clock.ticks_ms()
        U.settle(app)
        U.check_golden("gnss_satellites_%s" % theme, app.hal.display.surface)
        v = scr.view
        assert v.text == "3D" and not v.heading_up
        # below the title bar, to the bottom of the screen
        assert v.y == layouts.CONTENT_Y + 50 and v.y + v.h == layouts.SCREEN_H
        # GSV every fix while it shows (decision 261231-198)
        assert rig.dev._sky_shown(app.clock.ticks_ms())
        # A back to the GNSS menu, B closes every menu
        n = len(app.stack)
        assert scr.event((I.EV_KEY, I.KEY_C, I.CLICK))        # other keys do nothing
        assert len(app.stack) == n
        scr.event((I.EV_KEY, I.KEY_A, I.CLICK))
        assert len(app.stack) == n - 1
        app.push(P.SatellitesScreen(app))
        app.stack[-1].event((I.EV_SWIPE, I.SWIPE_RIGHT, 0))
        assert len(app.stack) == n - 1
        app.push(P.SatellitesScreen(app))
        app.stack[-1].event((I.EV_TAP, 20, layouts.CONTENT_Y + 20))   # the back arrow
        assert len(app.stack) == n - 1
        app.push(P.SatellitesScreen(app))
        assert app.stack[-1].event((I.EV_TAP, 160, 300))            # taps on the drawing: nothing
        assert len(app.stack) == n
        app.stack[-1].event((I.EV_KEY, I.KEY_B, I.CLICK))
        assert not app.stack


def test_satellites_take_the_gnss_page_orientation(tmp_path):
    app = _app(tmp_path, [{"type": "data", "layout": "1", "fields": [{"src": "speed"}]},
                          {"type": "gnss", "orient": "heading"}])
    assert P.SatellitesScreen(app).view.heading_up
    app = _app(tmp_path / "b", [{"type": "data", "layout": "1", "fields": [{"src": "speed"}]}])
    assert not P.SatellitesScreen(app).view.heading_up


def test_page_keys_and_swipes_work(tmp_path):
    import test_ui_helpers as U
    from c706 import input as I
    app = _app(tmp_path, [{"type": "gnss"}, {"type": "data", "layout": "1",
                                             "fields": [{"src": "speed"}]}])
    app.set_page(0)
    U.settle(app)
    assert app.page.event((I.EV_TAP, 100, 200))       # taps do nothing, consumed
    app.page.event((I.EV_KEY, I.KEY_D, I.CLICK))
    assert app.page_index == 1
    app.page.event((I.EV_KEY, I.KEY_E, I.CLICK))
    assert app.page_index == 0 and app.page.kind == "gnss"
    U.settle(app)
    assert app.page.view.text == "No GNSS"
