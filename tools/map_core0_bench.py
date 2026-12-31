# SPDX-License-Identifier: GPL-3.0-or-later
"""The core-0 map raster worker on the C706: raw raster times, contention
between the cores, the split-across-cores variant and the UI loop during an
asynchronous MapView render (decision 261230-003452-106).

On the device, from a fresh boot with the app not running:

    python tools/repl_run.py /dev/cu.usbmodem1101 tools/map_core0_bench.py --idle 90

Under the unix port or CPython the worker runs inline (c7map.ASYNC 0), so
only the code paths are exercised:

    build/mpunix/micropython -X heapsize=16M tools/map_core0_bench.py PACK LAT LON ZOOM

Cases per view (VIEWS below, or the one given on the command line), each
printed as one "R {json}" line:

  views     the tile batches MapView makes for a full 320 x 452 canvas
            (416 x 548 with the 48 px margin), heading up
  core1     the batches rendered with c7map.render_tiles on this core (the
            path before the worker), ms
  core0     the same posted to the worker and waited for: worker time and
            wall time, ms; pixel-identical to core1 (CRC of the canvas)
  load      core-1 work alone and while core 0 renders (a Python loop and a
            PSRAM blit loop): how much each slows the other
  split     top half on core 0 and bottom half on core 1 at the same time
            (both clipped), wall ms, and each half alone; CRC against core1
  ui        MapView.render with the worker (the page's path): a 33 ms loop
            of touch-like polls and small draws runs while the canvas
            renders; the longest gap between passes, and the time until the
            new canvas is shown
"""

import gc
import sys

try:
    from time import ticks_us, ticks_diff, sleep_ms
except ImportError:
    import time as _t

    def ticks_us():
        return int(_t.perf_counter() * 1000000)

    def ticks_diff(a, b):
        return a - b

    def sleep_ms(ms):
        _t.sleep(ms / 1000)

MPY = sys.implementation.name == "micropython"
if not MPY:
    import os
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, _root + "/sim/hostmods")
    sys.path.insert(0, _root + "/src")
elif "/" in sys.argv[0] if sys.argv else False:
    sys.path.insert(0, sys.argv[0].rsplit("/", 1)[0] + "/../src")

import json  # noqa: E402

import c7map  # noqa: E402
import gfx  # noqa: E402
from c706.maps.pack import Pack  # noqa: E402
from c706.maps.view import MapView  # noqa: E402

VIEWS = (
    ("Trafalgar z15", 51.5080, -0.1281, 15, 30),
    ("Brighton z14", 50.8225, -0.1372, 14, 0),
    ("Edinburgh z15", 55.9533, -3.1883, 15, 300),
    ("Las Palmas z15", 28.1235, -15.4363, 15, 0),
)
W = 320
H = 452
M = 48


def out(d):
    print("R " + json.dumps(d))


def crc(s):
    import binascii
    return binascii.crc32(s.buffer()) & 0xFFFFFFFF


class Recorder(MapView):
    """A MapView that records its tile batches instead of only drawing them."""

    def __init__(self, *a, **k):
        MapView.__init__(self, *a, **k)
        self.rec = None

    def _flush(self, surf, tiles, org, st, scale_q16, c14, s14):
        if self.rec is not None:
            from array import array
            self.rec.append((list(tiles), array("i", org[:2 * len(tiles)]), st, scale_q16,
                             c14, s14))
        return MapView._flush(self, surf, tiles, org, st, scale_q16, c14, s14)


def batches(mv, lat, lon, z, hd):
    mv.rec = []
    mv.invalidate()
    surf = gfx.Surface(W, H)
    mv.render(surf, 0, 0, W, H, lat, lon, z, heading=hd, labels=0)
    b = mv.rec
    mv.rec = None
    surf.deinit()
    return b


def run_sync(cv, bs, bg):
    cv.clear_clip()
    cv.fill(bg)
    t0 = ticks_us()
    n = 0
    for tiles, org, st, sc, c, s in bs:
        n += max(0, c7map.render_tiles(cv, tiles, org, st, sc, c, s))
    return ticks_diff(ticks_us(), t0), n


def run_async(cv, bs, bg, load=None, sleep=False):
    """Post every batch in turn; load(): core-1 work run while waiting;
    sleep: wait in c7map.wait() (core 1 idle) instead of polling busy().
    Returns (wall us, worker us summed, load iterations)."""
    cv.clear_clip()
    t0 = ticks_us()
    wus = 0
    it = 0
    first = True
    for tiles, org, st, sc, c, s in bs:
        c7map.post(cv, tiles, org, st, sc, c, s, bg if first else -1)
        first = False
        if sleep:
            c7map.wait()
        while c7map.busy():
            if load is not None:
                load()
                it += 1
        c7map.result()
        wus += c7map.job_info()[1]
    return ticks_diff(ticks_us(), t0), wus, it


def py_load():
    x = 0
    for i in range(200):
        x += i * i
    return x


_src = None
_dst = None


def blit_load():
    _dst.blit(_src, 0, 0)


def timed_loop(fn, us):
    t0 = ticks_us()
    n = 0
    while ticks_diff(ticks_us(), t0) < us:
        fn()
        n += 1
    return n


def case_view(mv, name, lat, lon, z, hd, bg):
    global _src, _dst
    gc.collect()
    bs = batches(mv, lat, lon, z, hd)
    ntiles = 0
    for b in bs:
        ntiles += len(b[0])
    cv = gfx.Surface(W + 2 * M, H + 2 * M)
    # warm the tile cache and the code paths
    run_sync(cv, bs, bg)
    t1 = []
    for i in range(3):
        us, nf = run_sync(cv, bs, bg)
        t1.append(us)
    ref = crc(cv)
    out({"case": "core1", "view": name, "batches": len(bs), "tiles": ntiles, "features": nf,
         "ms": [u // 1000 for u in t1]})
    if not hasattr(c7map, "post"):
        cv.deinit()
        return bs
    t0 = []
    for i in range(3):
        wall, wus, it = run_async(cv, bs, bg)
        t0.append((wall // 1000, wus // 1000))
    same = crc(cv) == ref
    tw = []
    for i in range(3):
        wall, wus, it = run_async(cv, bs, bg, sleep=True)
        tw.append((wall // 1000, wus // 1000))
    out({"case": "core0", "view": name, "wall_ms": [a for a, b in t0],
         "worker_ms": [b for a, b in t0], "same_pixels": same,
         "core": c7map.job_info()[2], "stack_free": c7map.job_info()[5],
         "core1_asleep_wall_ms": [a for a, b in tw], "core1_asleep_worker_ms": [b for a, b in tw]})
    # contention: core-1 loads alone and while core 0 renders
    _src = gfx.Surface(W, H)
    _dst = gfx.Surface(W, H)
    for nm, fn in (("python", py_load), ("blit", blit_load)):
        span = t0[-1][0] * 1000 or 100000
        alone = timed_loop(fn, span)
        wall, wus, it = run_async(cv, bs, bg, fn)
        rate_alone = alone * 1000000 // span
        rate_busy = it * 1000000 // max(1, wall)
        out({"case": "load", "view": name, "load": nm, "per_s_alone": rate_alone,
             "per_s_during": rate_busy, "core0_ms": wus // 1000,
             "core0_alone_ms": t0[-1][1]})
    _src.deinit()
    _dst.deinit()
    _src = _dst = None
    # split: top half on core 0, bottom half on core 1
    ch = H + 2 * M
    cw = W + 2 * M
    half = ch // 2
    res = []
    for i in range(3):
        cv.clear_clip()
        cv.fill(bg)
        t = ticks_us()
        for tiles, org, st, sc, c, s in bs:
            cv.set_clip(0, 0, cw, half)
            c7map.post(cv, tiles, org, st, sc, c, s)
            cv.set_clip(0, half, cw, ch - half)
            c7map.render_tiles(cv, tiles, org, st, sc, c, s)
            t_core1 = ticks_us()
            c7map.wait()
            c7map.result()
        wall = ticks_diff(ticks_us(), t)
        res.append((wall // 1000, c7map.job_info()[1] // 1000))
    cv.clear_clip()
    same = crc(cv) == ref
    # each half alone on core 1
    halves = []
    for y0, hh in ((0, half), (half, ch - half)):
        cv.clear_clip()
        cv.fill(bg)
        t = ticks_us()
        for tiles, org, st, sc, c, s in bs:
            cv.set_clip(0, y0, cw, hh)
            c7map.render_tiles(cv, tiles, org, st, sc, c, s)
        halves.append(ticks_diff(ticks_us(), t) // 1000)
    cv.clear_clip()
    out({"case": "split", "view": name, "wall_ms": [a for a, b in res],
         "core0_half_ms": [b for a, b in res], "halves_alone_core1_ms": halves,
         "full_core1_ms": t1[-1] // 1000, "same_pixels": same})
    cv.deinit()
    return bs


def case_ui(mv, name, lat, lon, z, hd):
    """MapView.render on the worker while a 33 ms loop runs (the UI task's
    pattern: poll, then a short sleep)."""
    if not getattr(mv, "async_raster", False):
        return
    surf = gfx.Surface(W, H)
    for rep in range(3):
        mv.invalidate()
        t0 = ticks_us()
        mv.render(surf, 0, 0, W, H, lat, lon, z, heading=hd, labels=8, stale_ok=True)
        t_first = ticks_diff(ticks_us(), t0)
        last = ticks_us()
        gap = 0
        passes = 0
        poll_max = 0
        while True:
            tp = ticks_us()
            done = mv.poll()
            pu = ticks_diff(ticks_us(), tp)
            if pu > poll_max:
                poll_max = pu
            passes += 1
            if done or not mv.pending:
                break
            surf.fill_rect(0, 0, 40, 40, 0)     # a small draw, as a field update
            sleep_ms(8)
            now = ticks_us()
            g = ticks_diff(now, last)
            if g > gap:
                gap = g
            last = now
        tr = ticks_us()
        mv.render(surf, 0, 0, W, H, lat, lon, z, heading=hd, labels=8, stale_ok=True)
        t_show = ticks_diff(ticks_us(), tr)
        total = ticks_diff(ticks_us(), t0)
        out({"case": "ui", "view": name, "first_frame_ms": t_first // 1000,
             "longest_pass_gap_ms": gap // 1000, "longest_poll_ms": poll_max // 1000,
             "passes": passes, "show_ms": t_show // 1000, "total_ms": total // 1000,
             "reused": mv.reused, "labels": mv.labels_placed})
    surf.deinit()


def main(views=VIEWS, paths=None):
    if paths is None:
        try:
            from c706.hal.device import mount_storage
            mount_storage()
        except Exception as e:  # noqa: BLE001 - a bench
            print("mount", e)
        d = "/sd/c706/maps"
        paths = [d + "/gb.c7m", d + "/es-canarias.c7m"]
    packs = [Pack(p) for p in paths]
    mv = Recorder(packs, gfx, c7map, canvas_margin=M, async_raster=False)
    av = MapView(packs, gfx, c7map, canvas_margin=M)
    from c706.maps import style
    bg = style.colour("day", "background")
    out({"case": "start", "async": getattr(c7map, "ASYNC", None), "free": gc.mem_free() if MPY else 0})
    try:
        import c7rt
        out({"case": "heap", "c7rt": c7rt.heap()})
    except (ImportError, AttributeError):
        pass
    for name, lat, lon, z, hd in views:
        case_view(mv, name, lat, lon, z, hd, bg)
    for name, lat, lon, z, hd in views:
        case_ui(av, name, lat, lon, z, hd)
    out({"case": "end"})


if __name__ == "__main__":
    if len(sys.argv) >= 5:
        main(((sys.argv[1], float(sys.argv[2]), float(sys.argv[3]), int(sys.argv[4]), 0),),
             [sys.argv[1]])
    else:
        main()
