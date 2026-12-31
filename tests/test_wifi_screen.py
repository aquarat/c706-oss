# SPDX-License-Identifier: GPL-3.0-or-later
"""The hotspot screen and its menu entries: goldens (day, night, a transfer,
not started), where the entries are, the ride rules (refused while moving,
asked while paused), the hotspot running only while the screen is up, and
no menu timeout for it."""

import asyncio
import sys

import pytest

import test_ui_helpers as H
from c706 import input as I

if H.ROOT not in sys.path:
    sys.path.insert(0, H.ROOT)
from sim.hal_sim import SimNet  # noqa: E402

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)


def key(app, k, a=I.CLICK):
    app.handle((I.EV_KEY, k, a))


def labels(menu):
    menu.build()
    return [it.label for it in menu.items]


def shown_on(app, clients=1, activity="Received North loop.gpx"):
    """The screen over a hotspot that is up, with fixed credentials."""
    from c706.wifi import screen as S
    app.hal.net = SimNet()
    scr = S.HotspotScreen(app)
    hs = scr.hs
    app.push(scr)           # no running loop: nothing starts
    hs.state = "on"
    hs.ssid = "C706-1A2B"
    hs.password = "abcd-efgh-jkmn"
    hs.token = "t"
    hs.url = "http://192.168.4.1/"
    hs.clients = clients
    hs.activity = activity
    hs._last = app.clock.ticks_ms()
    return scr


@pytest.mark.parametrize("theme", ["day", "night"])
def test_hotspot_screen_golden(tmp_path, theme):
    app = H.make_app(tmp_path, theme=theme)
    shown_on(app)
    H.settle(app)
    H.check_golden("wifi_hotspot_%s" % theme, app.hal.display.surface)


def test_hotspot_screen_transfer_and_countdown(tmp_path):
    app = H.make_app(tmp_path)
    scr = shown_on(app, clients=0, activity=None)
    H.settle(app)
    scr.hs.transfer = ["up", "Rutland loop.gpx", 3 * 1024 * 1024, 4 * 1024 * 1024]
    H.settle(app)
    assert scr._status[1] == "Receiving Rutland loop.gpx  75 %"
    assert scr._status[0] == "Waiting for a phone"
    scr.hs.transfer = None
    app.clock.advance((10 * 60 - 90) * 1000)
    H.settle(app)
    assert scr._status[2].startswith("Idle stop in 1:2")
    H.check_golden("wifi_hotspot_countdown", app.hal.display.surface)


def test_hotspot_screen_failed_golden(tmp_path):
    app = H.make_app(tmp_path)
    from c706.wifi import screen as S
    app.hal.net = SimNet()
    scr = S.HotspotScreen(app)
    app.push(scr)
    scr.hs.state = "failed"
    scr.hs.error = "Wi-Fi did not start: no radio"
    H.settle(app)
    H.check_golden("wifi_hotspot_failed", app.hal.display.surface)


def test_menu_entries(tmp_path):
    app = H.make_app(tmp_path)
    from c706.phone.menu import phone_menu
    from c706.ui.route_menu import routes_menu
    assert "Wi-Fi hotspot" in labels(phone_menu(app))
    assert "Upload from phone (Wi-Fi)" not in labels(routes_menu(app))   # no hal.net
    app.hal.net = SimNet()
    assert "Upload from phone (Wi-Fi)" in labels(routes_menu(app))


def test_ride_rules(tmp_path):
    from c706.wifi.screen import HotspotScreen, open_hotspot
    from c706.ui.popups import Confirm
    app = H.make_app(tmp_path)
    assert open_hotspot(app) is None and app._notes or app.banner is not None  # no Wi-Fi
    app.hal.net = SimNet()
    app.ride.start()
    assert open_hotspot(app) is None and app.popup is None                    # moving: refused
    app.ride.pause()
    assert open_hotspot(app) is None and isinstance(app.popup, Confirm)       # paused: asks
    app.popup.on_ok(app)
    assert isinstance(app.top(), HotspotScreen)
    app.close_menus()
    app.ride.stop()
    assert isinstance(open_hotspot(app), HotspotScreen)


def test_hotspot_runs_only_while_the_screen_is_up(tmp_path):
    app = H.make_app(tmp_path)
    app.hal.net = SimNet()
    res = {}

    async def body():
        from c706.wifi.screen import open_hotspot
        from c706.phone.menu import phone_menu
        app.push(phone_menu(app))
        app.push(open_hotspot(app))
        await asyncio.sleep(0.05)
        hs = app.hotspot
        res["on"] = (hs.state, app.hal.net.active)
        H.settle(app)
        key(app, I.KEY_A)                       # back: the screen closes, the hotspot stops
        res["off"] = (hs.state, app.hal.net.active, hs.password, len(app.stack))
        app.push(open_hotspot(app))             # a new session: new password and token
        await asyncio.sleep(0.05)
        res["again"] = (hs.state, hs.token)
        key(app, I.KEY_B)                       # B: everything closes
        res["b"] = (hs.state, len(app.stack))
    asyncio.run(body())
    assert res["on"] == ("on", True)
    assert res["off"] == ("off", False, None, 1)
    assert res["again"][0] == "on" and res["again"][1]
    assert res["b"] == ("off", 0)


def test_screen_closes_when_the_hotspot_stops_itself(tmp_path):
    app = H.make_app(tmp_path)
    app.hal.net = SimNet()

    async def body():
        from c706.wifi.screen import open_hotspot
        app.push(open_hotspot(app))
        await asyncio.sleep(0.05)
        H.settle(app)
        app.hotspot.stop("Stopped after 10 minutes without use")
        H.settle(app)
    asyncio.run(body())
    assert app.stack == [] and app.banner is not None
    assert app.banner.title == "Wi-Fi hotspot off"


def test_no_menu_timeout_while_paused(tmp_path):
    app = H.make_app(tmp_path)
    shown_on(app)
    app.ride.start()
    app.ride.pause()
    H.settle(app)
    app.clock.advance(120 * 1000)                # past menu_timeout_s (30 s)
    H.settle(app)
    from c706.wifi.screen import HotspotScreen
    assert isinstance(app.top(), HotspotScreen)
