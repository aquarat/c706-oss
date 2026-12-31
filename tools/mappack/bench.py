# SPDX-License-Identifier: GPL-3.0-or-later
"""Time full map redraws (320x452) over a grid of view centres in a pack.

    .venv/bin/python tools/mappack/bench.py pack.c7m [--zooms 10,12,13,14,15,16,17] [--grid 5]
        [--heading 30]
    .venv/bin/python tools/mappack/bench.py pack.c7m --view LAT,LON,ZOOM[,HEADING]

For every zoom: median and maximum host time of MapView.render with a warm
tile cache (decode + draw only) and with a cold cache (plus file reads),
tiles, features and points per view. Device estimates are in
docs/design/maps.md ("Performance").

--view renders one view once, for instruction counts:
    valgrind --tool=callgrind --toggle-collect=c7map_render \\
        .venv/bin/python tools/mappack/bench.py bristol.c7m --view 51.4545,-2.5879,15
"""

import argparse
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import preview  # noqa: E402


def run(pack_path, zooms, grid, heading=None, w=320, h=452, out=sys.stdout):
    gfx, c7map, Pack, MapView = preview.setup()
    pack = Pack(pack_path, cache_bytes=4 << 20)
    surf = gfx.Surface(w, h)
    mv = MapView([pack], gfx, c7map)
    b = pack.bounds
    res = {}
    for z in zooms:
        warm = []
        cold = []
        pts = []
        feats = []
        tiles = []
        for i in range(grid):
            for j in range(grid):
                lon = b[0] + (b[2] - b[0]) * (i + 0.5) / grid
                lat = b[1] + (b[3] - b[1]) * (j + 0.5) / grid
                pack._cache = {}
                pack._cached = 0
                t0 = time.perf_counter()
                mv.render(surf, 0, 0, w, h, lat, lon, z, heading=heading)
                cold.append((time.perf_counter() - t0) * 1000.0)
                t0 = time.perf_counter()
                mv.render(surf, 0, 0, w, h, lat, lon, z, heading=heading)
                warm.append((time.perf_counter() - t0) * 1000.0)
                st = c7map.stats()
                pts.append(st[2])
                feats.append(st[1])
                tiles.append(mv.tiles_drawn)
        warm.sort()
        cold.sort()
        n = len(warm)
        r = {"warm_med": warm[n // 2], "warm_max": warm[-1], "cold_med": cold[n // 2],
             "cold_max": cold[-1], "pts_max": max(pts), "pts_med": sorted(pts)[n // 2],
             "feat_max": max(feats), "tiles_max": max(tiles)}
        res[z] = r
        out.write("z%-5s warm %6.2f / %6.2f ms  cold %6.2f / %6.2f ms  (median / max)  "
                  "tiles <= %d, features <= %d, points med %d max %d\n" % (
                      z, r["warm_med"], r["warm_max"], r["cold_med"], r["cold_max"],
                      r["tiles_max"], r["feat_max"], r["pts_med"], r["pts_max"]))
    pack.close()
    return res


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("pack")
    ap.add_argument("--zooms", default="10,11,12,13,14,15,16,17")
    ap.add_argument("--grid", type=int, default=5)
    ap.add_argument("--heading", type=float, default=None)
    ap.add_argument("--view", default=None, help="LAT,LON,ZOOM[,HEADING]: render one view once")
    a = ap.parse_args(argv)
    if a.view:
        v = [float(x) for x in a.view.split(",")]
        preview.render(a.pack, v[0], v[1], v[2], heading=v[3] if len(v) > 3 else None, repeat=1)
        return 0
    zooms = [float(z) for z in a.zooms.split(",")]
    run(a.pack, zooms, a.grid, a.heading)
    return 0


if __name__ == "__main__":
    sys.exit(main())
