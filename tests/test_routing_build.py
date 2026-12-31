# SPDX-License-Identifier: GPL-3.0-or-later
"""Routing pack builder and format (docs/design/routing.md): edges cut at
junctions, long runs, loops, barriers, pieces a rider cannot reach and
leave, tiles and cross-tile edges, shapes, names, elevation, tow paths
beside canals, the header, determinism, and a build from an .osm file."""

import os
import struct
from array import array

import pytest

import routing_helpers as H
from routing_helpers import B, F, Net, c7route, pyroute

import tags as T  # noqa: E402  (tools/routepack, on the path through routing_helpers)
from c706.routing import pack as P  # noqa: E402
from c706.routing.pack import NetPack, read_meta  # noqa: E402


def all_tiles(pk):
    return [(tx, ty) + pk.tile(tx, ty) for tx, ty in pk.tiles()]


def count(pk):
    nodes = edges = ext = 0
    for _tx, _ty, g, _s in all_tiles(pk):
        nn, ne, nx = P.head(g)
        nodes += nn
        edges += ne
        ext += nx
    return nodes, edges, ext


def cross(tmp_path):
    """Two streets crossing at node 3, each 400 m long."""
    net = Net()
    net.node(1, 0, 0)
    net.node(2, 100, 0)
    net.node(3, 200, 0)
    net.node(4, 300, 0)
    net.node(5, 400, 0)
    net.node(6, 200, -200)
    net.node(7, 200, 200)
    net.way([1, 2, 3, 4, 5], H.ROAD, "East St")
    net.way([6, 3, 7], H.MAIN, "North Rd")
    return net, net.build(tmp_path / "cross.c7n")


def test_edges_are_cut_at_junctions_only(tmp_path):
    net, pk = cross(tmp_path)
    nodes, records, _ext = count(pk)
    # 4 way ends and the junction; nodes 2 and 4 are shape points
    assert nodes == 5
    assert records == 8                       # 4 edges, a record at each end
    assert net.stats["nodes"] == 5 and net.stats["edges"] == 4
    assert pk.meta["nodes"] == 5 and pk.meta["zoom"] == 16
    lens = sorted(P.edge(g, e)[1] for _x, _y, g, _s in all_tiles(pk)
                  for e in range(P.head(g)[1]))
    assert lens == [2000] * 8                 # dm
    for _tx, _ty, g, _s in all_tiles(pk):
        assert c7route.tile_check(g) == 0 and pyroute.tile_check(g) == 0


def test_shapes_and_names_round_trip(tmp_path):
    net = Net()
    pts = [(0, 0), (40, 30), (90, 35), (150, -20), (220, 0)]
    for i, (x, y) in enumerate(pts):
        net.node(i + 1, x, y)
    net.way([1, 2, 3, 4, 5], H.ROAD, "Bendy Ln")
    pk = net.build(tmp_path / "bend.c7n")
    buf = array("i", [0] * 64)
    seen = 0
    for tx, ty, g, s in all_tiles(pk):
        names = P.names(s)
        for e in range(P.head(g)[1]):
            for mod in (c7route, pyroute):
                n, ni = mod.shape(g, s, e, pk.tile_units, buf)
                assert n == 5 and names[ni] == "Bendy Ln"
                got = [((tx << pk.tile_shift) + buf[2 * i], (ty << pk.tile_shift) + buf[2 * i + 1])
                       for i in range(n)]
                want = [net.pos[i + 1] for i in range(5)]
                if got[0] != want[0]:
                    want.reverse()            # the record at the other end
                assert got == want
            seen += 1
    assert seen == 2
    # a too small buffer says how many points it needs
    tx, ty, g, s = all_tiles(pk)[0]
    assert c7route.shape(g, s, 0, pk.tile_units, array("i", [0] * 4))[0] == -105
    assert pyroute.shape(g, s, 0, pk.tile_units, array("i", [0] * 4))[0] == -105


def test_shape_simplification_keeps_within_tolerance(tmp_path):
    net = Net()
    n = 60
    for i in range(n):
        net.node(i + 1, i * 10.0, 0.4 * ((i % 3) - 1))      # 0.4 m wiggle
    net.way(list(range(1, n + 1)), H.ROAD)
    net.build(tmp_path / "wiggle.c7n")
    assert net.stats["points"] == 0           # all within 1.5 m of the chord


def test_long_runs_and_loops_get_nodes(tmp_path):
    net = Net()
    for i in range(13):
        net.node(i + 1, i * 1000.0, 0)        # 12 km without a junction
    net.way(list(range(1, 14)), H.ROAD)
    # a closed loop hanging off node 1
    net.node(20, 0, 100)
    net.node(21, 100, 100)
    net.node(22, 100, 200)
    net.node(23, 0, 200)
    net.way([20, 21, 22, 23, 20], H.ROAD)
    net.way([1, 20], H.ROAD)
    pk = net.build(tmp_path / "long.c7n")
    for _tx, _ty, g, _s in all_tiles(pk):
        for e in range(P.head(g)[1]):
            tgt, ln, _a, _s2 = P.edge(g, e)
            assert ln <= 60000                # dm: no edge over 6 km
            if not tgt & F.TARGET_EXT:
                assert tgt != P.edge_node(g, e)   # no edge from a node to itself
    assert net.stats["edges"] >= 3 + 2 + 1


def test_tiles_and_cross_tile_edges(tmp_path):
    net = Net()
    net.node(1, 0, 0)
    net.node(2, 700, 0)                        # a zoom-16 tile is about 376 m wide here
    net.node(3, 1400, 30)
    net.way([1, 2, 3], H.ROAD, "Long Rd")
    pk = net.build(tmp_path / "far.c7n")
    tiles = all_tiles(pk)
    assert len(tiles) == 2
    assert count(pk) == (2, 2, 2)
    buf = array("i", [0] * 16)
    ends = []
    for tx, ty, g, s in tiles:
        tgt, ln, a, sref = P.edge(g, 0)
        assert tgt & F.TARGET_EXT and not sref & F.SHAPE_REV   # each tile has its own copy
        assert abs(ln - 14006) <= 3
        t = P.target(g, tx, ty, tgt)
        assert (t[0], t[1]) != (tx, ty) and t[2] == 0
        n, _ni = c7route.shape(g, s, 0, pk.tile_units, buf)
        assert n == 3
        ends.append([((tx << pk.tile_shift) + buf[2 * i], (ty << pk.tile_shift) + buf[2 * i + 1])
                     for i in range(n)])
    assert ends[0] == list(reversed(ends[1]))
    assert sorted([ends[0][0], ends[0][2]]) == sorted([net.pos[1], net.pos[3]])
    # zoom 15 and 14 packs hold the same network in fewer tiles
    for z in (15, 14, 13):
        p2 = net.build(tmp_path / ("far%d.c7n" % z), zoom=z)
        assert p2.zoom == z and count(p2)[0] == 2
        r = H.router(p2)
        assert abs(H.go(r, (0, 0), (1400, 30)).length_dm - 14006) <= 30
        r.close()


def test_node_flags_and_blocking_barriers(tmp_path):
    net = Net()
    net.node(1, 0, 0)
    net.node(2, 100, 0, T.NODE_SIGNAL)
    net.node(3, 200, 0, T.NODE_SLOW)
    net.node(4, 300, 0, T.NODE_BLOCK)
    net.node(5, 400, 0)
    net.way([1, 2, 3, 4, 5], H.ROAD)
    pk = net.build(tmp_path / "flags.c7n")
    sig = bar = 0
    for _tx, _ty, g, _s in all_tiles(pk):
        for i in range(P.head(g)[0]):
            x, y, _fe, _el = P.node(g, i)
            sig += bool(x & F.NODE_SIGNAL)
            bar += bool(y & F.NODE_BARRIER)
    assert (sig, bar) == (1, 1)
    # the blocking barrier ends the way on both sides: 6 nodes, nothing through
    assert count(pk)[0] == 6
    r = H.router(pk)
    assert abs(H.go(r, (0, 0), (290, 0)).length_dm - 2900) < 30
    with pytest.raises(H.Router.__init__.__globals__["RouteError"]) as e:
        H.go(r, (0, 0), (400, 0))
    assert e.value.reason == "no_route"
    r.close()


def test_pieces_that_cannot_be_reached_and_left_are_dropped(tmp_path):
    def net():
        n = H.grid(5)
        n.node(100, -100, 0)
        n.way([1, 100], H.ONEWAY)              # in only: nothing comes back
        n.node(200, 5000, 5000)
        n.node(201, 5100, 5000)
        n.way([200, 201], H.ROAD)              # not connected at all
        return n

    a = net()
    a.build(tmp_path / "all.c7n")
    assert a.stats["nodes"] == 28
    b = net()
    b.build(tmp_path / "pruned.c7n", min_nodes=5)
    assert b.stats["nodes"] == 25 and b.stats["dropped_nodes"] == 3
    # a destination on the dropped stub snaps to the grid
    pk = NetPack(str(tmp_path / "pruned.c7n"))
    r = H.router(pk)
    s = r.snap(*H.world(-80, 0))
    assert abs(s.dist_m - 80) < 2
    r.close()


def test_tow_paths_beside_a_canal(tmp_path):
    net = Net()
    net.canal([(0, 0), (1000, 0)])
    for i, (x, y) in enumerate([(0, 10), (500, 12), (1000, 10)]):
        net.node(i + 1, x, y)
    for i, (x, y) in enumerate([(0, 200), (500, 200), (1000, 200)]):
        net.node(i + 11, x, y)
    for i, (x, y) in enumerate([(0, -12), (1000, -12)]):
        net.node(i + 21, x, y)
    beside = net.way([1, 2, 3], H.CYCLEWAY)
    away = net.way([11, 12, 13], H.CYCLEWAY)
    road = net.way([21, 22], H.ROAD)           # a road beside a canal is a road
    net.raw.towpath_cand += [beside, away]
    assert net.raw.mark_towpaths() == 1
    assert net.raw.attr[beside] & F.A_TOWPATH
    assert not net.raw.attr[away] & F.A_TOWPATH
    assert not net.raw.attr[road] & F.A_TOWPATH


def test_elevation_from_a_dem(tmp_path):
    class Dem:
        def elevation(self, lat, lon):
            return 100.0 + (lon - H.LON0) * 20000.0    # rises to the east

    net = H.grid(4)
    pk = net.build(tmp_path / "elev.c7n", dem=Dem())
    assert pk.elevation and pk.meta["elevation"] == 1
    el = sorted(set(P.node(g, i)[3] for _x, _y, g, _s in all_tiles(pk)
                    for i in range(P.head(g)[0])))
    assert el[0] == 100 and el[-1] > 100 and F.NO_ELEV not in el
    flat = H.grid(4).build(tmp_path / "flat.c7n")
    assert not flat.elevation
    g = all_tiles(flat)[0][2]
    assert P.node(g, 0)[3] == F.NO_ELEV


def test_elevations_are_looked_up_cell_by_cell_and_stored_per_node():
    """add_elevation walks the nodes in rows of DEM-tile-sized cells (the
    reader's cache then serves a country's nodes), and each node still gets
    the height of its own position, also where the DEM has none."""
    class G:
        pass

    class Dem:
        def __init__(self):
            self.calls = []

        def elevation(self, lat, lon):
            self.calls.append((lat, lon))
            if lon > 0.30:
                return None                         # open sea: no data
            return 100.0 * lat + 10.0 * lon

    import random
    rnd = random.Random(7)
    pts = [(51.0 + rnd.random() * 0.5, -0.4 + rnd.random() * 0.8) for _ in range(400)]
    g = G()
    xy = [B.world_xy(lon, lat) for lat, lon in pts]
    g.nx = array("i", [p[0] for p in xy])
    g.ny = array("i", [p[1] for p in xy])
    dem = Dem()
    miss = B.add_elevation(g, dem)
    assert len(g.nelev) == 400 and len(dem.calls) == 400
    for i in range(400):
        lon, lat = B.lonlat(g.nx[i], g.ny[i])
        want = F.NO_ELEV if lon > 0.30 else int(100.0 * lat + 10.0 * lon + 0.5)
        assert g.nelev[i] == want, i
    assert miss == sum(1 for i in range(400) if B.lonlat(g.nx[i], g.ny[i])[0] > 0.30) > 0
    # the order of the lookups: by cell row (north to south), then west to east
    at = {}
    for i in range(400):
        lon, lat = B.lonlat(g.nx[i], g.ny[i])
        at[(lat, lon)] = i
    cells = [(g.ny[at[c]] >> B.ELEV_CELL_SHIFT, g.nx[at[c]] >> B.ELEV_CELL_SHIFT)
             for c in dem.calls]
    assert cells == sorted(cells) and len(set(cells)) > 20


def test_header_metadata_and_directory(tmp_path):
    net, pk = cross(tmp_path)
    path = str(tmp_path / "cross.c7n")
    raw = open(path, "rb").read()
    assert raw[:4] == b"C7NP" and struct.unpack_from("<HH", raw, 4) == (2, 64)
    h, meta = read_meta(path)
    assert h.file_size == len(raw) and h.count == pk.count and h.data_off % 512 == 0
    assert meta["licence"] == "ODbL-1.0" and "OpenStreetMap" in meta["attribution"]
    assert meta["tool"] == B.TOOL and meta["version"] == "2026-12-30"
    # every tile is found, others are not
    for tx, ty in pk.tiles():
        assert pk.find(tx, ty) is not None
    assert pk.find(0, 0) is None and pk.graph(1, 1) is None and pk.tile(-1, 5) is None
    # a damaged header is refused
    bad = bytearray(raw)
    bad[20] ^= 1
    open(str(tmp_path / "bad.c7n"), "wb").write(bad)
    with pytest.raises(ValueError):
        NetPack(str(tmp_path / "bad.c7n"))
    bad = bytearray(raw)
    bad[0:4] = b"C7MP"
    open(str(tmp_path / "bad.c7n"), "wb").write(bad)
    with pytest.raises(ValueError):
        NetPack(str(tmp_path / "bad.c7n"))


def test_directory_in_blocks_gives_the_same_answers(tmp_path):
    net = H.grid(24, step=400.0)               # 9 km square: several hundred tiles
    pk = net.build(tmp_path / "wide.c7n")
    assert pk.count > 256                      # more than one directory block
    blocks = NetPack(str(tmp_path / "wide.c7n"), dir_ram=0)
    reads = blocks.reads
    for tx, ty in pk.tiles():
        assert blocks.find(tx, ty) == pk.find(tx, ty)
    assert blocks.reads - reads == (pk.count + 255) // 256   # one read per directory block
    assert blocks.graph(*pk.tiles()[3]) == pk.graph(*pk.tiles()[3])


def test_build_is_deterministic(tmp_path):
    H.grid(6).build(tmp_path / "a.c7n")
    H.grid(6).build(tmp_path / "b.c7n")
    assert open(str(tmp_path / "a.c7n"), "rb").read() == open(str(tmp_path / "b.c7n"), "rb").read()


def test_build_from_osm_file(tmp_path):
    pytest.importorskip("osmium")
    out = str(tmp_path / "tiny.c7n")
    src = os.path.join(H.ROOT, "tests", "data", "maps", "tiny.osm")
    rc = B.main([src, "-o", out, "--id", "tiny", "--name", "Tiny", "--built", "1798588800",
                 "--min-piece", "0"])
    assert rc == 0
    pk = NetPack(out)
    assert pk.meta["id"] == "tiny" and pk.meta["nodes"] == 4 and pk.meta["edges"] == 2
    seen = {}
    for _tx, _ty, g, s in all_tiles(pk):
        names = P.names(s)
        buf = array("i", [0] * 32)
        for e in range(P.head(g)[1]):
            _n, ni = c7route.shape(g, s, e, pk.tile_units, buf)
            seen[P.edge(g, e)[2] & F.CLS_MASK] = names[ni]
    # Mill Road (primary, abbreviated) and a footway designated for cycling
    assert seen == {F.CLS_PRIMARY: "Mill Rd", F.CLS_CYCLEWAY: ""}


def test_oakham_fixture_is_well_formed():
    pk = NetPack(H.OAKHAM)
    assert pk.meta["id"] == "test-oakham" and pk.elevation and pk.zoom == 16
    nodes, records, ext = count(pk)
    assert nodes == pk.meta["nodes"] and records == 2 * pk.meta["edges"]
    names = set()
    buf = array("i", [0] * 512)
    for tx, ty, g, s in all_tiles(pk):
        assert c7route.tile_check(g) == 0
        nm = P.names(s)
        names.update(nm)
        for e in range(P.head(g)[1]):
            a = c7route.shape(g, s, e, pk.tile_units, buf)
            b = pyroute.shape(g, s, e, pk.tile_units, array("i", [0] * 512))
            assert a[0] >= 2 and a == b
            tgt = P.edge(g, e)[0]
            t = P.target(g, tx, ty, tgt)
            assert pk.find(t[0], t[1]) is not None      # every edge ends in the pack
    assert "High St" in names and "Station Rd" in names


# --- steps, ferries and what only they reach (owner, 2026-12-30) ----------------

FERRY_OSM = """<?xml version="1.0" encoding="UTF-8"?>
<!-- Hand-made test input for tools/routepack/build.py (not OSM data; made-up names). -->
<osm version="0.6" generator="c706 test">
  <bounds minlat="52.000" minlon="0.000" maxlat="52.020" maxlon="0.020"/>
  <node id="1" lat="52.000" lon="0.000"/>
  <node id="2" lat="52.004" lon="0.000"/>
  <node id="3" lat="52.006" lon="0.000"/>
  <node id="4" lat="52.0062" lon="0.000"/>
  <node id="5" lat="52.010" lon="0.000"/>
  <node id="6" lat="52.004" lon="0.004"/>
  <node id="7" lat="52.004" lon="0.008"/>
  <node id="8" lat="52.006" lon="0.004"/>
  <node id="9" lat="52.000" lon="0.004"/>
  <node id="10" lat="52.000" lon="0.008"/>
  <node id="11" lat="52.0041" lon="0.0001"/>
  <node id="12" lat="52.0041" lon="0.0002"/>
  <way id="100"><nd ref="1"/><nd ref="2"/><tag k="highway" v="residential"/><tag k="name" v="Quay Road"/></way>
  <!-- a car ferry that takes bicycles, then a jetty and a footpath to the far road -->
  <way id="101"><nd ref="2"/><nd ref="3"/><tag k="route" v="ferry"/><tag k="bicycle" v="yes"/><tag k="motor_vehicle" v="yes"/><tag k="name" v="River Ferry"/></way>
  <way id="102"><nd ref="3"/><nd ref="4"/><tag k="man_made" v="pier"/></way>
  <way id="103"><nd ref="4"/><nd ref="5"/><tag k="highway" v="residential"/><tag k="name" v="Far Road"/></way>
  <!-- a passenger boat that does not mention bicycles: not stored -->
  <way id="104"><nd ref="2"/><nd ref="6"/><tag k="route" v="ferry"/><tag k="foot" v="yes"/><tag k="motor_vehicle" v="no"/></way>
  <way id="105"><nd ref="6"/><nd ref="7"/><tag k="highway" v="residential"/></way>
  <!-- a footway that touches no ferry: not stored (plain footways stay out) -->
  <way id="106"><nd ref="1"/><nd ref="9"/><tag k="highway" v="footway"/></way>
  <way id="107"><nd ref="9"/><nd ref="10"/><tag k="highway" v="residential"/></way>
  <!-- steps -->
  <way id="108"><nd ref="2"/><nd ref="11"/><tag k="highway" v="steps"/></way>
  <way id="109"><nd ref="11"/><nd ref="12"/><tag k="highway" v="residential"/></way>
</osm>
"""


def test_ferries_steps_and_the_ways_to_a_ferry_are_read(tmp_path):
    pytest.importorskip("osmium")
    src = str(tmp_path / "ferry.osm")
    open(src, "w").write(FERRY_OSM)
    out = str(tmp_path / "ferry.c7n")
    stats = str(tmp_path / "ferry.json")
    entry = str(tmp_path / "region.json")
    rc = B.main([src, "-o", out, "--id", "ferry", "--name", "Ferry", "--built", "1798588800",
                 "--min-piece", "0", "--stats", stats, "--entry", entry, "--url", "f.c7n"])
    assert rc == 0
    pk = NetPack(out)
    assert pk.header.version == 2 and pk.meta["tool"] == "c706-routepack 3"
    seen = {}
    buf = array("i", [0] * 64)
    for _tx, _ty, g, s in all_tiles(pk):
        names = P.names(s)
        for e in range(P.head(g)[1]):
            _n, ni = c7route.shape(g, s, e, pk.tile_units, buf)
            a = P.edge(g, e)[2]
            seen.setdefault(a & F.CLS_MASK, set()).add(names[ni])
            assert a & F.A_FWD and a & F.A_BACK
    assert seen[F.CLS_FERRY] == {"River Ferry"}
    assert seen[F.CLS_PUSH] == {""}                    # the pier, walked
    assert seen[F.CLS_STEPS] == {""}
    # Quay Road, Far Road, and the roads beyond the passenger boat, the plain
    # footway and the steps
    assert seen[F.CLS_RESIDENTIAL] == {"Quay Rd", "Far Rd", ""}
    assert set(seen) == {F.CLS_FERRY, F.CLS_PUSH, F.CLS_STEPS, F.CLS_RESIDENTIAL}
    import json
    st = json.load(open(stats))
    assert st["ferries"] == 1 and st["edges"] == 8
    e = json.load(open(entry))
    assert e["net"]["format"] == 2 and e["net"]["url"] == "f.c7n" and \
        e["net"]["size"] == os.path.getsize(out) and len(e["net"]["sha256"]) == 64


def _attrs(pk):
    """{(name, class): attr} of every edge record."""
    out = {}
    buf = array("i", [0] * 64)
    for _tx, _ty, g, s in all_tiles(pk):
        names = P.names(s)
        for e in range(P.head(g)[1]):
            _n, ni = c7route.shape(g, s, e, pk.tile_units, buf)
            a = P.edge(g, e)[2]
            out[(names[ni], a & F.CLS_MASK)] = a
    return out


def test_what_only_steps_or_a_ferry_reach_is_marked(tmp_path):
    net = H.river()
    net.stats = B.build(None, str(tmp_path / "river.c7n"), "t", "T", built=1798588800,
                        version="2026-12-30", raw=net.raw, min_nodes=5, min_m=1e12)
    pk = NetPack(str(tmp_path / "river.c7n"))
    a = _attrs(pk)
    # nothing is dropped: with its steps the deck can be reached and left
    assert net.stats["dropped_nodes"] == 0 and net.stats["nodes"] == 8
    assert a[("Footbridge", F.CLS_CYCLEWAY)] & F.A_LIMITED
    assert net.stats["limited_edges"] == 1
    for k in (("West Rd", F.CLS_RESIDENTIAL), ("East Rd", F.CLS_RESIDENTIAL),
              ("Bridge St", F.CLS_RESIDENTIAL), ("Ferry", F.CLS_FERRY), ("", F.CLS_STEPS)):
        assert not a[k] & F.A_LIMITED, k


def test_a_large_piece_beyond_a_ferry_is_not_marked(tmp_path):
    """An island keeps its network: only pieces under the drop threshold
    are marked."""
    net = H.grid(4)                                    # the mainland, 16 nodes
    for i in range(6):                                 # an island street, 6 nodes
        net.node(100 + i, 2000 + 100 * i, 0)
    for i in range(5):                                 # one way per block: 6 junctions
        net.way([100 + i, 101 + i], H.ROAD, "Island St")
    net.way([4, 100], H.FERRY, "Boat")
    net.stats = B.build(None, str(tmp_path / "isle.c7n"), "t", "T", built=1798588800,
                        version="2026-12-30", raw=net.raw, min_nodes=5, min_m=1e12)
    assert net.stats["nodes"] == 22 and net.stats["limited_edges"] == 0
    # without the ferry the island cannot be reached from the mainland, but it
    # is large enough to be kept as a network of its own
    net2 = H.grid(4)
    for i in range(6):
        net2.node(100 + i, 2000 + 100 * i, 0)
    for i in range(5):
        net2.way([100 + i, 101 + i], H.ROAD, "Island St")
    st = B.build(None, str(tmp_path / "isle2.c7n"), "t", "T", built=1798588800,
                 version="2026-12-30", raw=net2.raw, min_nodes=5, min_m=1e12)
    assert st["nodes"] == 22


def test_country_read_in_parts_takes_each_way_once(tmp_path):
    """--parts: the part extracts of tools/mappack/regions.py overlap by a
    margin and hold their ways whole; a way belongs to the part whose tile
    holds its first node."""
    pytest.importorskip("osmium")
    import json
    d = tmp_path / "parts"
    d.mkdir()
    # the zoom-8 tiles east and west of the Greenwich meridian at 52 N
    y = 84
    json.dump({"bbox": [-0.02, 51.99, 0.02, 52.03], "pbf": "x.osm.pbf", "zoom": 8,
               "margin": 0.05, "parts": [[127, y], [128, y]]},
              open(str(d / "plan.json"), "w"))
    body = """<?xml version="1.0" encoding="UTF-8"?>
<osm version="0.6" generator="c706 test">
  <node id="1" lat="52.000" lon="-0.010"/>
  <node id="2" lat="52.000" lon="0.010"/>
  <node id="3" lat="52.010" lon="0.010"/>
  <node id="4" lat="52.010" lon="-0.010"/>
  <way id="100"><nd ref="1"/><nd ref="2"/><tag k="highway" v="residential"/><tag k="name" v="Across"/></way>
  <way id="101"><nd ref="2"/><nd ref="3"/><tag k="highway" v="residential"/><tag k="name" v="East"/></way>
  <way id="102"><nd ref="4"/><nd ref="1"/><tag k="highway" v="residential"/><tag k="name" v="West"/></way>
  <way id="103"><nd ref="3"/><nd ref="4"/><tag k="highway" v="residential"/><tag k="name" v="Back"/></way>
</osm>
"""
    # both extracts hold all four ways (the margin)
    import shutil
    open(str(d / "part-127-84.osm"), "w").write(body)
    for nm in ("part-127-84", "part-128-84"):
        # pyosmium reads .osm by its extension: the builder looks for .osm.pbf
        shutil.copy(str(d / "part-127-84.osm"), str(d / (nm + ".osm.pbf.osm")))
    real = B.os.path.exists

    def exists(p):
        return real(p + ".osm") if p.endswith(".osm.pbf") else real(p)

    read = B.read_osm

    def read_osm(path, *a, **k):
        return read(path + ".osm" if path.endswith(".osm.pbf") else path, *a, **k)

    B.os.path.exists = exists
    B.read_osm = read_osm
    try:
        raw = B.read_parts(str(d))
    finally:
        B.os.path.exists = real
        B.read_osm = read
    assert sorted(raw.names[i] for i in raw.name) == ["Across", "Back", "East", "West"]
    assert raw.bounds == (-0.02, 51.99, 0.02, 52.03)
    out = str(tmp_path / "parts.c7n")
    st = B.build(None, out, "t", "T", built=1798588800, version="2026-12-30", raw=raw,
                 min_nodes=0)
    assert st["nodes"] == 4 and st["edges"] == 4


def test_a_ferry_line_with_points_far_apart_is_cut_into_edges(tmp_path):
    """A sea crossing drawn with two points 60 km apart: edges stay under
    the length an edge record holds and within reach of a cross-tile entry."""
    net = H.grid(4)
    for i in range(6):
        net.node(100 + i, 60000 + 100 * i, 0)
    for i in range(5):
        net.way([100 + i, 101 + i], H.ROAD, "Island St")
    net.way([4, 100], H.FERRY, "Sea Ferry")
    pk = net.build(tmp_path / "sea.c7n")
    total = 0
    longest = 0
    for _tx, _ty, g, s in all_tiles(pk):
        nm = P.names(s)
        buf = array("i", [0] * 64)
        for e in range(P.head(g)[1]):
            rec = P.edge(g, e)
            if rec[2] & F.CLS_MASK == F.CLS_FERRY:
                _n, ni = c7route.shape(g, s, e, pk.tile_units, buf)
                assert nm[ni] == "Sea Ferry"
                total += rec[1]
                longest = max(longest, rec[1])
    assert abs(total / 2 - 597000) < 3000           # each edge has two records
    assert longest < F.MAX_LEN_DM and longest <= 60500
    r = H.router(pk, prefs={"steps": 1})
    route = H.go(r, (0, 0), (60400, 0))
    assert abs(route.length_m() - 60400) < 200
    r.close()
