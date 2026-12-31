#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Host benchmark of the gfx C core (through sim/hostmods/gfx.py).

    .venv/bin/python tools/gfx_bench.py [--repeat N]

Prints time per call and per pixel touched for typical operations on a
320x480 surface. ctypes adds about 1-2 us per call, which matters only for
the small operations. See docs/design/gfx.md for the numbers and the S3
estimate derived from them.
"""

import array
import math
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "sim", "hostmods"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import gfx  # noqa: E402
from c706 import fonts  # noqa: E402


def painted_count(fn):
    """Pixels an operation changes on a black surface (its 'pixels touched')."""
    s = gfx.Surface(320, 480)
    fn(s)
    b = bytes(s.buffer())
    return sum(1 for i in range(0, len(b), 2) if b[i] or b[i + 1])


def timeit(fn, repeat):
    s = gfx.Surface(320, 480)
    fn(s)                                    # warm up
    best = None
    for _ in range(5):
        t0 = time.perf_counter()
        for _ in range(repeat):
            fn(s)
        dt = (time.perf_counter() - t0) / repeat
        best = dt if best is None else min(best, dt)
    return best


def bench(name, fn, pixels, repeat, overhead):
    best = timeit(fn, repeat)
    us = best * 1e6
    net = max(best - overhead, 0.0)
    ns_px = net * 1e9 / pixels if pixels else 0.0
    sys.stdout.write("%-30s %8.1f us/call %8.1f us net %7d px %7.2f ns/px\n"
                     % (name, us, net * 1e6, pixels, ns_px))
    return name, us, pixels, ns_px


def main():
    repeat = 200
    if "--repeat" in sys.argv:
        repeat = int(sys.argv[sys.argv.index("--repeat") + 1])
    W = 0xFFFF
    num120 = fonts.get("num120")
    ui18 = fonts.get("ui18")
    vals = array.array("h", [int(200 + 150 * math.sin(i * 0.05)) for i in range(600)])
    zones = bytearray((v // 60) % 6 for v in vals)
    pal = array.array("H", [0x8410, 0x3A9F, 0x3DA9, 0xF660, 0xF3C3, 0xD945])
    route = array.array("h")
    for i in range(200):
        t = i / 199.0
        route.extend([int(10 + 300 * t), int(240 + 200 * math.sin(t * 12))])
    lake = array.array("h")
    for i in range(400):
        a = i * 2 * math.pi / 400
        r = 140 + 25 * math.sin(a * 7)
        lake.extend([int(160 + r * math.cos(a)), int(240 + r * math.sin(a))])
    src = gfx.Surface(320, 480)

    cases = [
        ("fill 320x480", lambda s: s.fill(0x1234), 320 * 480),
        ("fill_rect 150x100 (odd x)", lambda s: s.fill_rect(11, 20, 150, 100, W), 150 * 100),
        ("blend_rect 320x480 a=128", lambda s: s.blend_rect(0, 0, 320, 480, W, 128), 320 * 480),
        ("blit 320x480", lambda s: s.blit(src, 0, 0), 320 * 480),
        ("text num120 '12:34'", lambda s: s.text(num120, "12:34", 0, 100, W), None),
        ("text ui18 30 chars", lambda s: s.text(ui18, "Speed 34.6 km/h, HR 152 bpm ok", 0, 10, W), None),
        ("line w1 (Wu) 300x200", lambda s: s.line(10, 10, 310, 210, W), None),
        ("line w3 300x200", lambda s: s.line(10, 10, 310, 210, W, 3), None),
        ("line w6 300x200", lambda s: s.line(10, 10, 310, 210, W, 6), None),
        ("polyline 200 pts w1", lambda s: s.polyline(route, W, 1), None),
        ("polyline 200 pts w4", lambda s: s.polyline(route, W, 4), None),
        ("fill_poly 400 pts", lambda s: s.fill_poly(lake, W), None),
        ("circle r=100 filled", lambda s: s.circle(160, 240, 100, W, True), None),
        ("circle r=100 outline", lambda s: s.circle(160, 240, 100, W), None),
        ("fill_round_rect 300x100 r=16", lambda s: s.fill_round_rect(10, 10, 300, 100, 16, W), None),
        ("graph 300x150 columns", lambda s: s.graph(10, 10, 300, 150, vals, zones, pal, 599, 0, 400, 0), None),
        ("graph 300x150 line", lambda s: s.graph(10, 10, 300, 150, vals, zones, pal, 599, 0, 400, 1), None),
    ]
    sys.stdout.write("libc706gfx: %s\n" % os.path.relpath(gfx._c7lib.LIB_PATH, ROOT))
    # Python + ctypes cost of one call that draws nothing; subtracted as "net".
    overhead = timeit(lambda s: s.fill_rect(0, 0, 0, 0, W), repeat * 10)
    sys.stdout.write("call overhead (empty fill_rect) %.2f us\n" % (overhead * 1e6))
    for name, fn, px in cases:
        if px is None:
            px = painted_count(fn)
        bench(name, fn, px, repeat, overhead)


if __name__ == "__main__":
    main()
