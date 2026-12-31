# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-country routing defaults (docs/design/routing.md, "Per-country
defaults"; decisions 261230-230000-187 to -190): speed words and the speed
lines of the big-road rule by country (the United Kingdom's unchanged), the
surface guess and its cost, destinations reached on foot from the nearest
road or only over gravel, the margin of neighbours' ways, and the routing
pack that cannot hold both ends."""

import json
import math
import os

import pytest

import routing_helpers as H
from routing_helpers import B, F, Net

import countries as C  # noqa: E402  (tools/routepack, on the path through routing_helpers)
import margin as MG  # noqa: E402
import tags as T  # noqa: E402
from c706.maps import proj  # noqa: E402
from c706.routing import profile, summary  # noqa: E402
from c706.routing.router import RouteError  # noqa: E402


# --- speed words and lines ------------------------------------------------------

def test_speed_lines_by_country():
    gb = C.rules("gb")
    # the constants the builder had before the table: the United Kingdom's packs do not change
    assert (gb.big, gb.slow, gb.tertiary_main, gb.residential) == (60, 33, 80, 60)
    za = C.rules("za")
    assert (za.big, za.slow, za.tertiary_main) == (75, 41, 82)
    de = C.rules("de")
    assert (de.big, de.slow, de.tertiary_main) == (62, 34, 82)
    fr = C.rules("fr")
    assert fr.tertiary_main == 66
    assert C.country_of("es-canarias") == "es"
    with pytest.raises(ValueError):
        C.rules("xx")
    # every EU-27 country, the United Kingdom and South Africa have a row
    eu = "at be bg hr cy cz dk ee fi fr de gr hu ie it lv lt lu mt nl pl pt ro sk si es se"
    for cc in eu.split() + ["gb", "za", "ls", "sz"]:
        r = C.rules(cc)
        assert 30 <= r.urban <= 60 and 70 <= r.rural <= 100


def test_speed_words():
    w = C.word_kmh
    assert w("DE:urban") == 50 and w("DE:rural") == 100 and w("FR:rural") == 80
    assert w("ZA:urban") == 60 and w("ZA:rural") == 100 and w("SE:rural") == 70
    assert w("BE-VLG:rural") == 70 and w("BE-WAL:rural") == 90 and w("BE-BRU:urban") == 30
    assert w("DE:30") == 30 and w("FR:zone30") == 30 and w("NL:living_street") == 15
    assert w("DE:living_street") == 7
    # the United Kingdom's words are the ones the builder always knew, no more
    assert w("GB:nsl_single") == 97 and w("GB:zone20") == 32 and w("GB:urban") is None
    assert w("GB:30") is None and w("XX:urban") is None and w("DE:999") is None
    assert w("ES:trunk") == 100 and w("national") == 97 and w("walk") == 8
    assert T.speed_kmh({"maxspeed": "DE:urban"}) == 50
    assert T.speed_kmh({"zone:traffic": "DE:rural"}) == 100
    assert T.speed_kmh({"zone:maxspeed": "DE:30"}) == 30
    assert T.speed_kmh({"source:maxspeed": "ZA:urban"}) == 60
    assert T.speed_kmh({"maxspeed": "60", "source:maxspeed": "ZA:rural"}) == 60


def level(tags, cc):
    return (T.classify(tags, rules=C.rules(cc)).attr >> F.TRAFFIC_SHIFT) & 3


def test_the_big_road_rule_is_relative_to_the_town_limit():
    # South Africa: 60 km/h is the limit in towns, so a primary road at 60 is "main"
    p60 = {"highway": "primary", "maxspeed": "60"}
    assert level(p60, "za") == 2 and level(p60, "gb") == 3
    assert level({"highway": "trunk", "maxspeed": "60"}, "za") == 2
    assert level({"highway": "primary", "maxspeed": "80"}, "za") == 3
    assert level({"highway": "primary", "maxspeed": "70"}, "za") == 2
    assert level({"highway": "primary", "source:maxspeed": "ZA:rural"}, "za") == 3
    assert level({"highway": "primary", "source:maxspeed": "ZA:urban"}, "za") == 2
    assert level({"highway": "primary", "maxspeed": "40"}, "za") == 1      # slow
    # lanes still make a road big wherever it is
    assert level({"highway": "primary", "maxspeed": "60", "lanes": "4"}, "za") == 3
    # an untagged road: its class, in every country
    for cc in ("gb", "za", "de", "fr"):
        assert level({"highway": "trunk"}, cc) == 3
        assert level({"highway": "primary"}, cc) == 2
        assert level({"highway": "tertiary"}, cc) == 1
    # Germany and France: a rural primary road is big, an urban one main
    assert level({"highway": "primary", "maxspeed:type": "DE:rural"}, "de") == 3
    assert level({"highway": "primary", "maxspeed": "DE:urban"}, "de") == 2
    assert level({"highway": "primary", "maxspeed": "70"}, "de") == 3
    assert level({"highway": "primary", "maxspeed": "60"}, "de") == 2
    assert level({"highway": "primary", "zone:maxspeed": "DE:30"}, "de") == 1
    assert level({"highway": "tertiary", "maxspeed:type": "FR:rural"}, "fr") == 2   # 80 >= 66
    assert level({"highway": "tertiary", "maxspeed": "80"}, "de") == 1             # < 82
    assert level({"highway": "tertiary", "maxspeed:type": "DE:rural"}, "de") == 2


def _old_speed_kmh(tags):
    """The builder's speed reading before the country table (2026-12-30)."""
    old = {"GB:nsl_single": 97, "GB:nsl_dual": 113, "GB:nsl_restricted": 48,
           "GB:motorway": 113, "GB:zone20": 32, "GB:zone30": 48, "GB:20 mph": 32,
           "GB:30 mph": 48, "ES:urban": 50, "ES:rural": 90, "ES:trunk": 100,
           "ES:motorway": 120, "ES:zone30": 30, "ES:zone20": 20, "ES:living_street": 20,
           "national": 97, "walk": 8}
    v = tags.get("maxspeed")
    if v:
        v = v.strip()
        if v in old:
            return old[v]
        mph = v.endswith("mph")
        num = v[:-3].strip() if mph else v
        try:
            n = float(num)
        except ValueError:
            n = None
        if n is not None and n > 0:
            return n * 1.609344 if mph else n
    for k in ("maxspeed:type", "source:maxspeed", "zone:maxspeed"):
        if tags.get(k) in old:
            return old[tags.get(k)]
    return None


def _old_level(cls, tags, oneway):
    sp = _old_speed_kmh(tags)
    ln = T.lanes_per_direction(tags, oneway)
    if cls in (F.CLS_TRUNK, F.CLS_PRIMARY, F.CLS_SECONDARY):
        fast = sp is not None and sp >= 60
        slow = sp is not None and sp <= 33
        wide = ln is not None and ln >= 2
        if (wide and not slow) or (ln is not None and ln >= 3):
            return 3, True
        if fast and cls != F.CLS_SECONDARY:
            return 3, True
        if slow:
            return (2 if wide else 1), True
        if cls == F.CLS_TRUNK and sp is None:
            return 3, False
        return 2, sp is not None
    if cls == F.CLS_TERTIARY:
        if sp is not None and sp >= 80:
            return 2, True
        return 1, sp is not None
    if cls == F.CLS_UNCLASSIFIED:
        return 1, False
    if cls == F.CLS_RESIDENTIAL and sp is not None and sp >= 60:
        return 1, True
    return 0, False


def test_the_united_kingdom_rules_are_unchanged():
    """Every speed value and word the UK data uses, every road class, lane
    count and direction: the same level and the same 'tagged' answer as the
    builder had before the country table."""
    values = [None, "signals", "none", "variable", "national", "walk", "50 km/h"]
    values += [str(v) for v in range(5, 131, 1)]
    values += ["%d mph" % v for v in range(5, 75, 5)] + ["%dmph" % v for v in (20, 30, 40)]
    values += list(C.LEGACY)
    hints = [None, "GB:nsl_single", "GB:nsl_dual", "GB:nsl_restricted", "GB:zone20",
             "GB:urban", "GB:rural", "DE:urban", "regulatory", "sign"]
    n = 0
    for cls in range(F.CLS_SERVICE + 1):
        for v in values:
            for h in hints:
                for hk in ("maxspeed:type", "source:maxspeed", "zone:maxspeed"):
                    for lanes in (None, "1", "2", "4", "6"):
                        for ow in (False, True):
                            t = {}
                            if v is not None:
                                t["maxspeed"] = v
                            if h is not None:
                                t[hk] = h
                            if lanes is not None:
                                t["lanes"] = lanes
                            new = T.traffic_level(cls, t, ow, C.rules("gb"))
                            old = _old_level(cls, t, ow)
                            if h == "DE:urban" and _old_speed_kmh(t) is None:
                                # a German word on a British road: now read as 50 km/h
                                continue
                            assert new == old, (cls, t, ow, new, old)
                            n += 1
    assert n > 100000


def test_towpath_tag_only_on_paths():
    road = T.classify({"highway": "service", "towpath": "yes"})
    path = T.classify({"highway": "path", "bicycle": "yes", "towpath": "yes"})
    assert not road.attr & F.A_TOWPATH and path.attr & F.A_TOWPATH


# --- the surface guess ------------------------------------------------------------

def _km_way(net, ids, x0, y0, km, a):
    net.node(ids[0], x0, y0)
    net.node(ids[1], x0 + km * 1000.0, y0)
    return net.way(ids, a)


def test_surface_guess_where_most_tagged_roads_are_unpaved(tmp_path):
    res = F.CLS_RESIDENTIAL | H.BOTH
    gravel = res | (F.SURF_GRAVEL << F.SURF_SHIFT)
    assumed = res | T.ASSUMED
    net = Net()
    # around x = 0: 25 km of tagged gravel streets and 10 km tagged paved
    _km_way(net, (1, 2), 0, 0, 25, gravel)
    _km_way(net, (3, 4), 0, 100, 10, res)
    w_dirt = _km_way(net, (5, 6), 0, 200, 1, assumed)
    # 300 km east: the tagged ones are paved
    _km_way(net, (7, 8), 300000, 0, 30, res)
    _km_way(net, (9, 10), 300000, 100, 5, gravel)
    w_town = _km_way(net, (11, 12), 300000, 200, 1, assumed)
    st = net.raw.mark_surface_guess()
    assert net.raw.attr[w_dirt] & F.A_SURF_GUESS
    assert not net.raw.attr[w_town] & F.A_SURF_GUESS
    assert abs(st["guessed_km"]["residential"] - 1.0) < 0.05
    assert abs(st["candidates_km"]["residential"] - 2.0) < 0.05
    # the bit stays on the road, the pack says what it means
    pk = net.build(tmp_path / "guess.c7n")
    assert pk.surf_guess
    got = set()
    for tx, ty in pk.tiles():
        g, _s = pk.tile(tx, ty)
        from c706.routing import pack as P
        for e in range(P.head(g)[1]):
            got.add(P.edge(g, e)[2] & F.A_SURF_GUESS)
    assert got == {0, F.A_SURF_GUESS}


def test_probably_unpaved_is_a_soft_cost_under_the_gravel_setting():
    a = F.CLS_RESIDENTIAL | H.BOTH | F.A_SURF_GUESS
    d = dict(profile.DEFAULT)
    plain = profile.factor(a & ~F.A_SURF_GUESS, d, True)
    assert profile.factor(a, d) == plain                    # a pack without the flag
    assert profile.factor(a, d, True) == profile.F_GUESS[0] < profile.AVOID
    assert profile.factor(a, dict(d, gravel=profile.LESS), True) == profile.F_GUESS[1]
    assert profile.factor(a, dict(d, gravel=profile.MORE), True) == plain
    # tagged gravel keeps None's strong avoid
    g = F.CLS_RESIDENTIAL | H.BOTH | (F.SURF_GRAVEL << F.SURF_SHIFT)
    assert profile.factor(g, d, True) == profile.AVOID
    # the bit on a path is the tow path, never a guess
    tp = F.CLS_PATH | H.BOTH | F.A_TOWPATH
    assert not profile.guessed(tp)
    assert profile.avoided(a, d, True) == (profile.GUESS,)
    assert profile.avoided(a, d) == ()
    assert profile.avoided(a, dict(d, gravel=profile.LESS), True) == ()
    t1 = profile.table(d, True)
    t0 = profile.table(d)
    assert t1[a & F.COST_MASK] == int(profile.F_GUESS[0] * profile.ONE + 0.5)
    assert t0[a & F.COST_MASK] == t0[(a & ~F.A_SURF_GUESS) & F.COST_MASK]


def test_the_preview_says_what_may_be_unpaved(tmp_path):
    a = F.CLS_RESIDENTIAL | H.BOTH | F.A_SURF_GUESS
    net = Net()
    net.node(1, 0, 0)
    net.node(2, 500, 0)
    net.way([1, 2], a)
    pk = net.build(tmp_path / "u.c7n")
    r = H.router(pk)
    rt = H.go(r, (0, 0), (500, 0))
    s = summary.summarise(rt, profile.DEFAULT)
    assert "500 m may be unpaved" in s.notes()
    s = summary.summarise(rt, dict(profile.DEFAULT, gravel=profile.LESS))
    assert not any("unpaved" in n for n in s.notes())


# --- destinations -------------------------------------------------------------

def test_a_place_reached_on_foot_from_the_nearest_road(tmp_path):
    """A memorial terrace: the nearest way is a walked one, joined to the
    road only by steps; the route ends on the road 60 m away and says so."""
    net = Net()
    for i in range(5):
        net.node(1 + i, i * 400.0, 0)
    net.way([1, 2, 3, 4, 5], H.ROAD, "Memorial Rd")
    net.node(10, 1600, 0)
    net.node(11, 1600, 50)
    net.node(12, 1600, 60)
    net.node(13, 1700, 60)
    net.way([5, 10], H.ROAD)
    net.way([10, 11], H.STEPS)
    net.way([11, 12, 13], H.PUSH, "Terrace")
    pk = net.build(tmp_path / "m.c7n")
    r = H.router(pk)
    src = r.snap(*H.world(0, 0))
    t = r.dest_targets(*H.world(1650, 62))
    assert len(t) == 1 and (t[0][0].attr & F.CLS_MASK) == F.CLS_PUSH
    assert (r.alt[0].attr & F.CLS_MASK) == F.CLS_RESIDENTIAL and r.alt[1] > 0
    for _ in r.find(src, t):
        pass
    rt = r.result
    # the terrace itself is not reached (steps): the second search ends on the road
    assert rt.join == 1 and 50 < rt.end_gap_m < 90 and not rt.relaxed and rt.tries == 2
    notes = summary.summarise(rt, r.prefs).notes()
    assert any(n.startswith("Ends ") and n.endswith(" from the destination") for n in notes)
    # on the road itself: one target, nothing to fall back on
    assert len(r.dest_targets(*H.world(800, 5))) == 1 and r.alt is None
    # a walked way that can be reached is ridden to as before, to its end
    net2 = Net()
    for i in range(3):
        net2.node(1 + i, i * 400.0, 0)
    net2.way([1, 2, 3], H.ROAD)
    net2.node(10, 800, 120)
    net2.way([3, 10], H.PUSH, "Square")
    pk2 = net2.build(tmp_path / "w.c7n")
    r2 = H.router(pk2)
    t2 = r2.dest_targets(*H.world(800, 110))
    assert r2.alt is not None
    for _ in r2.find(r2.snap(*H.world(0, 0)), t2):
        pass
    assert r2.result.join == 0 and r2.result.tries == 1 and r2.result.end_gap_m == 0.0


def test_a_start_on_a_square_not_joined_to_the_streets(tmp_path):
    """A pedestrian square whose outline touches the streets only by steps
    (Lisbon's Praça do Comércio in the Portugal pack): the search from it
    fails, and goes again from the nearest street ("Starts 70 m away")."""
    net = Net()
    for i in range(5):
        net.node(1 + i, i * 400.0, 0)
    net.way([1, 2, 3, 4, 5], H.ROAD, "Rua")
    net.node(10, 0, 60)
    net.node(11, 300, 60)
    net.node(12, 300, 260)
    net.node(13, 0, 260)
    net.way([10, 11, 12, 13, 10], H.PUSH, "Praca")
    net.way([1, 10], H.STEPS)
    pk = net.build(tmp_path / "sq.c7n")
    r = H.router(pk)
    src = r.start(*H.world(150, 62))
    assert (src.attr & F.CLS_MASK) == F.CLS_PUSH and r.src_alt is not None
    t = r.dest_targets(*H.world(1600, 0))
    for _ in r.find(src, t):
        pass
    rt = r.result
    assert rt.tries == 2 and 40 < rt.start_gap_m < 90
    notes = summary.summarise(rt, r.prefs).notes()
    assert any(n.startswith("Starts ") and n.endswith(" away") for n in notes), notes
    # a start on a street: no second start
    assert r.start(*H.world(800, 5)) is not None and r.src_alt is None


def test_a_place_only_gravel_reaches_is_found_with_gravel_eased(tmp_path):
    """A long gravel track is the only way there and no road is near: a
    search that runs out of memory tries once more with gravel on Less."""
    gravel = F.CLS_TRACK | H.BOTH | (F.SURF_GRAVEL << F.SURF_SHIFT)
    net = H.grid(40, 100.0)                  # nodes 1 .. 1600, the far corner at (3900, 3900)
    ids = [1600]
    for k in range(10):
        ids.append(net.node(5000 + k, 3900, 4200 + 300 * k))
    net.way(ids, gravel, "Track")
    pk = net.build(tmp_path / "g.c7n")
    r = H.router(pk, mem=96 * 1024, epsilons=(1.5,))
    src = r.snap(*H.world(0, 0))
    t = r.dest_targets(*H.world(3900, 6890))
    assert len(t) == 1 and r.relax
    for _ in r.find(src, t):
        pass
    rt = r.result
    assert rt.relaxed and rt.tries == 2
    notes = summary.summarise(rt, r.prefs).notes()
    assert any(n.startswith("Uses ") and n.endswith(" of gravel") for n in notes), notes
    # the rider's table is back for the next search
    assert r.table is profile.table(r.prefs, r.guess)
    # a destination on a road: no second try
    r3 = H.router(pk, mem=16 * 1024, epsilons=(1.5,))
    t3 = r3.dest_targets(*H.world(3900, 3900))
    assert not r3.relax
    with pytest.raises(RouteError) as e:
        for _ in r3.find(r3.snap(*H.world(0, 0)), t3):
            pass
    assert e.value.reason == "too_long" and r3.tries == 1


# --- margins ------------------------------------------------------------------

OSM = """<?xml version="1.0" encoding="UTF-8"?>
<osm version="0.6" generator="c706 test">
%s
</osm>
"""


def _osm(path, nodes, ways):
    body = []
    for nid, lat, lon in nodes:
        body.append('  <node id="%d" lat="%.6f" lon="%.6f"/>' % (nid, lat, lon))
    for wid, refs, hw in ways:
        nd = "".join('<nd ref="%d"/>' % r for r in refs)
        body.append('  <way id="%d">%s<tag k="highway" v="%s"/></way>' % (wid, nd, hw))
    open(path, "w").write(OSM % "\n".join(body))


def test_a_margin_of_the_neighbours_ways(tmp_path):
    pytest.importorskip("osmium")
    main = str(tmp_path / "main.osm")
    nb = str(tmp_path / "nb.osm")
    # the country: a road ending at the border (lon 0.0); the neighbour's
    # extract holds the same border road (way 1), a road on from it (2 km)
    # and a road 30 km away
    _osm(main, [(1, 52.0, -0.05), (2, 52.0, 0.0)], [(1, (1, 2), "residential")])
    _osm(nb, [(1, 52.0, -0.05), (2, 52.0, 0.0), (3, 52.0, 0.03), (4, 52.0, 0.45),
              (5, 52.0, 0.5)],
         [(1, (1, 2), "residential"), (2, (2, 3), "residential"), (3, (4, 5), "residential")])
    out = str(tmp_path / "m.c7n")
    st = B.build(main, out, "t", "T", built=1798588800, version="2026-12-30", min_nodes=0,
                 margins=[nb])
    assert st["margin_ways"] == 1 and st["margins"][0]["ways"] == 1
    assert st["nodes"] == 3 and st["edges"] == 2
    pk = H.NetPack(out)
    assert pk.meta["margin"] == ["nb.osm"] and pk.meta["country"] == "gb"


def test_margin_plan_boxes_follow_the_shared_border(tmp_path):
    a = tmp_path / "a.poly"
    b = tmp_path / "b.poly"
    a.write_text("a\n1\n 0.0 50.0\n 1.0 50.0\n 1.0 51.0\n 0.0 51.0\nEND\nEND\n")
    b.write_text("b\n1\n 1.0 50.0\n 2.0 50.0\n 2.0 51.0\n 1.0 51.0\nEND\nEND\n")
    cs = {"a": {"poly": str(a), "box": [-0.1, 49.9, 1.1, 51.1]},
          "b": {"poly": str(b), "box": [0.9, 49.9, 2.1, 51.1]}}
    out = MG.plan(cs, str(tmp_path / "m"), km=10.0, log=None)
    (ca, box_a), = out["b"]               # b's ways near a: a strip east of lon 1
    assert ca == "a" and 1.0 < box_a[2] <= 1.1 and box_a[0] >= 0.9
    (cb, box_b), = out["a"]
    assert cb == "b" and 0.9 <= box_b[0] < 1.0
    cfg = json.load(open(str(tmp_path / "m" / "margin-b.json")))
    assert cfg["extracts"][0]["output"] == "a-from-b.osm.pbf"
