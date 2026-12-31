# SPDX-License-Identifier: GPL-3.0-or-later
"""A route's line in the two coordinate systems the firmware uses
(docs/design/routing.md, "Search" and "Re-routing").

A found route's points are Z21 world units (c706.maps.proj). The route
matcher works in a local metric plane around an origin in 1e-7 degrees
(c706.route.geo.Local), where the rider's fixes are projected, so
geometry() turns world units into that plane: east is linear in world x;
north is integrated segment by segment with the cosine of the latitude at
the segment's middle, which keeps metre precision with 32-bit floats (a
whole latitude never goes through a float).

Line gives a point at a distance along such a line (the re-join targets,
the straight line of crow-flies guidance).

Runs on MicroPython 1.29 and CPython 3.11+.
"""

import math
from array import array

from c706.maps import proj
from c706.route import geo

EARTH_M = 40075016.686
M_PER_DEG = 111319.491
_RAD = math.pi / 180.0


def lat_e7(wy):
    """Latitude in 1e-7 degrees of world y, to one unit (bisection on the
    exact forward projection)."""
    lo = -850000000
    hi = 850000000
    while lo < hi:
        mid = (lo + hi) // 2
        if proj.world_y_e7(mid) > wy:
            lo = mid + 1                 # y grows southwards: mid is too far south
        else:
            hi = mid
    return lo


def lon_e7(wx):
    """Longitude in 1e-7 degrees of world x (integers only)."""
    return (wx * 360 * proj.E7 + proj.WORLD // 2) // proj.WORLD - 180 * proj.E7


def latlon_e7(wx, wy):
    return lat_e7(wy), lon_e7(wx)


def geometry(pts):
    """pts: world x, y values -> (x, y, d, local): metres east and north of
    the first point in its geo.Local plane, and metres along the line."""
    n = len(pts) // 2
    la0 = lat_e7(pts[1])
    lo0 = lon_e7(pts[0])
    loc = geo.Local(la0, lo0)
    x = array("f", bytearray(4 * n))
    y = array("f", bytearray(4 * n))
    d = array("f", bytearray(4 * n))
    kx = 360.0 * proj.E7 / proj.WORLD * loc.kx       # metres east per world unit
    k = EARTH_M / proj.WORLD                         # metres per world unit at the equator
    lat0 = la0 * 1e-7
    x0 = pts[0]
    px = x0
    py = pts[1]
    ym = 0.0
    dist = 0.0
    cos = math.cos
    sqrt = math.sqrt
    for i in range(1, n):
        wx = pts[2 * i]
        wy = pts[2 * i + 1]
        dyw = py - wy                                # north positive
        c = cos((lat0 + ym / M_PER_DEG) * _RAD)
        # the cosine half way along the segment
        c = cos((lat0 + (ym + dyw * k * c * 0.5) / M_PER_DEG) * _RAD)
        dy = dyw * k * c
        dx = (wx - px) * k * c
        dist += sqrt(dx * dx + dy * dy)
        ym += dy
        x[i] = (wx - x0) * kx
        y[i] = ym
        d[i] = dist
        px = wx
        py = wy
    return x, y, d, loc


class Line:
    """World points with their distance along: pts (x, y values; an array
    or maps.overlay.Points) and d (metres, one per point)."""

    def __init__(self, pts, d, n=None):
        self.pts = pts
        self.d = d
        self.n = n if n is not None else len(d)
        self.total = d[self.n - 1] if self.n else 0.0

    def index_at(self, v):
        """The last point at or before v metres."""
        d = self.d
        lo = 0
        hi = self.n - 1
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if d[mid] <= v:
                lo = mid
            else:
                hi = mid - 1
        return lo

    def point_at(self, v):
        """World (x, y) at v metres along (clamped to the line)."""
        if v <= 0.0 or self.n < 2:
            return self.pts[0], self.pts[1]
        if v >= self.total:
            return self.pts[2 * self.n - 2], self.pts[2 * self.n - 1]
        i = self.index_at(v)
        p = self.pts
        d = self.d
        seg = d[i + 1] - d[i]
        t = (v - d[i]) / seg if seg > 0 else 0.0
        return (int(p[2 * i] + (p[2 * i + 2] - p[2 * i]) * t),
                int(p[2 * i + 1] + (p[2 * i + 3] - p[2 * i + 1]) * t))
