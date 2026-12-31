# SPDX-License-Identifier: GPL-3.0-or-later
"""Cut the neighbours' roads near a country's border out of their extracts,
for the routing pack's margin (docs/design/routing.md, "Margins"; decision
261230-230000-190).

    .venv/bin/python tools/routepack/margin.py plan countries.json --out DIR [--km 12]

countries.json: {"de": {"poly": "de.poly", "pbf": "germany-261229.osm.pbf",
"box": [5.85, 47.25, 15.05, 55.1]}, ...}, the boundary polygons being
Geofabrik's (`<extract>.poly`, the outline the extract was cut with). For
every country C and every other country N whose polygon holds part of the
strip within --km of C's outline, the plan names one box: the cells of that
strip that lie in N, and C's own box over them. It writes one osmium
extract config per N (DIR/margin-N.json), so each neighbour's extract is
read once for all the countries around it:

    osmium extract -c DIR/margin-N.json -s complete_ways N.osm.pbf

giving DIR/C-from-N.osm.pbf. The routing builder takes these with --margin
and keeps of them only the ways that start within about one zoom-12 cell
(6 km) of the country's own ways (build.py, MARGIN_ZOOM). The boxes only
make the files the builder reads small.
"""

import argparse
import json
import math
import os
import sys

CELL = 0.05                   # degrees: the strip's cells
STEP_KM = 1.0                 # boundary points this far apart


def read_poly(path):
    """[(ring points [(lon, lat)], hole)] of an osmosis .poly file."""
    rings = []
    with open(path) as f:
        lines = [ln.strip() for ln in f]
    i = 1                          # the first line is the name
    while i < len(lines):
        name = lines[i]
        i += 1
        if name == "END" or not name:
            continue
        pts = []
        while i < len(lines) and lines[i] != "END":
            v = lines[i].split()
            if len(v) >= 2:
                pts.append((float(v[0]), float(v[1])))
            i += 1
        i += 1
        if len(pts) >= 3:
            rings.append((pts, name.startswith("!")))
    return rings


def inside(rings, lon, lat):
    """Point in the polygon (even-odd over all rings: outer rings and holes)."""
    c = False
    for pts, _hole in rings:
        n = len(pts)
        j = n - 1
        for k in range(n):
            xi, yi = pts[k]
            xj, yj = pts[j]
            if (yi > lat) != (yj > lat):
                x = xi + (lat - yi) * (xj - xi) / (yj - yi)
                if x > lon:
                    c = not c
            j = k
    return c


def bbox_of(rings):
    xs = [p[0] for r, _ in rings for p in r]
    ys = [p[1] for r, _ in rings for p in r]
    return (min(xs), min(ys), max(xs), max(ys))


def strip_cells(rings, km):
    """Cells (i, j) of CELL degrees within about km of the outline."""
    cells = set()
    for pts, _hole in rings:
        n = len(pts)
        for k in range(n):
            x0, y0 = pts[k]
            x1, y1 = pts[(k + 1) % n]
            kx = 111.32 * math.cos(math.radians((y0 + y1) / 2.0))
            d = math.hypot((x1 - x0) * kx, (y1 - y0) * 111.32)
            m = max(1, int(d / STEP_KM))
            for s in range(m + 1):
                x = x0 + (x1 - x0) * s / m
                y = y0 + (y1 - y0) * s / m
                rx = int(math.ceil(km / (kx * CELL))) if kx > 0 else 1
                ry = int(math.ceil(km / (111.32 * CELL)))
                ci = int(math.floor(x / CELL))
                cj = int(math.floor(y / CELL))
                for di in range(-rx, rx + 1):
                    for dj in range(-ry, ry + 1):
                        cells.add((ci + di, cj + dj))
    return cells


def plan(countries, out_dir, km=12.0, log=print):
    """-> {neighbour: [(country, box)]}; writes the osmium configs."""
    polys = {}
    for cc, c in countries.items():
        polys[cc] = read_poly(c["poly"])
    boxes = dict((cc, bbox_of(r)) for cc, r in polys.items())
    out = {}
    for cc, c in sorted(countries.items()):
        box = c["box"]
        got = {}                       # neighbour -> [min lon, min lat, max lon, max lat]
        for ci, cj in strip_cells(polys[cc], km):
            lon = (ci + 0.5) * CELL
            lat = (cj + 0.5) * CELL
            if not (box[0] <= lon <= box[2] and box[1] <= lat <= box[3]):
                continue
            if inside(polys[cc], lon, lat):
                continue
            for nn, nb in boxes.items():
                if nn == cc or not (nb[0] <= lon <= nb[2] and nb[1] <= lat <= nb[3]):
                    continue
                if not inside(polys[nn], lon, lat):
                    continue
                g = got.get(nn)
                if g is None:
                    got[nn] = [lon, lat, lon, lat]
                else:
                    g[0] = min(g[0], lon)
                    g[1] = min(g[1], lat)
                    g[2] = max(g[2], lon)
                    g[3] = max(g[3], lat)
        h = CELL
        for nn in sorted(got):
            g = got[nn]
            b = (round(max(box[0], g[0] - h), 3), round(max(box[1], g[1] - h), 3),
                 round(min(box[2], g[2] + h), 3), round(min(box[3], g[3] + h), 3))
            out.setdefault(nn, []).append((cc, b))
            if log:
                log("%s from %s: %s" % (cc, nn, b))
    os.makedirs(out_dir, exist_ok=True)
    for nn, lst in out.items():
        cfg = {"directory": out_dir, "extracts": [
            {"output": "%s-from-%s.osm.pbf" % (cc, nn), "output_format": "pbf",
             "bbox": list(b)} for cc, b in lst]}
        with open(os.path.join(out_dir, "margin-%s.json" % nn), "w") as f:
            json.dump(cfg, f, indent=1)
    with open(os.path.join(out_dir, "plan.json"), "w") as f:
        json.dump(dict((nn, [[cc, list(b)] for cc, b in lst]) for nn, lst in out.items()), f,
                  indent=1, sort_keys=True)
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("plan")
    p.add_argument("countries")
    p.add_argument("--out", required=True)
    p.add_argument("--km", type=float, default=12.0)
    a = ap.parse_args(argv)
    with open(a.countries) as f:
        countries = json.load(f)
    plan(countries, a.out, a.km)
    return 0


if __name__ == "__main__":
    sys.exit(main())
