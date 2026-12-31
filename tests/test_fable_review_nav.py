# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent review 2026-12-30, track `nav` (on-device routing and
navigation, Python side). Each test states the wanted behaviour and fails
today; the markers are strict, so a fix turns its test into a failure of the
marker until the marker is removed (convention: decision 118).

No owner data: the positions are the Oakham test pack's public roads and
hand-made networks around the helpers' origin."""

import os

import pytest

import routing_helpers as RH
import test_link_nav as LNK
import test_link_routes as LR
import test_nav_guide as NG

from c706.link import frames as F
from c706.route import guide as G
from c706.route import store
from c706.route.nav import Nav
from c706.routing import cues as CU
from c706.routing import pack as RP
from c706.routing import profile

HOME, PARK, FAR = NG.HOME, NG.PARK, NG.FAR


def _e7(x_m, y_m):
    lon, lat = RH.lonlat(x_m, y_m)
    return int(round(lat * 1e7)), int(round(lon * 1e7))


def _pack(tmp_path, net, name, bounds_m=None):
    d = os.path.join(str(tmp_path), "c706", "maps")
    os.makedirs(d, exist_ok=True)
    if bounds_m is not None:
        lo0, la0 = RH.lonlat(bounds_m[0], bounds_m[1])
        lo1, la1 = RH.lonlat(bounds_m[2], bounds_m[3])
        net.raw.bounds = (lo0, la0, lo1, la1)
    RH.B.build(None, os.path.join(d, name + ".c7n"), name, name, built=1798588800,
               version="2026-12-30", raw=net.raw, min_nodes=0, min_m=1e12)


def _app(tmp_path):
    app = NG.App(str(tmp_path))
    app.ride.state = "running"
    app.nav = Nav(app)
    return app, app.nav, app.nav.guide


# fable review 261230 nav-1, fixed: off the network the route was found again every 20 s,
# each time with an "Off route" and a "Route updated" banner and tone
def test_one_off_route_banner_while_the_rider_stays_off_the_network(tmp_path):
    # decision 261230-134500-129: "one Off route banner per off-route episode"
    app, nav, g, ev = NG.followed(tmp_path)
    ar = nav.active
    NG.ride(app, nav, ar.line, 0.0, 600.0)
    la, lo = NG.off_point(ar.line, 700.0)         # 120 m from the route and from any road
    before = g.searches
    NG.step(app, nav, la, lo, 6.0, n=120)         # two minutes on a way that is not in the pack
    off = [a for a in app.alerts if a[1] == "Off route"]
    assert len(off) == 1, "%d Off route banners, %d searches in 120 s" % (
        len(off), g.searches - before)
    # the new route is told once too, and each tone sounds once
    assert len([a for a in app.alerts if a[1] == "Route updated"]) == 1
    tones = [a[3] for a in app.alerts if a[0] == "off_route"]
    assert tones == ["nav_off", "nav_ready"], tones
    assert g.searches - before == 3               # 20 s, then 40 s apart; the next is 80 s on


def _search_times(app, nav, g, la, lo, seconds, t=0):
    """Step a fix a second at (la, lo); the seconds at which a search started."""
    out = []
    n = g.searches
    for i in range(seconds):
        NG.step(app, nav, la, lo, 6.0)
        if g.searches != n:
            n = g.searches
            out.append(t + i)
    return out


def test_searches_back_off_while_the_new_route_is_not_reached(tmp_path):
    """nav-1: the gap between searches doubles from 20 s to 320 s and stays
    there; nothing more is said or sounded after the first notices."""
    app, nav, g, ev = NG.followed(tmp_path)
    ar = nav.active
    NG.ride(app, nav, ar.line, 0.0, 600.0)
    la, lo = NG.off_point(ar.line, 700.0)
    ts = _search_times(app, nav, g, la, lo, 1400)
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    assert gaps == [20, 40, 80, 160, 320, 320, 320], (ts, gaps)
    assert G.REROUTE_GAP_MAX_S == 320
    said = [(a[1], a[3]) for a in app.alerts if a[0] == "off_route"]
    assert said == [("Off route", "nav_off"), ("Route updated", "nav_ready")]
    # every search still gives the rider the route from where they are
    assert nav.active is not ar and g.state == "following"
    assert len([e for e in ev if e[0] == "updated"]) == len(ts)


def test_a_rider_who_has_moved_is_searched_for_without_the_longer_gap(tmp_path):
    """nav-1: 300 m from where the last route was searched another road may
    be the nearest, so the next search comes after the plain 20 s."""
    app, nav, g, ev = NG.followed(tmp_path)
    ar = nav.active
    NG.ride(app, nav, ar.line, 0.0, 600.0)
    la, lo = NG.off_point(ar.line, 700.0)
    ts = _search_times(app, nav, g, la, lo, 100)          # three searches: the gap is now 80 s
    assert len(ts) == 3 and g._tries == 3
    # 310 m further into the field, still far from every road of the pack
    la2, lo2 = NG.off_point(ar.line, 700.0, 430.0)
    assert G.line_to(la, lo, la2, lo2)[0] > G.RETRY_M
    t2 = _search_times(app, nav, g, la2, lo2, 30, t=100)
    assert ts[-1] == 72 and t2 == [100], (ts, t2)       # at once: 20 s have passed, not 80
    # standing there the long gap is back
    assert _search_times(app, nav, g, la2, lo2, 100) == []
    assert len([a for a in app.alerts if a[0] == "off_route"]) == 2


def test_reaching_the_new_route_ends_the_episode(tmp_path):
    """nav-1: back on a road the rider is on the route again; leaving it
    later is a new episode with its own notice and a search without the
    longer gap."""
    app, nav, g, ev = NG.followed(tmp_path)
    ar = nav.active
    NG.ride(app, nav, ar.line, 0.0, 600.0)
    la, lo = NG.off_point(ar.line, 700.0)
    _search_times(app, nav, g, la, lo, 100)
    new = nav.active
    assert g._tries == 3 and new.matcher.state != "on"
    NG.ride(app, nav, new.line, 0.0, 200.0)               # onto the new route's road
    assert new.matcher.state == "on" and g._tries == 0 and not g._off_told
    assert "off_route" not in app.cleared                 # "Route updated" was not taken down
    la3, lo3 = NG.off_point(new.line, 300.0)
    n = g.searches
    t3 = _search_times(app, nav, g, la3, lo3, 30)
    assert g.searches == n + 1 and t3[0] <= 20
    said = [a[1] for a in app.alerts if a[0] == "off_route"]
    assert said == ["Off route", "Route updated", "Off route", "Route updated"]


def test_an_off_route_banner_is_taken_down_when_the_rider_is_back(tmp_path):
    app, nav, g, ev = NG.followed(tmp_path, nav_reroute=False)
    ar = nav.active
    NG.ride(app, nav, ar.line, 0.0, 600.0)
    la, lo = NG.off_point(ar.line, 700.0)
    NG.step(app, nav, la, lo, 6.0, n=20)
    assert [a[1] for a in app.alerts if a[0] == "off_route"] == ["Off route"]
    NG.ride(app, nav, ar.line, 700.0, 800.0)
    assert ar.matcher.state == "on" and app.cleared == ["off_route"]


def test_a_way_back_that_is_not_reached_is_found_again_quietly(tmp_path):
    """nav-1 for an imported route: "Way back found" and its tone once."""
    app, nav, g, ev, line = NG.imported(tmp_path)
    NG.ride(app, nav, line, 0.0, 900.0)
    la, lo = NG.off_point(line, 1000.0, 150.0)            # 150 m from the route, in a field
    ts = _search_times(app, nav, g, la, lo, 330)
    gaps = [b - a for a, b in zip(ts, ts[1:])]
    assert gaps == [20, 40, 80, 160], (ts, gaps)
    said = [(a[1], a[3]) for a in app.alerts if a[0] == "off_route"]
    assert said == [("Off route", "nav_off"), ("Way back found", "nav_ready")]
    assert g.detour is not None


def test_no_way_back_found_is_said_once(tmp_path, monkeypatch):
    """nav-1: the try made every 300 m after three failed searches does not
    ring the alert again."""
    app, nav, g, ev = NG.followed(tmp_path)
    ar = nav.active
    NG.ride(app, nav, ar.line, 0.0, 600.0)

    def fails(self, job):
        job.err = "too_long"
    monkeypatch.setattr(G.Guide, "_search", fails)
    n = g.searches
    for side in (120.0, 430.0, 740.0, 1050.0):
        la, lo = NG.off_point(ar.line, 700.0, side)
        NG.step(app, nav, la, lo, 6.0, n=75)
    assert g.searches == n + 6                            # three, then one per 300 m
    gave = [a for a in app.alerts if a[2] == "No way back found: straight line"]
    assert len(gave) == 1
    assert [a[3] for a in app.alerts if a[0] == "off_route"] == ["nav_off", "nav_off"]


# fable review 261230 nav-2, fixed: Cancel after a restart left the destination in nav.json;
# guidance started again at every boot
def test_cancel_after_a_restart_forgets_the_destination(tmp_path):
    app, nav, g, ev = NG.make(tmp_path)
    NG.fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Park")
    g.go()
    app2, nav2, g2 = _app(tmp_path)               # the device restarts, no fix yet
    assert g2.resume() and g2.state == "waiting"  # (resumed by the rider: decision 156)
    assert g2.cancel() and g2.state == "idle"     # the rider (or nav.cancel) drops it
    app3, nav3, g3 = _app(tmp_path)               # the next restart
    assert g3.state == "idle" and g3.kept is None


# fable review 261230 nav-3, fixed (decision 261230-161200-156): a destination kept over a
# restart replaced the route the rider loaded before the first fix. The kept destination is
# now an offer; the test was written for a request that waits, so it has both shapes: the
# offer unanswered, and the offer accepted before the route is picked.
@pytest.mark.parametrize("resumed", (False, True))
def test_a_route_loaded_before_the_first_fix_is_not_replaced_by_a_saved_destination(
        tmp_path, resumed):
    app, nav, g, ev, line = NG.imported(tmp_path)
    rid = nav.active.id
    NG.fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Park")
    g.go()                                        # the last ride ended with guidance running
    app2, nav2, g2 = _app(tmp_path)
    assert g2.state == "idle" and g2.kept.name == "Park"
    if resumed:
        assert g2.resume() and g2.state == "waiting"
    assert nav2.load(rid)                         # today's route, picked before the first fix
    NG.step(app2, nav2, HOME[0], HOME[1], n=3)
    assert nav2.active is not None and nav2.active.id == rid
    assert not getattr(nav2.active, "computed", False)
    assert store.load_index(str(tmp_path)).get("active") == rid
    assert g2.state == "idle" and g2.kept is None and g2.searches == 0
    # the loaded route was the rider's answer: nothing is offered at the next start
    app3, nav3, g3 = _app(tmp_path)
    assert g3.kept is None and nav3.active.id == rid


def test_a_route_active_at_the_start_is_not_replaced_by_a_kept_destination(tmp_path):
    """Both on the storage (a power cut between the two writes): the route
    stays loaded and the destination is only offered."""
    import json
    app, nav, g, ev, line = NG.imported(tmp_path)
    rid = nav.active.id
    p = os.path.join(str(tmp_path), "c706", "routes", "nav.json")
    with open(p, "w") as f:
        f.write(json.dumps({"recent": [], "dest": {"lat": PARK[0], "lon": PARK[1],
                                                   "name": "Park"}}))
    app2, nav2, g2 = _app(tmp_path)
    said = []
    g2.listeners.append(lambda e, gd: said.append(e))
    NG.step(app2, nav2, HOME[0], HOME[1], n=5)
    assert nav2.active.id == rid and not getattr(nav2.active, "computed", False)
    assert g2.state == "idle" and g2.searches == 0 and said == ["offer"]
    assert g2.kept.name == "Park"                 # the rider may still say yes
    assert g2.resume() and g2.state == "following" and nav2.active.computed


# fable review 261230 nav-4, fixed: a turn less than 15 m before the next was dropped, so a
# staggered junction announced only its second turn
def test_a_staggered_junction_announces_the_first_turn(tmp_path):
    # east along Main St, left into Short St for 10 m, right into Far St
    net = RH.Net()
    net.node(1, 0, 0)
    net.node(2, 300, 0)
    net.node(3, 600, 0)
    net.node(4, 300, 10)
    net.node(5, 300, 200)
    net.node(6, 600, 10)
    net.node(7, 0, 10)
    net.way([1, 2, 3], RH.ROAD, "Main St")
    net.way([2, 4, 5], RH.ROAD, "Short St")
    net.way([7, 4, 6], RH.ROAD, "Far St")
    _pack(tmp_path, net, "stagger")
    app, nav, g = _app(tmp_path)
    NG.fix(app, *_e7(50, 0))
    assert g.goto(*_e7(550, 10), "Far St east") == "preview"
    g.go()
    x = 50.0
    while x < 300.0:                              # up to the junction with Short St
        NG.step(app, nav, *_e7(x, 0), 5.0, 90.0)
        x += 5.0
    said = [a[1] for a in app.alerts if a[0] == "turn"]
    # what the rider has been told on reaching the first junction is the turn there
    assert said and said[-1].startswith("Left"), said
    # both turns in one banner, ahead and at the junction, with the first one's tone and
    # the name of the road the rider ends up on
    turns = [a for a in app.alerts if a[0] == "turn"]
    assert [t[1] for t in turns] == ["Left in 100 m, then right", "Left, then right"]
    assert turns[0][2] == "Far St" and turns[0][3] == turns[1][3] == "nav_left"
    cue = [c for c in nav.active.cues if c.kind == CU.LEFT][0]
    assert cue.then == CU.RIGHT and abs(cue.d - 250.0) < 2 and cue.text(True) == "Left, Right"
    assert app.tel.get("route_turn") == "Left, Right"
    assert [c.kind for c in nav.active.cues] == [CU.DEPART, CU.LEFT, CU.ARRIVE]


def test_cues_told_together(tmp_path):
    """nav-4, cues.place(): a cue less than 15 m before the next keeps its
    place and takes the next as its `then`; of three in a row the third
    stands alone; DEPART and ARRIVE are never joined."""
    def cues(*kd):
        out = []
        for i, (kind, _d) in enumerate(kd):
            out.append(CU.Cue(i, kind, "way %d" % i, 2 if kind == CU.ROUNDABOUT else 0))
        return CU.place(out, [d for _k, d in kd])
    got = cues((CU.DEPART, 0), (CU.LEFT, 5), (CU.RIGHT, 100), (CU.SLIGHT_LEFT, 110),
               (CU.RIGHT, 120), (CU.ROUNDABOUT, 300), (CU.LEFT, 500), (CU.ROUNDABOUT, 510),
               (CU.RIGHT, 700), (CU.ARRIVE, 705))
    assert [(c.kind, c.then, int(c.d)) for c in got] == [
        (CU.DEPART, 0, 0), (CU.LEFT, 0, 5),                 # the start is not joined
        (CU.RIGHT, CU.SLIGHT_LEFT, 100), (CU.RIGHT, 0, 120),
        (CU.ROUNDABOUT, 0, 300), (CU.LEFT, CU.ROUNDABOUT, 500),
        (CU.RIGHT, 0, 700), (CU.ARRIVE, 0, 705)]            # nor the arrival
    assert got[2].text() == "Right, then slight left" and got[2].name == "way 3"
    assert got[2].text(True) == "Right, Slight L"
    assert got[5].text() == "Left, then roundabout, exit 2" and got[5].text(True) == "Left, Rbt 2"
    assert got[4].text() == "Roundabout, exit 2" and got[1].text() == "Left"


# fable review 261230 nav-5, fixed: without a routing pack the rider who left an imported
# route was told "Finding a way back", then "No way back found"; no search ran
def test_no_way_back_is_promised_without_a_routing_pack(tmp_path):
    app, nav, g, ev, line = NG.imported(tmp_path)
    os.remove(os.path.join(str(tmp_path), "c706", "maps", "oakham.c7n"))
    NG.ride(app, nav, line, 0.0, 900.0)
    la, lo = NG.off_point(line, 1000.0, 150.0)
    n = g.searches
    NG.step(app, nav, la, lo, 6.0, n=80)
    texts = [a[2] for a in app.alerts if a[0] == "off_route"]
    assert texts and "Finding a way back" not in texts and \
        "No way back found: straight line" not in texts, texts
    # told once, with the distance; the straight line to where the route was left is drawn
    assert len(texts) == 1 and texts[0].endswith(" m") and g.searches == n
    assert app.detour is not None and len(app.detour) == 2
    # further on there is still nothing to search with, and nothing more is said
    la2, lo2 = NG.off_point(line, 1000.0, 470.0)
    NG.step(app, nav, la2, lo2, 6.0, n=60)
    assert len([a for a in app.alerts if a[0] == "off_route"]) == 1 and g.searches == n
    # back on the route the line goes
    NG.ride(app, nav, line, 1000.0, 1100.0)
    assert app.detour is None and nav.active.matcher.state == "on"


@pytest.mark.parametrize("why", ("routing_off", "hotspot", "left_the_pack"))
def test_no_way_back_is_promised_when_none_can_be_searched(tmp_path, why):
    """nav-5 for a destination: with routing switched off, a search refused,
    or no pack where the rider is, "Off route" gives the distance and the
    straight line to the destination shows at once."""
    app, nav, g, ev = NG.followed(tmp_path)
    ar = nav.active
    NG.ride(app, nav, ar.line, 0.0, 600.0)
    if why == "routing_off":
        app.settings.set("nav_routing", False)
    elif why == "hotspot":
        class Hotspot:
            state = "on"
        app.hotspot = Hotspot()
    else:
        os.remove(os.path.join(str(tmp_path), "c706", "maps", "oakham.c7n"))
    la, lo = NG.off_point(ar.line, 700.0)
    n = g.searches
    NG.step(app, nav, la, lo, 6.0, n=40)
    off = [a for a in app.alerts if a[0] == "off_route"]
    assert len(off) == 1 and off[0][1] == "Off route" and off[0][2].endswith(" m"), off
    assert g.searches == n and g.state == "following"
    assert app.detour is not None and len(app.detour) == 2
    assert abs(app.tel.get("route_left") - G.line_to(la, lo, PARK[0], PARK[1])[0]) < 5
    if why == "hotspot":
        # the hotspot goes off: 300 m on, the search runs and the route is told
        app.hotspot.state = "off"
        la2, lo2 = NG.off_point(ar.line, 700.0, 430.0)
        NG.step(app, nav, la2, lo2, 6.0, n=30)
        assert g.searches == n + 1 and nav.active is not ar
        assert [a[1] for a in app.alerts if a[0] == "off_route"] == ["Off route",
                                                                     "Route updated"]


# fable review 261230 nav-6, fixed: turn and re-route banners gave metres and kilometres to a
# rider who chose imperial units
def test_turn_banners_use_the_riders_units(tmp_path):
    app, nav, g, ev = NG.followed(tmp_path)
    app.profile.units = "imperial"
    ar = nav.active
    NG.ride(app, nav, ar.line, 0.0, 700.0)
    early = [a[1] for a in app.alerts if a[0] == "turn" and " in " in a[1]]
    assert early
    for t in early:
        assert not t.endswith(" m") and not t.endswith(" km"), t
        assert t.endswith(" ft"), t                 # 100 m ahead: "Left in 350 ft"
    # off the route and the new route, in the same units
    la, lo = NG.off_point(ar.line, 800.0)
    app.settings.set("nav_reroute", False)
    NG.step(app, nav, la, lo, 6.0, n=20)
    off = [a for a in app.alerts if a[1] == "Off route"]
    assert len(off) == 1 and off[0][2].endswith(" ft"), off
    app.settings.set("nav_reroute", True)
    NG.step(app, nav, la, lo, 6.0, n=30)
    upd = [a for a in app.alerts if a[1] == "Route updated"]
    assert len(upd) == 1 and upd[0][2].endswith(" mi to go"), upd


def test_banner_distances():
    assert G.dist_text(104.0) == "100 m" and G.dist_text(996.0) == "1000 m"
    assert G.dist_text(1250.0) == "1.2 km" or G.dist_text(1250.0) == "1.3 km"
    assert G.dist_text(100.0, True) == "350 ft" and G.dist_text(30.0, True) == "100 ft"
    assert G.dist_text(300.0, True) == "1000 ft"    # below 0.2 mi: feet, to 50
    assert G.dist_text(400.0, True) == "0.2 mi" and G.dist_text(5000.0, True) == "3.1 mi"


# fable review 261230 nav-7, fixed: a 48-character name of 3-byte characters made nav.status
# and nav.recent answer "too big" at the smallest frame, and its nav event was dropped
def test_status_and_recent_fit_the_smallest_frame_with_a_48_character_name(tmp_path):
    async def body():
        app, nav, g, r = LNK.rig(tmp_path)
        r.t.max_frame = F.MIN_FRAME
        NG.fix(app, *HOME)
        name = "\u6771" * 48                      # link-protocol.md 3.10: 48 characters are kept
        a = await r.req(op="nav.goto", lat=PARK[0], lon=PARK[1], name=name)
        assert a["ok"]
        st = await r.req(op="nav.status")
        assert st["ok"], st
        g.go()
        rec = await r.req(op="nav.recent")
        assert rec["ok"] and len(rec["places"]) == 1, rec
        # the name is kept whole characters, 80 bytes at most (link-protocol.md 3.10)
        kept = st["name"]
        assert kept == "\u6771" * 26 and len(kept.encode()) == 78
        assert rec["places"][0]["name"] == kept and g.recent[0]["name"] == kept
        # every state that carries the name fits, with the largest numbers
        from c706.link import cbor
        big = 0xFFFFFFFF
        for d in ({"id": big, "ok": True, "nav": "preview", "name": kept, "dist": big,
                   "line": True},
                  {"id": big, "ok": True, "nav": "following", "name": kept, "left": big},
                  {"id": big, "ok": True, "nav": "failed", "name": kept, "err": "too long"},
                  {"evt": "nav", "state": "following", "name": kept, "dist": big, "line": True},
                  {"id": big, "ok": True, "next": big,
                   "places": [{"lat": -900000000, "lon": -1800000000, "name": kept, "t": big}]}):
            assert len(cbor.encode(d)) <= F.MIN_FRAME, d
    LR.run(body())


@pytest.mark.parametrize("name, kept", [
    ("A" * 60, "A" * 48),                           # 48 characters
    ("\u00e9" * 48, "\u00e9" * 40),                 # 2 bytes each: 80 bytes
    ("\u6771" * 48, "\u6771" * 26),                 # 3 bytes each: 78 bytes, not 80
    ("\U0001F6B2" * 30, "\U0001F6B2" * 20),         # 4 bytes each
    ("Caf\u00e9 " + "\u6771" * 40, "Caf\u00e9 " + "\u6771" * 24),
    ("", "Map point"),
])
def test_names_are_cut_at_a_character_within_48_characters_and_80_bytes(tmp_path, name, kept):
    app, nav, g, ev = NG.make(tmp_path)
    NG.fix(app, *HOME)
    g.goto(PARK[0], PARK[1], name)
    assert g.req.name == kept and len(kept.encode()) <= G.NAME_BYTES
    g.go()
    # ... and the same after a restart, from nav.json
    app2, nav2, g2 = _app(tmp_path)
    assert g2.kept.name == kept
    if kept != "Map point":
        assert g2.recent[0]["name"] == kept


def _threads(app, g):
    """Searches as on the device: each runs in a thread and ends later.
    -> (running, finish): the jobs whose thread is alive, and finish(job)
    that lets one end (the search itself, then Guide._done on the UI task)."""
    running = []

    def spawn(job):
        g.job = job
        g.searches += 1
        job.size = "all"
        job.speed_kmh = 20.0
        job.t0 = app.clock.ticks_ms()
        running.append(job)

    def finish(job):
        running.remove(job)
        g._search(job)
        g._done(job)
    g._spawn = spawn
    return running, finish


# fable review 261230 nav-8, fixed: a destination sent while a re-route search ran started a
# second search beside it (two 1.5 MiB blocks, or EBUSY from the worker: "Routing data error")
def test_a_destination_during_a_reroute_does_not_run_two_searches(tmp_path):
    app, nav, g, ev = NG.followed(tmp_path)
    ar = nav.active
    NG.ride(app, nav, ar.line, 0.0, 600.0)
    running, finish = _threads(app, g)
    la, lo = NG.off_point(ar.line, 700.0)
    NG.step(app, nav, la, lo, 6.0, n=16)
    assert [j.kind for j in running] == ["reroute"]
    g.goto(FAR[0], FAR[1], "Far", source="phone")
    alive = [j.kind for j in running if not j.cancelled]
    assert len(alive) <= 1, alive
    # the re-route is cancelled and the destination waits for its thread to end
    assert [(j.kind, j.cancelled) for j in running] == [("reroute", True)]
    assert g.state == "searching" and g.job.kind == "dest" and g.status()["pct"] == 0
    NG.step(app, nav, la, lo, 6.0, n=30)          # nothing else starts meanwhile
    assert len(running) == 1
    finish(running[0])                            # the cancelled search comes back
    assert [(j.kind, j.cancelled) for j in running] == [("dest", False)]
    assert nav.active is ar                       # its result is not used
    finish(running[0])
    assert g.state == "preview" and g.plan.dest.name == "Far" and not g.plan.crow
    assert g.guiding == "following" and not running


def test_a_second_destination_waits_for_the_first_search_to_end(tmp_path):
    """nav-8, the same for two destinations in a row (the phone sends one,
    then another): one thread at a time."""
    app, nav, g, ev = NG.make(tmp_path)
    NG.fix(app, *HOME)
    running, finish = _threads(app, g)
    assert g.goto(PARK[0], PARK[1], "Park") == "searching"
    assert g.goto(FAR[0], FAR[1], "Far") == "searching"
    assert [(j.name, j.cancelled) for j in running] == [("Park", True)]
    assert g.goto(PARK[0] + 5000, PARK[1], "Third") == "searching"   # replaces the one waiting
    assert len(running) == 1 and g.searches == 1
    finish(running[0])
    assert [(j.name, j.cancelled) for j in running] == [("Third", False)]
    finish(running[0])
    assert g.state == "preview" and g.plan.dest.name == "Third" and g.searches == 2


def test_cancel_drops_a_search_that_waits_for_another_to_end(tmp_path):
    app, nav, g, ev = NG.make(tmp_path)
    NG.fix(app, *HOME)
    running, finish = _threads(app, g)
    g.goto(PARK[0], PARK[1], "Park")
    g.goto(FAR[0], FAR[1], "Far")
    assert g.cancel() and g.state == "idle"
    finish(running[0])
    assert not running and g.state == "idle" and g.job is None and g.searches == 1


def test_a_reroute_does_not_start_beside_a_search_that_is_ending(tmp_path):
    """nav-8 from the other side: a destination's search was cancelled and
    its thread has not ended; the re-route waits for it."""
    app, nav, g, ev = NG.followed(tmp_path)
    ar = nav.active
    NG.ride(app, nav, ar.line, 0.0, 600.0)
    running, finish = _threads(app, g)
    g.goto(FAR[0], FAR[1], "Far")
    g.cancel()                                    # the preview's Cancel while searching
    assert [(j.kind, j.cancelled) for j in running] == [("dest", True)]
    la, lo = NG.off_point(ar.line, 700.0)
    NG.step(app, nav, la, lo, 6.0, n=30)
    assert len(running) == 1                      # off the route, but the thread is alive
    finish(running[0])
    NG.step(app, nav, la, lo, 6.0, n=2)
    assert [(j.kind, j.cancelled) for j in running] == [("reroute", False)]
    finish(running[0])
    assert nav.active is not ar and g.state == "following"


def test_memory_is_looked_at_when_the_waiting_search_starts(tmp_path, monkeypatch):
    """nav-8: while the cancelled search still holds its block the new one
    is not refused for memory; it is when the block is back and there is
    still too little."""
    import sys
    import types
    from c706.routing import router as RT
    app, nav, g, ev = NG.make(tmp_path)
    NG.fix(app, *HOME)
    running, finish = _threads(app, g)
    g.goto(PARK[0], PARK[1], "Park")
    free = [RT.MEM_BYTES]                         # the first search holds the rest
    fake = types.ModuleType("c7rt")
    fake.heap = lambda: (0, 0, free[0], free[0])
    monkeypatch.setitem(sys.modules, "c7rt", fake)
    assert g.goto(FAR[0], FAR[1], "Far") == "searching"
    free[0] = 4 * 1024 * 1024                     # the block came back with the thread
    finish(running[0])
    assert [j.name for j in running] == ["Far"]
    g.goto(PARK[0], PARK[1], "Park")
    free[0] = RT.MEM_BYTES                        # something else took the memory
    finish(running[0])
    assert not running and g.state == "failed" and g.err == "memory" and g.job is None


def _loop(x0):
    net = RH.Net()
    net.node(1, x0, 0)
    net.node(2, x0, 1000)
    net.node(3, x0 + 300, 1000)
    net.node(4, x0 + 300, 0)
    net.way([1, 2, 3, 4, 1], RH.ROAD, "Loop")
    return net


def _two_countries(tmp_path):
    # a small country whose rectangle reaches over the border, and its neighbour
    _pack(tmp_path, _loop(0), "small", (-500, -500, 6000, 1500))
    _pack(tmp_path, _loop(5000), "big", (4000, -5000, 20000, 5000))
    assert len(RP.list_packs(str(tmp_path))) == 2


# fable review 261230 nav-9, fixed: of two packs whose rectangles overlap the smaller was
# used even when it had no road at either end ("No road near that point")
def test_a_trip_in_the_larger_of_two_overlapping_packs_is_found(tmp_path):
    _two_countries(tmp_path)
    app, nav, g = _app(tmp_path)
    NG.fix(app, *_e7(5000, 100))
    assert g.goto(*_e7(5300, 900), "Over the border") == "preview", g.err
    assert not g.plan.crow
    assert 1250 < g.plan.dist_m < 1350 and g.searches == 1
    # a trip the smaller pack has roads for still uses it
    NG.fix(app, *_e7(0, 100))
    assert g.goto(*_e7(300, 900), "At home") == "preview" and not g.plan.crow
    # no road in either pack: said once, after both were tried
    NG.fix(app, *_e7(5000, 100))
    assert g.goto(*_e7(4100, 1400), "Nowhere") == "failed" and g.err == "no_road"


def test_packs_for_lists_every_pack_that_holds_the_points_smallest_first(tmp_path):
    _two_countries(tmp_path)
    root = str(tmp_path)
    both = RP.packs_for(root, (_e7(5000, 100), _e7(5300, 900)))
    assert [os.path.basename(p) for p in both] == ["small.c7n", "big.c7n"]
    assert RP.pack_for(root, (_e7(5000, 100),)) == both[0]
    one = RP.packs_for(root, (_e7(0, 100), _e7(300, 900)))
    assert [os.path.basename(p) for p in one] == ["small.c7n"]
    assert [os.path.basename(p) for p in RP.packs_for(root, (_e7(12000, 100),))] == ["big.c7n"]
    assert RP.packs_for(root, (_e7(0, 100), _e7(12000, 0))) == []
    assert RP.pack_for(root, (_e7(30000, 0),)) is None


def test_ends_in_two_packs_fail_clearly(tmp_path):
    """Decision 261230-230000-190: one routing pack has a road at the start,
    another at the end, and none has both: "Ends in different packs", for a
    search over packs whose rectangles hold both ends and for ends that no
    one rectangle holds (a straight line, with that reason)."""
    _pack(tmp_path, _loop(0), "west", (-500, -500, 8000, 1500))
    _pack(tmp_path, _loop(5000), "east", (-1000, -5000, 20000, 5000))
    app, nav, g = _app(tmp_path)
    NG.fix(app, *_e7(0, 100))
    assert g.goto(*_e7(5300, 900), "Over the border") == "failed"
    assert g.err == "two_packs" and G.ERRORS["two_packs"][0] == "Ends in different packs"
    assert g.status()["err"] == "no road"


def test_ends_no_one_pack_holds_give_the_straight_line_with_the_reason(tmp_path):
    _two_countries(tmp_path)
    app, nav, g = _app(tmp_path)
    NG.fix(app, *_e7(0, 100))
    assert g.goto(*_e7(12000, 0), "Far over the border") == "preview"
    assert g.plan.crow and g.plan.why == "two_packs"
    assert G.CROW_WHY["two_packs"] == "Ends in different packs"
    NG.fix(app, *_e7(0, 100))
    assert g.goto(*_e7(40000, 0), "Nowhere") == "preview"
    assert g.plan.crow and g.plan.why == "no_pack"


def test_a_reroute_in_the_larger_of_two_overlapping_packs(tmp_path):
    """nav-9 for the search made when the rider leaves the route."""
    _two_countries(tmp_path)
    app, nav, g = _app(tmp_path)
    NG.fix(app, *_e7(5000, 100))
    g.goto(*_e7(5300, 900), "Over the border")
    g.go()
    ar = nav.active
    y = 100.0
    while y < 500.0:                              # north along the west side
        NG.step(app, nav, *_e7(5000, y), 5.0, 0.0)
        y += 5.0
    assert ar.matcher.state == "on"
    n = g.searches
    NG.step(app, nav, *_e7(5150, 520), 6.0, 90.0, n=16)   # into the middle of the loop
    assert g.searches == n + 1 and nav.active is not ar and g.state == "following"
    assert [a[1] for a in app.alerts if a[0] == "off_route"] == ["Off route", "Route updated"]


# fable review 261230 nav-10, fixed: with preferences that are not the defaults every search
# built the 4096-entry cost table twice (the Router's default, then the rider's)
def test_the_cost_table_is_kept_between_searches(tmp_path, monkeypatch):
    calls = [0]
    real = profile.factor

    def counted(attr, prefs, *more):
        calls[0] += 1
        return real(attr, prefs, *more)
    monkeypatch.setattr(profile, "factor", counted)
    app, nav, g, ev = NG.make(tmp_path, nav_big=2)
    NG.fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Park")
    g.cancel()
    calls[0] = 0
    g.goto(PARK[0], PARK[1], "Park")              # the same preferences again
    assert calls[0] == 0, "%d tables built" % (calls[0] // 4096)
    assert g.state == "preview" and not g.plan.crow
    # changed preferences: one table, not two
    app.settings.set("nav_gravel", 2)
    g.goto(PARK[0], PARK[1], "Park")
    assert calls[0] == 4096
    # the search used the rider's table, not the default's
    from c706.routing import pack as RP2
    from c706.routing.router import Router
    pk = RP2.NetPack(RH.OAKHAM)
    r = Router(pk, RH.c7route, 1 << 20, prefs=g.prefs())
    assert r.prefs["gravel"] == 2 and r.prefs["big"] == 2 and r.table is profile.table(g.prefs())
    r.close()
    pk.close()


# fable review 261230 nav-11, fixed: a recent place whose "t" is not a number in nav.json made
# nav.recent answer "internal"
def test_recent_places_survive_a_damaged_time(tmp_path):
    async def body():
        d = os.path.join(str(tmp_path), "c706", "routes")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, "nav.json"), "w") as f:
            f.write('{"recent": [{"lat": 520000000, "lon": 0, "name": "a", "t": "x"}, '
                    '{"lat": 521000000, "lon": 0, "name": "b", "t": -5}]}')
        app, nav, g, r = LNK.rig(tmp_path)
        rec = await r.req(op="nav.recent")
        assert rec["ok"], rec
        for p in rec["places"]:
            assert isinstance(p["t"], int) and p["t"] >= 0
        assert [(p["name"], p["t"]) for p in rec["places"]] == [("a", 0), ("b", 0)]
        # whatever a device object hands the engine, the row is sent
        g.recent.append({"lat": 1, "lon": 2, "name": None, "t": [3]})
        g.recent.append({"lat": 1, "lon": 2, "name": "c", "t": True})
        g.recent.append({"lat": 1, "lon": 2, "name": "d", "t": 1798588800})
        rec = await r.req(op="nav.recent")
        assert rec["ok"] and [p["t"] for p in rec["places"]] == [0, 0, 0, 0, 1798588800]
    LR.run(body())


@pytest.mark.parametrize("t, kept", [(1798588800, 1798588800), (1798588800.7, 1798588800),
                                     ("x", 0), (-5, 0), (None, 0), (True, 0), ([1], 0),
                                     (1e30, 0), (float("nan"), 0)])
def test_a_recent_places_time_is_a_whole_number_or_zero(t, kept):
    assert G._time(t) == kept and isinstance(G._time(t), int)


# fable review 261230 nav-12, fixed: a way back found for a route the rider had since
# replaced was attached to the new route
def test_a_way_back_for_the_old_route_is_dropped_when_another_route_is_loaded(tmp_path):
    import test_route_helpers as H
    app, nav, g, ev, line = NG.imported(tmp_path)
    pts = H.walk([(90, 800)], start=PARK)
    H.write_gpx(os.path.join(str(tmp_path), "c706", "routes", "other.gpx"), pts, name="Other")
    other = store.import_source(str(tmp_path), "other.gpx", created=H.T0)
    running, finish = _threads(app, g)            # as on the device: the search ends later
    NG.ride(app, nav, line, 0.0, 900.0)
    la, lo = NG.off_point(line, 1000.0, 150.0)
    NG.step(app, nav, la, lo, 6.0, n=16)
    assert [j.kind for j in running] == ["rejoin"]
    assert nav.load(other)                        # the rider picks another route meanwhile
    job = running[0]
    assert job.cancelled and g.job is None        # the search is told to stop
    finish(job)
    assert g.detour is None and app.detour is None
    assert not [a for a in app.alerts if a[1] == "Way back found"]


def test_a_way_back_that_was_not_cancelled_is_still_not_attached_to_another_route(tmp_path):
    """nav-12, the second guard: a result is only used for the route its
    search was started for."""
    import test_route_helpers as H
    app, nav, g, ev, line = NG.imported(tmp_path)
    pts = H.walk([(90, 800)], start=PARK)
    H.write_gpx(os.path.join(str(tmp_path), "c706", "routes", "other.gpx"), pts, name="Other")
    other = store.import_source(str(tmp_path), "other.gpx", created=H.T0)
    running, finish = _threads(app, g)
    NG.ride(app, nav, line, 0.0, 900.0)
    la, lo = NG.off_point(line, 1000.0, 150.0)
    NG.step(app, nav, la, lo, 6.0, n=16)
    job = running[0]
    assert nav.load(other)
    job.cancelled = False                         # as if the stop had not reached it
    g.job = job
    finish(job)
    assert g.detour is None and app.detour is None and nav.active.id == other


# ---- the review's unconfirmed suspicions in this track: both confirmed, both closed ----

@pytest.mark.parametrize("how", ("station", "download", "session"))
def test_no_search_while_wifi_is_on_for_the_map_installer(tmp_path, how):
    """Suspicion: "a route search and the installer do not exclude each
    other". Confirmed for the search (a destination sent during a download
    was searched for); it is refused now, as beside the hotspot. One reason
    for the station, a download and the open pack list."""
    from c706.maps import install
    app, nav, g, ev = NG.make(tmp_path)
    NG.fix(app, *HOME)

    class Station:
        state = "connected"

    class Installer:
        job = None
        _session = False
        active = install.Installer.active         # the installer's own rule
    if how == "station":
        app.station = Station()                   # Menu > Maps joined a network
    else:
        app.map_install = Installer()
        if how == "download":
            app.map_install.job = object()        # a download runs
        else:
            app.map_install._session = True       # the pack list is open
    assert g.goto(PARK[0], PARK[1], "Park") == "failed"
    assert g.err == "wifi" and g.searches == 0 and g.status()["err"] == "wifi"
    assert G.ERRORS["wifi"] == ("Wi-Fi is on", "Leave Menu > Maps to find a route.")
    assert g.straight() and g.plan.crow           # the straight line is still offered
    g.cancel()
    # Wi-Fi off again: the same destination is searched for
    if how == "station":
        app.station.state = "off"
    else:
        app.map_install.job = None
        app.map_install._session = False
    assert g.goto(PARK[0], PARK[1], "Park") == "preview" and g.searches == 1


def test_a_cancelled_search_keeps_the_map_installer_out_until_its_thread_ends(tmp_path):
    """The two tracks met here: the installer's side asked for Guide.job,
    which a cancel clears at once, while the search's thread reads the
    routing pack until its next slice (Guide._thread)."""
    from c706.maps import install
    app, nav, g, ev = NG.make(tmp_path)
    NG.fix(app, *HOME)
    assert not g.searching() and not install.searching(app)
    running, finish = _threads(app, g)
    assert g.goto(PARK[0], PARK[1], "Park") == "searching"
    assert install.searching(app)
    g.cancel()
    assert g.job is None and len(running) == 1
    assert g.searching() and install.searching(app)       # its thread still has the pack open
    finish(running[0])
    assert not g.searching() and not install.searching(app)


def test_no_reroute_while_wifi_is_on_for_the_map_installer(tmp_path):
    app, nav, g, ev = NG.followed(tmp_path)
    ar = nav.active
    NG.ride(app, nav, ar.line, 0.0, 600.0)

    class Station:
        state = "connecting"
    app.station = Station()
    la, lo = NG.off_point(ar.line, 700.0)
    n = g.searches
    NG.step(app, nav, la, lo, 6.0, n=40)
    assert g.searches == n and nav.active is ar
    off = [a for a in app.alerts if a[0] == "off_route"]
    assert len(off) == 1 and off[0][2].endswith(" m")     # no way back is promised


@pytest.mark.parametrize("keep", (0.9, 0.5, 0.01))
def test_a_routing_pack_that_is_cut_short_is_refused_when_opened(tmp_path, keep):
    """Suspicion: "a truncated .c7n opens and fails only when a search needs
    a tile past the cut". Confirmed (with 90 % of the file a near trip was
    found and a far one failed); the size in the header is compared now."""
    app, nav, g, ev = NG.make(tmp_path)
    p = os.path.join(str(tmp_path), "c706", "maps", "oakham.c7n")
    with open(RH.OAKHAM, "rb") as f:
        data = f.read()
    with open(p, "wb") as f:
        f.write(data[:max(80, int(len(data) * keep))])
    with pytest.raises(ValueError):
        RP.NetPack(p)
    NG.fix(app, *HOME)
    for dest in (PARK, FAR):                      # near and far alike, and at once
        assert g.goto(dest[0], dest[1], "x") == "failed" and g.err == "data"
        assert G.ERRORS["data"][0] == "Routing data error"
        g.cancel()
    # the whole file again: found
    with open(p, "wb") as f:
        f.write(data)
    assert g.goto(PARK[0], PARK[1], "Park") == "preview"
    # (a file longer than its header says is read as before)
    with open(p, "ab") as f:
        f.write(b"\0" * 100)
    pk = RP.NetPack(p)
    pk.close()


def test_helpers_are_not_the_reason(tmp_path):
    """The helpers above work: the staggered network routes as drawn, and the
    cue that is kept is the second turn."""
    net = RH.Net()
    net.node(1, 0, 0)
    net.node(2, 300, 0)
    net.node(4, 300, 10)
    net.node(6, 600, 10)
    net.way([1, 2], RH.ROAD, "Main St")
    net.way([2, 4], RH.ROAD, "Short St")
    net.way([4, 6], RH.ROAD, "Far St")
    _pack(tmp_path, net, "plain")
    app, nav, g = _app(tmp_path)
    NG.fix(app, *_e7(50, 0))
    assert g.goto(*_e7(550, 10), "x") == "preview"
    assert 500 < g.plan.dist_m < 520
    assert g.plan.route.cues[0].kind == CU.DEPART and g.plan.route.cues[-1].kind == CU.ARRIVE
