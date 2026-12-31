# SPDX-License-Identifier: GPL-3.0-or-later
"""Cost of the map label pass (docs/design/map-labels.md).

    build/mpunix/micropython -X heapsize=16M tools/label_bench.py [PACK [LAT LON]]
    .venv/bin/python tools/label_bench.py [PACK [LAT LON]]

Renders a 320 x 452 MapView with a 48 px canvas margin (as the map page)
at zooms 13..17, north up and heading up (30 degrees), a grid of 3 x 3
centres 300 m apart around LAT, LON (default Oakham, the test pack), each
view three times with labels off and three times on (cap 8), with a warm
tile cache. Prints per zoom the median of: the full canvas render without
labels, with labels, and the label pass alone (MapView.label_us: place and
draw, after collection), the candidates the C collector returned and the
labels placed. Then "RESULT {json}". Runs under the MicroPython unix port
(built-in gfx and c7map) or CPython (host twins).
"""

import json
import os
import sys

MPY = sys.implementation.name == "micropython"
if MPY:
    _here = sys.argv[0].rsplit("/", 1)[0] if "/" in sys.argv[0] else "."
    ROOT = _here + "/.."
else:
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, ROOT + "/sim/hostmods")
sys.path.insert(0, ROOT + "/src")

import time  # noqa: E402

import c7map  # noqa: E402
import gfx  # noqa: E402
from c706.maps.pack import Pack  # noqa: E402
from c706.maps.view import MapView  # noqa: E402


def us():
    if MPY:
        return time.ticks_us()
    return int(time.perf_counter() * 1000000)


def med(v):
    v = sorted(v)
    return v[len(v) // 2] if v else 0


def main():
    args = sys.argv[1:]
    pack = args[0] if args else ROOT + "/tests/data/maps/oakham.c7m"
    lat0 = float(args[1]) if len(args) > 2 else 52.6705
    lon0 = float(args[2]) if len(args) > 2 else -0.7270
    p = Pack(pack)
    mv = MapView([p], gfx, c7map, canvas_margin=48)
    s = gfx.Surface(320, 452)
    res = {}
    for z in (13, 14, 15, 16, 17):
        off = []
        on = []
        lab = []
        cand = []
        placed = []
        for heading in (None, 30.0):
            for i in range(9):
                lat = lat0 + (i // 3 - 1) * 0.0027
                lon = lon0 + (i % 3 - 1) * 0.0044
                mv.render(s, 0, 0, 320, 452, lat, lon, z, heading=heading)   # warm the cache
                for labels in (0, 8):
                    for _ in range(3):
                        mv.invalidate()
                        t0 = us()
                        mv.render(s, 0, 0, 320, 452, lat, lon, z, heading=heading,
                                  labels=labels)
                        dt = us() - t0
                        if labels:
                            on.append(dt)
                            lab.append(mv.label_us)
                            cand.append(mv._lab.collected)
                            placed.append(mv.labels_placed)
                        else:
                            off.append(dt)
        r = {"render_us": med(off), "render_labels_us": med(on), "label_pass_us": med(lab),
             "candidates": med(cand), "candidates_max": max(cand), "placed": med(placed)}
        res["z%d" % z] = r
        print("z%d: render %d us, with labels %d us, label pass %d us; candidates %d (max %d),"
              " placed %d" % (z, r["render_us"], r["render_labels_us"], r["label_pass_us"],
                              r["candidates"], r["candidates_max"], r["placed"]))
    print("RESULT " + json.dumps(res))
    p.close()


main()
