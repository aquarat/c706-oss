# SPDX-License-Identifier: GPL-3.0-or-later
"""Map tile I/O and memory (robustness round, review H2 / M1 / M2): the
arena tile cache, reads in file order, directories in RAM, the block-stored
track and its decimation, and the integer (1e-7 degree) projection path."""

import math
import os
import random
import struct
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "src"))

from c706.maps import overlay, proj  # noqa: E402
from c706.maps.arena import Arena  # noqa: E402
from c706.maps.pack import Pack  # noqa: E402

DATA = os.path.join(HERE, "data", "maps")
OAKHAM = os.path.join(DATA, "oakham.c7m")


# ---- arena -------------------------------------------------------------------


def test_arena_fifo_and_contents():
    a = Arena(1000)
    for i in range(30):
        v = a.put(i, bytes([i]) * 100)
        assert bytes(v) == bytes([i]) * 100
    assert a.used <= 1000
    # the newest entries are there and intact, the oldest are gone
    assert bytes(a.get(29)) == bytes([29]) * 100
    assert 0 not in a.entries
    for k in a.entries:
        assert bytes(a.entries[k][2]) == bytes([k]) * 100


def test_arena_refresh_keeps_a_working_set():
    a = Arena(4000)
    keep = [a.put(("k", i), bytes([i + 1]) * 300) for i in range(3)]
    assert keep
    for j in range(200):
        a.put(("x", j), bytes([200]) * 250)
        for i in range(3):                    # the "view" uses these every round
            v = a.get(("k", i))
            assert v is not None and bytes(v) == bytes([i + 1]) * 300
    assert a.refreshed > 0


def test_arena_refresh_at_the_head_keeps_the_view():
    """An entry that starts right at the head (a copy there would overwrite
    itself) becomes the newest where it is. It used to be left in place, just
    ahead of the head, so the next store overwrote the view get() had handed
    out: the missing map tiles of 2026-12-30."""
    a = Arena(1000)
    for i in range(11):
        a.put(i, bytes([i]) * 100)        # full, wrapped once: 1 is the oldest
    assert a.head == a.entries[1][0]
    assert a.will_refresh(1) == 100
    v = a.get(1)
    a.put(11, bytes([11]) * 100)
    a.put(12, bytes([12]) * 100)
    assert bytes(v) == bytes([1]) * 100
    assert bytes(a.get(1)) == bytes([1]) * 100
    assert 2 not in a.entries and 3 not in a.entries   # the older ones went instead
    assert sum(e[1] for e in a.entries.values()) == a.used


def test_arena_refresh_just_ahead_of_the_head_counts_the_gap():
    a = Arena(1000)
    for i in range(10):
        a.put(i, bytes([i]) * 100)
    a.put(10, bytes([10]) * 150)          # wraps: 0 and 1 go, the head is at 150
    assert a.head == 150 and a.entries[2][0] == 200
    assert a.will_refresh(2) == 50 + 100   # the 50 bytes before it go too
    v = a.get(2)
    assert a.head == 300 and 2 in a.entries
    for k in range(20, 23):
        a.put(k, bytes([k]) * 100)
    assert bytes(v) == bytes([2]) * 100


def test_arena_writes_and_span():
    a = Arena(2000)
    a.put("a", bytes(300))
    assert a.span("a") == (0, 300) and a.span("b") is None
    assert a.writes(200) == (300, 500)
    assert a.writes(800) is None           # over a quarter: not cached
    for k in "bcd":
        a.put(k, bytes(500))               # up to 1800
    assert a.writes(300) == (0, 300)       # does not fit before the end: from 0


def test_arena_too_large_entries_are_not_cached():
    a = Arena(1000)
    big = bytes(400)
    assert a.put("b", big) is big and "b" not in a.entries
    assert a.reserve("b", 400) is None


def test_arena_random_never_corrupts():
    rnd = random.Random(5)
    a = Arena(8192)
    for step in range(3000):
        k = rnd.randrange(60)
        if k in a.entries and rnd.random() < 0.6:
            v = a.get(k)
            assert bytes(v) == bytes([k]) * len(v)
        else:
            a.put(k, bytes([k]) * rnd.randrange(1, 2000))
        assert 0 <= a.used <= a.size
        assert sum(e[1] for e in a.entries.values()) == a.used


# ---- pack reads --------------------------------------------------------------


def _view_coords(p, li):
    lev = p.levels[li]
    out = []
    for y in range(lev.y0, lev.y1 + 1):
        for x in range(lev.x0, lev.x1 + 1):
            out.append((x, y))
    return out


def test_directories_are_in_ram_and_lookups_read_nothing():
    p = Pack(OAKHAM)
    assert all(lev.dir is not None for lev in p.levels if lev.count)
    assert p.dir_bytes == sum(lev.count * 12 for lev in p.levels)
    r = p.reads
    for li, lev in enumerate(p.levels):
        for x, y in _view_coords(p, li):
            p.find(li, x, y)
    assert p.reads == r
    p.close()


def test_small_directory_budget_falls_back_to_blocks():
    a = Pack(OAKHAM)
    b = Pack(OAKHAM, dir_ram=0)
    assert all(lev.dir is None for lev in b.levels)
    for li in range(len(a.levels)):
        for x, y in _view_coords(a, li):
            assert a.find(li, x, y) == b.find(li, x, y)
    a.close()
    b.close()


def test_fetch_reads_in_file_order_and_matches_tile():
    p = Pack(OAKHAM)
    ref = Pack(OAKHAM)
    li = p.level_for(15)
    coords = _view_coords(p, li)[:32]
    out = []
    n = p.fetch(li, coords, out)
    assert n == len(coords)
    assert p.seeks_back == 0                      # forward seeks only
    for c, d in zip(coords, out):
        e = ref.tile(li, c[0], c[1])
        assert (d is None) == (e is None)
        if d is not None:
            assert bytes(d) == bytes(e)
    r = p.reads
    out2 = []
    p.fetch(li, coords, out2)                     # warm: no reads
    assert p.reads == r
    p.close()
    ref.close()


def test_fetch_splits_batches_to_keep_views_valid():
    p = Pack(OAKHAM, cache_bytes=24 * 1024)
    li = p.level_for(15)
    coords = _view_coords(p, li)
    ref = Pack(OAKHAM)
    i = 0
    batches = 0
    while i < len(coords):
        out = []
        n = p.fetch(li, coords[i:i + 32], out)
        assert n >= 1
        for c, d in zip(coords[i:i + n], out):    # all views of a batch still valid
            e = ref.tile(li, c[0], c[1])
            assert (d is None) == (e is None)
            if d is not None:
                assert bytes(d) == bytes(e)
        i += n
        batches += 1
    assert batches > (len(coords) + 31) // 32
    p.close()
    ref.close()


@pytest.mark.parametrize("cache_kb", [12, 16, 24, 40, 64])
def test_fetch_payloads_stay_valid_until_the_next_fetch(cache_kb):
    """Random batches over a working set that moves, as panning does: every
    payload a fetch hands out is the tile's, whatever the ring's state."""
    p = Pack(OAKHAM, cache_bytes=cache_kb * 1024)
    ref = Pack(OAKHAM)
    rnd = random.Random(cache_kb)
    levels = [li for li, lev in enumerate(p.levels) if lev.count]
    truth = {}
    for step in range(600):
        li = levels[-1] if rnd.random() < 0.8 else rnd.choice(levels)
        coords = _view_coords(p, li)
        s = rnd.randrange(len(coords))
        batch = coords[s:s + rnd.randrange(1, 16)]
        if rnd.random() < 0.3:
            rnd.shuffle(batch)
        out = []
        n = p.fetch(li, batch, out)
        assert 1 <= n <= len(batch) and len(out) == n
        for c, d in zip(batch, out):
            k = (li, c)
            if k not in truth:
                truth[k] = ref.tile(li, c[0], c[1])
                truth[k] = None if truth[k] is None else bytes(truth[k])
            assert (d is None) == (truth[k] is None)
            if d is not None:
                assert bytes(d) == truth[k], (step, c, n)
    p.close()
    ref.close()


@pytest.mark.parametrize("cache_kb", [12, 24])
def test_fetch_store_check_alone_keeps_the_views(cache_kb):
    """With the budget estimate out of the way (a batch may take the whole
    ring, as a deflated payload that grows on inflating could), the check of
    each store against the views already handed out still cuts the batch in
    time."""
    p = Pack(OAKHAM, cache_bytes=cache_kb * 1024)
    p.budget_share = 1
    ref = Pack(OAKHAM)
    li = p.level_for(15)
    coords = _view_coords(p, li)
    rnd = random.Random(cache_kb)
    short = 0
    for step in range(200):
        s = rnd.randrange(len(coords))
        batch = coords[s:s + 32]
        out = []
        n = p.fetch(li, batch, out)
        assert 1 <= n <= len(batch)
        short += n < len(batch)
        for c, d in zip(batch, out):
            e = ref.tile(li, c[0], c[1])
            assert (d is None) == (e is None)
            if d is not None:
                assert bytes(d) == bytes(e), (step, c, n)
    assert short > 0
    p.close()
    ref.close()


# ---- track storage -------------------------------------------------------------


def test_points_blocks_and_pieces_join():
    pts = overlay.Points()
    n = 2 * overlay.BLOCK + 17
    for i in range(n):
        pts.add(i, -i)
    assert len(pts) == 2 * n and pts[-2] == n - 1 and pts[-1] == -(n - 1)
    assert len(pts.blocks) == 3
    pieces = pts.pieces(overlay.BLOCK - 5, 30)
    assert [(c, f) for _a, f, c in pieces] == [(6, overlay.BLOCK - 5), (25, 0)]
    first = pieces[0]
    # the first run ends on the next block's first point
    assert first[0][2 * overlay.BLOCK] == overlay.BLOCK
    flat = []
    for arr, f, c in pieces:
        for j in range(c):
            flat.append(arr[2 * (f + j)])
    assert flat[:6] == list(range(overlay.BLOCK - 5, overlay.BLOCK + 1))
    assert flat[6:] == list(range(overlay.BLOCK, overlay.BLOCK + 25))


def test_track_decimates_instead_of_growing_without_bound():
    p = overlay.Path(max_points=1000)
    for i in range(5000):
        p.append_world(268435456 + 40 * i, 175000000)
    assert len(p) <= 1000 and p.decimations >= 3
    xs = [p.pts[2 * i] for i in range(len(p))]
    assert xs == sorted(xs) and xs[0] == 268435456      # order and start kept
    assert xs[-1] == 268435456 + 40 * 4999              # the newest point kept
    t, rng = p.ranges(15, 0, 0, proj.WORLD, proj.WORLD)
    assert rng and rng[0][0] == 0


def test_render_with_a_long_track_crosses_blocks():
    from test_ui_helpers import HAVE_GFX
    if not HAVE_GFX:
        pytest.skip("host gfx library not built")
    import gfx
    from c706.maps.view import MapView
    mv = MapView([Pack(OAKHAM)])
    track = overlay.Path()
    for i in range(3 * overlay.BLOCK):
        a = i * 0.01
        track.append(52.6705 + 0.003 * math.sin(a), -0.7270 + 0.005 * math.cos(a))
    s = gfx.Surface(320, 452)
    mv.render(s, 0, 0, 320, 452, 52.6705, -0.7270, 15, track=track)
    assert mv.tiles_drawn > 0


# ---- projection ------------------------------------------------------------------


def _ref(lat, lon):
    x = (lon + 180.0) / 360.0 * proj.WORLD
    s = math.sin(lat * math.pi / 180)
    y = (0.5 - math.log((1 + s) / (1 - s)) / (4 * math.pi)) * proj.WORLD
    return x, y


def _f32(v):
    return struct.unpack("<f", struct.pack("<f", v))[0]


@pytest.mark.parametrize("lat_e7,lon_e7", [(526705000, -7270000), (514545000, -25879000),
                                           (-338688000, 1512093000), (0, 0),
                                           (749000000, 1794000000), (-753000000, -1799000000)])
def test_world_e7_is_exact(lat_e7, lon_e7):
    x, y = proj.world(lat_e7, lon_e7)
    rx, ry = _ref(lat_e7 / 1e7, lon_e7 / 1e7)
    assert abs(x - rx) <= 0.5 and abs(y - ry) <= 1.0


def test_float32_degrees_explain_the_device_offset():
    # QEMU saw y 175700094 on the device for 52.6705: the float32 input
    # itself is 1.7e-6 degrees off; the e7 integers give the host's value
    la = _f32(52.6705)
    host = proj.world(52.6705, -0.727)
    e7 = proj.world(526705000, -7270000)
    assert abs(e7[1] - host[1]) <= 1 and abs(e7[0] - host[0]) <= 1
    assert abs(proj.world_y(la) - host[1]) >= 3
