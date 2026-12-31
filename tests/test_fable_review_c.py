# SPDX-License-Identifier: GPL-3.0-or-later
"""Regression tests of the independent review of 2026-12-30, track c (memory
safety and concurrency of the C code and its Python callers).

Each test states the behaviour wanted and is marked xfail(strict=True) while
its finding is open (decision 261230-110000-118): the mark is removed with the
fix.
"""

import ctypes
import os
import sys
import types

import pytest

import test_ui_helpers as H
import test_map_core0 as MC
import routing_helpers as RH

needs_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")
needs_pack = pytest.mark.skipif(not os.path.exists(MC.PACK),
                                reason="tests/data/maps/oakham.c7m missing")


# fable review 261230 c-2, fixed: a second MapView over the same packs (the route preview's)
# fetched tiles into the shared cache while the map page's batch was on the worker, then
# failed with EBUSY and showed no map
@needs_gfx
@needs_pack
def test_a_second_view_waits_for_the_worker_before_it_fetches():
    """The map page's view and the route preview's (nav_ui.PreviewScreen._view)
    share app.map_packs, so one tile cache, and the one raster worker. While
    the page's batch is on the worker the preview's render must not store
    tiles in that cache (decision 261230-003452-106, point 4) and must not
    fail: it waits and gets its map when the worker is free."""
    import gfx
    from c706.maps.view import MapView
    fw = MC.FakeWorker(polls=6)
    packs = MC._packs()                  # one Pack, as app.map_packs
    page = MapView(packs, c7map_mod=fw, canvas_margin=48)
    prev = MapView(packs, c7map_mod=fw, canvas_margin=2)
    sp = gfx.Surface(320, 351)
    sv = gfx.Surface(320, 300)
    lat, lon = MC.OAKHAM
    page.render(sp, 0, 0, 320, 351, lat, lon, 15, heading=None)
    assert page.pending and fw.left > 0  # the page's batch is on the worker
    ar = packs[0]._arena
    head = ar.head
    reads = packs[0].reads
    raised = None
    try:
        prev.render(sv, 0, 0, 320, 300, lat + 0.02, lon + 0.03, 12, heading=None,
                    heading_up=False, labels=0)
    except OSError as e:
        raised = e
    assert (ar.head, packs[0].reads) == (head, reads), \
        "the tile cache was written while the worker read the other view's payloads"
    assert raised is None
    assert prev.pending                  # it waits for the worker
    while fw.left > 0:                   # the worker finishes the page's batch
        fw.busy()
    assert MC._finish(prev)              # and the preview gets its map


def _two_views(polls=4):
    import gfx
    from c706.maps.view import MapView
    fw = MC.FakeWorker(polls)
    packs = MC._packs(fw)                # (its fetch asserts that the worker is idle)
    fw.valid = None
    page = MapView(packs, c7map_mod=fw, canvas_margin=48)
    prev = MapView(packs, c7map_mod=fw, canvas_margin=2)
    return fw, packs, page, prev, gfx.Surface(320, 351), gfx.Surface(320, 300)


@needs_gfx
@needs_pack
def test_two_views_take_turns_and_both_get_the_right_map():
    """c-2: the page's view is not polled while the preview is open (its
    finished batch is never collected), the preview draws, and the page's
    job, whose payloads the preview's fetches may have overwritten, starts
    again when the page is back. Both canvases are those of a view alone."""
    import gfx
    from c706.maps.view import MapView
    fw, packs, page, prev, sp, sv = _two_views()
    lat, lon = MC.OAKHAM
    kw = dict(heading=30.0, labels=8)
    pv = dict(heading=None, heading_up=False, labels=0)
    page.render(sp, 0, 0, 320, 351, lat, lon, 15, **kw)
    assert page.pending and fw.left > 0 and page._job.posted
    prev.render(sv, 0, 0, 320, 300, lat + 0.02, lon + 0.03, 12, **pv)
    assert prev.pending and prev._job.gen is None     # waits; nothing fetched or posted
    posts = fw.posts
    assert MC._finish(prev)                           # only the preview is polled now
    assert fw.posts > posts and not prev.pending
    prev.render(sv, 0, 0, 320, 300, lat + 0.02, lon + 0.03, 12, **pv)
    assert prev.reused
    # the preview closes with nothing of its own on the worker
    cancels = fw.cancels
    prev.release()
    assert fw.cancels == cancels
    # the page is polled again: its job starts from the first batch
    assert page._job is not None and page._job.posted
    assert MC._finish(page)
    page.render(sp, 0, 0, 320, 351, lat, lon, 15, **kw)
    assert page.reused and not page.pending and page.raster_errors == 0
    alone = MapView(MC._packs(), canvas_margin=48)
    sa = gfx.Surface(320, 351)
    alone.render(sa, 0, 0, 320, 351, lat, lon, 15, **kw)
    assert bytes(sp.buffer()) == bytes(sa.buffer())
    assert page.labels_placed == alone.labels_placed > 0
    alone2 = MapView(MC._packs(), canvas_margin=2)
    sb = gfx.Surface(320, 300)
    alone2.render(sb, 0, 0, 320, 300, lat + 0.02, lon + 0.03, 12, **pv)
    assert bytes(sv.buffer()) == bytes(sb.buffer())


@needs_gfx
@needs_pack
def test_a_view_does_not_cancel_or_collect_another_views_batch():
    """c-2: the worker is one; a view that lost it to another does not stop
    that one's batch when it is cancelled or closed, and does not take its
    result."""
    fw, packs, page, prev, sp, sv = _two_views()
    lat, lon = MC.OAKHAM
    page.render(sp, 0, 0, 320, 351, lat, lon, 15, heading=None)
    assert page._job.posted
    while fw.left > 0:
        fw.busy()                                     # the page's batch is done, not collected
    prev.render(sv, 0, 0, 320, 300, lat + 0.02, lon + 0.03, 12, heading=None,
                heading_up=False, labels=0)
    assert prev._job is not None and prev._job.posted and fw.left > 0
    cancels = fw.cancels
    page.invalidate()                                 # e.g. a pack swap: drops the page's job
    assert fw.cancels == cancels and not page._drain  # the preview's batch goes on
    page.close()
    assert fw.left > 0 and fw.results == []
    assert MC._finish(prev) and prev.raster_errors == 0
    # the other way round: the preview is closed while its own batch runs
    prev.invalidate()
    prev.render(sv, 0, 0, 320, 300, lat + 0.02, lon + 0.03, 12, heading=None,
                heading_up=False, labels=0)
    assert prev._job.posted and fw.left > 0
    prev.release()
    assert fw.cancels == cancels + 1 and fw.left == 0


# fable review 261230 c-5, fixed: c7route_init laid a context out for a cache_bytes that
# wrapped its 32-bit position sum; tile_put then copied past the block (host twin and the
# 64-bit unix port)
def test_c7route_init_refuses_a_cache_larger_than_the_block():
    lib = RH.c7route._load()
    mem_bytes = 256 * 1024
    mem = ctypes.create_string_buffer(mem_bytes)
    ctx = lib.c7route_init(ctypes.addressof(mem), mem_bytes, 0xFFFFF000, 2000, 15, 16)
    assert not ctx
    for cache in (0xFFFFFFFC, 0xFFFF0000, 0x80000000, mem_bytes, mem_bytes - 4):
        assert not lib.c7route_init(ctypes.addressof(mem), mem_bytes, cache, 2000, 15, 16), cache
    # a cache that fits is still taken
    assert lib.c7route_init(ctypes.addressof(mem), mem_bytes, 64 * 1024, 2000, 15, 16)


# fable review 261230 c-4, fixed: NetPack.close() kept its 8 KB staging buffer (internal DMA
# RAM on the device) until the collector ran; maps.Pack.close() gives its one back at once
def test_netpack_close_gives_the_staging_buffer_back(monkeypatch):
    made = []

    class Buf(bytearray):
        freed = False

        def deinit(self):
            self.freed = True

    def make(n, kind=0):
        b = Buf(n)
        made.append((b, kind))
        return b

    fake = types.ModuleType("c7rt")
    fake.Buffer = make
    monkeypatch.setitem(sys.modules, "c7rt", fake)
    from c706.routing.pack import NetPack
    pk = NetPack(RH.OAKHAM)
    assert len(made) == 1 and made[0][1] == 1 and pk._stage is made[0][0]
    tx, ty = pk.tiles()[0]
    g, s = pk.tile(tx, ty)               # reads go through the staging buffer
    held = bytes(g)
    pk.close()
    assert made[0][0].freed
    assert bytes(g) == held              # a tile is a copy: it outlives the buffer
    pk.close()                           # twice is fine
    # a file that is not a pack, or is not there: the buffer goes back as well
    for bad in (__file__, RH.OAKHAM + ".missing"):
        with pytest.raises((OSError, ValueError)):
            NetPack(bad)
        assert made[-1][0].freed and len(made) >= 2


_F32_ROUTE = """
import sys
sys.path.insert(0, %r)
import c7route
from c706.maps import proj
from c706.routing.pack import NetPack
from c706.routing.router import Router
r = Router(NetPack(%r), c7route, 1 << 20)
r.epsilons = (1.0,)
rt = r.route(r.snap(*proj.world(526724000, -7335000)), r.snap(*proj.world(526706000, -7273000)))
p = rt.pts
print(len(p) // 2, p[0], p[1], p[len(p) - 2], p[len(p) - 1])
"""


# fable review 261230 c-6, fixed: router._at added a float offset to a world coordinate, so
# with 32-bit floats (the device) a route's first and last points were rounded to 16 world
# units and its last node was doubled
def test_route_ends_are_the_same_with_32_bit_floats():
    import subprocess
    import test_build_mpunix as MU
    if not MU._have_binary():
        pytest.skip("no MicroPython unix port at %s" % MU.MP)
    from c706.maps import proj
    from c706.routing.pack import NetPack
    from c706.routing.router import Router
    r = Router(NetPack(RH.OAKHAM), RH.c7route, 1 << 20)
    r.epsilons = (1.0,)
    rt = r.route(r.snap(*proj.world(526724000, -7335000)),
                 r.snap(*proj.world(526706000, -7273000)))
    p = rt.pts
    want = [len(p) // 2, p[0], p[1], p[len(p) - 2], p[len(p) - 1]]
    r.close()
    out = subprocess.run([MU.MP, "-X", "heapsize=8m", "-c",
                          _F32_ROUTE % (MU.SRC, RH.OAKHAM)], cwd=MU.ROOT,
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stdout + out.stderr
    got = [int(v) for v in out.stdout.split()]
    assert got[0] == want[0]                         # the same number of points
    for a, b in zip(got[1:], want[1:]):
        assert abs(a - b) <= 1                       # the same ends, to one world unit


def _varint(v):
    out = bytearray()
    while True:
        b = v & 0x7F
        v >>= 7
        if v:
            out.append(b | 0x80)
        else:
            out.append(b)
            return bytes(out)


def _rd(buf, i):
    v = 0
    sh = 0
    while True:
        b = buf[i]
        i += 1
        v |= (b & 0x7F) << sh
        if not b & 0x80:
            return v, i
        sh += 7


def _shape_with_a_wild_delta(shp):
    """The shape payload with the first point of its first shape that has
    points moved by +0x7FFFFFFF (zig-zag 0xFFFFFFFE): what a damaged pack can
    hold. -> (payload, index of that shape)."""
    shp = bytes(shp)
    n, i = _rd(shp, 0)
    for _ in range(n):                               # the names
        ln, i = _rd(shp, i)
        i += ln
    nshapes, i = _rd(shp, i)
    for sid in range(nshapes):
        at = i
        ln, i = _rd(shp, i)
        body = shp[i:i + ln]
        _name, j = _rd(body, 0)
        npts, j = _rd(body, j)
        if npts:
            _dx, k = _rd(body, j)
            new = body[:j] + _varint(0xFFFFFFFE) + body[k:]
            return shp[:at] + _varint(len(new)) + new + shp[i + ln:], sid
        i += ln
    raise AssertionError("no shape with points in this tile")


def _tile_with_shapes():
    from c706.routing.pack import NetPack
    pk = NetPack(RH.OAKHAM)
    try:
        for tx, ty in pk.tiles():
            g, s = pk.tile(tx, ty)
            try:
                bad, sid = _shape_with_a_wild_delta(s)
            except AssertionError:
                continue
            return bytes(g), bytes(s), bad, sid
    finally:
        pk.close()
    raise AssertionError("no tile with shape points")


# fable review 261230 c-7, fixed: a shape delta that takes a point out of int32 overflowed
# the signed sum in c7route_snap, c7route_shape and c7route_trace (UBSan; wrong numbers
# without it). The payload is refused as data.
def test_a_wild_shape_delta_is_refused_as_data():
    from array import array
    import struct
    from c706.routing import fmt
    g, s, bad, sid = _tile_with_shapes()
    c7 = RH.c7route
    units = 16384
    assert c7.snap(g, s, units // 2, units // 2, units) is not None
    with pytest.raises(ValueError):
        c7.snap(g, bad, units // 2, units // 2, units)
    # the edge that owns that shape, through shape() as well
    ne = struct.unpack_from("<H", g, 4)[0]
    nn = struct.unpack_from("<H", g, 2)[0]
    edges = fmt.TILE_HEAD + (nn + 1) * fmt.NODE_LEN
    owner = [e for e in range(ne)
             if struct.unpack_from("<H", g, edges + e * fmt.EDGE_LEN + 6)[0] == sid]
    assert owner
    out = array("i", [0] * 4096)
    n_ok, _nm = c7.shape(g, s, owner[0], units, out)
    assert n_ok >= 3
    n_bad, _nm = c7.shape(g, bad, owner[0], units, out)
    assert n_bad == c7.ERR_DATA
