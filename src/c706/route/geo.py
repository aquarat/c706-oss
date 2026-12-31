# SPDX-License-Identifier: GPL-3.0-or-later
"""Coordinates for routes.

Positions are integers in 1e-7 degrees (as Gnss.lat_e7 / lon_e7 and the .c7r
PNTS records), so the device's 32-bit floats never hold a whole latitude.
Distances use a local equirectangular projection around an origin: the
integer difference to the origin is exact and is scaled by a float, which
keeps metre precision on MicroPython (float32) anywhere within a few hundred
km of the origin. Segment lengths along a route are computed the same way per
segment (error under 0.1 % for segments under a few km).
"""

import math

M_PER_E7 = 0.0111319491   # metres per 1e-7 degree of latitude (WGS84 mean)


def parse_e7(s):
    """Decimal degrees text ("52.6675", "-0.72012344") -> int 1e-7 degrees,
    exactly (no float). Raises ValueError for anything else."""
    s = s.strip()
    neg = False
    if s.startswith("-"):
        neg = True
        s = s[1:]
    elif s.startswith("+"):
        s = s[1:]
    if not s or s == ".":
        # an empty or missing coordinate is no position, not 0 degrees
        # (external review 261230 finding 16b)
        raise ValueError("no number")
    if "e" in s or "E" in s:
        v = float(("-" if neg else "") + s)
        return int(round(v * 1e7))
    i = s.find(".")
    if i < 0:
        whole = int(s) if s else 0
        frac = 0
    else:
        whole = int(s[:i]) if i > 0 else 0
        f = s[i + 1:]
        if f and not f.isdigit():
            raise ValueError("bad number")
        f7 = (f + "0000000")[:7]
        frac = int(f7) if f7 else 0
        if len(f) > 7 and f[7] >= "5":
            frac += 1
    v = whole * 10000000 + frac
    return -v if neg else v


class Local:
    """Local metric projection around (lat0_e7, lon0_e7): xy(lat, lon) in m,
    x east, y north."""

    def __init__(self, lat0_e7, lon0_e7):
        self.lat0 = lat0_e7
        self.lon0 = lon0_e7
        self.ky = M_PER_E7
        self.kx = M_PER_E7 * math.cos(lat0_e7 * 1e-7 * math.pi / 180.0)

    def x(self, lon_e7):
        return (lon_e7 - self.lon0) * self.kx

    def y(self, lat_e7):
        return (lat_e7 - self.lat0) * self.ky


def seg_m(lat1, lon1, lat2, lon2):
    """Distance in metres between two close points in 1e-7 degrees."""
    c = math.cos((lat1 + lat2) * 0.5e-7 * math.pi / 180.0)
    dy = (lat2 - lat1) * M_PER_E7
    dx = (lon2 - lon1) * M_PER_E7 * c
    return math.sqrt(dx * dx + dy * dy)


def bearing(dx, dy):
    """Compass bearing in degrees (0 north, 90 east) of a vector (x east, y north)."""
    b = math.atan2(dx, dy) * 180.0 / math.pi
    return b + 360.0 if b < 0 else b


def angle_diff(a, b):
    """Absolute difference of two bearings, 0..180."""
    d = abs(a - b) % 360.0
    return 360.0 - d if d > 180.0 else d
