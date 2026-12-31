# SPDX-License-Identifier: GPL-3.0-or-later
"""Navigation in the event log (c706.route.navlog; docs/design/diag.md,
"Event log"): the real navigation core on the Oakham routing pack is driven
through a destination from each source, a search that finds a route and one
that does not, refusals, the preview, Go, Cancel by the rider and by the
phone, an off-route episode with its re-routes, a way back onto an imported
route, an arrival and a kept destination. The lines are checked word for
word; none holds a position or a destination's name; the cap holds; the
event log's repeat rule does not swallow a line of a normal sequence."""

import os
import re

import test_link_nav as LN
import test_link_routes as LR
import test_nav_guide as NG

from c706 import compat
from c706.diag import evlog
from c706.route import guide as G
from c706.route import navlog
from c706.routing import router as RT

HOME, PARK, FAR = NG.HOME, NG.PARK, NG.FAR
NAMES = ("Quarry Gate", "Heron Yard", "Start", "Map point", "Loop")
# 1e-7 degrees have seven digits or more, degrees three decimals or more
POSITION = re.compile(r"\d{6,}|\d+\.\d{3,}")
FOUND = r" in \d+ ms, \d+ settled, \d+ KB, \d+ km"


def logged(tmp_path, **kw):
    app, nav, g, ev = NG.make(tmp_path, **kw)
    lines = []
    lg = navlog.attach(app, lines.append)
    assert lg is not None and navlog.attach(app) is lg       # once
    return app, nav, g, lines, lg


def private(lines):
    """No position and no place name in any line; all short and tagged."""
    for ln in lines:
        assert ln.startswith("nav: ") and len(ln) <= 100, ln
        assert not POSITION.search(ln), ln
        for name in NAMES:
            assert name not in ln, ln


def take(lines):
    out = list(lines)
    del lines[:]
    private(out)
    return out


def matches(lines, patterns):
    assert len(lines) == len(patterns), lines
    for ln, p in zip(lines, patterns):
        assert re.match("^" + p + "$", ln), (ln, p)


# ------------------------------------------------------------ a destination

def test_a_destination_is_searched_previewed_followed_and_stopped(tmp_path):
    app, nav, g, lines, lg = logged(tmp_path)
    NG.fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Quarry Gate", False, "map")
    got = take(lines)
    matches(got, ["nav: destination set by a long tap on the map",
                  "nav: search started",
                  "nav: search finished" + FOUND,
                  "nav: preview ready: route, 4 km"])
    # the numbers are the search's own
    st = g.last_stats
    assert ", %d settled, %d KB, 4 km" % (st["settled"], navlog.used_kb(st)) in got[2]
    assert 10 < navlog.used_kb(st) < RT.MEM_BYTES // 1024
    assert g.go()
    assert take(lines) == ["nav: go from the preview, following the route"]
    NG.step(app, nav, *HOME, n=3)
    assert lines == []                                       # nothing changes: no line
    assert g.stop()
    assert take(lines) == ["nav: guidance stopped by the rider"]
    assert g.listener_error is None


def test_every_source_has_its_words(tmp_path):
    app, nav, g, lines, lg = logged(tmp_path)
    app.ride.state = "running"
    NG.step(app, nav, *HOME)                                 # the ride's first fix: the start
    NG.fix(app, *PARK)
    said = {}
    for source in ("map", "phone", "recent", "other"):
        g.goto(HOME[0], HOME[1], "Heron Yard", False, source)
        said[source] = take(lines)[0]
        assert g.cancel()
        assert take(lines) == ["nav: cancelled by the rider (preview)"]
    assert said == {"map": "nav: destination set by a long tap on the map",
                    "phone": "nav: destination set by the phone",
                    "recent": "nav: destination set from the recent places",
                    "other": "nav: destination set"}
    assert g.back_to_start()
    assert take(lines)[0] == "nav: destination set to the start"
    g.cancel()
    take(lines)
    # the phone's "go" is not honoured while riding, and says so in its line
    g.goto(HOME[0], HOME[1], "Heron Yard", True, "phone")
    assert take(lines)[0] == "nav: destination set by the phone, to follow at once"
    assert g.state == "preview"
    # every source's line has a shape of its own for the event log's repeat rule
    shapes = set(evlog._shape(s.encode()) for s in said.values())
    assert len(shapes) == len(said)


def test_go_at_once_and_a_straight_line(tmp_path):
    app, nav, g, lines, lg = logged(tmp_path)
    NG.fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Quarry Gate", True, "phone")   # stopped, no menu: followed
    matches(take(lines), ["nav: destination set by the phone, to follow at once",
                          "nav: search started", "nav: search finished" + FOUND,
                          "nav: go without a preview, following the route"])
    app2, nav2, g2, lines2, lg2 = logged(tmp_path / "nopack", pack=False)
    NG.fix(app2, *HOME)
    g2.goto(PARK[0], PARK[1], "Quarry Gate", False, "recent")
    assert take(lines2) == ["nav: destination set from the recent places",
                            "nav: preview ready: straight line, 3 km (no routing data here)"]
    g2.go()
    assert take(lines2) == ["nav: go from the preview, straight line"]
    app3, nav3, g3, lines3, lg3 = logged(tmp_path / "off", nav_routing=False)
    NG.fix(app3, *HOME)
    g3.goto(PARK[0], PARK[1], "Quarry Gate", False, "map")
    assert take(lines3)[1] == "nav: preview ready: straight line, 3 km (routing is off)"


def test_no_fix_then_a_fix(tmp_path):
    app, nav, g, lines, lg = logged(tmp_path)
    g.goto(PARK[0], PARK[1], "Quarry Gate", False, "phone")
    assert take(lines) == ["nav: destination set by the phone", "nav: waiting for a position fix"]
    NG.step(app, nav, n=3)
    assert lines == []
    g.cancel("phone")
    assert take(lines) == ["nav: cancelled by the phone (waiting)"]
    g.goto(PARK[0], PARK[1], "Quarry Gate", False, "phone")
    take(lines)
    NG.step(app, nav, *HOME)
    matches(take(lines), ["nav: search started", "nav: search finished" + FOUND,
                          "nav: preview ready: route, 4 km"])


# ------------------------------------------------------------ failures

def test_a_failed_search_and_the_straight_line_after_it(tmp_path, monkeypatch):
    app, nav, g, lines, lg = logged(tmp_path)
    monkeypatch.setattr(RT, "MEM_BYTES", 16 * 1024)          # a block no trip fits in
    NG.fix(app, *HOME)
    assert g.goto(FAR[0], FAR[1], "Quarry Gate", False, "map") == "failed"
    matches(take(lines), ["nav: destination set by a long tap on the map",
                          "nav: search started",
                          r"nav: search failed in \d+ ms: Route too long"])
    assert g.straight()
    assert take(lines) == ["nav: preview ready: straight line, 5 km "
                           "(chosen after a failed search)"]
    g.go()
    assert take(lines) == ["nav: go from the preview, straight line"]
    g.cancel("phone")
    assert take(lines) == ["nav: guidance stopped by the phone"]


def test_refusals_say_why(tmp_path):
    app, nav, g, lines, lg = logged(tmp_path)

    class Hotspot:
        state = "on"
    app.hotspot = Hotspot()
    NG.fix(app, *HOME)
    assert g.goto(PARK[0], PARK[1], "Quarry Gate", False, "map") == "failed"
    assert take(lines) == ["nav: destination set by a long tap on the map",
                           "nav: search refused: Wi-Fi hotspot is on"]
    g.cancel()
    assert take(lines) == ["nav: cancelled by the rider (failed)"]
    app.hotspot = None

    class Station:
        state = "connected"
    app.station = Station()
    g.goto(PARK[0], PARK[1], "Quarry Gate", False, "map")
    assert take(lines)[1] == "nav: search refused: Wi-Fi is on"
    app.station = None
    monkeypatch_busy = nav.busy
    nav.busy = lambda: True
    g.goto(PARK[0], PARK[1], "Quarry Gate", False, "map")
    assert take(lines)[1] == "nav: search refused: Route import running"
    nav.busy = monkeypatch_busy
    # out of memory in the search itself
    real = G.Guide._search_pack

    def no_memory(self, job, path):
        raise MemoryError()
    G.Guide._search_pack = no_memory
    try:
        g.goto(PARK[0], PARK[1], "Quarry Gate", False, "map")
    finally:
        G.Guide._search_pack = real
    matches(take(lines)[1:], ["nav: search started",
                              r"nav: search failed in \d+ ms: Not enough memory"])
    # every reason the guide has gives words, and none is a key left bare
    for key in G.ERRORS:
        assert navlog.reason(key) == G.ERRORS[key][0]
    for key in G.CROW_WHY:
        assert " " in navlog.reason(key)


def test_a_search_cancelled_while_its_thread_runs(tmp_path):
    """On the device a search runs in a thread: a new destination cancels it
    and the cancelled search's return is logged with its time."""
    app, nav, g, lines, lg = logged(tmp_path)
    NG.fix(app, *HOME)
    held = []
    real = G.Guide._spawn

    def spawn(self, job):                 # as the device: the search has not come back
        self.job = job
        self.searches += 1
        job.t0 = self.app.clock.ticks_ms()
        self._note("search", job)
        held.append(job)
    G.Guide._spawn = spawn
    try:
        g.goto(PARK[0], PARK[1], "Quarry Gate", False, "map")
        assert take(lines) == ["nav: destination set by a long tap on the map",
                               "nav: search started"]
        g.goto(FAR[0], FAR[1], "Heron Yard", False, "phone")     # waits for the thread
        assert take(lines) == ["nav: destination set by the phone"]
        app.clock.advance(300)
        held[0].err = "cancelled"
        g._done(held[0])
        assert take(lines) == ["nav: search cancelled after 300 ms", "nav: search started"]
    finally:
        G.Guide._spawn = real


# ------------------------------------------------------------ off route

def test_an_off_route_episode_with_its_re_routes_and_the_arrival(tmp_path):
    app, nav, g, ev = NG.followed(tmp_path)
    lines = []
    navlog.attach(app, lines.append)
    ar = nav.active
    NG.ride(app, nav, ar.line, 0.0, 600.0)
    assert lines == []                                       # on the route: nothing to say
    la, lo = NG.off_point(ar.line, 700.0)
    NG.step(app, nav, la, lo, 6.0, n=16)
    matches(take(lines), ["nav: off the route to the destination",
                          "nav: re-route 1 found" + FOUND + ", next not before 20 s"])
    # still off the new route (it starts on the nearest road): found again,
    # and the gap to the next search grows
    NG.step(app, nav, la, lo, 6.0, n=33)
    matches(take(lines), ["nav: re-route 2 found" + FOUND + ", next not before 40 s"])
    new = nav.active
    NG.ride(app, nav, new.line, 0.0, 200.0)
    matches(take(lines), [r"nav: back on a route after \d+ s"])
    NG.ride(app, nav, new.line, 206.0, new.total - 2.0)
    assert take(lines) == ["nav: arrived"]
    assert g.state == "idle" and g.listener_error is None


def test_failed_re_routes_and_the_straight_line(tmp_path, monkeypatch):
    app, nav, g, ev = NG.followed(tmp_path)
    lines = []
    navlog.attach(app, lines.append)
    ar = nav.active
    NG.ride(app, nav, ar.line, 0.0, 600.0)
    la, lo = NG.off_point(ar.line, 700.0)

    def fails(self, job):
        job.err = "too_long"
    monkeypatch.setattr(G.Guide, "_search", fails)
    NG.step(app, nav, la, lo, 6.0, n=75)
    assert take(lines) == ["nav: off the route to the destination",
                           "nav: re-route not found in 0 ms: Route too long, 1 in a row",
                           "nav: re-route not found in 0 ms: Route too long, 2 in a row",
                           "nav: re-route not found in 0 ms: Route too long, 3 in a row",
                           "nav: no way back found, straight line shown"]
    NG.step(app, nav, la, lo, 6.0, n=30)                     # no try where the last failed
    assert lines == []
    # guidance stopped while off the route: the episode is closed in the log
    g.stop()
    matches(take(lines), ["nav: guidance stopped by the rider",
                          r"nav: off-route episode over after \d+ s, "
                          "the guidance or the route ended"])


def test_off_route_where_nothing_can_be_searched(tmp_path):
    app, nav, g, ev = NG.followed(tmp_path)
    lines = []
    navlog.attach(app, lines.append)
    ar = nav.active
    NG.ride(app, nav, ar.line, 0.0, 600.0)

    class Hotspot:
        state = "on"
    app.hotspot = Hotspot()
    la, lo = NG.off_point(ar.line, 700.0)
    NG.step(app, nav, la, lo, 6.0, n=60)
    assert take(lines) == ["nav: off the route to the destination",
                           "nav: no search for a way back: Wi-Fi hotspot is on",
                           "nav: no way back found, straight line shown"]
    # re-routing switched off: said with the off-route line, nothing after it
    app2, nav2, g2, ev2 = NG.followed(tmp_path / "noreroute", nav_reroute=False)
    lines2 = []
    navlog.attach(app2, lines2.append)
    ar2 = nav2.active
    NG.ride(app2, nav2, ar2.line, 0.0, 600.0)
    la, lo = NG.off_point(ar2.line, 700.0)
    NG.step(app2, nav2, la, lo, 6.0, n=40)
    assert take(lines2) == ["nav: off the route to the destination, re-routing is off"]


def test_an_imported_route_left_and_met_again(tmp_path):
    app, nav, g, ev, line = NG.imported(tmp_path)
    lines = []
    navlog.attach(app, lines.append)
    ar = nav.active
    NG.ride(app, nav, line, 0.0, 900.0)
    la, lo = NG.off_point(line, 1000.0, 150.0)
    NG.step(app, nav, la, lo, 6.0, n=16)
    matches(take(lines), ["nav: off the imported route",
                          "nav: way back 1 found" + FOUND + ", next not before 20 s"])
    det = g.detour
    NG.ride(app, nav, det.line, 0.0, min(120.0, det.total - 20.0))
    matches(take(lines), [r"nav: back on a route after \d+ s"])
    # a destination beside the loaded route, then the route loaded again
    rid = ar.id
    NG.fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Quarry Gate", False, "map")
    g.go()
    take(lines)
    assert nav.load(rid)
    assert take(lines) == ["nav: guidance ended, a route was loaded or unloaded"]


# ------------------------------------------------------------ kept over a restart

def test_a_kept_destination_offered_continued_and_dropped(tmp_path):
    app, nav, g, ev = NG.make(tmp_path)
    NG.fix(app, *HOME)
    g.goto(PARK[0], PARK[1], "Quarry Gate")
    g.go()

    def again():
        a, n, gd, e = NG.restarted(tmp_path)
        out = []
        navlog.attach(a, out.append)
        return a, n, gd, out

    app2, nav2, g2, lines2 = again()
    NG.step(app2, nav2)
    assert take(lines2) == ["nav: kept destination offered"]
    assert g2.forget()                                       # the rider's No
    assert take(lines2) == ["nav: kept destination dropped"]
    g.goto(PARK[0], PARK[1], "Quarry Gate")
    g.go()
    app3, nav3, g3, lines3 = again()
    NG.step(app3, nav3, *HOME)
    take(lines3)
    assert g3.cancel("phone")                                # the phone's nav.cancel
    assert take(lines3) == ["nav: kept destination dropped by the phone"]
    g.goto(PARK[0], PARK[1], "Quarry Gate")
    g.go()
    app4, nav4, g4, lines4 = again()
    NG.step(app4, nav4, *HOME)
    take(lines4)
    assert g4.resume()                                       # the rider's yes
    matches(take(lines4), ["nav: kept destination continued", "nav: search started",
                           "nav: search finished" + FOUND,
                           "nav: go without a preview, following the route"])


# ------------------------------------------------------------ the phone

def test_the_phones_ops_are_logged_and_answer_as_before(tmp_path):
    async def body():
        app, nav, g, r = LN.rig(tmp_path)
        lines = []
        navlog.attach(app, lines.append)
        NG.fix(app, *HOME)
        a = await r.req(op="nav.goto", lat=PARK[0], lon=PARK[1], name="Quarry Gate")
        assert a == {"id": a["id"], "ok": True, "nav": "preview"}
        await LN.settle()
        ev = LN.events(r)
        assert ev[0] == {"evt": "nav", "state": "searching", "name": "Quarry Gate"}
        assert ev[-1]["state"] == "preview" and ev[-1]["name"] == "Quarry Gate"
        matches(take(lines), ["nav: destination set by the phone", "nav: search started",
                              "nav: search finished" + FOUND,
                              "nav: preview ready: route, 4 km"])
        c = await r.req(op="nav.cancel")
        assert c == {"id": c["id"], "ok": True}
        await LN.settle()
        assert LN.events(r) == [{"evt": "nav", "state": "idle"}]
        assert take(lines) == ["nav: cancelled by the phone (preview)"]
        c = await r.req(op="nav.cancel")                     # nothing to cancel: no line
        assert c["ok"] and lines == []
    LR.run(body())


# ------------------------------------------------------------ the cap, errors, the event log

def test_the_cap_and_its_reset_at_a_ride_start(tmp_path):
    app, nav, g, lines, lg = logged(tmp_path, pack=False)
    NG.fix(app, *HOME)
    for _ in range(80):                                      # three lines each
        g.goto(PARK[0], PARK[1], "Quarry Gate", False, "map")
        g.cancel()
    private(lines)
    assert len(lines) == navlog.CAP + 1 == 201
    assert lines[-1] == "nav: 200 lines logged, no more until the next ride starts"
    assert lines[-2] == "nav: preview ready: straight line, 3 km (no routing data here)"
    assert lg.summary() == {"lines": 200, "since_reset": 200, "skipped": 40}
    del lines[:]
    for ev in ("tick", "pause", "resume", "stop"):
        lg.ride(ev, app.ride)
    g.goto(PARK[0], PARK[1], "Quarry Gate", False, "map")
    assert lines == []                                       # still capped
    for f in app.ride.listeners:
        f("start", app.ride)                                 # attach() listens to the ride
    assert lines == ["nav: 42 lines were not logged"]              # 40, and the two of this goto
    g.cancel()
    assert lines[-1] == "nav: cancelled by the rider (preview)" and lg.n == 2


def test_a_failing_log_does_not_reach_the_navigation(tmp_path):
    app, nav, g, ev = NG.make(tmp_path)

    def broken(msg):
        raise OSError(28)
    navlog.attach(app, broken)
    app.ride.state = "running"
    NG.fix(app, *HOME)
    assert g.goto(PARK[0], PARK[1], "Quarry Gate", False, "map") == "preview"
    assert g.listener_error is not None and "OSError" in g.listener_error
    assert g.go() and g.state == "following"
    ar = nav.active
    NG.ride(app, nav, ar.line, 0.0, 600.0)
    la, lo = NG.off_point(ar.line, 700.0)
    before = g.searches
    NG.step(app, nav, la, lo, 6.0, n=16)
    assert g.searches == before + 1 and nav.active is not ar
    assert g.cancel() and g.state == "idle"
    # the other listeners still heard everything
    assert ("updated", "following") in ev and ev[-1] == ("state", "idle")
    for f in app.ride.listeners:
        f("start", app.ride)                                 # nor the ride


def test_the_lines_reach_the_event_log_and_none_is_folded(tmp_path):
    """main attaches the log; a whole trip's lines are in events.log, each
    once (the repeat rule passes three lines of a shape a minute)."""
    from c706 import main
    root = str(tmp_path / "log")
    os.makedirs(root)
    evlog.close()
    app, nav, g, ev = NG.followed(tmp_path / "nav")
    log = evlog.open_log(root, compat.ManualClock(utc=1767020591, ticks=1000))
    try:
        main._evlog_nav(app)
        assert isinstance(g.log, navlog.NavLog) and g.log.sink is None
        g.stop()
        NG.fix(app, *HOME)
        g.goto(PARK[0], PARK[1], "Quarry Gate", False, "map")
        g.go()
        ar = nav.active
        NG.ride(app, nav, ar.line, 0.0, 600.0)
        la, lo = NG.off_point(ar.line, 700.0)
        NG.step(app, nav, la, lo, 6.0, n=49)
        new = nav.active
        NG.ride(app, nav, new.line, 0.0, new.total - 2.0)
        assert g.state == "idle"
        log.flush(True)
        text = open(os.path.join(root, evlog.LOG_FILE)).read()
    finally:
        evlog.close()
    got = [ln.split(" ", 2)[2] for ln in text.splitlines()][1:]
    private(got)
    matches(got, ["nav: guidance stopped by the rider",
                  "nav: destination set by a long tap on the map",
                  "nav: search started",
                  "nav: search finished" + FOUND,
                  "nav: preview ready: route, 4 km",
                  "nav: go from the preview, following the route",
                  "nav: off the route to the destination",
                  "nav: re-route 1 found" + FOUND + ", next not before 20 s",
                  "nav: re-route 2 found" + FOUND + ", next not before 40 s",
                  r"nav: back on a route after \d+ s",
                  "nav: arrived"])
    assert log.suppressed == 0
    # with no event log open nothing is kept for a later one
    g.goto(PARK[0], PARK[1], "Quarry Gate", False, "map")
    assert evlog._early == []


def test_an_app_without_navigation(tmp_path):
    class Bare:
        nav = None
    assert navlog.attach(Bare()) is None
    assert navlog.used_kb(None) is None and navlog.used_kb({}) is None
    assert navlog._numbers(None, None) == "" and navlog._numbers({"settled": 5}, 1499.0) \
        == ", 5 settled, 1 km"
