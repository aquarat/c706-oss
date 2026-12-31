# SPDX-License-Identifier: GPL-3.0-or-later
"""Render a view of a region pack to PNG with the host build of the C core
(the same c7map renderer as the device), and time it.

    .venv/bin/python tools/mappack/preview.py pack.c7m -o view.png \
        --lat 52.66 --lon -0.62 --zoom 15 [--heading 40] [--theme night] \
        [--size 320x452] [--repeat 5]
"""

import argparse
import os
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(_HERE))
for p in (os.path.join(REPO, "src"), os.path.join(REPO, "sim", "hostmods"), REPO):
    if p not in sys.path:
        sys.path.insert(0, p)


def setup():
    """Import the host modules; returns (gfx, c7map, Pack, MapView)."""
    import gfx
    import c7map
    from c706.maps.pack import Pack
    from c706.maps.view import MapView
    return gfx, c7map, Pack, MapView


def save_png(path, surface):
    from sim import png
    png.save(path, surface.buffer(), surface.width, surface.height)


def render(pack_path, lat, lon, zoom, w=320, h=452, heading=None, theme="day", route=None,
           track=None, repeat=1, cold=True):
    """-> (surface, best ms, stats dict). cold: drop the tile cache before each run."""
    gfx, c7map, Pack, MapView = setup()
    pack = Pack(pack_path)
    surf = gfx.Surface(w, h)
    mv = MapView([pack], gfx, c7map)
    best = None
    for _ in range(repeat):
        if cold:
            pack._cache = {}
            pack._cached = 0
        t0 = time.perf_counter()
        mv.render(surf, 0, 0, w, h, lat, lon, zoom, heading=heading, route=route,
                  track=track, theme=theme)
        dt = (time.perf_counter() - t0) * 1000.0
        best = dt if best is None or dt < best else best
    st = {"tiles": mv.tiles_drawn, "features": mv.features, "loaded": pack.loaded_bytes,
          "c7": c7map.stats()}
    pack.close()
    return surf, best, st


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("pack")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--lat", type=float, required=True)
    ap.add_argument("--lon", type=float, required=True)
    ap.add_argument("--zoom", type=float, default=15)
    ap.add_argument("--heading", type=float, default=None)
    ap.add_argument("--theme", default="day")
    ap.add_argument("--size", default="320x452")
    ap.add_argument("--repeat", type=int, default=1)
    a = ap.parse_args(argv)
    w, h = (int(v) for v in a.size.split("x"))
    surf, ms, st = render(a.pack, a.lat, a.lon, a.zoom, w, h, a.heading, a.theme,
                          repeat=a.repeat)
    save_png(a.out, surf)
    print("%s: %.2f ms, %d tiles, %d features, %d bytes loaded" % (
        a.out, ms, st["tiles"], st["features"], st["loaded"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
