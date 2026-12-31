# SPDX-License-Identifier: GPL-3.0-or-later
"""Draw found routes over a map pack with the host build of the device's
map renderer, to PNG.

    .venv/bin/python tools/routepack/preview.py map.c7m net.c7n -o out.png \
        --from "Limehouse Basin" --to "Victoria Park, Hackney" \
        [--prefs paths=2,gravel=2] [--other big=0] [--size 640x640] [--theme day]

--from / --to: a name from bench.PLACES or LAT,LON. The route under --prefs
(changes to the default settings: key=0|1|2 for None / Less / More) is drawn
in the map's route colour (magenta); --other draws a second route, under
other settings, in the track colour (blue).
"""

import argparse
import math
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(_HERE))
for p in (_HERE, os.path.join(REPO, "src"), os.path.join(REPO, "sim", "hostmods"), REPO):
    if p not in sys.path:
        sys.path.insert(0, p)

import bench  # noqa: E402
from c706.maps import proj  # noqa: E402
from c706.routing import profile  # noqa: E402
from c706.routing.pack import NetPack  # noqa: E402


def place(s):
    if s in bench.PLACES:
        return bench.PLACES[s]
    v = s.split(",")
    return float(v[0]), float(v[1])


def prefs(s):
    out = dict(profile.DEFAULT)
    if s:
        for part in s.split(","):
            k, v = part.split("=")
            out[k] = int(v)
    return profile.check(out)


def draw(map_path, routes, out, size=(640, 640), theme="day", labels=8):
    """routes: one or two Route objects (the first magenta, the second blue)."""
    import gfx
    import c7map
    from c706.maps.overlay import Path
    from c706.maps.pack import Pack
    from c706.maps.view import MapView
    from sim import png

    xs = []
    ys = []
    paths = []
    for r in routes:
        p = Path()
        for i in range(len(r.pts) // 2):
            p.append_world(r.pts[2 * i], r.pts[2 * i + 1])
            xs.append(r.pts[2 * i])
            ys.append(r.pts[2 * i + 1])
        paths.append(p)
    w, h = size
    ext = max((max(xs) - min(xs)) / float(w - 60), (max(ys) - min(ys)) / float(h - 60), 1.0)
    zoom = min(17.0, 21.0 - math.log(ext, 2))
    lat, lon = proj.latlon((min(xs) + max(xs)) // 2, (min(ys) + max(ys)) // 2)
    pack = Pack(map_path, cache_bytes=8 << 20)
    surf = gfx.Surface(w, h)
    mv = MapView([pack], gfx, c7map)
    mv.render(surf, 0, 0, w, h, lat, lon, zoom, route=paths[0],
              track=paths[1] if len(paths) > 1 else None, theme=theme, labels=labels)
    png.save(out, surf.buffer(), surf.width, surf.height)
    pack.close()
    return zoom


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("map")
    ap.add_argument("net")
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--from", dest="src", required=True)
    ap.add_argument("--to", dest="dst", required=True)
    ap.add_argument("--prefs", default="")
    ap.add_argument("--other", default=None)
    ap.add_argument("--size", default="640x640")
    ap.add_argument("--theme", default="day")
    a = ap.parse_args(argv)
    net = NetPack(a.net)
    routes = []
    for spec in (a.prefs, a.other):
        if spec is None:
            continue
        r = bench.search(net, place(a.src), place(a.dst), 64 * bench.MIB, prefs=prefs(spec))
        if not r["ok"]:
            sys.stderr.write("no route: %s\n" % r["reason"])
            return 1
        s = r["summary"]
        print("%s: %.1f km, %d min; %s; %s" % (spec or "default", s.length_m / 1000.0,
                                               int(s.seconds / 60 + 0.5), bench.fmt_kinds(s),
                                               "; ".join(s.notes()) or "no notes"))
        routes.append(r["route"])
    w, h = (int(v) for v in a.size.split("x"))
    z = draw(a.map, routes, a.out, (w, h), a.theme)
    print("%s: zoom %.2f" % (a.out, z))
    net.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
