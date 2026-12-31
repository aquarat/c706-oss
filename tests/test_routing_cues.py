# SPDX-License-Identifier: GPL-3.0-or-later
"""The found route's geometry and junction records built in C
(c7route.trace, docs/design/routing.md "Search") against the Python
reference, and the turn cues made from them (c706.routing.cues, "Turn
cues"): junctions, bends, forks, roundabouts, walked stretches, the turn
onto the destination's street."""

import math
import random
from array import array

import pytest

import routing_helpers as H
from routing_helpers import F, Net, c7route, pyroute

from c706.maps import proj  # noqa: E402
from c706.routing import cues as C  # noqa: E402
from c706.routing import profile  # noqa: E402
from c706.routing.pack import NetPack  # noqa: E402
from c706.routing.router import metres_per_unit  # noqa: E402

import test_routing_search as S  # noqa: E402  (random_net)


def retrace(r, route, mod):
    """The route's records and points again with `mod`'s trace, from the
    path the search left in the router."""
    pk = r.pack
    path = r._path
    n = route.nodes
    T = mod.TREC
    recs = array("i", bytes(4 * T * n))
    buf = array("i", bytes(4 * (len(route.pts) + 1024)))
    np = route.recs[4] + 1
    buf[0:2 * np] = route.pts[0:2 * np]
    reach = int(15.0 / metres_per_unit(route.pts[1]))
    i = 0
    while i < n:
        tx, ty = path[4 * i], path[4 * i + 1]
        g, s = pk.tile(tx, ty)
        done, np = mod.trace(g, s, path, n, i, tx << pk.tile_shift, ty << pk.tile_shift,
                             pk.unit_shift, pk.tile_units, r.table, reach, buf, np, recs)
        assert done > 0
        i += done
    return recs, buf[0:2 * np]


def test_bearing_is_within_a_third_of_a_degree():
    rnd = random.Random(5)
    for mod in H.MODS:
        assert mod.bearing(0, -10) == 0 and mod.bearing(10, 0) == 90
        assert mod.bearing(0, 10) == 180 and mod.bearing(-10, 0) == 270
        assert mod.bearing(0, 0) == 0
    worst = 0.0
    for _ in range(3000):
        dx = rnd.randint(-200000, 200000)
        dy = rnd.randint(-200000, 200000)
        if dx == 0 and dy == 0:
            continue
        b = c7route.bearing(dx, dy)
        assert b == pyroute.bearing(dx, dy) and 0 <= b < 360
        want = math.degrees(math.atan2(dx, -dy)) % 360.0
        d = abs(b - want)
        d = min(d, 360.0 - d)
        worst = max(worst, d)
    assert worst < 0.8                    # 0.22 of the formula, 0.5 of whole degrees


@pytest.mark.parametrize("seed", range(4))
def test_trace_matches_the_reference_on_random_networks(tmp_path, seed):
    pk = S.random_net(seed).build(tmp_path / "rand.c7n")
    rnd = random.Random(200 + seed)
    r = H.router(pk, c7route, prefs=S.prefs(steps=1))
    n = 0
    for _ in range(25):
        a = r.snap(*H.world(rnd.uniform(0, 540), rnd.uniform(0, 540)))
        b = r.snap(*H.world(rnd.uniform(0, 540), rnd.uniform(0, 540)))
        try:
            route = r.route(a, b, keep_cache=False)
        except S.RouteError:
            continue
        if route.nodes == 0:
            continue
        recs, pts = retrace(r, route, pyroute)
        assert list(recs) == list(route.recs)
        # (the last node's edge is traced whole; the route keeps its piece)
        k = 2 * (recs[pyroute.TREC * (route.nodes - 1) + 4] + 1)
        assert list(pts[0:k]) == list(route.pts[0:k])
        # one record per graph node, one edge per record with a way out
        assert len(route.node_d) == route.nodes == len(route.node_e)
        assert len(route.e_attr) == route.nodes + 1
        assert sum(route.e_len) == route.length_dm
        n += 1
    assert n >= 8
    r.close()


def test_trace_matches_the_reference_on_oakham():
    pk = NetPack(H.OAKHAM)
    r = H.router(pk, c7route)
    places = [(52.6724, -0.7335), (52.6600, -0.7200), (52.6830, -0.7400), (52.6520, -0.6900),
              (52.6850, -0.6950), (52.6650, -0.7500)]
    for i in range(len(places)):
        a = r.snap(*proj.world(*places[i]))
        b = r.snap(*proj.world(*places[(i + 2) % len(places)]))
        route = r.route(a, b)
        recs, pts = retrace(r, route, pyroute)
        assert list(recs) == list(route.recs)
        k = 2 * (recs[pyroute.TREC * (route.nodes - 1) + 4] + 1)
        assert list(pts[0:k]) == list(route.pts[0:k])
        # the polyline is as long as the edges say (1 %)
        assert abs(H.route_len_m(route) * 10 - route.length_dm) <= route.length_dm * 0.01 + 20
        cs = C.make(route)
        assert cs[0].kind == C.DEPART and cs[-1].kind == C.ARRIVE
        assert all(0 <= c.pt < len(route.pts) // 2 for c in cs)
        assert [c.pt for c in cs] == sorted(c.pt for c in cs)
    r.close()


def test_a_small_point_buffer_grows(tmp_path):
    pk = NetPack(H.OAKHAM)
    r = H.router(pk, c7route)
    a = r.snap(*proj.world(52.6830, -0.7400))
    b = r.snap(*proj.world(52.6600, -0.7200))
    want = r.route(a, b)
    r._pts = array("i", bytes(4 * 2 * 40))          # 40 points
    got = r.route(a, b)
    assert list(got.pts) == list(want.pts) and list(got.recs) == list(want.recs)
    assert len(got.pts) // 2 > 40
    r.close()


# --- cues -------------------------------------------------------------------------

def town(tmp_path, name="town"):
    """High St runs east from (0, 0) to (800, 0) with junctions every 200 m:
    Mill Lane north at 200, Church Rd south at 400 (a crossroads with Park
    Rd north), a 30 degree bend at 600 with no side road, and a driveway at
    700. Mill Lane ends at North Rd (y = 300)."""
    net = Net()
    net.node(1, 0, 0)
    net.node(2, 200, 0)
    net.node(3, 400, 0)
    net.node(4, 600, 0)
    net.node(5, 700, 58)
    net.node(6, 800, 116)
    net.node(10, 200, 300)
    net.node(11, 0, 300)
    net.node(12, 400, 300)
    net.node(20, 400, -300)
    net.node(30, 700, 0)
    net.way([1, 2, 3, 4, 5, 6], H.ROAD, "High St")
    net.way([2, 10], H.ROAD, "Mill Lane")
    net.way([11, 10, 12], H.ROAD, "North Rd")
    net.way([3, 12], H.ROAD, "Park Rd")
    net.way([3, 20], H.ROAD, "Church Rd")
    net.way([5, 30], H.attr(F.CLS_SERVICE), "")
    return net.build(tmp_path / (name + ".c7n"))


def cues_of(r, a_m, b_m):
    route = H.go(r, a_m, b_m)
    cs = C.make(route)
    d = [0.0]
    p = route.pts
    for i in range(1, len(p) // 2):
        d.append(d[-1] + math.hypot(p[2 * i] - p[2 * i - 2], p[2 * i + 1] - p[2 * i - 1]) *
                 metres_per_unit(p[2 * i + 1]))
    return C.place(cs, d), route


def kinds(cs):
    return [(C.text(c.kind, c.exit), c.name, int(round(c.d / 10.0)) * 10) for c in cs]


@pytest.mark.parametrize("mod", H.MODS)
def test_straight_through_junctions_and_bends_gives_no_cue(tmp_path, mod):
    r = H.router(town(tmp_path), mod)
    cs, route = cues_of(r, (10, 0), (790, 110))
    # past two side roads, a crossroads, a bend and a driveway on High St
    assert kinds(cs) == [("Start", "High St", 0), ("Arrive", "", 810)]
    assert [c for c in cs if c.kind not in (C.DEPART, C.ARRIVE)] == []
    r.close()


@pytest.mark.parametrize("mod", H.MODS)
def test_turns_name_the_street_turned_into(tmp_path, mod):
    r = H.router(town(tmp_path), mod)
    cs, _ = cues_of(r, (10, 0), (200, 290))
    assert kinds(cs) == [("Start", "High St", 0), ("Left", "Mill Lane", 190),
                         ("Arrive", "", 480)]
    cs, _ = cues_of(r, (790, 110), (400, -290))
    assert kinds(cs) == [("Start", "High St", 0), ("Left", "Church Rd", 420),
                         ("Arrive", "", 710)]
    cs, _ = cues_of(r, (10, 300), (10, 0))
    # North Rd, right into Mill Lane, right into High St
    assert kinds(cs) == [("Start", "North Rd", 0), ("Right", "Mill Lane", 190),
                         ("Right", "High St", 490), ("Arrive", "", 680)]
    # a cue's point is the junction itself
    route = H.go(r, (10, 0), (200, 290))
    c = C.make(route)[1]
    assert (route.pts[2 * c.pt], route.pts[2 * c.pt + 1]) == H.world(200, 0)
    r.close()


@pytest.mark.parametrize("mod", H.MODS)
def test_the_turn_onto_the_destinations_street(tmp_path, mod):
    r = H.router(town(tmp_path), mod)
    # the destination is on Church Rd, 100 m from the crossroads: the search
    # ends at the crossroads and the last piece turns right
    cs, _ = cues_of(r, (10, 0), (400, -100))
    assert kinds(cs) == [("Start", "High St", 0), ("Right", "Church Rd", 390),
                         ("Arrive", "", 490)]
    r.close()


def fork(tmp_path, angle, name="fork", both="Main Rd"):
    """Main Rd runs north; at 500 m a branch leaves it `angle` degrees to
    the right, Main Rd itself bearing 10 degrees left."""
    net = Net()
    net.node(1, 0, 0)
    net.node(2, 0, 500)
    net.node(3, -500 * math.sin(math.radians(10)), 500 + 500 * math.cos(math.radians(10)))
    net.node(4, 500 * math.sin(math.radians(angle)), 500 + 500 * math.cos(math.radians(angle)))
    net.way([1, 2, 3], H.MAIN, "Main Rd")
    net.way([2, 4], H.MAIN, both)
    return net.build(tmp_path / (name + ".c7n"))


@pytest.mark.parametrize("mod", H.MODS)
def test_forks(tmp_path, mod):
    r = H.router(fork(tmp_path, 15, both="Branch Rd"), mod, prefs=S.prefs(big=profile.MORE))
    left, _ = cues_of(r, (0, 10), (-80, 960))
    right, _ = cues_of(r, (0, 10), (120, 970))
    assert kinds(left)[1][:2] == ("Keep left", "Main Rd")
    assert kinds(right)[1][:2] == ("Keep right", "Branch Rd")
    r.close()
    # a side road 50 degrees off a named road that goes on: nothing for the
    # road, a turn for the side road
    r = H.router(fork(tmp_path, 50, "side", both="Side St"), mod, prefs=S.prefs(big=profile.MORE))
    on, _ = cues_of(r, (0, 10), (-80, 960))
    off, _ = cues_of(r, (0, 10), (370, 800))
    assert [k[0] for k in kinds(on)] == ["Start", "Arrive"]
    assert kinds(off)[1][:2] == ("Slight right", "Side St")
    r.close()


def roundabout(tmp_path):
    """A roundabout of four one-way pieces (clockwise, as in the UK) with an
    arm at each corner: South Rd, West Rd, North Rd, East Rd."""
    net = Net()
    ring = H.attr(F.CLS_TERTIARY, traffic=1, flags=F.A_FWD) | F.A_ROUNDABOUT
    net.node(1, 0, -20)       # south
    net.node(2, -20, 0)       # west
    net.node(3, 0, 20)        # north
    net.node(4, 20, 0)        # east
    net.way([1, 2], ring)
    net.way([2, 3], ring)
    net.way([3, 4], ring)
    net.way([4, 1], ring)
    net.node(11, 0, -400)
    net.node(12, -400, 0)
    net.node(13, 0, 400)
    net.node(14, 400, 0)
    net.way([11, 1], H.ROAD, "South Rd")
    net.way([2, 12], H.ROAD, "West Rd")
    net.way([3, 13], H.ROAD, "North Rd")
    net.way([4, 14], H.ROAD, "East Rd")
    return net.build(tmp_path / "rbt.c7n")


@pytest.mark.parametrize("mod", H.MODS)
def test_roundabout_exit_numbers(tmp_path, mod):
    r = H.router(roundabout(tmp_path), mod)
    for dest, exit_, name in (((-390, 0), 1, "West Rd"), ((0, 390), 2, "North Rd"),
                              ((390, 0), 3, "East Rd")):
        cs, _ = cues_of(r, (0, -390), dest)
        assert kinds(cs)[1][:2] == ("Roundabout, exit %d" % exit_, name), dest
        # one cue for the roundabout, none on it
        assert len(cs) == 3
    r.close()


@pytest.mark.parametrize("mod", H.MODS)
def test_walked_stretches_steps_and_ferries(tmp_path, mod):
    net = H.river()
    net.stats = H.B.build(None, str(tmp_path / "river.c7n"), "t", "T", built=1798588800,
                          version="2026-12-30", raw=net.raw, min_nodes=5, min_m=1e12)
    r = H.router(NetPack(str(tmp_path / "river.c7n")), mod, prefs=S.prefs(steps=1))
    cs, _ = cues_of(r, (0, 1400), (300, 1400))
    assert [k[:2] for k in kinds(cs)] == [
        ("Start", "West Rd"), ("Steps", ""), ("Ride", "Footbridge"), ("Steps", ""),
        ("Ride", "East Rd"), ("Arrive", "")]
    cs, _ = cues_of(r, (0, 100), (300, 100))
    assert [k[:2] for k in kinds(cs)] == [
        ("Start", "West Rd"), ("Ferry", "Ferry"), ("Ride", "East Rd"), ("Arrive", "")]
    r.close()


def test_close_cues_merge_into_the_later_one():
    a = C.Cue(1, C.LEFT, "A")
    b = C.Cue(2, C.RIGHT, "B")
    c = C.Cue(3, C.LEFT, "C")
    cs = [C.Cue(0, C.DEPART), a, b, c, C.Cue(4, C.ARRIVE)]
    kept = C.place(cs, [0.0, 100.0, 110.0, 300.0, 305.0])
    assert [x.name for x in kept[1:-1]] == ["B", "C"] and kept[-1].d == 305.0
    assert C.text(C.ROUNDABOUT, 3) == "Roundabout, exit 3" and C.text(C.LEFT) == "Left"
    assert C.text(C.ROUNDABOUT, 3, short=True) == "Rbt 3"
    assert C.by_angle(10) == C.STRAIGHT and C.by_angle(-40) == C.SLIGHT_LEFT
    assert C.by_angle(90) == C.RIGHT and C.by_angle(-140) == C.SHARP_LEFT
    assert C.by_angle(170) == C.U_TURN


# --- the line in the matcher's plane ----------------------------------------------

def test_line_geometry_matches_the_rider_projection():
    """geometry() puts a found route's world points where route.geo.Local
    puts the same places from their 1e-7 degree coordinates (what the
    matcher does with the rider's fixes), to centimetres over 5 km."""
    from c706.route import geo
    from c706.routing import line as LN
    pts = array("i")
    ll = []
    la, lo = 526000000, -7400000
    for i in range(120):
        ll.append((la, lo))
        x, y = proj.world(la, lo)
        pts.append(x)
        pts.append(y)
        la += 3000 + (i % 7) * 400            # north-east, about 45 m a step
        lo += 4000 - (i % 5) * 600
    x, y, d, loc = LN.geometry(pts)
    assert abs(loc.lat0 - ll[0][0]) <= 5 and abs(loc.lon0 - ll[0][1]) <= 4     # a world unit
    want = 0.0
    for i in range(len(ll)):
        assert abs(x[i] - loc.x(ll[i][1])) < 0.15, i
        assert abs(y[i] - loc.y(ll[i][0])) < 0.15, i
        if i:
            want += geo.seg_m(ll[i - 1][0], ll[i - 1][1], ll[i][0], ll[i][1])
            assert abs(d[i] - want) < 0.002 * want + 0.2
    assert 4000 < d[len(ll) - 1] < 7000
    # the inverse projection of a point
    for la, lo in ((515080000, -1281000), (281235000, -154363000), (-339249000, 184241000)):
        wx, wy = proj.world(la, lo)
        la2, lo2 = LN.lat_e7(wy), LN.lon_e7(wx)
        assert abs(la2 - la) <= 8 and abs(lo2 - lo) <= 4
    ln = LN.Line(pts, d)
    assert ln.point_at(0.0) == (pts[0], pts[1]) and ln.point_at(1e9) == (pts[-2], pts[-1])
    mx, my = ln.point_at((d[10] + d[11]) / 2)
    assert min(pts[20], pts[22]) <= mx <= max(pts[20], pts[22])
    assert ln.index_at(d[10] + 0.01) == 10
