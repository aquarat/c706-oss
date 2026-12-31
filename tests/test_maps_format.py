# SPDX-License-Identifier: GPL-3.0-or-later
"""Region pack format: varints, tile payload round trip, pack write/read,
directory lookup across blocks, deduplication, deflated tiles, header checks."""

import os
import random
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "mappack"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import encode as E  # noqa: E402
import packwriter as W  # noqa: E402
from c706.maps import fmt  # noqa: E402
from c706.maps.pack import Pack, read_meta  # noqa: E402

DATA = os.path.join(ROOT, "tests", "data", "maps")


def test_zigzag_round_trip():
    for v in [0, 1, -1, 2, -2, 63, -64, 64, 1 << 20, -(1 << 20), (1 << 31) - 1, -(1 << 31)]:
        assert E.unzigzag(E.zigzag(v)) == v
    assert [E.zigzag(v) for v in (0, -1, 1, -2, 2)] == [0, 1, 2, 3, 4]


def test_varint_round_trip_and_bytes():
    out = bytearray()
    vals = [0, 1, 127, 128, 300, 16383, 16384, (1 << 32) - 1]
    for v in vals:
        E.put_varint(out, v)
    assert bytes(out[:4]) == b"\x00\x01\x7f\x80"
    pos = 0
    for v in vals:
        got, pos = E.get_varint(out, pos)
        assert got == v
    assert pos == len(out)
    with pytest.raises(ValueError):
        E.get_varint(b"\x80\x80", 0)
    with pytest.raises(ValueError):
        E.put_varint(bytearray(), -1)


def test_tile_encoding_exact_bytes():
    # one line class with two features: cursor continues across features
    payload = E.encode_tile([(3, E.KIND_LINE, [[(0, 0), (10, 0)], [(10, 5), (4, 5)]])])
    # version 1, 1 group, class 3, kind 0, 2 features, then the body:
    # npts 2: (0,0)->zz 0,0; (10,0)->20,0; npts 2: (10,5)->0,10; (4,5)->11,0
    body = bytes([2, 0, 0, 20, 0, 2, 0, 10, 11, 0])
    assert payload == bytes([1, 1, 3, 0, 2, len(body)]) + body


def test_tile_round_trip_mixed():
    rnd = random.Random(7)
    groups = []
    lines = [[(rnd.randint(-64, 4160), rnd.randint(-64, 4160)) for _ in range(rnd.randint(2, 40))]
             for _ in range(20)]
    areas = [[[(rnd.randint(-8, 4104), rnd.randint(-8, 4104)) for _ in range(rnd.randint(3, 30))]
              for _ in range(rnd.randint(1, 3))] for _ in range(10)]
    groups.append((12, E.KIND_LINE, lines))
    groups.append((2, E.KIND_AREA, areas))
    data = E.encode_tile(groups)
    back = E.decode_tile(data)
    assert [g[0] for g in back] == [2, 12]          # sorted by class
    assert back[0][2] == areas
    assert back[1][2] == lines


def test_empty_tile_and_group_dropped():
    assert E.encode_tile([]) == b""
    assert E.encode_tile([(1, E.KIND_LINE, [[(1, 1)]])]) == b""     # 1-point line dropped
    assert E.decode_tile(b"") == []


def test_decode_rejects_bad_payloads():
    good = E.encode_tile([(1, E.KIND_LINE, [[(0, 0), (100, 100)]])])
    with pytest.raises(ValueError):
        E.decode_tile(good[:-1])
    with pytest.raises(ValueError):
        E.decode_tile(bytes([2]) + good[1:])
    with pytest.raises(ValueError):
        E.decode_tile(good + b"\0")


def test_morton():
    assert fmt.morton(0, 0) == 0
    assert fmt.morton(1, 0) == 1
    assert fmt.morton(0, 1) == 2
    assert fmt.morton(3, 3) == 15
    for x, y in [(16301, 10812), (65535, 0), (0, 65535), (12345, 54321)]:
        assert fmt.unmorton(fmt.morton(x, y)) == (x, y)


def _payload(i):
    return E.encode_tile([(i % 5, E.KIND_LINE, [[(i % 4096, 0), (0, i % 4096 + 1)]])])


def _write(tmp_path, deflate=False, n=700):
    tiles = {}
    for i in range(n):
        x = 1000 + (i * 7) % 61
        y = 2000 + (i * 13) % 53
        tiles[(x, y)] = _payload(i)
    # duplicates of one payload (deduplicated on write)
    big = E.encode_tile([(1, E.KIND_AREA, [[[(0, 0), (4096, 0), (4096, 4096), (0, 4096)]]])])
    for x in range(3000, 3010):
        tiles[(x, 5)] = big
    # a compressible tile
    tiles[(3100, 5)] = E.encode_tile([(4, E.KIND_LINE, [[(i, 0), (i, 10)] for i in range(300)])])
    small = {(50, 60): _payload(3)}
    levels = [({"zoom": 8, "zmin": 0, "zmax": 10}, small),
              ({"zoom": 13, "zmin": 11, "zmax": 18}, tiles)]
    meta = {"id": "t", "name": "Test", "version": "1", "classes": [["a", 0], ["b", 1]]}
    path = str(tmp_path / "t.c7m")
    st = W.write_pack(path, levels, meta, (-1.0, 50.0, 1.5, 52.25), 1798416000, deflate=deflate)
    return path, tiles, small, st


@pytest.mark.parametrize("deflate", [False, True])
def test_pack_round_trip(tmp_path, deflate):
    path, tiles, small, st = _write(tmp_path, deflate)
    assert st["dedup_tiles"] == 10       # 9 copies of `big`, `small` repeats _payload(3)
    assert os.path.getsize(path) == st["size"]
    p = Pack(path, cache_bytes=1 << 20)
    assert p.meta["id"] == "t"
    assert p.classes == ["a", "b"]
    assert p.bounds == pytest.approx((-1.0, 50.0, 1.5, 52.25))
    assert [lev.zoom for lev in p.levels] == [8, 13]
    assert p.levels[1].nblocks == (len(tiles) + 255) // 256
    assert p.header.flags & fmt.FLAG_DEFLATE == (fmt.FLAG_DEFLATE if deflate else 0)
    for (x, y), data in tiles.items():
        assert p.tile(1, x, y) == data
    assert p.tile(0, 50, 60) == small[(50, 60)]
    # misses: inside and outside the level's range
    assert p.tile(1, 1001, 2001) is None or (1001, 2001) in tiles
    assert p.tile(1, 999, 1999) is None
    assert p.tile(1, 60000, 60000) is None
    assert p.find(0, 51, 60) is None
    p.close()


def test_lookup_reads_are_few(tmp_path):
    path, tiles, _small, _st = _write(tmp_path)
    p = Pack(path, cache_bytes=1 << 20)
    keys = list(tiles)[:50]
    r0 = p.reads
    for x, y in keys:
        p.tile(1, x, y)
    # one payload read per tile plus at most one directory block read each
    assert p.reads - r0 <= 2 * len(keys)
    r1 = p.reads
    for x, y in keys:
        p.tile(1, x, y)                 # cached
    assert p.reads == r1
    p.close()


def test_cache_budget_and_lru(tmp_path):
    path, tiles, _small, _st = _write(tmp_path)
    p = Pack(path, cache_bytes=2000)
    keys = sorted(tiles)[:200]
    for x, y in keys:
        p.tile(1, x, y)
        assert p.cached_bytes() <= 2000
    last = keys[-1]
    r = p.reads
    p.tile(1, last[0], last[1])         # most recent: still cached
    assert p.reads == r
    p.close()


def test_level_for(tmp_path):
    path, _t, _s, _st = _write(tmp_path)
    p = Pack(path)
    assert p.levels[p.level_for(5)].zoom == 8       # below every level: lowest
    assert p.levels[p.level_for(12.7)].zoom == 8
    assert p.levels[p.level_for(13)].zoom == 13
    assert p.levels[p.level_for(17.5)].zoom == 13
    p.close()


def test_header_checks(tmp_path):
    path, _t, _s, _st = _write(tmp_path)
    raw = bytearray(open(path, "rb").read())
    h, meta = read_meta(path)
    assert h.extent_log2 == 12 and meta["name"] == "Test"
    bad = bytearray(raw)
    bad[0:4] = b"XXXX"
    with pytest.raises(ValueError):
        fmt.Header(bytes(bad[:64]))
    bad = bytearray(raw)
    bad[20] ^= 0xFF                      # bounds byte: checksum no longer matches
    with pytest.raises(ValueError):
        fmt.Header(bytes(bad[:64]))
    bad = bytearray(raw)
    bad[4] = 9                           # version
    with pytest.raises(ValueError):
        fmt.Header(bytes(bad[:64]))


def test_test_pack_opens():
    p = Pack(os.path.join(DATA, "oakham.c7m"))
    assert p.meta["attribution"].endswith("OpenStreetMap contributors")
    assert p.meta["licence"] == "ODbL-1.0"
    assert [lev.zoom for lev in p.levels] == [8, 11, 13, 15]
    n = 0
    for lev_i, lev in enumerate(p.levels):
        for y in range(lev.y0, lev.y1 + 1):
            for x in range(lev.x0, lev.x1 + 1):
                t = p.tile(lev_i, x, y)
                if t is not None:
                    E.decode_tile(t)
                    n += 1
    assert n == sum(lev.count for lev in p.levels)
    p.close()
