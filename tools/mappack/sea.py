# SPDX-License-Identifier: GPL-3.0-or-later
"""Sea areas for the region pack builder, from the OSM-derived water polygons
of https://osmdata.openstreetmap.de/ (water-polygons-split-4326: the sea
between the coastlines, split into a grid of pieces with a slight overlap;
ODbL, (c) OpenStreetMap contributors).

    feats = sea.read_shp("water_polygons.shp", bbox=(-8.7, 49.8, 1.8, 60.9))

Pure Python ESRI shapefile reading (polygon records only), so the builder
needs no GDAL. Records are filtered by their bounding box; rings come back
in world coordinates [0, 1) as builder Features of class SEA (outer rings
first, each followed by the holes it contains: islands).
"""

import os
import struct
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

import geom as G  # noqa: E402

SHAPE_POLYGON = 5


def read_records(path, bbox=None):
    """Yield (record number, [ring, ...]) of the polygon records whose box
    meets bbox (min_lon, min_lat, max_lon, max_lat); rings as lists of (lon,
    lat), closing point dropped."""
    with open(path, "rb") as f:
        head = f.read(100)
        if len(head) != 100 or struct.unpack(">i", head[:4])[0] != 9994:
            raise ValueError("not a shapefile: " + path)
        file_len = struct.unpack(">i", head[24:28])[0] * 2
        pos = 100
        while pos + 8 <= file_len:
            f.seek(pos)
            rh = f.read(8)
            if len(rh) < 8:
                break
            recno, clen = struct.unpack(">ii", rh)
            clen *= 2
            pos += 8 + clen
            hdr = f.read(44)
            if len(hdr) < 4:
                break
            stype = struct.unpack("<i", hdr[:4])[0]
            if stype != SHAPE_POLYGON:
                continue
            x0, y0, x1, y1 = struct.unpack("<4d", hdr[4:36])
            if bbox is not None and (x1 < bbox[0] or x0 > bbox[2] or y1 < bbox[1] or
                                     y0 > bbox[3]):
                continue
            nparts, npts = struct.unpack("<ii", hdr[36:44])
            parts = struct.unpack("<%di" % nparts, f.read(4 * nparts))
            raw = f.read(16 * npts)
            xy = struct.unpack("<%dd" % (2 * npts), raw)
            rings = []
            for i in range(nparts):
                a = parts[i]
                b = parts[i + 1] if i + 1 < nparts else npts
                r = [(xy[2 * j], xy[2 * j + 1]) for j in range(a, b)]
                if len(r) > 1 and r[0] == r[-1]:
                    r.pop()
                if len(r) >= 3:
                    rings.append(r)
            if rings:
                yield recno, rings


def _area_ll(r):
    """Signed area in lon/lat, y up (positive = counter-clockwise)."""
    s = 0.0
    n = len(r)
    for i in range(n):
        x0, y0 = r[i]
        x1, y1 = r[(i + 1) % n]
        s += x0 * y1 - x1 * y0
    return s / 2.0


def _inside(pt, ring):
    x, y = pt
    c = False
    n = len(ring)
    j = n - 1
    for i in range(n):
        xi, yi = ring[i]
        xj, yj = ring[j]
        if (yi > y) != (yj > y) and x < (xj - xi) * (y - yi) / (yj - yi) + xi:
            c = not c
        j = i
    return c


def polygons(rings):
    """Group a record's rings into polygons [outer, hole, ...]: in a
    shapefile outer rings run clockwise (y up) and holes counter-clockwise;
    each hole goes to the first outer ring containing its first point."""
    outers = [r for r in rings if _area_ll(r) < 0]
    holes = [r for r in rings if _area_ll(r) >= 0]
    if not outers:                     # wrongly wound data: largest ring is the outer
        rings = sorted(rings, key=lambda r: -abs(_area_ll(r)))
        outers = rings[:1]
        holes = rings[1:]
    polys = [[o] for o in outers]
    for h in holes:
        for p in polys:
            if len(polys) == 1 or _inside(h[0], p[0]):
                p.append(h)
                break
    return polys


def read_shp(path, bbox=None, cls=None):
    """-> list of builder Features (build.Feature) of the sea polygons
    meeting bbox. cls: the class id to give them (default classes.SEA_ID)."""
    import build as B
    import classes as C
    if cls is None:
        cls = C.SEA_ID
    feats = []
    for recno, rings in read_records(path, bbox):
        for k, poly in enumerate(polygons(rings)):
            wr = [[G.lonlat_to_world(lon, lat) for lon, lat in r] for r in poly]
            feats.append(B.Feature((2, recno * 64 + k), cls, C.AREA, {}, wr))
    return feats
