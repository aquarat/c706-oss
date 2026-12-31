# SPDX-License-Identifier: GPL-3.0-or-later
"""The hotspot in the whole simulator (c706.main on the virtual-time loop):
record a ride, open Menu > Phone > Wi-Fi hotspot with the keys, then a
client thread does what the phone's browser does: load the page, take the
token, upload a GPX, wait for the conversion, navigate the route, download
the ride and delete it. Key A closes the screen and the hotspot with it."""

import asyncio
import gzip
import http.client
import importlib
import json
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "tests"))


def _need_app():
    import sim
    sim.setup_paths()
    try:
        importlib.import_module("c706.main")
        import gfx
        gfx.Surface(4, 4)
    except (ImportError, OSError) as e:
        pytest.skip("app or host gfx not available: %s" % e)


async def in_thread(fn, limit_s=120.0):
    import threading
    box = {}

    def target():
        try:
            box["r"] = fn()
        except BaseException as e:       # noqa: BLE001 - handed to the test
            box["e"] = e
    th = threading.Thread(target=target, daemon=True)
    th.start()
    t0 = time.monotonic()
    while th.is_alive():
        await asyncio.sleep(0.01)
        if time.monotonic() - t0 > limit_s:
            raise AssertionError("client thread still running after %d s" % limit_s)
    if "e" in box:
        raise box["e"]
    return box.get("r")


def test_hotspot_in_the_simulator(tmp_path):
    _need_app()
    from sim import synth
    from sim.testing import run_virtual
    from sim.world import Simulator
    from test_wifi_hotspot import gpx_text
    res = {}

    async def body(clock):
        s = Simulator(synth.generate(minutes=5), clock, workdir=str(tmp_path / "wd"), app="main",
                      gnss_fix_delay_s=2.0)
        s.start()
        await asyncio.sleep(12.0)
        app = s.hal.app
        assert app is not None and s.app_error is None
        app.ride.start()
        await asyncio.sleep(30.0)
        app.ride.stop()
        await asyncio.sleep(2.0)
        rid = os.path.basename(app.recorder.last_path)[:-4]
        res["rid"] = rid
        # Menu > Phone > Wi-Fi hotspot, as the rider would
        from c706.phone.menu import phone_menu
        from c706.wifi.screen import HotspotScreen
        app.close_menus()
        app.open_menu()
        m = phone_menu(app)
        app.push(m)
        m.build()
        item = [it for it in m.items if it.label == "Wi-Fi hotspot"][0]
        app.push(item.action(app))
        await asyncio.sleep(1.0)
        assert isinstance(app.top(), HotspotScreen)
        hs = app.hotspot
        assert hs.state == "on", hs.error
        port = hs.http.port
        res["url"] = hs.url

        def client():
            out = {}
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)

            def call(method, path, body=None, tok=True):
                h = {"X-C706-Token": out["token"]} if tok else {}
                c.request(method, path, body=body, headers=h)
                r = c.getresponse()
                return r.status, r.read()
            st, page = call("GET", "/", tok=False)
            out["page"] = (st, len(gzip.decompress(page)))
            c.request("GET", "/api/session")
            out["token"] = json.loads(c.getresponse().read())["token"]
            st, b = call("PUT", "/api/routes?name=Sim%20loop.gpx", gpx_text("Sim loop", 5))
            out["put"] = st
            t0 = time.monotonic()
            while time.monotonic() - t0 < 60:
                st, b = call("GET", "/api/routes")
                j = json.loads(b)
                if j["routes"] and j["importing"] is None:
                    break
                time.sleep(0.05)
            out["routes"] = j
            rid_route = j["routes"][0]["id"]
            out["load"] = call("POST", "/api/routes/%s/load" % rid_route)[0]
            st, b = call("GET", "/api/rides")
            out["rides"] = json.loads(b)["rides"]
            st, b = call("GET", "/api/rides/%s.fit" % res["rid"])
            out["fit"] = (st, b)
            out["del_unsynced"] = call("DELETE", "/api/rides/%s" % res["rid"])[0]
            out["del_force"] = call("DELETE", "/api/rides/%s?force=1" % res["rid"])[0]
            st, b = call("GET", "/api/info")
            out["info"] = json.loads(b)
            c.close()
            return out
        res["client"] = await in_thread(client)
        res["nav"] = app.nav.active.name if app.nav.active is not None else None
        res["path_exists"] = os.path.exists(app.recorder.last_path)
        # A closes the screen: the hotspot stops with it
        from c706 import input as I
        app.events.put((I.EV_KEY, I.KEY_A, I.CLICK))
        await asyncio.sleep(0.5)
        res["after"] = (hs.state, s.hal.net.active, type(app.top()).__name__)
        await s.shutdown()
    run_virtual(body)
    c = res["client"]
    assert c["page"][0] == 200 and c["page"][1] > 10000
    assert c["put"] == 201
    r = c["routes"]["routes"]
    assert [x["name"] for x in r] == ["Sim loop"] and 4900 <= r[0]["distance"] <= 5100
    assert c["load"] == 200 and res["nav"] == "Sim loop"
    assert [x["id"] for x in c["rides"]] == [res["rid"]] and c["rides"][0]["dur"] >= 25
    assert c["fit"][0] == 200 and c["fit"][1][8:12] == b".FIT"
    assert c["del_unsynced"] == 409 and c["del_force"] == 200 and not res["path_exists"]
    assert c["info"]["board"] == "sim" and c["info"]["fw"]
    assert res["after"][0] == "off" and res["after"][1] is False and res["after"][2] != "HotspotScreen"
