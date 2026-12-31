# SPDX-License-Identifier: GPL-3.0-or-later
"""Navigation ops of the link protocol (docs/design/link-protocol.md 3.10):
nav.goto, nav.status, nav.cancel, nav.recent and the nav / nav_arrived
events, through the engine and AppDevice into the real navigation core
(c706.route.guide) on the Oakham routing pack; refusals; a device without
navigation; the vector session."""

import asyncio
import json
import os

import pytest

import test_link_routes as LR
import test_nav_guide as NG

from c706.link import cbor, engine
from c706.link import frames as F
from c706.link.device import AppDevice
from c706.route import guide as G

V = LR.V
HOME, PARK, FAR = NG.HOME, NG.PARK, NG.FAR


class Hal:
    board = "test"


def rig(tmp_path, **kw):
    app, nav, g, ev = NG.make(tmp_path, **kw)
    app.hal = Hal()
    dev = AppDevice(app)
    r = LR.Rig(tmp_path, device=dev)
    dev.attach(r.eng)
    return app, nav, g, r


def events(r):
    return [cbor.decode(d) for c, d in r.t.take() if c == F.CH_STATUS]


async def settle():
    for _ in range(5):
        await asyncio.sleep(0)


def test_feature_tag_and_idle_status(tmp_path):
    async def body():
        app, nav, g, r = rig(tmp_path)
        info = await r.req(op="info")
        assert "nav" in info["feat"] and info["proto"] == 0
        st = await r.req(op="nav.status")
        assert st == {"id": st["id"], "ok": True, "nav": "idle"}
        rec = await r.req(op="nav.recent")
        assert rec["ok"] and rec["places"] == [] and "next" not in rec
        c = await r.req(op="nav.cancel")
        assert c == {"id": c["id"], "ok": True}
    LR.run(body())


def test_a_destination_from_the_phone(tmp_path):
    async def body():
        app, nav, g, r = rig(tmp_path)
        NG.fix(app, *HOME)
        a = await r.req(op="nav.goto", lat=PARK[0], lon=PARK[1], name="Burley Park Way")
        # (no thread on the host: the search has already run)
        assert a["ok"] and a["nav"] == "preview"
        await settle()
        ev = events(r)
        assert ev[0] == {"evt": "nav", "state": "searching", "name": "Burley Park Way"}
        assert ev[-1]["evt"] == "nav" and ev[-1]["state"] == "preview"
        assert ev[-1]["name"] == "Burley Park Way" and 3800 < ev[-1]["dist"] < 4300
        st = await r.req(op="nav.status")
        assert st["nav"] == "preview" and st["dist"] == ev[-1]["dist"]
        # nothing is followed until the rider presses Go on the device
        assert g.guiding is None
        g.go()
        await settle()
        assert events(r) == [{"evt": "nav", "state": "following", "name": "Burley Park Way"}]
        nav.step()
        st = await r.req(op="nav.status")
        assert st["nav"] == "following" and st["name"] == "Burley Park Way"
        rec = await r.req(op="nav.recent")
        assert [p["name"] for p in rec["places"]] == ["Burley Park Way"]
        p = rec["places"][0]
        assert (p["lat"], p["lon"]) == PARK and p["t"] == app.clock.utc()
        c = await r.req(op="nav.cancel")
        assert c["ok"] and g.state == "idle"
        await settle()
        assert events(r) == [{"evt": "nav", "state": "idle"}]
    LR.run(body())


def test_send_and_go_and_arrival_event(tmp_path):
    async def body():
        app, nav, g, r = rig(tmp_path, pack=False)
        NG.fix(app, *HOME)
        a = await r.req(op="nav.goto", lat=PARK[0], lon=PARK[1], name="Park", go=True)
        assert a["nav"] == "crow"                 # no routing pack: a straight line, at once
        await settle()
        assert events(r)[-1] == {"evt": "nav", "state": "crow", "name": "Park"}
        NG.step(app, nav, PARK[0] + 100, PARK[1], speed=0.5, n=8)
        await settle()
        ev = events(r)
        assert {"evt": "nav_arrived", "name": "Park"} in ev
        assert ev[-1] == {"evt": "nav", "state": "idle"}
    LR.run(body())


def test_go_is_not_honoured_while_riding_and_a_new_destination_replaces_the_request(tmp_path):
    async def body():
        app, nav, g, r = rig(tmp_path)
        NG.fix(app, *HOME)
        app.ride.state = "running"
        a = await r.req(op="nav.goto", lat=PARK[0], lon=PARK[1], name="Park", go=True)
        assert a["nav"] == "preview" and g.guiding is None    # the rider decides
        # a second destination replaces the first request
        a = await r.req(op="nav.goto", lat=FAR[0], lon=FAR[1], name="Far")
        st = await r.req(op="nav.status")
        assert st["nav"] == "preview" and st["name"] == "Far" and "line" not in st
        g.go()
        await settle()
        events(r)
        # a request beside running guidance is what status reports; cancelling
        # it leaves the guidance
        a = await r.req(op="nav.goto", lat=PARK[0], lon=PARK[1], name="Park")
        assert (await r.req(op="nav.status"))["name"] == "Park" and g.dest.name == "Far"
        await r.req(op="nav.cancel")
        st = await r.req(op="nav.status")
        assert st["nav"] == "following" and st["name"] == "Far"
        await settle()
        ev = events(r)
        assert ev[-1] == {"evt": "nav", "state": "following", "name": "Far"}
        # the same state is not sent twice
        g._emit("state")
        g._emit("state")
        await settle()
        assert events(r) == []
    LR.run(body())


def test_after_a_restart_the_state_is_idle_until_the_rider_continues(tmp_path):
    """link-protocol.md 3.10, decision 261230-161200-156: a destination kept
    over a restart is an offer on the device; the link says idle, sends no
    event for the offer, and nav.cancel forgets it."""
    async def body():
        app, nav, g, r = rig(tmp_path)
        NG.fix(app, *HOME)
        await r.req(op="nav.goto", lat=PARK[0], lon=PARK[1], name="Park", go=True)
        assert g.state == "following"
        app2, nav2, g2, r2 = rig(tmp_path)                # the device restarts
        NG.step(app2, nav2, *HOME)
        await settle()
        assert g2.kept.name == "Park" and events(r2) == []
        st = await r2.req(op="nav.status")
        assert st == {"id": st["id"], "ok": True, "nav": "idle"}
        g2.resume()                                       # the rider: Continue
        await settle()
        ev = events(r2)
        assert [e["state"] for e in ev] == ["searching", "following"]
        assert ev[-1] == {"evt": "nav", "state": "following", "name": "Park"}
        app3, nav3, g3, r3 = rig(tmp_path)                # again, and the phone cancels
        assert g3.kept is not None
        c = await r3.req(op="nav.cancel")
        assert c["ok"] and g3.kept is None
        app4, nav4, g4, r4 = rig(tmp_path)
        assert g4.kept is None
        # a new destination from the phone takes the kept one's place
        g4.goto(PARK[0], PARK[1], "Park")
        g4.go()
        app5, nav5, g5, r5 = rig(tmp_path)
        NG.fix(app5, *HOME)
        a = await r5.req(op="nav.goto", lat=FAR[0], lon=FAR[1], name="Far")
        assert a["nav"] == "preview" and g5.kept is None
        await r5.req(op="nav.cancel")
        app6, nav6, g6, r6 = rig(tmp_path)
        assert g6.kept is None and g6.state == "idle"
    LR.run(body())


def test_a_straight_line_plan_says_so(tmp_path):
    async def body():
        app, nav, g, r = rig(tmp_path, nav_routing=False)
        NG.fix(app, *HOME)
        a = await r.req(op="nav.goto", lat=PARK[0], lon=PARK[1], name="Park")
        assert a["nav"] == "preview"
        st = await r.req(op="nav.status")
        assert st["line"] is True and 2800 < st["dist"] < 3000
        await settle()
        assert events(r)[-1] == {"evt": "nav", "state": "preview", "name": "Park",
                                 "dist": st["dist"], "line": True}
        g.go()
        nav.step()
        st = await r.req(op="nav.status")
        assert st["nav"] == "crow" and 2800 < st["left"] < 3000
    LR.run(body())


def test_states_waiting_failed_and_the_name_limit(tmp_path, monkeypatch):
    async def body():
        app, nav, g, r = rig(tmp_path)
        a = await r.req(op="nav.goto", lat=PARK[0], lon=PARK[1])
        assert a["nav"] == "waiting"              # no fix yet: not an error
        st = await r.req(op="nav.status")
        assert st["nav"] == "waiting" and st["name"] == "Map point"
        long_name = "Tottenham Hale station, Ferry Lane, Tottenham Hale, London N17 9LR"
        NG.fix(app, *HOME)
        a = await r.req(op="nav.goto", lat=PARK[0], lon=PARK[1], name=long_name)
        st = await r.req(op="nav.status")
        assert st["name"] == long_name[:48]
        # a search that hits the memory cap
        from c706.routing import router as RT
        monkeypatch.setattr(RT, "MEM_BYTES", 16 * 1024)    # too small even with gravel eased
        a = await r.req(op="nav.goto", lat=FAR[0], lon=FAR[1], name="Far")
        assert a["ok"] and a["nav"] == "failed"
        st = await r.req(op="nav.status")
        assert st["nav"] == "failed" and st["err"] == "too long" and st["name"] == "Far"
        await settle()
        assert {"evt": "nav", "state": "failed", "name": "Far", "err": "too long"} in events(r)
        # while the hotspot is on
        monkeypatch.setattr(RT, "MEM_BYTES", 3 * 512 * 1024)

        class Hotspot:
            state = "on"
        app.hotspot = Hotspot()
        a = await r.req(op="nav.goto", lat=PARK[0], lon=PARK[1], name="Park")
        assert a["nav"] == "failed"
        assert (await r.req(op="nav.status"))["err"] == "hotspot"
    LR.run(body())


def test_bad_requests_and_busy(tmp_path):
    async def body():
        app, nav, g, r = rig(tmp_path)
        NG.fix(app, *HOME)
        for bad in ({"lat": 915883000, "lon": 0}, {"lat": 0, "lon": 1810000000},
                    {"lat": 515883000}, {"lon": -600000}, {"lat": 51.5883, "lon": -0.06},
                    {"lat": "515883000", "lon": "-600000"}, {"lat": True, "lon": 0},
                    {"lat": PARK[0], "lon": PARK[1], "name": 7},
                    {"lat": PARK[0], "lon": PARK[1], "go": 1}):
            a = await r.req(op="nav.goto", **bad)
            assert a == {"id": a["id"], "ok": False, "err": "bad request"}, bad
        assert g.state == "idle"
        a = await r.req(op="nav.recent", offset=-1)
        assert a["err"] == "bad request"
        # a route import is converting: one heavy job at a time
        nav.importing = ("x.gpx", 0.5)
        a = await r.req(op="nav.goto", lat=PARK[0], lon=PARK[1], name="Park")
        assert a == {"id": a["id"], "ok": False, "err": "busy"}
        nav.importing = None
        a = await r.req(op="nav.goto", lat=PARK[0], lon=PARK[1], name="Park")
        assert a["ok"]
    LR.run(body())


def test_recent_places_are_paged_to_the_frame(tmp_path):
    async def body():
        app, nav, g, r = rig(tmp_path, pack=False)
        NG.fix(app, *HOME)
        for i in range(10):
            g.goto(PARK[0] + i * 10000, PARK[1], "A place with quite a long name %d" % i)
            g.go()
        seen = []
        off = 0
        pages = 0
        while off is not None:
            a = await r.req(op="nav.recent", offset=off)
            assert a["ok"] and len(cbor.encode(a)) <= r.s.frame()
            seen += [p["name"] for p in a["places"]]
            off = a.get("next")
            pages += 1
        assert pages >= 3 and len(seen) == 10
        assert seen[0].endswith(" 9") and seen[-1].endswith(" 0")
    LR.run(body())


def test_a_device_without_navigation_does_not_know_the_ops(tmp_path):
    async def body():
        r = LR.Rig(tmp_path)                      # the vectors' FixedDevice: no nav_* methods
        for op in ("nav.goto", "nav.status", "nav.cancel", "nav.recent"):
            a = await r.req(op=op, lat=PARK[0], lon=PARK[1])
            assert a == {"id": a["id"], "ok": False, "err": "unknown op"}
    LR.run(body())


def test_the_ops_need_an_authenticated_session(tmp_path):
    async def body():
        app, nav, g, r = rig(tmp_path)
        r2 = LR.Rig(tmp_path, kind="tcp", device=r.dev)
        a = await r2.req(op="nav.goto", lat=PARK[0], lon=PARK[1])
        assert a["err"] == "unauthorized" and g.state == "idle"
    LR.run(body())


def test_vector_session_shows_every_state():
    with open(os.path.join(LR.ROOT, "tests", "fixtures", "link", "vectors.json")) as f:
        vec = json.load(f)
    s = vec["sessions"][6]
    assert s["name"].startswith("ble: a destination")
    states = set()
    errs = set()
    evts = set()
    for e in s["exchanges"]:
        d = e.get("decoded") or {}
        if d.get("evt"):
            evts.add(d["evt"])
            states.add(d.get("state"))
        if "nav" in d:
            states.add(d["nav"])
        if d.get("ok") is False:
            errs.add(d["err"])
        if d.get("nav") == "failed":
            assert d["err"] in G.LINK_ERR.values()
    assert {"idle", "waiting", "searching", "preview", "following", "failed"} <= states
    assert evts == {"nav", "nav_arrived"} and errs == {"bad request", "busy"}
    # the first six sessions are where clients index them
    assert vec["sessions"][4]["name"].startswith("ble: route upload")


@pytest.mark.parametrize("err", sorted(G.LINK_ERR.values()))
def test_error_texts_are_short_plain_words(err):
    assert err == err.lower() and len(err) <= 12
