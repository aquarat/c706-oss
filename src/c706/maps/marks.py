# SPDX-License-Identifier: GPL-3.0-or-later
"""Marked points drawn over the map: the waypoints that came with the loaded
route (GPX <wpt>, FIT course points that are not turns; .c7r WPTS) and,
later, the rider's own POIs (docs/design/map-labels.md, "User POIs").

    m = Marks()
    m.add(lat_e7, lon_e7, kind, "Cafe stop")     # kind: FIT course_point type
    mv.render(..., marks=m)

A mark is a symbol disc over the route line (an overlay, like the position
arrow, drawn on every map frame); its name is a label of the label pass
(top priority, under the route, beside the disc). The rider's own POIs
(c706.maps.userpois, up to 500) are Marks too, but drawn by the label pass
only (render(..., pois=)), so they cost nothing per frame.

Runs on MicroPython 1.29 and CPython 3.11+.
"""

from array import array

from c706.maps import proj

MAX_MARKS = 64


class Marks:
    def __init__(self, cap=MAX_MARKS):
        self.cap = cap
        self.x = array("i")       # Z21 world units
        self.y = array("i")
        self.kind = bytearray()
        self.names = []

    def __len__(self):
        return len(self.names)

    def add(self, lat, lon, kind=0, name=""):
        """lat / lon: 1e-7 degree ints (or float degrees). False when full."""
        if len(self.names) >= self.cap:
            return False
        x, y = proj.world(lat, lon)
        self.x.append(x)
        self.y.append(y)
        self.kind.append(kind & 255)
        self.names.append(name or "")
        return True
