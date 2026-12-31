# SPDX-License-Identifier: GPL-3.0-or-later
"""The route search (docs/design/routing.md, "Search" and "Cost model"): the
host build of the C core against the Python reference on hand-made networks
and on the Oakham fixture, one-way streets and forbidden ways, what each
preference does, None as a strong avoid with a reported fallback, the
memory cap and its clean failure, tiles read one at a time, the weighted
retry, re-joining a route, snapping."""

import math
import random

import pytest

import routing_helpers as H
from routing_helpers import F, Net, c7route, pyroute

from c706.maps import proj  # noqa: E402
from c706.routing import profile, summary  # noqa: E402
from c706.routing.pack import NetPack  # noqa: E402
from c706.routing.router import RouteError, Router  # noqa: E402

N, L, M = profile.NONE, profile.LESS, profile.MORE


def prefs(**kw):
    p = dict(profile.DEFAULT)
    p.update(kw)
    return p


def two_ways(tmp_path, direct, other=H.ROAD, name="net", h=400):
    """A straight 1000 m way S..A--B..T of attr `direct` between A (0, 0) and
    B (1000, 0), and a way round through C (500, h) of attr `other` (1281 m
    for h = 400, 1720 m for h = 700); 100 m stubs at both ends carry the
    start and the end."""
    net = Net()
    net.node(1, -100, 0)
    net.node(2, 0, 0)
    net.node(3, 1000, 0)
    net.node(4, 1100, 0)
    net.node(5, 500, h)
    net.way([1, 2], H.ROAD, "Start St")
    net.way([3, 4], H.ROAD, "End St")
    net.way([2, 3], direct, "Direct")
    if other is not None:
        net.way([2, 5, 3], other, "Round")
    return net.build(tmp_path / (name + ".c7n"))


def names(route):
    out = []
    for n in route.e_name:
        if not out or out[-1] != n:
            out.append(n)
    return out


def run(pk, p=None, a=(-50, 0), b=(1050, 0), mod=c7route):
    r = H.router(pk, mod, prefs=p)
    try:
        return H.go(r, a, b), r.prefs
    finally:
        r.close()


# --- the core against the reference ----------------------------------------------

def random_net(seed, n=7):
    """A grid with random classes, surfaces, one-way streets and gaps."""
    rnd = random.Random(seed)
    net = Net()
    for r in range(n):
        for c in range(n):
            net.node(r * n + c + 1, c * 90.0 + rnd.uniform(-20, 20), r * 90.0 + rnd.uniform(-20, 20),
                     rnd.choice((0, 0, 0, 0, 1, 2)))

    def a():
        cls = rnd.choice((F.CLS_PRIMARY, F.CLS_TERTIARY, F.CLS_RESIDENTIAL, F.CLS_RESIDENTIAL,
                          F.CLS_SERVICE, F.CLS_CYCLEWAY, F.CLS_PATH, F.CLS_TRACK, F.CLS_PUSH))
        flags = rnd.choice((H.BOTH, H.BOTH, H.BOTH, F.A_FWD, F.A_BACK))
        v = H.attr(cls, traffic=rnd.randrange(4) if cls <= F.CLS_SERVICE else 0,
                   infra=rnd.randrange(4) if cls <= F.CLS_SERVICE else 0,
                   surf=rnd.randrange(4), flags=flags)
        if rnd.random() < 0.2:
            v |= F.A_CYCLE_ROUTE
        if cls == F.CLS_CYCLEWAY and rnd.random() < 0.5:
            v |= F.A_TOWPATH
        return v

    for r in range(n):
        for c in range(n):
            if c + 1 < n and rnd.random() < 0.9:
                net.way([r * n + c + 1, r * n + c + 2], a())
            if r + 1 < n and rnd.random() < 0.9:
                net.way([r * n + c + 1, (r + 1) * n + c + 1], a())
    return net


@pytest.mark.parametrize("seed", range(6))
def test_core_matches_reference_on_random_networks(tmp_path, seed):
    pk = random_net(seed).build(tmp_path / "rand.c7n")
    rnd = random.Random(100 + seed)
    p = prefs(big=rnd.choice((N, L, M)), small=rnd.choice((L, M)), paths=rnd.choice((N, L, M)),
              cycle=rnd.choice((N, L, M)), gravel=rnd.choice((N, L, M)),
              offroad=rnd.choice((N, L, M)))
    rc = H.router(pk, c7route, prefs=p)
    rp = H.router(pk, pyroute, prefs=p)
    found = 0
    for _ in range(25):
        a = (rnd.uniform(0, 540), rnd.uniform(0, 540))
        b = (rnd.uniform(0, 540), rnd.uniform(0, 540))
        sa, sb = rc.snap(*H.world(*a)), rc.snap(*H.world(*b))
        pa, pb = rp.snap(*H.world(*a)), rp.snap(*H.world(*b))
        for s, q in ((sa, pa), (sb, pb)):
            assert (s.tx, s.ty, s.edge, s.x, s.y) == (q.tx, q.ty, q.edge, q.x, q.y)
            assert abs(s.frac - q.frac) < 1e-9
        try:
            want = rp.route(pa, pb, keep_cache=False)
        except RouteError as e:
            assert e.reason == "no_route"
            with pytest.raises(RouteError) as e2:
                rc.route(sa, sb, keep_cache=False)
            assert e2.value.reason == "no_route"
            continue
        got = rc.route(sa, sb, keep_cache=False)
        assert got.cost == want.cost
        # the cheapest route is the same up to ties: same cost from its edges
        assert abs(got.length_dm - want.length_dm) <= max(40, want.length_dm // 50) or \
            got.cost == want.cost
        assert rc.r.guard_ok()
        found += 1
    assert found >= 8
    rc.close()
    rp.close()


def test_oakham_core_matches_reference():
    pk = NetPack(H.OAKHAM)
    rc = H.router(pk, c7route)
    rp = H.router(pk, pyroute)
    places = [(52.6724, -0.7335), (52.6706, -0.7273), (52.6681, -0.7256), (52.6600, -0.7200),
              (52.6830, -0.7400), (52.6520, -0.6900), (52.6850, -0.6950), (52.6650, -0.7500)]
    n = 0
    for i in range(len(places)):
        for j in range(len(places)):
            if i == j:
                continue
            a = proj.world(*places[i])
            b = proj.world(*places[j])
            got = rc.route(rc.snap(*a), rc.snap(*b), keep_cache=True)
            want = rp.route(rp.snap(*a), rp.snap(*b), keep_cache=True)
            assert got.cost == want.cost
            assert got.stats["settled"] > 0
            # the polyline is as long as the edges say (1 %)
            assert abs(H.route_len_m(got) * 10 - got.length_dm) <= got.length_dm * 0.01 + 20
            n += 1
    assert n == 56
    rc.close()
    rp.close()


def test_weighted_search_stays_within_its_bound():
    pk = NetPack(H.OAKHAM)
    exact = H.router(pk, c7route, epsilons=(1.0,))
    fast = H.router(pk, c7route, epsilons=(1.5,))
    a = proj.world(52.6830, -0.7400)
    b = proj.world(52.6520, -0.6900)
    r1 = exact.route(exact.snap(*a), exact.snap(*b))
    r2 = fast.route(fast.snap(*a), fast.snap(*b))
    assert r1.cost <= r2.cost <= r1.cost * 1.5
    assert r2.stats["settled"] < r1.stats["settled"]
    assert r2.epsilon == 1.5 and r1.epsilon == 1.0
    exact.close()
    fast.close()


def test_heuristic_norm_never_overestimates():
    rnd = random.Random(5)
    for _ in range(2000):
        dx = rnd.randrange(-2000000, 2000000)
        dy = rnd.randrange(-2000000, 2000000)
        true = math.hypot(dx, dy)
        for mod in (c7route, pyroute):
            n = mod.norm(dx, dy)
            assert n <= true + 1e-6 and n >= true * 0.98 - 2
    assert c7route.norm(0, 0) == 0 and c7route.norm(-5, 0) == 5 and c7route.norm(3, -4) <= 5


# --- directions and forbidden ways --------------------------------------------------

def test_one_way_streets(tmp_path):
    pk = two_ways(tmp_path, H.ONEWAY)          # Direct runs A -> B only
    out, _ = run(pk)
    assert names(out) == ["Start St", "Direct", "End St"]
    assert abs(out.length_dm - 11000) < 30
    back, _ = run(pk, a=(1050, 0), b=(-50, 0))
    assert names(back) == ["End St", "Round", "Start St"]
    assert abs(back.length_dm - (1000 + 12806)) < 60
    for mod in (c7route, pyroute):
        assert names(run(pk, a=(1050, 0), b=(-50, 0), mod=mod)[0])[1] == "Round"


def test_forbidden_class_is_never_used(tmp_path):
    pk = two_ways(tmp_path, H.BIG)
    r = H.router(pk, prefs=prefs(big=M))
    assert names(H.go(r, (-50, 0), (1050, 0)))[1] == "Direct"
    # factor 0 = may not be used at all (steps and ferries while not allowed);
    # a table of the test's own (profile.table() hands out a shared one)
    from array import array
    r.table = array("H", r.table)
    r.table[H.BIG & F.COST_MASK] = 0
    r.r.set_costs(r.table, profile.SIGNAL_DM, profile.BARRIER_DM, 0)
    assert names(H.go(r, (-50, 0), (1050, 0)))[1] == "Round"
    r.table[H.ROAD & F.COST_MASK] = 0          # everything else gone too
    r.r.set_costs(r.table, profile.SIGNAL_DM, profile.BARRIER_DM, 0)
    with pytest.raises(RouteError) as e:
        H.go(r, (-50, 0), (1050, 0))
    assert e.value.reason in ("no_route", "no_road")
    r.close()


# --- preferences -------------------------------------------------------------------

def test_default_avoids_a_big_road_and_more_takes_it(tmp_path):
    pk = two_ways(tmp_path, H.BIG)
    route, p = run(pk)                         # default: bigger roads Less
    assert names(route)[1] == "Round"
    s = summary.summarise(route, p)
    assert s.kinds.get("bigger roads", 0) == 0 and s.notes() == []
    route, p = run(pk, prefs(big=M))
    assert names(route)[1] == "Direct"
    assert abs(summary.summarise(route, p).kinds["bigger roads"] - 1000) < 5
    # a main road that is neither fast nor wide costs 1.4 by default, not 4:
    # taken against a way round 72 % longer, not against one 28 % longer
    assert profile.factor(H.MAIN, prefs()) == 1.4 and profile.factor(H.BIG, prefs()) == 4.0
    assert names(run(two_ways(tmp_path, H.MAIN, name="m7", h=700))[0])[1] == "Direct"
    assert names(run(two_ways(tmp_path, H.MAIN, name="m4"))[0])[1] == "Round"
    assert names(run(two_ways(tmp_path, H.MAIN, name="m7"), prefs(big=N))[0])[1] == "Round"


def test_none_is_a_strong_avoid_with_a_reported_fallback(tmp_path):
    # the big road is the only way: None still finds it and says so
    pk = two_ways(tmp_path, H.BIG, other=None)
    route, p = run(pk, prefs(big=N))
    assert names(route) == ["Start St", "Direct", "End St"]
    s = summary.summarise(route, p)
    assert abs(s.avoided["big"] - 1000) < 5
    assert s.notes() == ["Uses 1.0 km of bigger roads"]
    # with a way round 16 times longer still open, None takes the way round
    assert names(run(two_ways(tmp_path, H.BIG, name="both"), prefs(big=N))[0])[1] == "Round"
    # a short avoided stretch against a very long way round: used, and reported
    net = Net()
    net.node(1, -100, 0)
    net.node(2, 0, 0)
    net.node(3, 150, 0)
    net.node(4, 250, 0)
    net.node(5, 75, 2500)
    net.way([1, 2], H.ROAD, "Start St")
    net.way([3, 4], H.ROAD, "End St")
    net.way([2, 3], H.BIG, "Bridge")
    net.way([2, 5, 3], H.ROAD, "Round")
    route, p = run(net.build(tmp_path / "bridge.c7n"), prefs(big=N), b=(200, 0))
    assert "Bridge" in names(route)
    assert summary.summarise(route, p).notes() == ["Uses 150 m of bigger roads"]


def test_every_slider_moves_the_route(tmp_path):
    cases = [
        # direct way, preference, level that takes the round way, level that takes it
        (H.BIG, "big", L, M),
        (H.attr(F.CLS_TERTIARY, traffic=1), "small", N, M),
        (H.CYCLEWAY, "cycle", N, M),
        (H.attr(F.CLS_PATH), "paths", N, M),
        (H.attr(F.CLS_RESIDENTIAL, surf=F.SURF_GRAVEL), "gravel", N, M),
        (H.attr(F.CLS_RESIDENTIAL, surf=F.SURF_OFFROAD), "offroad", N, M),
    ]
    for i, (direct, key, off, on) in enumerate(cases):
        # the way round is of another kind, so only the direct way's factor changes
        other = H.attr(F.CLS_CYCLEWAY) if key in ("small", "gravel", "offroad") else H.ROAD
        pk = two_ways(tmp_path, direct, other, name="s%d" % i, h=700)
        base = prefs(gravel=M, offroad=M) if key == "paths" else prefs()
        base[key] = off
        assert names(run(pk, base)[0])[1] == "Round", key
        base[key] = on
        assert names(run(pk, base)[0])[1] == "Direct", key


def test_levels_are_ordered(tmp_path):
    """None costs more than Less, Less more than More, for every preference
    and every edge kind; nothing is cheaper than its length."""
    for key in profile.PREFS:
        for idx in range(4096):
            for steps in (0, 1):
                f = [profile.factor(idx, prefs(**{key: lv, "steps": steps}))
                     for lv in (N, L, M)]
                if (idx & F.CLS_MASK) >= F.CLS_STEPS and not steps:
                    assert f == [0.0, 0.0, 0.0], (key, idx)
                else:
                    assert f[0] >= f[1] >= f[2] >= 1.0, (key, idx)
    t = profile.table()
    assert len(t) == 4096 and min(v for v in t if v) == 64
    assert t[H.ROAD & F.COST_MASK] == int(1.08 * 64 + 0.5)
    # steps and ferries: never used by default, dear when the rider allows them
    assert t[F.CLS_PUSH] == 5 * 64 and t[F.CLS_STEPS] == 0 and t[F.CLS_FERRY] == 0
    t = profile.table(prefs(steps=1))
    assert t[F.CLS_PUSH] == 5 * 64 and t[F.CLS_STEPS] == 20 * 64 and t[F.CLS_FERRY] == 10 * 64
    assert profile.check({"steps": True})["steps"] == 1 and profile.check({})["steps"] == 0
    assert profile.PREF_NAMES["paths"] == "Paths and tow paths"


def test_stricter_of_road_type_and_surface_wins(tmp_path):
    tow = H.TOWPATH_GRAVEL                     # an unpaved canal tow path
    assert profile.group(tow) == "paths" and profile.surface_pref(tow) == "gravel"
    assert profile.kind(tow) == "tow paths"
    f = profile.factor
    assert f(tow, prefs(paths=M, gravel=N)) == profile.AVOID       # gravel None wins
    assert f(tow, prefs(paths=N, gravel=M)) == profile.AVOID       # tow paths None wins
    assert f(tow, prefs(paths=M, gravel=M)) == profile.F_GRAVEL[M]
    assert f(tow, prefs(paths=L, gravel=M)) == profile.F_PATHS[L]
    assert profile.avoided(tow, prefs(paths=M, gravel=N)) == ("gravel",)
    assert profile.avoided(tow, prefs(paths=N, gravel=N)) == ("paths", "gravel")
    assert profile.avoided(tow, prefs(paths=M, gravel=M)) == ()
    # the tow path is the short cut: the default keeps a road bike off it
    pk = two_ways(tmp_path, tow)
    route, p = run(pk)
    assert names(route)[1] == "Round"
    assert summary.summarise(route, p).surfaces.get("gravel", 0) == 0
    route, p = run(pk, prefs(paths=M))                             # still gravel None
    assert names(route)[1] == "Round"
    route, p = run(pk, prefs(paths=M, gravel=M))
    assert names(route)[1] == "Direct"
    s = summary.summarise(route, p)
    assert abs(s.surfaces["gravel"] - 1000) < 5 and abs(s.kinds["tow paths"] - 1000) < 5
    # no other way: used, with a note
    route, p = run(two_ways(tmp_path, tow, other=None, name="only"))
    assert summary.summarise(route, p).notes() == ["Uses 1.0 km of gravel"]


def test_cycle_lane_on_a_road_lifts_it(tmp_path):
    plain = H.attr(F.CLS_PRIMARY, traffic=3)
    lane = H.attr(F.CLS_PRIMARY, traffic=3, infra=2)
    track = H.attr(F.CLS_PRIMARY, traffic=3, infra=3)
    f = profile.factor
    assert f(plain, prefs()) > f(lane, prefs()) > f(track, prefs()) >= 1.0
    assert profile.kind(track) == "cycle lanes" and profile.kind(plain) == "bigger roads"
    # cycle lanes None does not make a road worse than it is without the lane
    assert f(track, prefs(cycle=N)) == f(plain, prefs(cycle=N))
    assert names(run(two_ways(tmp_path, track, h=700))[0])[1] == "Direct"
    assert names(run(two_ways(tmp_path, plain, name="p", h=700))[0])[1] == "Round"


def test_signals_and_barriers_cost(tmp_path):
    import tags as T
    net = Net()
    net.node(1, -100, 0)
    net.node(2, 0, 0)
    net.node(3, 1000, 0)
    net.node(4, 1100, 0)
    for i in range(8):
        net.node(10 + i, 100 + i * 100, 0, T.NODE_SIGNAL)
    net.node(5, 500, 150)
    net.way([1, 2], H.ROAD, "Start St")
    net.way([3, 4], H.ROAD, "End St")
    net.way([2] + [10 + i for i in range(8)] + [3], H.ROAD, "Lights")
    net.way([2, 5, 3], H.ROAD, "Round")        # 44 m longer, no signals
    route, _ = run(net.build(tmp_path / "sig.c7n"))
    assert names(route)[1] == "Round"


# --- the memory cap ------------------------------------------------------------------

def test_cap_fails_cleanly_and_releases_memory(tmp_path):
    pk = H.grid(40).build(tmp_path / "grid.c7n")
    r = H.router(pk, mem=24 * 1024, epsilons=(1.0,))
    cap = r.r.stats()["label_cap"]
    assert cap < 1600
    reads = pk.reads
    with pytest.raises(RouteError) as e:
        H.go(r, (0, 0), (3900, 3900))
    assert e.value.reason == "too_long"
    assert r.result is None                    # no partial route
    st = r.r.stats()
    assert st["labelled"] <= cap and st["heap_peak"] <= st["heap_cap"]
    assert r.r.guard_ok()                      # nothing written outside the block
    assert pk.reads > reads
    # the same router still answers a trip that fits
    short = H.go(r, (0, 0), (300, 200))
    assert abs(short.length_dm - 5000) < 30
    inner = r.r
    r.close()
    assert r.r is None and inner.closed()      # the block is given back
    with pytest.raises(ValueError):
        inner.run(10)
    # enough memory: found
    r = H.router(pk, mem=256 * 1024, epsilons=(1.0,))
    route = H.go(r, (0, 0), (3900, 3900))
    assert abs(route.length_dm - 78000) < 100
    st = route.stats
    need = st["labelled"] * 16 + st["heap_peak"] * 8 + st["cache_peak"] + st["tiles_seen"] * 22
    assert need < 256 * 1024
    r.close()


def test_every_cap_is_checked(tmp_path):
    pk = H.grid(30).build(tmp_path / "grid.c7n")
    # too few tile slots
    r = Router(pk, c7route, mem_bytes=512 * 1024, max_tiles=8)
    r.epsilons = (1.0,)
    with pytest.raises(RouteError) as e:
        H.go(r, (0, 0), (2900, 2900))
    assert e.value.reason == "too_long" and r.r.stats()["tiles_seen"] <= 8 and r.r.guard_ok()
    r.close()
    # a heap of 5 % of a small table
    r = Router(pk, c7route, mem_bytes=64 * 1024, heap_pct=5)
    r.epsilons = (1.0,)
    try:
        H.go(r, (0, 0), (2900, 2900))
    except RouteError as e:
        assert e.reason == "too_long"
    st = r.r.stats()
    assert st["heap_peak"] <= st["heap_cap"] and st["labelled"] <= st["label_cap"]
    assert r.r.guard_ok()
    r.close()
    # a cache smaller than one tile
    with pytest.raises(ValueError):
        c7route.Router(4096, 512, 8, 10, 16)
    with pytest.raises(ValueError):
        c7route.Router(1024, 2048, 8, 10, 16)


def test_weighted_retry_before_giving_up(tmp_path):
    pk = H.grid(40).build(tmp_path / "grid.c7n")
    need = {}
    for eps in (1.0, 3.0):
        r = H.router(pk, mem=1 << 20, epsilons=(eps,))
        need[eps] = H.go(r, (0, 0), (3900, 3900)).stats["labelled"]
        r.close()
    assert need[3.0] * 2 < need[1.0]
    # memory for the greedy search but not for the exact one
    mem = 108 * 1024
    while True:
        r = H.router(pk, mem=mem, epsilons=(1.0, 3.0), max_tiles=160, cache_bytes=96 * 1024,
                     heap_pct=60)
        cap = r.r.stats()["label_cap"]
        if cap > need[3.0] * 1.3:
            break
        r.close()
        mem += 1024
    assert cap < need[1.0]
    route = H.go(r, (0, 0), (3900, 3900))
    assert r.tries == 2 and route.tries == 2 and route.epsilon == 3.0
    assert route.length_dm <= 78000 * 1.3
    r.close()
    # neither fits: one clean failure after both tries
    r = H.router(pk, mem=24 * 1024, epsilons=(1.0, 3.0))
    with pytest.raises(RouteError) as e:
        H.go(r, (0, 0), (3900, 3900))
    assert e.value.reason == "too_long" and r.tries == 2 and r.result is None
    r.close()


def test_tiles_are_read_one_at_a_time_and_evicted(tmp_path):
    pk = H.grid(40).build(tmp_path / "grid.c7n")
    big = H.router(pk, mem=1 << 20, epsilons=(1.0,))
    a, b = big.snap(*H.world(0, 0)), big.snap(*H.world(3900, 3900))
    reads = pk.reads
    want = big.route(a, b, keep_cache=False)
    st = want.stats
    assert st["evictions"] == 0 and st["tiles_put"] == st["tiles_seen"]
    assert st["tiles_put"] <= pk.reads - reads <= st["tiles_put"] + 40   # + the route's geometry
    assert st["bytes_put"] <= pk.read_bytes
    big.close()
    # a cache of a few tiles: the same route, tiles read again after eviction
    small = Router(pk, c7route, mem_bytes=128 * 1024, cache_bytes=2048, max_tiles=160)
    small.epsilons = (1.0,)
    got = small.route(small.snap(*H.world(0, 0)), small.snap(*H.world(3900, 3900)),
                      keep_cache=False)
    assert got.cost == want.cost
    st2 = got.stats
    assert st2["evictions"] > 0 and st2["tiles_put"] > st2["tiles_seen"]
    assert st2["cache_peak"] <= 2048 and small.r.guard_ok()
    small.close()


def test_cache_keeps_tiles_between_searches(tmp_path):
    pk = H.grid(20).build(tmp_path / "grid.c7n")
    r = H.router(pk, mem=512 * 1024)
    a, b = r.snap(*H.world(0, 0)), r.snap(*H.world(1900, 1900))
    first = r.route(a, b, keep_cache=False).stats["tiles_put"]
    again = r.route(a, b, keep_cache=True).stats["tiles_put"]
    assert first > 5 and again == 0
    r.close()


def test_bad_tiles_are_refused(tmp_path):
    pk = H.grid(6).build(tmp_path / "grid.c7n")
    tx, ty = pk.tiles()[0]
    g = pk.graph(tx, ty)
    for mod in (c7route, pyroute):
        assert mod.tile_check(g) == 0
        assert mod.tile_check(g[:-1]) == mod.ERR_DATA
        assert mod.tile_check(b"") == mod.ERR_DATA
        bad = bytearray(g)
        bad[0] = 9                             # version
        assert mod.tile_check(bytes(bad)) == mod.ERR_DATA
        bad = bytearray(g)
        bad[2] = 0xFF
        bad[3] = 0x7F                          # node count beyond the payload
        assert mod.tile_check(bytes(bad)) == mod.ERR_DATA
    rnd = random.Random(1)
    for _ in range(300):                       # random damage never crashes the core
        bad = bytearray(g)
        for _k in range(rnd.randrange(1, 6)):
            bad[rnd.randrange(len(bad))] = rnd.randrange(256)
        rc = c7route.tile_check(bytes(bad))
        assert rc in (0, c7route.ERR_DATA)
        if rc == 0:
            r = c7route.Router(64 * 1024, 16 * 1024, 16, 10, 16)
            r.set_costs(profile.table(), 0, 0, 0)
            r.begin(0, 0, 1000, False)
            assert r.tile_put(tx, ty, bytes(bad)) == 0
            if r.add_source(tx, ty, 0, 0) == 0:
                assert r.run(10000) in (c7route.NO_ROUTE, c7route.NEED_TILE, c7route.CAP,
                                        c7route.DONE)
            assert r.guard_ok()
            r.close()

    class Broken:
        """A pack whose tiles are cut short."""
        def __init__(self, pk):
            self.__dict__.update(pk.__dict__)
            self._pk = pk

        def graph(self, tx, ty):
            return self._pk.graph(tx, ty)[:20]

        def tile(self, tx, ty):
            return self._pk.tile(tx, ty)

    r = H.router(Broken(pk))
    with pytest.raises(RouteError) as e:
        H.go(r, (0, 0), (500, 500))
    assert e.value.reason == "data" and r.result is None
    r.close()


def test_cancel(tmp_path):
    pk = H.grid(30).build(tmp_path / "grid.c7n")
    r = H.router(pk, epsilons=(1.0,))
    a, b = r.snap(*H.world(0, 0)), r.snap(*H.world(2900, 2900))
    steps = 0
    with pytest.raises(RouteError) as e:
        for done in r.find(a, [(b, 0)], pops=50):
            steps += 1
            if steps == 12:
                assert 0 < done < 899
                r.r.cancel()
    assert e.value.reason == "cancelled" and steps == 12 and r.result is None
    assert abs(r.route(a, b).length_dm - 58000) < 100      # and it can start again
    r.close()


# --- snapping, geometry, re-join ------------------------------------------------------

def test_snap_and_route_geometry(tmp_path):
    pk = H.grid(6).build(tmp_path / "grid.c7n")
    for mod in (c7route, pyroute):
        r = H.router(pk, mod)
        s = r.snap(*H.world(130, 12))          # 12 m north of Row 0, 30 % along a block
        assert abs(s.dist_m - 12) < 1 and s.name == "Row 0"
        assert abs(min(s.frac, 1 - s.frac) - 0.3) < 0.02 and s.len_dm == 1000
        route = H.go(r, (130, 12), (470, 300))
        # starts and ends at the snapped points, 30 m + 3 blocks + 3 blocks + 30 m
        x0, y0 = H.world(130, 0)
        x1, y1 = H.world(470, 300)
        p = route.pts
        assert abs(p[0] - x0) < 30 and abs(p[1] - y0) < 30
        assert abs(p[-2] - x1) < 30 and abs(p[-1] - y1) < 30
        assert abs(route.length_dm - 6400) < 30
        assert abs(H.route_len_m(route) - 640) < 3
        assert len(route.e_attr) == len(route.e_len) == len(route.e_name) == len(route.e_pt)
        assert sum(route.e_len) == route.length_dm
        assert route.node_d[0] > 0 and len(route.node_d) == len(route.node_e)
        # both ends on one edge: along it, no search
        short = H.go(r, (110, 0), (180, 0))
        assert abs(short.length_dm - 700) < 10 and len(short.e_attr) == 1
        # far from any way: still the nearest; outside the pack: nothing
        far = r.snap(*H.world(250, 900))
        assert far is not None and abs(far.dist_m - 400) < 3
        assert r.snap(*H.world(250000, 250000)) is None
        r.close()


def test_snap_looks_into_the_next_tile(tmp_path):
    net = Net()
    net.node(1, 0, 0)
    net.node(2, 0, 300)
    net.way([1, 2], H.ROAD, "Only St")
    pk = net.build(tmp_path / "one.c7n")
    r = H.router(pk)
    ts = pk.tile_shift
    other = 0
    for dx in (-700, -200, 200, 700):
        x, y = H.world(dx, 150)
        s = r.snap(x, y)
        assert s is not None and s.name == "Only St" and abs(s.dist_m - abs(dx)) < 3
        other += (x >> ts) != s.tx
    assert other >= 2                          # found from a neighbouring tile
    assert r.snap(*H.world(1500, 150)) is None     # more than two tiles away
    r.close()


def test_rejoin_picks_the_cheapest_way_back(tmp_path):
    """The rider is 300 m north of a route along Row 0; targets along the
    next 1500 m of it carry what is left of the window after them."""
    pk = H.grid(20).build(tmp_path / "grid.c7n")
    for mod in (c7route, pyroute):
        r = H.router(pk, mod)
        src = r.snap(*H.world(500, 300))
        targets = []
        end = 1900.0
        for x in range(400, 1901, 100):
            targets.append((r.snap(*H.world(x + 20, 0)), int((end - x - 20) * 10)))
        for _ in r.find(src, targets, H.world(end + 20, 0), keep_cache=False):
            pass
        res = r.result
        # every way back costs the same distance here; the walk back along the
        # route is paid for, so it never goes behind where it can join ahead
        joined = 400 + 100 * res.join + 20
        assert joined >= 500
        total = res.length_dm / 10.0 + (end - joined) * 1.08
        assert total <= 300 * 1.08 + (end - 500) * 1.08 + 30
        assert res.stats["settled"] < 200
        # a target far ahead with nothing left to ride wins over a near one with a lot
        near = r.snap(*H.world(520, 0))
        ahead = r.snap(*H.world(1520, 0))
        for _ in r.find(src, [(near, 50000), (ahead, 0)], H.world(1520, 0)):
            pass
        assert r.result.join == 1
        for _ in r.find(src, [(near, 0), (ahead, 50000)], H.world(520, 0)):
            pass
        assert r.result.join == 0
        r.close()


def test_summary_of_a_route():
    pk = NetPack(H.OAKHAM)
    r = H.router(pk, epsilons=(1.5, 2.5))
    route = r.route(r.snap(*proj.world(52.6830, -0.7400)), r.snap(*proj.world(52.6600, -0.7200)))
    s = summary.summarise(route, r.prefs)
    assert abs(s.length_m - route.length_dm / 10.0) < 1e-6
    assert 2500 < s.length_m < 6000
    assert abs(sum(s.kinds.values()) - s.length_m) < 1e-6
    assert abs(sum(s.surfaces.values()) - s.length_m) < 1e-6
    assert abs(sum(s.share(k) for k in summary.KINDS) - 100.0) < 1e-6
    # between 10 and 25 km/h overall
    assert s.length_m / 25 * 3.6 < s.seconds < s.length_m / 10 * 3.6
    # the pack was built with a DEM: a profile without a DEM pack on the device
    assert s.profile is not None and s.ascent_m is not None and 0 <= s.ascent_m < 120
    assert 80 < s.profile.at(0) < 200 and s.profile.total == pytest.approx(s.length_m)
    assert summary.fmt_m(312) == "310 m" and summary.fmt_m(1250) == "1.2 km"
    r.close()


def test_default_profile_on_oakham_keeps_to_roads():
    pk = NetPack(H.OAKHAM)
    r = H.router(pk)
    a, b = proj.world(52.6850, -0.6950), proj.world(52.6650, -0.7500)
    route = r.route(r.snap(*a), r.snap(*b))
    s = summary.summarise(route, r.prefs)
    assert s.surfaces.get("gravel", 0) + s.surfaces.get("off-road", 0) < 50
    r.set_prefs(prefs(big=N))
    quiet = summary.summarise(r.route(r.snap(*a), r.snap(*b)), r.prefs)
    r.set_prefs(prefs(big=M))
    direct = summary.summarise(r.route(r.snap(*a), r.snap(*b)), r.prefs)
    assert direct.kinds.get("bigger roads", 0) >= s.kinds.get("bigger roads", 0) >= \
        quiet.kinds.get("bigger roads", 0)
    assert direct.length_m <= s.length_m + 1 <= quiet.length_m + 2
    r.close()


# --- steps and ferries: only when the rider allows them (owner, 2026-12-30) ------

def _river(tmp_path, mod=c7route, **p):
    net = H.river()
    net.stats = H.B.build(None, str(tmp_path / "river.c7n"), "t", "T", built=1798588800,
                          version="2026-12-30", raw=net.raw, min_nodes=5, min_m=1e12)
    return H.router(NetPack(str(tmp_path / "river.c7n")), mod, prefs=prefs(**p))


@pytest.mark.parametrize("mod", H.MODS)
def test_steps_and_ferries_are_not_used_unless_allowed(tmp_path, mod):
    r = _river(tmp_path, mod)
    # across the river at the ferry, and at the footbridge: both go round by
    # the bridge, 3 km up and 3 km back
    for y in (100, 1400):
        route = H.go(r, (0, y), (300, y))
        s = summary.summarise(route, r.prefs)
        assert s.steps_m == 0 and s.ferry_m == 0 and s.notes() == []
        assert abs(s.length_m - (2 * (3000 - y) + 300)) < 10
    r.close()


@pytest.mark.parametrize("mod", H.MODS)
def test_allowed_steps_and_ferries_are_used_at_a_high_cost(tmp_path, mod):
    r = _river(tmp_path, mod, steps=1)
    # at the ferry: 100 m, the 300 m crossing at 10 times its length, 100 m
    route = H.go(r, (0, 100), (300, 100))
    s = summary.summarise(route, r.prefs)
    assert abs(s.length_m - 500) < 5 and abs(s.ferry_m - 300) < 2 and s.steps_m == 0
    assert s.notes() == ["Includes a ferry"]
    assert abs(route.cost - (200 * 1.08 + 300 * 10) * 10) < 60
    # the estimated time counts the crossing at ferry speed, not riding speed
    assert s.seconds > 300 * 3.6 / profile.FERRY_KMH
    # at the footbridge: 2 x 20 m of steps at 20 times, the deck as a cycle lane
    route = H.go(r, (0, 1400), (300, 1400))
    s = summary.summarise(route, r.prefs)
    assert abs(s.steps_m - 40) < 2 and s.ferry_m == 0
    assert s.notes() == ["40 m on foot", "Includes steps"]
    assert abs(route.cost - (200 * 1.08 + 40 * 20 + 260) * 10) < 60
    # dear enough that a short way round is taken instead: from the far end
    # the bridge (600 m) beats the footbridge (1500 + 1060 + 1500)
    route = H.go(r, (0, 2900), (300, 2900))
    assert summary.summarise(route, r.prefs).notes() == []
    r.close()


def test_snapping_passes_over_what_only_steps_reach(tmp_path):
    r = _river(tmp_path)
    mid = H.world(150, 1500)                           # on the footbridge deck
    s = r.snap(*mid)
    assert s.name in ("West Rd", "East Rd") and 140 < s.dist_m < 160
    # so a destination on the deck is still routed to (its nearest road)
    route = H.go(r, (0, 100), (140, 1500))
    assert abs(route.length_m() - 1400) < 10
    r.set_prefs(prefs(steps=1))
    s = r.snap(*mid)
    assert s.name == "Footbridge" and s.dist_m < 2
    route = H.go(r, (0, 100), (150, 1500))
    assert summary.summarise(route, r.prefs).steps_m > 15
    r.close()
    # the reference agrees
    r = _river(tmp_path, pyroute)
    assert r.snap(*mid).name in ("West Rd", "East Rd")
    r.close()


def test_progress_of_a_search():
    """Router.progress: 0..100, how much of the straight line the nearest
    closed label has covered; the same from the C core and the reference."""
    pk = NetPack(H.OAKHAM)
    seen = {}
    for mod in H.MODS:
        r = H.router(pk, mod, epsilons=(1.5,))
        a = r.snap(*proj.world(52.6830, -0.7400))
        b = r.snap(*proj.world(52.6600, -0.7200))
        got = []
        for _ in r.find(a, [(b, 0)], pops=50):
            got.append(r.progress)
        seen[mod.__name__] = got
        assert got == sorted(got) and 0 <= got[0] < 30 and got[-1] <= 100
        assert got[-1] > 90
        r.close()
    assert seen["c7route"] == seen["pyroute"]


# --- getting back onto a route: the targets (owner, 2026-12-30) -------------------

def _line(route):
    from c706.routing.line import Line, geometry
    _x, _y, d, _loc = geometry(route.pts)
    return Line(route.pts, d)


def test_rejoin_targets_cover_the_window_and_no_more(tmp_path):
    from c706.routing import rejoin
    pk = NetPack(H.OAKHAM)
    r = H.router(pk, epsilons=(1.5, 2.5))
    a = r.snap(*proj.world(52.6830, -0.7400))
    b = r.snap(*proj.world(52.6520, -0.6900))
    route = r.route(a, b)
    line = _line(route)
    assert abs(line.total - route.length_dm / 10.0) < 0.01 * line.total
    along = 1000.0
    tg, aim, ds = rejoin.targets(r, line, along)
    # from 200 m behind to 3 km ahead, about every 150 m, the window's end first
    assert 18 <= len(tg) <= rejoin.MAX_TARGETS
    assert abs(ds[0] - 4000.0) < 1 and abs(ds[-1] - 800.0) < 1
    assert ds == sorted(ds, reverse=True)
    assert aim == line.point_at(4000.0)
    # each target owes the route still to ride to the window's end
    for (s, extra), d in zip(tg, ds):
        assert s.dist_m < rejoin.SNAP_TOL_M and abs(extra - (4000.0 - d) * 10) <= 10
    # near the route's end the window stops there
    tg, aim, ds = rejoin.targets(r, line, line.total - 500.0)
    assert abs(ds[0] - line.total) < 1 and aim == line.point_at(line.total)
    assert 4 <= len(tg) <= 6
    r.close()


def test_rejoin_search_joins_ahead_within_the_window(tmp_path):
    """Off the route by a few hundred metres: the search comes back onto it
    ahead of where it was left, and never beyond 3 km ahead."""
    from c706.routing import rejoin
    pk = NetPack(H.OAKHAM)
    r = H.router(pk, epsilons=(1.5, 2.5))
    a = r.snap(*proj.world(52.6830, -0.7400))
    b = r.snap(*proj.world(52.6520, -0.6900))
    route = r.route(a, b)
    line = _line(route)
    along = 1500.0
    x, y = line.point_at(along)
    here = r.snap(x + 6000, y - 4000)            # some 300 m to the side
    assert here is not None and here.dist_m < 300
    tg, aim, ds = rejoin.targets(r, line, along)
    r.epsilons = rejoin.EPSILONS
    for _ in r.find(here, tg, aim):
        pass
    back = r.result
    joined = ds[back.join]
    assert along - rejoin.BACK_M - 1 <= joined <= along + rejoin.AHEAD_M + 1
    assert 0 < back.length_m() < 3000
    # unweighted, the join is the cheapest: the detour plus the route still
    # to ride to the window's end (the route's cost counts both) is no more
    # than by any other target
    total = back.cost
    assert total > (along + rejoin.AHEAD_M - joined) * 10
    for i in range(len(tg)):
        try:
            other = r.route(here, tg[i][0])
        except RouteError:
            continue
        assert total <= other.cost + tg[i][1] + 20, (i, ds[i])
    r.close()
