# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for routing: run by tests/test_build_mpunix.py under
the unix port (plain asserts, no pytest; 32-bit floats). The pack reader,
the cost table and the search driver (c706.routing.router) give the same
route, geometry and cues on the committed Oakham pack as the host C core
does on CPython: over the unix port's native `c7route` module (the device's
binding, mod_c7route.c) and over the Python reference
(tools/routepack/pyroute.py), which has the same API and the same integer
arithmetic. The binding's memory cap, its closed state and the staged
bytearray reads of the pack are checked too."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
for _p in (_root + "/src", _root + "/tools/routepack"):
    if _p not in sys.path:              # pytest on CPython also collects this file
        sys.path.append(_p)

import pyroute  # noqa: E402

try:
    import c7route                      # the unix port's native module
except ImportError:                     # CPython: the host twin
    sys.path.append(_root + "/sim/hostmods")
    import c7route
MODS = (c7route, pyroute)

from c706.maps import proj  # noqa: E402
from c706.routing import cues, fmt, pack, profile, summary  # noqa: E402
from c706.routing.router import Router, RouteError  # noqa: E402

PACK = _root + "/tests/data/routing/oakham.c7n"
# from the host C core on CPython (tests/test_routing_search.py checks the two agree)
COST = 42154
LENGTH_DM = 41545


def test_pack_reads():
    pk = pack.NetPack(PACK)
    assert pk.zoom == 16 and pk.count == 119 and pk.elevation
    assert pk.meta["id"] == "test-oakham" and pk.meta["licence"] == "ODbL-1.0"
    tiles = pk.tiles()
    assert len(tiles) == 119
    nodes = 0
    for tx, ty in tiles:
        g = pk.graph(tx, ty)
        assert pyroute.tile_check(g) == 0 and c7route.tile_check(g) == 0
        nodes += pack.head(g)[0]
    assert nodes == pk.meta["nodes"] == 1785
    blocks = pack.NetPack(PACK, dir_ram=0)
    assert blocks.find(tiles[50][0], tiles[50][1]) == pk.find(tiles[50][0], tiles[50][1])
    assert pk.find(1, 1) is None
    g, s = pk.tile(tiles[10][0], tiles[10][1])
    assert pack.names(s)[1] == "Hilltop Dr"
    assert c7route.name(s, 1) == "Hilltop Dr" and pyroute.name(s, 1) == "Hilltop Dr"
    assert c7route.name(s, 0) == ""
    # a tile is memoryviews of a buffer of its own: still whole after other reads
    keep = bytes(g)
    for tx, ty in tiles[:8]:
        pk.tile(tx, ty)
    assert bytes(g) == keep
    pk.close()
    blocks.close()


def test_cost_table():
    t = profile.table()
    assert len(t) == 4096 and sum(t) == 1965644      # steps and ferries: 0 by default
    assert t[fmt.CLS_STEPS] == 0 and t[fmt.CLS_FERRY] == 0
    assert profile.table({"steps": 1})[fmt.CLS_STEPS] == 20 * 64
    assert t[fmt.CLS_RESIDENTIAL] == 69 and t[fmt.CLS_PUSH] == 320
    p = profile.check({"big": 0, "gravel": 2, "junk": 7, "small": 9})
    assert p["big"] == 0 and p["gravel"] == 2 and p["small"] == profile.MORE
    assert profile.factor(fmt.CLS_PRIMARY | (3 << fmt.TRAFFIC_SHIFT), p) == profile.AVOID


CUES = [("Start", "", 0), ("Left", "Panniers Way", 5), ("Left", "Hackamore Way", 7),
        ("Left", "Lands End Way", 15), ("Right", "Burley Park Way", 18),
        ("Left", "Burley Park Way", 37), ("Slight left", "Burley Park Way", 52),
        ("Arrive", "", 95)]


def _route(mod):
    pk = pack.NetPack(PACK)
    r = Router(pk, mod, mem_bytes=1 << 20)
    r.epsilons = (1.0,)
    a = r.snap(*proj.world(526830000, -7400000))
    b = r.snap(*proj.world(526600000, -7200000))
    assert b.name == "Burley Park Way" and abs(a.dist_m - 4.9) < 0.2
    steps = 0
    for _ in r.find(a, [(b, 0)]):
        steps += 1
    route = r.result
    assert steps > 5
    assert abs(route.cost - COST) <= 4 and abs(route.length_dm - LENGTH_DM) <= 4
    assert 90 <= len(route.pts) // 2 <= 102 and 42 <= len(route.e_attr) <= 46   # ties differ
    s = summary.summarise(route, r.prefs)
    assert abs(s.length_m - 4154.5) < 1.0
    assert abs(s.kinds["cycle lanes"] - 3541.4) < 2.0
    assert s.notes() == []
    assert s.profile is not None and abs(s.ascent_m - 5.6) < 0.5
    assert 700 < s.seconds < 1000
    r.close()
    assert r.r is None
    pk.close()
    return route


def test_route_matches_the_host():
    for mod in MODS:
        _route(mod)


def test_geometry_and_cues_match_the_host():
    """c7route.trace on MicroPython: the same points and junction records
    from the native module and the reference, and the cues the host gives."""
    a = _route(c7route)
    b = _route(pyroute)
    assert len(a.pts) == len(b.pts) and len(a.recs) == len(b.recs)
    for i in range(len(a.pts)):
        assert a.pts[i] == b.pts[i]
    for i in range(len(a.recs)):
        assert a.recs[i] == b.recs[i]
    assert a.e_name == b.e_name and a.nodes == b.nodes
    got = [(cues.text(c.kind, c.exit), c.name, c.pt) for c in cues.make(a)]
    # the last piece is cut with floats: a point more or less with 32-bit ones
    assert got[:-1] == CUES[:-1] and got[-1][:2] == CUES[-1][:2], got
    assert abs(got[-1][2] - CUES[-1][2]) <= 1


def test_slices_go_through_the_map_worker():
    """mod_c7route.c hands every Router.run() to mod_c7map.c's worker entry
    (c7map_aux_run; inline in the unix port), which counts them."""
    if not hasattr(c7route, "MEM_MAX"):
        return                          # CPython: the host twin calls the core itself
    import c7map
    before = c7map.aux_info()
    route = _route(c7route)
    after = c7map.aux_info()
    assert after[0] - before[0] >= route.stats["tiles_put"] > 5
    assert after[1] == before[1] and after[2] == 0      # no map job waited; no hold left


def test_native_router_caps_and_closes():
    if not hasattr(c7route, "MEM_MAX"):
        return                          # the host twin has no cap (the bench)
    assert c7route.MEM_MAX == 3 * 512 * 1024
    try:
        c7route.Router(c7route.MEM_MAX + 4, 600000, 1000, 15, 16)
        assert False
    except ValueError:
        pass
    r = c7route.Router(c7route.MEM_MAX, 983040, 1920, 15, 16)
    assert not r.closed() and r.stats()["label_cap"] > 30000
    try:
        r.run(100)                      # no cost table yet
        assert False
    except ValueError:
        pass
    r.close()
    r.close()
    assert r.closed()
    try:
        r.stats()
        assert False
    except ValueError:
        pass


def test_nothing_reachable_is_an_error():
    for mod in MODS:
        pk = pack.NetPack(PACK)
        r = Router(pk, mod, mem_bytes=1 << 20)
        assert r.snap(*proj.world(510000000, 10000000)) is None
        a = r.snap(*proj.world(526830000, -7400000))
        try:
            for _ in r.find(a, []):
                pass
            assert False
        except RouteError as e:
            assert e.reason == "no_road"
        r.close()
        pk.close()
