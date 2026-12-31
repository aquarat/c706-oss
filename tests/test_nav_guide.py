# SPDX-License-Identifier: GPL-3.0-or-later
"""The navigation core (c706.route.guide, docs/design/routing.md
"Navigation"): destinations and their states, straight-line guidance, the
two switches, refusals, following a found route with its cues, arrival,
re-routing to a destination, re-joining an imported route, recent
destinations, back to start, and what survives a restart. The Oakham
routing pack stands in for the device's; positions are points of routes
found on it (public roads)."""

import math
import os
import shutil

import pytest

import routing_helpers as RH  # noqa: F401  (puts sim/hostmods and tools/routepack on the path)
import test_route_helpers as H

from c706.route import guide as G
from c706.route import store
from c706.route.nav import Nav
from c706.routing import line as LN
from c706.routing import router as RT

# two places in Oakham, 1e-7 degrees: Hilltop Drive and Burley Park Way
HOME = (526830000, -7400000)
PARK = (526600000, -7200000)
FAR = (526520000, -6900000)


class App(H.StubApp):
    def __init__(self, root, **settings):
        H.StubApp.__init__(self, root)
        self.settings = H.StubSettings(**settings)
        self.alerts = []
        self.cleared = []
        self.detour = None
        self.route_marks = None
        self.hotspot = None
        self.history = None

    def alert(self, key, title, text="", kind="alert", persistent=False, sound=None):
        self.alerts.append((key, title, text, sound))

    def clear_alert(self, key):
        self.cleared.append(key)


def make(tmp_path, pack=True, **settings):
    root = str(tmp_path)
    if pack:
        os.makedirs(os.path.join(root, "c706", "maps"), exist_ok=True)
        shutil.copy(RH.OAKHAM, os.path.join(root, "c706", "maps", "oakham.c7n"))
    app = App(root, **settings)
    app.nav = nav = Nav(app)
    events = []
    nav.guide.listeners.append(lambda ev, g: events.append((ev, g.state)))
    return app, nav, nav.guide, events


def fix(app, la, lo, speed=6.0, heading=None):
    tel = app.tel
    tel.put("lat", la / 1e7)
    tel.put("lon", lo / 1e7)
    tel.put("speed", speed)
    if heading is not None:
        tel.put("heading", heading)


def step(app, nav, la=None, lo=None, speed=6.0, heading=None, n=1):
    for _ in range(n):
        if la is not None:
            fix(app, la, lo, speed, heading)
        nav.step()
        app.clock.advance(1000)


def ride(app, nav, line, d0, d1, v=6.0):
    """Ride the line from d0 to d1 metres at v m/s, a fix a second."""
    d = d0
    while d <= d1:
        x, y = line.point_at(d)
        la, lo = LN.lat_e7(y), LN.lon_e7(x)
        x2, y2 = line.point_at(min(d + 10.0, line.total))
        hd = (math.degrees(math.atan2(x2 - x, -(y2 - y))) + 360.0) % 360.0
        step(app, nav, la, lo, v, hd)
        d += v
    return la, lo


# ------------------------------------------------------------ requests

def test_a_destination_is_found_previewed_and_followed(tmp_path):
    app, nav, g, ev = make(tmp_path)
    fix(app, *HOME)
    assert g.state == "idle" and g.status() == {"nav": "idle"}
    assert g.goto(PARK[0], PARK[1], "Burley Park") == "preview"
    assert ev == [("state", "searching"), ("ready", "preview")]
    plan = g.plan
    assert not plan.crow and 3800 < plan.dist_m < 4300
    assert plan.summary is not None and abs(plan.summary.length_m - plan.dist_m) < 50
    assert plan.route.profile is not None and len(plan.route.cues) >= 4
    assert g.status() == {"nav": "preview", "name": "Burley Park", "dist": int(plan.dist_m)}
    # nothing is followed before Go
    assert nav.active is None and app.route is None and g.guiding is None
    assert g.go()
    assert g.state == "following" and nav.active is plan.route and app.route is plan.route.path
    assert nav.active.computed and nav.active.name == "Burley Park"
    assert g.dest.name == "Burley Park" and g.recent[0]["name"] == "Burley Park"
    assert g.start == HOME
    # the search's memory is gone and the pack is closed
    assert g.job is None and g.last_stats["settled"] > 100
    saved = store.routes_dir(str(tmp_path)) + "/nav.json"
    assert '"Burley Park"' in open(saved).read()
    # no file of the route is written
    assert store.load_index(str(tmp_path))["routes"] == []
    assert g.cancel() and g.state == "idle" and nav.active is None and app.route is None


def test_a_destination_waits_for_the_first_fix(tmp_path):
    app, nav, g, ev = make(tmp_path)
    assert g.goto(PARK[0], PARK[1], "Park") == "waiting"
    step(app, nav)
    assert g.state == "waiting" and g.status() == {"nav": "waiting", "name": "Park"}
    step(app, nav, *HOME)
    assert g.state == "preview" and not g.plan.crow


def test_bad_coordinates_are_refused(tmp_path):
    app, nav, g, ev = make(tmp_path)
    for la, lo in ((910000000, 0), (0, 1810000000), (51.5, -0.1), (None, 0), (True, 0)):
        with pytest.raises(ValueError):
            g.goto(la, lo, "x")
    assert g.state == "idle"


def test_no_routing_pack_gives_a_straight_line(tmp_path):
    app, nav, g, ev = make(tmp_path, pack=False)
    fix(app, *HOME)
    assert g.goto(PARK[0], PARK[1], "Park") == "preview"
    assert g.plan.crow and g.plan.why == "no_pack"
    assert G.CROW_WHY["no_pack"] == "No routing data here"
    assert 2800 < g.plan.dist_m < 3000
    assert g.status()["line"] is True
    assert g.go() and g.state == "crow"
    step(app, nav, *HOME)
    tel = app.tel
    assert abs(tel.get("route_left") - g_dist(HOME, PARK)) < 2
    assert abs(tel.get("dest_dist") - tel.get("route_left")) < 0.01
    assert 140 < tel.get("dest_bearing") < 160            # south-east
    assert tel.get("route_eta") is not None               # at 20 km/h without a history
    assert abs(tel.get("route_eta") - app.clock.utc() - tel.get("route_left") * 3.6 / 20) < 3
    # the straight line is the map's second line
    assert app.detour is not None and len(app.detour) == 2
    assert g.status() == {"nav": "crow", "name": "Park", "left": int(tel.get("route_left"))}
    # at the destination, slow: arrived
    step(app, nav, PARK[0] + 100, PARK[1], speed=0.5, n=8)
    assert ("nav_arrived", "Arrived", "Park", "nav_arrive") in app.alerts
    assert g.state == "idle" and ("arrived", "idle") in ev


def g_dist(a, b):
    return G.line_to(a[0], a[1], b[0], b[1])[0]


def test_routing_switched_off_gives_a_straight_line(tmp_path):
    app, nav, g, ev = make(tmp_path, nav_routing=False)
    fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Park")
    assert g.plan.crow and g.plan.why == "off" and g.searches == 0


def test_a_search_is_refused_while_the_hotspot_is_on(tmp_path):
    app, nav, g, ev = make(tmp_path)

    class Hotspot:
        state = "on"
    app.hotspot = Hotspot()
    fix(app, *HOME)
    assert g.goto(PARK[0], PARK[1], "Park") == "failed"
    assert g.err == "hotspot" and g.searches == 0
    assert g.status() == {"nav": "failed", "name": "Park", "err": "hotspot"}
    assert G.ERRORS["hotspot"][0] == "Wi-Fi hotspot is on"
    # the straight line is offered
    assert g.straight() and g.state == "preview" and g.plan.crow and g.plan.why == "chosen"
    # with the hotspot off the same request searches
    app.hotspot.state = "off"
    assert g.goto(PARK[0], PARK[1], "Park") == "preview" and not g.plan.crow


def test_route_too_long_fails_loudly_and_keeps_nothing(tmp_path, monkeypatch):
    app, nav, g, ev = make(tmp_path)
    monkeypatch.setattr(RT, "MEM_BYTES", 16 * 1024)      # a block no trip fits in
    fix(app, *HOME)
    # (FAR is on a gravel path: the search tries once more with the surface
    # settings eased, test_a_place_only_gravel_reaches; 16 KB is too small
    # for that too)
    assert g.goto(FAR[0], FAR[1], "Far") == "failed"
    assert g.err == "too_long" and g.plan is None and g.job is None
    assert g.status()["err"] == "too long"
    assert G.ERRORS["too_long"] == ("Route too long",
                                    "The C706 cannot work out a route this long.")
    assert ("failed", "failed") in ev
    assert g.straight() and g.plan.crow
    assert g.cancel() and g.state == "idle"


def test_a_place_only_gravel_reaches(tmp_path, monkeypatch):
    """Rutland Water's shore paths are gravel and no road is within 200 m of
    FAR: a search that runs out of memory goes once more with gravel and
    off-road eased to Less, and the preview says how much gravel it uses
    (decision 261230-230000-189)."""
    app, nav, g, ev = make(tmp_path)
    monkeypatch.setattr(RT, "MEM_BYTES", 24 * 1024)
    fix(app, *HOME)
    assert g.goto(FAR[0], FAR[1], "Far") == "preview"
    notes = g.plan.route.summary.notes()
    assert any(n.startswith("Uses ") and n.endswith(" of gravel") for n in notes), notes


def test_no_road_near_the_point(tmp_path):
    app, nav, g, ev = make(tmp_path)
    fix(app, *HOME)
    # inside the pack's bounds, but nothing within two tiles
    lake = (526700000, -6810000)
    st = g.goto(lake[0], lake[1], "Water")
    if st == "failed":
        assert g.err == "no_road" and g.status()["err"] == "no road"
    else:
        assert not g.plan.crow          # a road was near after all


def test_send_and_go_starts_at_once_when_idle_only(tmp_path):
    app, nav, g, ev = make(tmp_path)
    fix(app, *HOME)
    assert g.goto(PARK[0], PARK[1], "Park", go=True) == "following"
    g.cancel()
    app.ride.state = "running"                            # riding: the preview is offered
    assert g.goto(PARK[0], PARK[1], "Park", go=True) == "preview"


def test_a_new_request_leaves_the_running_guidance_until_go(tmp_path):
    app, nav, g, ev = make(tmp_path)
    fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Park")
    g.go()
    first = nav.active
    assert g.goto(FAR[0], FAR[1], "Far") == "preview"
    assert g.guiding == "following" and nav.active is first and g.dest.name == "Park"
    g.cancel()                                            # drops the request only
    assert g.state == "following" and nav.active is first
    g.goto(FAR[0], FAR[1], "Far")
    g.go()
    assert nav.active is not first and g.dest.name == "Far"
    assert [r["name"] for r in g.recent] == ["Far", "Park"]


def test_recent_destinations_keep_ten_places_newest_first(tmp_path):
    app, nav, g, ev = make(tmp_path, pack=False)
    fix(app, *HOME)
    for i in range(13):
        g.goto(PARK[0] + i * 10000, PARK[1], "Place %d" % i)
        g.go()
    assert len(g.recent) == 10 and g.recent[0]["name"] == "Place 12"
    # the same place again moves to the head and is not listed twice
    g.goto(PARK[0] + 5 * 10000, PARK[1], "Again")
    g.go()
    assert g.recent[0]["name"] == "Again" and len(g.recent) == 10
    assert "Place 5" not in [r["name"] for r in g.recent]


def test_back_to_start(tmp_path):
    app, nav, g, ev = make(tmp_path)
    assert not g.back_to_start()
    app.ride.state = "running"
    step(app, nav, *HOME)                                 # the ride's first fix
    assert g.start == HOME
    fix(app, *PARK)
    assert g.back_to_start() and g.state == "preview" and g.req.name == "Start"
    assert not g.plan.crow and g.plan.dist_m > 3000
    g.go()
    assert g.recent == []                                 # "Start" is not a recent place
    # the start is kept over a restart of the device during the ride ...
    app2 = App(str(tmp_path))
    app2.ride.state = "running"
    app2.nav = nav2 = Nav(app2)
    step(app2, nav2, *PARK)
    assert nav2.guide.start == HOME
    # ... and the next ride has its own
    g.stop()
    app.ride.state = "stopped"
    step(app, nav, *PARK)
    assert g.start == HOME
    app.ride.state = "running"
    step(app, nav, *PARK)
    assert g.start == PARK


def restarted(tmp_path, riding=True):
    """A new app on the same storage (the device was switched off and on)."""
    app = App(str(tmp_path))
    if riding:
        app.ride.state = "running"
    app.nav = nav = Nav(app)
    ev = []
    nav.guide.listeners.append(lambda e, g: ev.append((e, g.state)))
    return app, nav, nav.guide, ev


def test_a_destination_kept_over_a_restart_is_offered_not_started(tmp_path):
    # decision 261230-161200-156
    app, nav, g, ev = make(tmp_path)
    fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Park")
    g.go()
    app2, nav2, g2, ev2 = restarted(tmp_path)
    # kept, and nothing asked of the router: no request, no guidance
    assert g2.state == "idle" and g2.kept.name == "Park" and g2.recent[0]["name"] == "Park"
    assert g2.status() == {"nav": "idle"}
    step(app2, nav2)                                      # the first tick, no fix yet
    assert ev2 == [("offer", "idle")]
    step(app2, nav2, HOME[0] + 2000, HOME[1], n=5)        # fixes do not start it either
    assert g2.state == "idle" and g2.searches == 0 and nav2.active is None
    assert ev2 == [("offer", "idle")]                     # offered once
    # unanswered, it is still kept at the next start
    app3, nav3, g3, ev3 = restarted(tmp_path)
    assert g3.kept.name == "Park"
    # the rider's yes: found again and followed without a preview
    step(app3, nav3, HOME[0] + 2000, HOME[1])
    assert g3.resume()
    assert g3.state == "following" and nav3.active.computed and g3.dest.name == "Park"
    assert g3.kept is None and g3.source == "restart"
    # stopped guidance is not kept
    g3.stop()
    app4, nav4, g4, ev4 = restarted(tmp_path)
    assert g4.state == "idle" and g4.kept is None and g4.recent[0]["name"] == "Park"
    step(app4, nav4)
    assert ev4 == []


def test_a_kept_destination_resumed_before_the_first_fix_waits_for_it(tmp_path):
    app, nav, g, ev = make(tmp_path)
    fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Park")
    g.go()
    app2, nav2, g2, ev2 = restarted(tmp_path)
    step(app2, nav2)
    assert g2.resume() and g2.state == "waiting" and g2.req.name == "Park"
    assert not g2.resume()                                # there is nothing kept any more
    # switched off again before the fix: still kept
    app3, nav3, g3, ev3 = restarted(tmp_path)
    assert g3.kept.name == "Park"
    step(app2, nav2, *HOME)
    assert g2.state == "following"


def test_a_kept_destination_is_forgotten_when_declined(tmp_path):
    app, nav, g, ev = make(tmp_path)
    fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Park")
    g.go()
    for how in ("forget", "cancel", "goto"):
        app2, nav2, g2, ev2 = restarted(tmp_path)
        assert g2.kept is not None, how
        fix(app2, *HOME)
        if how == "forget":
            assert g2.forget() and not g2.forget()        # the rider's No
        elif how == "cancel":
            assert g2.cancel()                            # the phone's nav.cancel
        elif how == "goto":
            g2.goto(FAR[0], FAR[1], "Far")                # another destination is asked for
            g2.cancel()
        assert g2.kept is None and g2.state == "idle"
        app3, nav3, g3, ev3 = restarted(tmp_path)
        assert g3.kept is None and g3.state == "idle", how
        step(app3, nav3, *HOME)
        assert ev3 == [] and g3.searches == 0
        # (kept again for the next way of declining)
        g3.goto(PARK[0], PARK[1], "Park")
        g3.go()


def test_estimated_time_uses_the_ride_history(tmp_path):
    app, nav, g, ev = make(tmp_path)

    class Hist:
        def totals(self, now, tz=0):
            return [("week", 0, 0, 0, 0), ("all", 12, 300000, 40000, 2000)]   # 7.5 m/s
    assert g.speed_kmh() == 20.0
    app.history = Hist()
    assert abs(g.speed_kmh() - 27.0) < 0.01
    fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Park")
    s = g.plan.summary
    assert abs(s.seconds - s.length_m * 3.6 / 27.0) < 0.05 * s.seconds
    # an average that cannot be right is not used
    Hist.totals = lambda self, now, tz=0: [("all", 3, 300000, 2000, 0)]
    assert g.speed_kmh() == 20.0


# ------------------------------------------------------------ following

def followed(tmp_path, **settings):
    app, nav, g, ev = make(tmp_path, **settings)
    app.ride.state = "running"
    fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Park")
    g.go()
    return app, nav, g, ev


def test_following_gives_progress_cues_and_arrival(tmp_path):
    app, nav, g, ev = followed(tmp_path)
    ar = nav.active
    total = ar.total
    tel = app.tel
    from c706.routing import cues as CU
    # a turn with room before it: the cue before it is at least 250 m back
    k = [i for i in range(2, len(ar.cues) - 1)
         if ar.cues[i].d - ar.cues[i - 1].d > 250 and ar.cues[i].kind in (CU.LEFT, CU.RIGHT)][0]
    first = ar.cues[k]
    word = CU.text(first.kind)
    tone = "nav_left" if first.kind == CU.LEFT else "nav_right"
    ride(app, nav, ar.line, 0.0, first.d - 200.0)
    assert ar.matcher.state == "on"
    assert abs(tel.get("route_left") - (total - ar.matcher.along)) < 1
    assert tel.get("route_off") < 15
    assert 180 < tel.get("route_next") < 215
    assert tel.get("route_turn") == word
    assert tel.get("dest_dist") < total and 0 <= tel.get("dest_bearing") < 360
    said = len([a for a in app.alerts if a[0] == "turn"])
    ride(app, nav, ar.line, first.d - 194.0, first.d - 40.0)
    turns = [a for a in app.alerts if a[0] == "turn"][said:]
    # announced once ahead (100 m at this speed) with the distance, by name,
    # with the tone of its side
    assert len(turns) == 1 and turns[0][1].startswith(word + " in ")
    assert turns[0][1].endswith(" m") and turns[0][2] == first.name and turns[0][3] == tone
    ride(app, nav, ar.line, first.d - 34.0, first.d + 20.0)
    turns = [a for a in app.alerts if a[0] == "turn"][said:]
    # and once at the turn
    assert turns[1] == ("turn", word, first.name, tone)
    assert len([a for a in turns if a[2] == first.name and a[1].startswith(word)]) == 2
    n_before = len(app.alerts)
    ride(app, nav, ar.line, first.d + 26.0, total - 2.0)
    assert ("nav_arrived", "Arrived", "Park", "nav_arrive") in app.alerts[n_before:]
    assert g.state == "idle" and nav.active is None
    assert ("arrived", "idle") in ev
    # the route's end is the guide's: no "End of route" beside "Arrived"
    assert not [a for a in app.alerts if a[0] == "route_end"]


def off_point(line, d, side_m=120.0):
    """A point side_m to the left of the line at d metres."""
    x, y = line.point_at(d)
    x2, y2 = line.point_at(d + 30.0)
    n = math.hypot(x2 - x, y2 - y) or 1.0
    k = side_m / RT.metres_per_unit(y) / n
    px, py = int(x - (y2 - y) * k), int(y + (x2 - x) * k)
    return LN.lat_e7(py), LN.lon_e7(px)


def test_leaving_the_route_recomputes_it(tmp_path):
    app, nav, g, ev = followed(tmp_path)
    ar = nav.active
    ride(app, nav, ar.line, 0.0, 600.0)
    before = g.searches
    la, lo = off_point(ar.line, 700.0)
    # off the route and moving: five missed fixes, then 8 s, then the search
    step(app, nav, la, lo, 6.0, n=4)
    assert g.searches == before and ar.matcher.state == "on"
    step(app, nav, la, lo, 6.0, n=12)
    assert g.searches == before + 1
    new = nav.active
    assert new is not ar and new.computed and g.state == "following"
    assert ("off_route", "Off route", "Finding a way back", "nav_off") in app.alerts
    upd = [a for a in app.alerts if a[1] == "Route updated"]
    assert len(upd) == 1 and upd[0][2].endswith("to go") and upd[0][3] == "nav_ready"
    assert ("updated", "following") in ev
    # the new route starts where the rider is and ends at the same place
    x, y = new.line.point_at(0.0)
    assert g_dist((la, lo), (LN.lat_e7(y), LN.lon_e7(x))) < 130
    assert new.line.point_at(new.total) == ar.line.point_at(ar.total)
    # not again within 20 s, even when still off the new route; then again
    # (the new route starts on the nearest road, out of the matcher's reach)
    step(app, nav, la, lo, 6.0, n=3)
    assert g.searches == before + 1
    step(app, nav, la, lo, 6.0, n=30)
    assert g.searches == before + 2 and nav.active is not new
    # ... without a second notice or tone (tests/test_fable_review_nav.py, nav-1)
    assert [a[1] for a in app.alerts if a[0] == "off_route"] == ["Off route", "Route updated"]


def test_no_reroute_when_stopped_or_switched_off(tmp_path):
    app, nav, g, ev = followed(tmp_path)
    ar = nav.active
    ride(app, nav, ar.line, 0.0, 600.0)
    la, lo = off_point(ar.line, 700.0)
    before = g.searches
    step(app, nav, la, lo, 0.3, n=25)                     # at a cafe beside the route
    assert g.searches == before and nav.active is ar
    app.ride.state = "paused"
    step(app, nav, la, lo, 6.0, n=25)
    assert g.searches == before
    app.ride.state = "running"
    app.settings.set("nav_reroute", False)
    step(app, nav, la, lo, 6.0, n=25)
    assert g.searches == before and nav.active is ar
    # told once that the route was left, with the distance
    off = [a for a in app.alerts if a[0] == "off_route"]
    assert len(off) == 1 and off[0][1] == "Off route" and off[0][2].endswith(" m")
    assert 70 < app.tel.get("route_off") < 150


def test_three_failed_searches_give_the_straight_line(tmp_path, monkeypatch):
    app, nav, g, ev = followed(tmp_path)
    ar = nav.active
    ride(app, nav, ar.line, 0.0, 600.0)
    la, lo = off_point(ar.line, 700.0)
    real = G.Guide._search

    def fails(self, job):
        job.err = "too_long"
    monkeypatch.setattr(G.Guide, "_search", fails)       # every search now fails
    before = g.searches
    step(app, nav, la, lo, 6.0, n=75)
    assert g.searches == before + 3 and nav.active is ar and g.state == "following"
    assert ("off_route", "Off route", "No way back found: straight line", "nav_off") \
        in app.alerts
    assert app.detour is not None and len(app.detour) == 2
    assert abs(app.tel.get("route_left") - g_dist((la, lo), PARK)) < 5
    # no more tries where the last one failed; one more 300 m further on
    step(app, nav, la, lo, 6.0, n=30)
    assert g.searches == before + 3
    monkeypatch.setattr(G.Guide, "_search", real)
    la2, lo2 = off_point(ar.line, 1100.0)
    step(app, nav, la2, lo2, 6.0, n=30)
    assert g.searches == before + 4 and nav.active is not ar
    assert app.detour is None


# ------------------------------------------------------------ an imported route

def imported(tmp_path, **settings):
    """An imported route along roads of the Oakham pack (the points of a
    found route, as a GPX file)."""
    app, nav, g, ev = make(tmp_path, **settings)
    fix(app, *HOME)
    g.goto(FAR[0], FAR[1], "x")
    cr = g.plan.route
    g.cancel()
    pts = []
    for i in range(cr.n):
        pts.append((LN.lat_e7(cr.line.pts[2 * i + 1]), LN.lon_e7(cr.line.pts[2 * i])))
    d = os.path.join(str(tmp_path), "c706", "routes")
    os.makedirs(d, exist_ok=True)
    H.write_gpx(os.path.join(d, "loop.gpx"), pts, name="Loop")
    rid = store.import_source(str(tmp_path), "loop.gpx", created=H.T0)
    assert nav.load(rid)
    app.ride.state = "running"
    g.recent = []
    return app, nav, g, ev, cr.line


def test_an_imported_route_is_rejoined_by_a_detour(tmp_path):
    app, nav, g, ev, line = imported(tmp_path)
    ar = nav.active
    assert not getattr(ar, "computed", False)
    ride(app, nav, line, 0.0, 900.0)
    assert ar.matcher.state == "on" and g.detour is None
    # the end of the route is the "destination" of an imported route
    assert abs(app.tel.get("dest_dist") - g_dist(off_point(line, 900.0, 0.0), FAR)) < 80
    assert app.tel.get("route_turn") is None              # no cues for imported routes
    la, lo = off_point(line, 1000.0, 150.0)
    before = g.searches
    step(app, nav, la, lo, 6.0, n=16)
    assert g.searches == before + 1 and g.detour is not None
    det = g.detour
    assert nav.active is ar                                # the route stays loaded
    assert app.detour is det.path and app.route is ar.path
    found = [a for a in app.alerts if a[1] == "Way back found"]
    assert len(found) == 1 and found[0][2].endswith("to the route")
    # it joins the route within the window: 200 m back to 3 km ahead
    along = ar.matcher.along
    assert along - 201 <= det.join_d <= along + 3001
    # on the detour the distance to go is the detour and the route beyond it
    ride(app, nav, det.line, 0.0, min(120.0, det.total - 20.0))
    assert det.matcher.state == "on"
    left = app.tel.get("route_left")
    assert abs(left - (det.total - det.matcher.along + ar.total - det.join_d)) < 2
    # back on the route: the detour is dropped
    ride(app, nav, line, det.join_d + 20.0, det.join_d + 120.0)
    assert ar.matcher.state == "on" and g.detour is None and app.detour is None
    assert abs(app.tel.get("route_left") - (ar.total - ar.matcher.along)) < 1


def test_an_imported_route_is_followed_as_before_with_rerouting_off(tmp_path):
    app, nav, g, ev, line = imported(tmp_path, nav_reroute=False)
    ar = nav.active
    ride(app, nav, line, 0.0, 900.0)
    along = ar.matcher.along
    la, lo = off_point(line, 1000.0, 150.0)
    before = g.searches
    step(app, nav, la, lo, 6.0, n=40)
    assert g.searches == before and g.detour is None and app.detour is None
    assert ar.matcher.state == "off" and ar.matcher.along == along   # progress frozen
    off = [a for a in app.alerts if a[0] == "off_route"]
    assert len(off) == 1 and off[0][1] == "Off route"


def test_loading_a_route_ends_guidance_to_a_destination(tmp_path):
    app, nav, g, ev, line = imported(tmp_path)
    rid = nav.active.id
    fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Park")
    g.go()
    # the destination replaced the loaded route, also in the index
    assert g.state == "following" and nav.active.computed
    assert store.load_index(str(tmp_path)).get("active") is None
    assert nav.load(rid)
    assert g.state == "idle" and g.dest is None and not getattr(nav.active, "computed", False)
    # and the destination is not kept for the next start
    app2 = App(str(tmp_path))
    app2.nav = Nav(app2)
    assert app2.nav.guide.state == "idle" and app2.nav.active.id == rid
    assert app2.nav.guide.kept is None


# ------------------------------------------------------------ telemetry fields

NAV_FIELDS = ("dist_to_go", "time_to_go", "eta", "off_route", "dist_next", "turn_next",
              "dest_dist", "dest_bearing")


def fields(app):
    from c706.telemetry.sources import SOURCES
    return dict((sid, SOURCES[sid].read(app.tel, app.ride)) for sid in NAV_FIELDS)


def test_navigation_fields_are_sources_in_the_page_editors_list():
    from c706.telemetry.sources import SOURCES
    nav = [s.id for s in SOURCES.category("Navigation")]
    for sid in NAV_FIELDS:
        assert sid in nav, sid
    assert SOURCES["turn_next"].quantity == "text" and SOURCES["dest_bearing"].quantity == "heading"
    assert SOURCES["dest_dist"].quantity == "distance"
    # every one of them is a valid page field
    from c706 import config
    for sid in NAV_FIELDS:
        assert config.source_ok(SOURCES, sid)


def test_navigation_fields_for_a_found_route(tmp_path):
    app, nav, g, ev = followed(tmp_path)
    ar = nav.active
    ride(app, nav, ar.line, 0.0, 300.0)
    f = fields(app)
    assert abs(f["dist_to_go"] - (ar.total - ar.matcher.along)) < 1
    # no moving average yet: the time is the distance at 20 km/h
    assert abs(f["time_to_go"] - f["dist_to_go"] * 3.6 / 20) < 3
    assert abs(f["eta"] - app.clock.utc() - f["time_to_go"]) < 2
    assert 0 <= f["off_route"] < 15
    assert f["dist_next"] > 0 and f["turn_next"] in ("Left", "Right", "Slight L", "Slight R",
                                                     "Keep L", "Keep R", "Sharp L", "Sharp R")
    assert abs(f["dest_dist"] - g_dist(off_point(ar.line, ar.matcher.along, 0.0), PARK)) < 30
    assert 0 <= f["dest_bearing"] < 360
    # with a moving average the arrival time is Nav's own
    app.ride.vals["speed_avg_moving"] = 8.0
    step(app, nav)
    app.clock.advance(11000)                              # the old values go stale
    la, lo = off_point(ar.line, 312.0, 0.0)
    step(app, nav, la, lo)
    f = fields(app)
    assert abs(f["time_to_go"] - f["dist_to_go"] / 8.0) < 3
    # formatted as any field
    from c706.telemetry.sources import SOURCES
    assert SOURCES["dest_bearing"].format(app.tel, app.ride)[0] in ("N", "NE", "E", "SE", "S",
                                                                      "SW", "W", "NW")
    assert SOURCES["dist_to_go"].format(app.tel, app.ride, "km")[0].replace(".", "").isdigit()


def test_distance_to_go_shows_before_the_route_is_reached(tmp_path):
    app, nav, g, ev = followed(tmp_path)
    ar = nav.active
    # 120 m to the side of the route's start, standing: not matched yet
    la, lo = off_point(ar.line, 0.0, 120.0)
    step(app, nav, la, lo, 0.0, n=2)
    assert ar.matcher.state == "none" and ar.matcher.along is None
    f = fields(app)
    assert abs(f["dist_to_go"] - (ar.total + f["off_route"])) < 1 and 80 < f["off_route"] < 140
    assert f["time_to_go"] > 0 and g.status()["left"] == int(f["dist_to_go"])


def test_navigation_fields_for_a_straight_line(tmp_path):
    app, nav, g, ev = make(tmp_path, pack=False)
    fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Park")
    g.go()
    step(app, nav, *HOME)
    f = fields(app)
    d = g_dist(HOME, PARK)
    assert abs(f["dist_to_go"] - d) < 2 and abs(f["dest_dist"] - d) < 2
    assert abs(f["time_to_go"] - d * 3.6 / 20) < 3 and f["eta"] > app.clock.utc()
    assert 140 < f["dest_bearing"] < 160
    # no route: nothing to be off, no turns
    assert f["off_route"] is None and f["dist_next"] is None and f["turn_next"] is None


def test_navigation_fields_for_an_imported_route(tmp_path):
    app, nav, g, ev, line = imported(tmp_path)
    ar = nav.active
    ride(app, nav, line, 0.0, 400.0)
    f = fields(app)
    assert abs(f["dist_to_go"] - (ar.total - ar.matcher.along)) < 1
    assert abs(f["time_to_go"] - f["dist_to_go"] * 3.6 / 20) < 3 and f["eta"] > app.clock.utc()
    assert 0 <= f["off_route"] < 15
    # the destination of an imported route is its end
    assert abs(f["dest_dist"] - g_dist(off_point(line, 400.0, 0.0), FAR)) < 60
    assert 0 <= f["dest_bearing"] < 360
    # imported routes have no turn cues
    assert f["dist_next"] is None and f["turn_next"] is None
    # off the route the distance from it is shown, and on the way back the
    # turns of the detour
    ride(app, nav, line, 400.0, 900.0)
    la, lo = off_point(line, 1000.0, 150.0)
    step(app, nav, la, lo, 6.0, n=16)
    assert g.detour is not None
    off = fields(app)["off_route"]
    assert 40 < off < 200 and abs(off - ar.matcher.off_distance(la, lo)) < 1
    det = g.detour
    ride(app, nav, det.line, 0.0, min(120.0, det.total - 20.0))
    assert g.detour is det and det.matcher.state == "on"
    f = fields(app)
    from c706.routing import cues as CU
    nxt = [c for c in det.cues if c.d >= det.matcher.along - 8 and c.kind != CU.DEPART][0]
    assert f["turn_next"] == CU.text(nxt.kind, nxt.exit, True)
    assert abs(f["dist_next"] - (nxt.d - det.matcher.along)) < 1
    # the way back ends with "Rejoin", not "Arrive"
    assert det.cues[-1].kind == CU.REJOIN and CU.text(CU.REJOIN, 0, True) == "Rejoin"
    assert abs(f["dist_to_go"] - (det.total - det.matcher.along + ar.total - det.join_d)) < 2
