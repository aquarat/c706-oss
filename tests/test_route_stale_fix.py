# SPDX-License-Identifier: GPL-3.0-or-later
"""A position past its timeout feeds nothing (external review 261230 findings
07b and 07c, decision 261230-115800-123): App.position_e7() gives the
driver's integers only while the `lat` channel is fresh, a fix feeds the
route matcher once, and the route fields are put only with a new fix.
Positions are synthetic (test_route_helpers)."""

import math

import test_route_helpers as H
from test_triage_nav import _nav_with_gnss, _rmc


def _ride(app, nav, pts, a, b):
    for i in range(a, b):
        app.clock.advance(1000)
        app.gnss.feed(_rmc(pts[i][0], pts[i][1], True))
        nav.tick()


def _void(app, nav, at, seconds):
    for _ in range(seconds):
        app.clock.advance(1000)
        app.gnss.feed(_rmc(at[0], at[1], False))
        nav.tick()


def test_position_integers_expire_with_the_lat_channel(tmp_path):
    pts = H.walk([(90, 3000)], spacing=8.0)
    app, nav = _nav_with_gnss(tmp_path, pts)
    assert app.position_e7() == (None, None)             # no fix yet
    app.gnss.feed(_rmc(pts[0][0], pts[0][1], True))
    la, lo = app.position_e7()
    assert abs(la - pts[0][0]) <= 2 and abs(lo - pts[0][1]) <= 2
    app.clock.advance(2999)
    assert app.position_e7() == (la, lo)
    app.clock.advance(1)                                 # 3 s: the channel's timeout
    assert app.position_e7() == (None, None)
    assert app.gnss.lat_e7 == la                         # the driver still holds it
    app.gnss.feed(_rmc(pts[5][0], pts[5][1], True))
    assert app.position_e7()[0] is not None


def test_route_fields_outlast_a_short_gap_and_end_ten_seconds_after_the_fix(tmp_path):
    pts = H.walk([(90, 3000)], spacing=8.0)
    app, nav = _nav_with_gnss(tmp_path, pts)
    _ride(app, nav, pts, 0, 20)
    left = app.tel.get("route_left")
    eta = app.tel.get("route_eta")
    assert left is not None and eta is not None
    _void(app, nav, pts[19], 9)                          # 9 s without a fix
    assert app.tel.get("route_left") == left             # held, not counted on
    assert app.tel.get("route_eta") == eta               # the arrival time does not move
    _void(app, nav, pts[19], 1)                          # 10 s: the route channels' timeout
    assert app.tel.get("route_left") is None and app.tel.get("route_eta") is None
    assert nav.active.matcher.state == "on"              # the match itself is kept
    _ride(app, nav, pts, 30, 32)                         # the fix is back, 80 m further on
    assert app.tel.get("route_left") < left - 60
    assert app.tel.get("route_eta") is not None


def test_a_fix_feeds_the_matcher_once(tmp_path):
    pts = H.walk([(90, 3000)], spacing=8.0)
    app, nav = _nav_with_gnss(tmp_path, pts)
    m = nav.active.matcher
    calls = []
    real = m.update
    m.update = lambda *a: calls.append(a[:2]) or real(*a)
    app.gnss.feed(_rmc(pts[0][0], pts[0][1], True))
    for _ in range(3):                                   # three ticks inside its 3 s
        app.clock.advance(900)
        nav.tick()
    assert len(calls) == 1
    app.gnss.feed(_rmc(pts[1][0], pts[1][1], True))
    nav.tick()
    assert len(calls) == 2


def test_two_fixes_at_the_finish_still_confirm_arrival(tmp_path):
    pts = H.walk([(90, 1000)], spacing=20.0)
    app, nav = _nav_with_gnss(tmp_path, pts)
    kx = H.M_PER_E7 * math.cos(math.radians(pts[0][0] * 1e-7))
    for back in (30, 20, 10, 6):                         # metres before the end
        app.clock.advance(1000)
        app.gnss.feed(_rmc(pts[-1][0], pts[-1][1] - int(back / kx), True))
        nav.tick()
    assert nav.active.matcher.state == "on"
    assert app.alerts == ["route_end"]
