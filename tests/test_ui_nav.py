# SPDX-License-Identifier: GPL-3.0-or-later
"""Navigation screens (c706.ui.nav_ui, docs/design/routing.md "UI") in the
real app with the test HAL: the route preview with Go / Cancel, the
searching and failure screens, the straight-line preview, the banner that
offers a route while riding and opens it on a tap, Menu > Navigation, the
map's "Route here", the turn banner, the way back drawn on the map, and the
golden images of the new screens. Data: the Oakham routing and map packs."""

import os
import shutil

import pytest

import routing_helpers as RH  # noqa: F401  (sim/hostmods and tools/routepack on the path)
import test_ui_helpers as H

from c706 import input as I
from c706.route import guide as G
from c706.ui import nav_ui

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="libc706gfx.so not built")

HOME = (526830000, -7400000)
PARK = (526600000, -7200000)
MAP = os.path.join(H.ROOT, "tests", "data", "maps", "oakham.c7m")


def make(tmp_path, net=True, maps=True, theme=None, settings=None):
    d = os.path.join(str(tmp_path), "c706", "maps")
    os.makedirs(d, exist_ok=True)
    if net:
        shutil.copy(RH.OAKHAM, os.path.join(d, "oakham.c7n"))
    if maps:
        shutil.copy(MAP, os.path.join(d, "oakham.c7m"))
    app = H.make_app(tmp_path, theme=theme, settings=settings)
    return app, app.nav.guide


def fix(app, la, lo, speed=0.0, heading=90.0):
    tel = app.tel
    tel.put("lat", la / 1e7)
    tel.put("lon", lo / 1e7)
    tel.put("speed", speed)
    tel.put("heading", heading)
    tel.put("sats", 14)


def key(app, k):
    app.handle((I.EV_KEY, k, I.CLICK))


def top(app):
    return app.top()


# ------------------------------------------------------------ preview

def test_a_destination_opens_the_preview_and_go_follows_it(tmp_path):
    app, g = make(tmp_path)
    fix(app, *HOME)
    H.settle(app)
    assert not app.stack
    g.goto(PARK[0], PARK[1], "Burley Park Way", source="phone")
    # stopped, nothing open: the preview is on the screen at once
    assert isinstance(top(app), nav_ui.PreviewScreen) and g.state == "preview"
    H.settle(app)
    H.check_golden("nav_preview", app.hal.display.surface)
    key(app, I.KEY_C)                                     # Go
    assert g.state == "following" and not app.stack
    assert app.page.kind == "map" and app.route is app.nav.active.path
    H.settle(app)
    H.check_golden("nav_following_map", app.hal.display.surface)


def test_cancel_drops_the_route(tmp_path):
    app, g = make(tmp_path)
    fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Park", source="phone")
    key(app, I.KEY_A)
    assert g.state == "idle" and not app.stack and app.route is None
    g.goto(PARK[0], PARK[1], "Park", source="phone")
    c, o = top(app).btn_rects()
    app.handle((I.EV_TAP, c[0] + 10, c[1] + 10))          # the Cancel button
    assert g.state == "idle" and not app.stack
    g.goto(PARK[0], PARK[1], "Park", source="phone")
    c, o = top(app).btn_rects()
    app.handle((I.EV_TAP, o[0] + 10, o[1] + 10))          # the Go button
    assert g.state == "following"


def test_a_request_ended_elsewhere_closes_the_preview(tmp_path):
    app, g = make(tmp_path)
    fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Park", source="phone")
    H.settle(app)
    scr = top(app)
    assert isinstance(scr, nav_ui.PreviewScreen) and scr._mv is not None
    g.cancel()                                            # the phone's nav.cancel
    assert not app.stack and scr._mv is None              # its map view is released
    H.settle(app)                                         # and the page draws again
    assert app.top() is app.page
    # a search that ends while its screen is open shows the plan
    g.goto(PARK[0], PARK[1], "Park", source="phone")
    scr = top(app)
    g.goto(526520000, -6900000, "Far", source="phone")    # replaces the request
    assert top(app) is scr and g.req.name == "Far"
    H.settle(app)
    g.go()                                                # "send and go" from elsewhere
    assert not app.stack and g.state == "following"
    H.settle(app)


def test_preview_night_theme(tmp_path):
    app, g = make(tmp_path, theme="night")
    fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Burley Park Way", source="phone")
    H.settle(app)
    H.check_golden("nav_preview_night", app.hal.display.surface)


def test_preview_without_a_map_pack_draws_the_line(tmp_path):
    app, g = make(tmp_path, maps=False)
    fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Burley Park Way", source="phone")
    H.settle(app)
    H.check_golden("nav_preview_no_map", app.hal.display.surface)


def test_searching_and_waiting_screens(tmp_path):
    app, g = make(tmp_path)
    g.goto(PARK[0], PARK[1], "Burley Park Way", source="phone")      # no fix yet
    assert g.state == "waiting" and isinstance(top(app), nav_ui.PreviewScreen)
    H.settle(app)
    H.check_golden("nav_waiting", app.hal.display.surface)
    # a search in progress (on the device it runs in a thread)
    fix(app, *HOME)
    g._pos = HOME
    g.pending = "searching"
    g.job = G.Job("dest", g.req, HOME, g.prefs(), "x")
    g.job.progress = 40
    top(app).invalidate()
    H.settle(app)
    H.check_golden("nav_searching", app.hal.display.surface)
    # only Cancel: C does nothing while searching
    key(app, I.KEY_C)
    assert g.pending == "searching"
    key(app, I.KEY_B)
    assert g.state == "idle" and not app.stack


def test_route_too_long_offers_the_straight_line(tmp_path, monkeypatch):
    app, g = make(tmp_path)
    fix(app, *HOME)
    from c706.routing import router as RT
    monkeypatch.setattr(RT, "MEM_BYTES", 16 * 1024)    # too small even with gravel eased
    g.goto(526520000, -6900000, "Far", source="phone")
    assert g.state == "failed" and g.err == "too_long"
    assert isinstance(top(app), nav_ui.PreviewScreen)
    H.settle(app)
    H.check_golden("nav_too_long", app.hal.display.surface)
    key(app, I.KEY_C)                                     # Straight line
    assert g.state == "preview" and g.plan.crow
    H.settle(app)
    H.check_golden("nav_straight_line", app.hal.display.surface)
    key(app, I.KEY_C)                                     # Go
    assert g.state == "crow" and app.detour is not None


def test_hotspot_refusal_screen(tmp_path):
    app, g = make(tmp_path)
    fix(app, *HOME)

    class Hotspot:
        state = "on"
    app.hotspot = Hotspot()
    g.goto(PARK[0], PARK[1], "Park", source="phone")
    assert g.err == "hotspot"
    H.settle(app)
    H.check_golden("nav_hotspot", app.hal.display.surface)


def test_no_routing_data_previews_a_straight_line(tmp_path):
    app, g = make(tmp_path, net=False)
    fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Burley Park Way", source="phone")
    assert g.plan.crow and g.plan.why == "no_pack"
    H.settle(app)
    H.check_golden("nav_no_data", app.hal.display.surface)


# ------------------------------------------------------------ while riding

def riding(app):
    app.ride.start()
    fix(app, HOME[0], HOME[1], speed=6.0)
    H.settle(app)


def test_while_riding_a_banner_comes_first_and_a_tap_opens_the_preview(tmp_path):
    app, g = make(tmp_path)
    fix(app, *HOME)
    riding(app)
    assert app.touch_locked()
    g.goto(PARK[0], PARK[1], "Burley Park Way", source="phone")
    assert g.state == "preview" and not app.stack         # no screen taken from the rider
    b = app.banner
    assert isinstance(b, nav_ui.NavBanner) and b.title == "Route ready"
    assert b.line1 == "Burley Park Way: tap to view"
    H.settle(app, 1)
    H.check_golden("nav_banner_ready", app.hal.display.surface)
    # the banner takes a tap even with the touch lock on
    app.handle((I.EV_TAP, 160, b.y + 20))
    assert isinstance(top(app), nav_ui.PreviewScreen) and app.banner is None
    key(app, I.KEY_C)
    assert g.state == "following"


def test_a_failure_while_riding_is_a_banner_too(tmp_path):
    app, g = make(tmp_path)
    fix(app, *HOME)
    riding(app)

    class Hotspot:
        state = "on"
    app.hotspot = Hotspot()
    g.goto(PARK[0], PARK[1], "Park", source="phone")
    assert app.banner.title == "Wi-Fi hotspot is on" and not app.stack


def test_turn_banner(tmp_path):
    app, g = make(tmp_path)
    fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Park", source="phone")
    key(app, I.KEY_C)
    app.alert("turn", "Left in 150 m", "Panniers Way", kind="note", sound="nav_left")
    H.settle(app, 1)
    b = app.banner
    assert b.title == "Left in 150 m" and b.line1 == "Panniers Way" and b.kind == "note"
    H.check_golden("nav_turn_banner", app.hal.display.surface)
    # the next one takes its place (the same key), it does not queue behind it
    app.alert("turn", "Left", "Panniers Way", kind="note", sound="nav_left")
    assert app.banner.title == "Left" and not app._notes


# ------------------------------------------------------------ a kept destination

def kept(tmp_path, name="Burley Park Way"):
    """The app after a restart with guidance to `name` running when it went off."""
    app, g = make(tmp_path)
    fix(app, *HOME)
    g.goto(PARK[0], PARK[1], name, source="phone")
    key(app, I.KEY_C)
    assert g.state == "following"
    app2 = H.make_app(tmp_path)
    return app2, app2.nav.guide


def test_a_kept_destination_is_asked_about_when_stopped(tmp_path):
    # decision 261230-161200-156
    app, g = kept(tmp_path)
    H.settle(app)
    assert g.state == "idle" and app.popup is None and app.route is None
    app.nav.step()                                        # the first tick
    p = app.popup
    assert isinstance(p, nav_ui.KeptOffer) and p.title == "Continue navigation?"
    assert p.text == "To Burley Park Way"
    assert p.ok_label == "C Continue" and p.cancel_label == "A No"
    H.settle(app, 1)
    H.check_golden("nav_continue", app.hal.display.surface)
    # unanswered it closes by itself and is no answer: nothing starts, the offer stays
    app.clock.advance(nav_ui.OFFER_MS + 100)
    app.frame()
    assert app.popup is None and g.kept is not None and g.state == "idle"
    app.nav.step()
    assert app.popup is None and app.banner is None       # asked once
    # ... under Menu > Navigation
    app.push(nav_ui.navigation_menu(app))
    m = top(app)
    assert labels(m)[0] == "Continue to Burley Park Way"
    m.activate(0)
    assert isinstance(app.popup, nav_ui.KeptOffer)
    fix(app, *HOME)
    key(app, I.KEY_C)                                     # Continue
    assert g.state == "following" and g.kept is None and app.route is app.nav.active.path
    assert top(app) is m and "Continue to Burley Park Way" not in labels(m)


def test_no_to_a_kept_destination_forgets_it(tmp_path):
    app, g = kept(tmp_path)
    app.nav.step()
    assert isinstance(app.popup, nav_ui.KeptOffer)
    key(app, I.KEY_A)                                     # No
    assert app.popup is None and g.kept is None and g.state == "idle"
    app.push(nav_ui.navigation_menu(app))
    assert labels(top(app))[0] == "Recent destinations"
    app2 = H.make_app(tmp_path)
    app2.nav.step()
    assert app2.nav.guide.kept is None and app2.popup is None


def test_continue_before_the_first_fix_shows_the_wait_and_follows(tmp_path):
    app, g = kept(tmp_path)
    app.nav.step()
    key(app, I.KEY_C)                                     # Continue, no position yet
    assert g.state == "waiting" and isinstance(top(app), nav_ui.PreviewScreen)
    fix(app, *HOME)
    app.nav.step()
    # found and followed without a preview; its screen is gone
    assert g.state == "following" and not app.stack


def test_a_kept_destination_while_riding_is_a_banner_first(tmp_path):
    app, g = kept(tmp_path)
    fix(app, *HOME)
    riding(app)
    app.nav.step()
    b = app.banner
    assert app.popup is None and isinstance(b, nav_ui.NavBanner)
    assert b.title == "Continue to Burley Park Way?" and b.line1 == "Tap to answer"
    H.settle(app, 1)
    H.check_golden("nav_banner_continue", app.hal.display.surface)
    assert g.state == "idle" and app.route is None        # nothing started by itself
    app.handle((I.EV_TAP, 160, b.y + 20))                 # also under the touch lock
    assert isinstance(app.popup, nav_ui.KeptOffer) and app.banner is None
    app.clock.advance(1100)                               # (a popup is armed after 1 s in a ride)
    key(app, I.KEY_C)
    assert g.state == "following" and g.dest.name == "Burley Park Way"


def test_a_route_loaded_at_the_start_is_kept_beside_the_question(tmp_path):
    """The finding (fable review nav-3): the rider picks today's route before
    the first fix; the kept destination must not take its place."""
    import test_route_helpers as RH2
    from c706.route import store
    app, g = kept(tmp_path)
    d = os.path.join(str(tmp_path), "c706", "routes")
    RH2.write_gpx(os.path.join(d, "today.gpx"), RH2.walk([(90, 800)], start=HOME), name="Today")
    rid = store.import_source(str(tmp_path), "today.gpx", created=RH2.T0)
    app.nav.step()
    assert isinstance(app.popup, nav_ui.KeptOffer)
    app.popup.on_timeout()
    app.popup.close()                                     # not answered
    assert app.nav.load(rid)
    fix(app, *HOME)
    for _ in range(3):
        app.nav.step()
    assert app.nav.active.id == rid and app.route is app.nav.active.path
    assert g.kept is None and g.state == "idle" and g.searches == 0


# ------------------------------------------------------------ menu

def labels(menu):
    return [it.label for it in menu.items]


def test_navigation_menu(tmp_path):
    app, g = make(tmp_path)
    fix(app, *HOME)
    app.open_menu()
    main = top(app)
    assert "Navigation" in labels(main)
    app.push(nav_ui.navigation_menu(app))
    m = top(app)
    want = ["Recent destinations", "Back to start", "Routing", "Re-routing", "Bigger roads",
            "Small roads", "Paths and tow paths", "Cycle lanes", "Gravel", "Off-road",
            "Allow steps and ferries", "Reset road preferences"]
    assert labels(m)[:len(want)] == want
    assert labels(m)[-2:] == ["Oakham (test)  0 MB", "\u00a9 OpenStreetMap contributors"]
    vals = dict((it.label, it.value_text()) for it in m.items if it.value is not None)
    assert vals["Bigger roads"] == "Less" and vals["Small roads"] == "More"
    assert vals["Paths and tow paths"] == "Less" and vals["Cycle lanes"] == "More"
    assert vals["Gravel"] == "None" and vals["Off-road"] == "None"
    H.settle(app)
    H.check_golden("menu_navigation", app.hal.display.surface)
    # the two switches and the steps switch are settings
    s = app.settings
    assert s.get("nav_routing") and s.get("nav_reroute") and not s.get("nav_steps")
    m.activate(labels(m).index("Allow steps and ferries"))
    m.activate(labels(m).index("Re-routing"))
    assert s.get("nav_steps") is True and s.get("nav_reroute") is False
    assert g.prefs()["steps"] == 1
    # a road preference: None / Less / More with what falls under it
    m.activate(labels(m).index("Gravel"))
    c = top(app)
    assert labels(c) == ["None", "Less", "More", "Unpaved but firm"]
    H.settle(app)
    H.check_golden("menu_navigation_pref", app.hal.display.surface)
    c.activate(2)
    assert s.get("nav_gravel") == 2 and top(app) is m and g.prefs()["gravel"] == 2
    m.activate(labels(m).index("Reset road preferences"))
    assert s.get("nav_gravel") == 0 and s.get("nav_steps") is False
    assert s.get("nav_reroute") is False                  # the switches are not preferences


def test_recent_destinations_and_stop_from_the_menu(tmp_path):
    app, g = make(tmp_path)
    fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Burley Park Way", source="phone")
    key(app, I.KEY_C)
    app.push(nav_ui.navigation_menu(app))
    m = top(app)
    assert labels(m)[:2] == ["To Burley Park Way", "Stop navigation"]
    m.activate(1)
    assert g.state == "idle" and labels(m)[0] == "Recent destinations"
    m.activate(0)
    r = top(app)
    assert labels(r) == ["Burley Park Way"] and r.items[0].value_text().endswith("km")
    H.settle(app)
    H.check_golden("menu_navigation_recent", app.hal.display.surface)
    r.activate(0)
    assert isinstance(top(app), nav_ui.PreviewScreen) and g.state == "preview"
    assert g.source == "recent"
    key(app, I.KEY_C)
    assert g.state == "following"
    # back to start: where the first guidance began
    app.push(nav_ui.navigation_menu(app))
    m = top(app)
    fix(app, *PARK)
    m.activate(labels(m).index("Back to start"))
    assert isinstance(top(app), nav_ui.PreviewScreen) and g.req.name == "Start"


# ------------------------------------------------------------ map

def map_page(app):
    for i in range(len(app.pages)):
        if app.pages[i].kind == "map":
            app.set_page(i)
            return app.pages[i]
    raise AssertionError("no map page")


def test_map_long_tap_routes_to_the_point(tmp_path):
    app, g = make(tmp_path)
    fix(app, *HOME)
    page = map_page(app)
    page.set_orient("north")
    H.settle(app, 4)
    assert page.drawn
    x, y, w, h = page.map_rect
    app.handle((I.EV_LONG_TAP, x + w // 2 + 60, y + h // 2 - 40))
    assert app.popup is not None and app.popup.title == "Route here?"
    H.settle(app, 1)
    H.check_golden("nav_route_here", app.hal.display.surface)
    key(app, I.KEY_C)
    assert isinstance(top(app), nav_ui.PreviewScreen)
    assert g.state == "preview" and g.req.name == "Map point" and g.source == "map"
    # the point is where the finger was: north-east of the position
    assert g.req.lat > HOME[0] and g.req.lon > HOME[1]
    d, b = G.line_to(HOME[0], HOME[1], g.req.lat, g.req.lon)
    assert 20 < d < 600 and 10 < b < 100
    # a long tap on a zoom button or a field is not "Route here"
    key(app, I.KEY_A)
    bx, by, bw, bh = page._plus
    app.handle((I.EV_LONG_TAP, bx + 5, by + 5))
    assert app.popup is None
    # heading up (east): a point above the position on the screen is east of it
    page.set_orient("heading")
    fix(app, HOME[0], HOME[1], speed=5.0, heading=90.0)
    page._map_dirty = True
    H.settle(app, 4)
    last = page.view._last
    assert page.view.rot == 90
    app.handle((I.EV_LONG_TAP, int(last[4]), int(last[5]) - 70))
    key(app, I.KEY_C)
    d, b = G.line_to(HOME[0], HOME[1], g.req.lat, g.req.lon)
    assert 80 < b < 100 and 30 < d < 400
    key(app, I.KEY_A)
    fix(app, HOME[0], HOME[1], speed=0.0)
    # with the touch lock on while riding the long tap is ignored
    riding(app)
    assert app.touch_locked()
    app.handle((I.EV_LONG_TAP, x + w // 2 + 60, y + h // 2 - 40))
    assert app.popup is None and g.state == "idle"


def test_the_way_back_is_a_second_line_on_the_map(tmp_path):
    app, g = make(tmp_path, maps=True)
    fix(app, *HOME)
    page = map_page(app)
    # a straight line to a destination is drawn the same way (hollow)
    app.settings.set("nav_routing", False)
    g.goto(PARK[0], PARK[1], "Park", source="phone")
    key(app, I.KEY_C)
    assert g.state == "crow" and app.detour is not None
    page._map_dirty = True
    H.settle(app, 4)
    assert page.view.extra is app.detour
    H.check_golden("nav_straight_on_map", app.hal.display.surface)
