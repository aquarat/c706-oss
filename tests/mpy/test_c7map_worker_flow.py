# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for the c7map raster worker API (decision 261230-003452-106):
run by tests/test_build_mpunix.py under the unix port (plain asserts, no
pytest). The unix port has no worker task: post() renders at once
(c7map.ASYNC 0), busy() is never true and result() hands the count back
once. The device's asynchronous path is covered by tests/test_map_core0.py
(a fake worker) and measured on the C706 (tools/map_core0_bench.py).
Also runs on CPython with the host twin (sim/hostmods/c7map.py)."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")
if sys.implementation.name != "micropython" and _root + "/sim/hostmods" not in sys.path:
    sys.path.append(_root + "/sim/hostmods")

PACK = _root + "/tests/data/maps/oakham.c7m"


def _batches():
    import gfx
    import c7map
    from c706.maps.pack import Pack
    from c706.maps.view import MapView
    from array import array
    mv = MapView([Pack(PACK)], gfx, c7map, canvas_margin=48, async_raster=False)
    rec = []
    orig = mv._flush

    def flush(surf, tiles, org, st, sc, c, s):
        rec.append((list(tiles), array("i", org[:2 * len(tiles)]), st, sc, c, s))
        return orig(surf, tiles, org, st, sc, c, s)
    mv._flush = flush
    mv.render(gfx.Surface(320, 452), 0, 0, 320, 452, 526705000, -7270000, 15, heading=30.0)
    assert rec
    return rec


def test_post_renders_like_render_tiles():
    import gfx
    import c7map
    bs = _batches()
    a = gfx.Surface(416, 548)
    b = gfx.Surface(416, 548)
    a.fill(0x1234)
    n = 0
    for tiles, org, st, sc, c, s in bs:
        n += c7map.render_tiles(a, tiles, org, st, sc, c, s)
    first = True
    m = 0
    for tiles, org, st, sc, c, s in bs:
        c7map.post(b, tiles, org, st, sc, c, s, 0x1234 if first else -1)
        first = False
        assert c7map.wait(1000)
        assert not c7map.busy()
        rc = c7map.result()
        assert rc is not None and rc > 0
        assert c7map.result() is None          # handed back once
        m += rc
        info = c7map.job_info()
        assert info[0] == rc and len(info) == 6
    assert m == n
    assert bytes(a.buffer()) == bytes(b.buffer())


def test_post_honours_the_clip_and_checks_arguments():
    import gfx
    import c7map
    from array import array
    bs = _batches()
    tiles, org, st, sc, c, s = bs[0]
    a = gfx.Surface(416, 548)
    a.set_clip(0, 0, 416, 100)
    c7map.post(a, tiles, org, st, sc, c, s, 0x00F8)
    c7map.wait()
    c7map.result()
    a.clear_clip()
    assert a.pixel(10, 300) == 0             # below the clip: untouched
    try:
        c7map.post(a, [None] * 33, array("i", [0] * 66), st, sc, c, s)
        raise AssertionError("too many tiles accepted")
    except ValueError:
        pass
    assert c7map.result() is None
    c7map.cancel()                           # nothing running: no effect
    assert c7map.wait(0)
    assert c7map.ASYNC in (0, 1)
