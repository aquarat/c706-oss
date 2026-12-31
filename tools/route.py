#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Route files on the host: the same converter the device runs.

    .venv/bin/python tools/route.py convert ride.gpx -o ride.c7r [--dem DIR_OR_C7D ...] [--name N]
    .venv/bin/python tools/route.py info ride.c7r
    .venv/bin/python tools/route.py profile ride.c7r -o profile.png    (needs the host gfx build)

convert: GPX or FIT course -> .c7r (src/c706/route/convert.py), elevation
from the file or, when it has none, from DEM packs (.c7d files or folders of
them). info: META, totals and the climb list. The phone app's encoder is
checked against this output (tests/test_route_c7r.py fixture).
"""

import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, os.path.join(ROOT, "src"))

from c706.route import c7r, convert as CV  # noqa: E402


def open_dem(paths):
    from c706.dem.pack import DemPack, DemSet
    packs = []
    for p in paths or ():
        if os.path.isdir(p):
            packs.extend(DemSet.open_dir(p).packs)
        else:
            packs.append(DemPack(p))
    return DemSet(packs) if packs else None


def cmd_convert(a):
    dem = open_dem(a.dem)
    out = a.out or os.path.splitext(a.src)[0] + ".c7r"
    c = CV.Converter(a.src, dem, a.name)
    for _p in c.steps():
        pass
    c7r.write(out + ".tmp", c.rd)
    os.replace(out + ".tmp", out)
    m = c.rd.meta
    print("%s: %d -> %d points, %.1f km, ascent %d m (elevation: %s), %d climbs" % (
        out, c.raw_points, c.rd.n, m["distance_m"] / 1000.0, m["ascent_m"], m["elevation"],
        len(c.rd.climbs)))
    return 0


def cmd_info(a):
    rd = c7r.read(a.file)
    for k in sorted(rd.meta):
        print("%-14s %s" % (k, rd.meta[k]))
    print("points         %d" % rd.n)
    for i, c in enumerate(rd.climbs):
        s = rd.dist[c[0]] / 10.0
        e = rd.dist[c[1]] / 10.0
        print("Climb %d: %.2f-%.2f km, %.1f km, +%.0f m, %.1f %% (max %.1f %%) %s" % (
            i + 1, s / 1000, e / 1000, (e - s) / 1000, c[2] / 10.0, c[3] / 10.0, c[4] / 10.0,
            c7r.CAT_NAMES[c[5]] if c[5] < len(c7r.CAT_NAMES) else ""))
    return 0


def cmd_profile(a):
    sys.path.insert(0, os.path.join(ROOT, "sim", "hostmods"))
    import gfx
    from PIL import Image
    from c706.route.nav import ActiveRoute
    from c706.ui import route_view as RV
    from c706.ui import theme as T
    rd = c7r.read(a.file)
    ar = ActiveRoute("x", rd)
    if ar.profile is None:
        print("no elevation in %s" % a.file)
        return 1
    s = gfx.Surface(a.width, a.height)
    th = T.get("day")
    s.fill(th.bg)
    RV.draw_profile(s, RV.palette(th), ar.profile, 0.0, ar.total, 0, 0, a.width, a.height,
                    ar.climbs)
    img = Image.frombuffer("RGB", (a.width, a.height), bytes(s.buffer()), "raw", "BGR;16", 0, 1)
    img.save(a.out)
    print(a.out)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("convert")
    p.add_argument("src")
    p.add_argument("-o", "--out")
    p.add_argument("--dem", action="append", help=".c7d file or folder (repeatable)")
    p.add_argument("--name")
    p.set_defaults(f=cmd_convert)
    p = sub.add_parser("info")
    p.add_argument("file")
    p.set_defaults(f=cmd_info)
    p = sub.add_parser("profile")
    p.add_argument("file")
    p.add_argument("-o", "--out", required=True)
    p.add_argument("--width", type=int, default=800)
    p.add_argument("--height", type=int, default=200)
    p.set_defaults(f=cmd_profile)
    a = ap.parse_args(argv)
    return a.f(a)


if __name__ == "__main__":
    sys.exit(main())
