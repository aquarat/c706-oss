# SPDX-License-Identifier: GPL-3.0-or-later
"""What the route preview shows for a found route: length, estimated time,
the share of each road type and surface, the climb, the elevation profile
and the notes about ways the rider's settings avoid (docs/design/routing.md,
"Preview").

Elevation comes from the routing pack's node elevations (node_profile), so
a preview needs no DEM pack; a pack built without a DEM gives no profile.

Runs on MicroPython 1.29 and CPython 3.11+.
"""

from c706.route import profile as PR
from c706.routing import fmt as F
from c706.routing import profile

KINDS = ("bigger roads", "small roads", "cycle lanes", "tow paths", "paths", "on foot",
         "ferry")
SURFACES = ("paved", "rough", "gravel", "off-road")
NOTE_MIN_M = 20.0              # shorter stretches are not worth a note
END_GAP_M = 30.0               # a route that ends further than this from its destination says so


class Summary:
    def __init__(self):
        self.length_m = 0.0
        self.seconds = 0.0
        self.kinds = {}            # kind -> m
        self.surfaces = {}         # surface -> m
        self.avoided = {}          # preference key -> m used although set to None
                                   # (profile.GUESS: roads probably unpaved, gravel None)
        self.start_gap_m = 0.0     # the route starts this far from the start asked for
        self.end_gap_m = 0.0       # the route ends this far from the destination
                                   # (a place reached on foot from the nearest road)
        self.steps_m = 0.0         # m of steps (the bicycle is carried)
        self.ferry_m = 0.0         # m by ferry
        self.ascent_m = None       # None: no elevation data
        self.profile = None        # c706.route.profile.Profile or None

    def share(self, kind):
        """Percentage of the route on `kind` (a name in KINDS or SURFACES)."""
        if self.length_m <= 0:
            return 0.0
        v = self.kinds.get(kind)
        if v is None:
            v = self.surfaces.get(kind, 0.0)
        return 100.0 * v / self.length_m

    def notes(self):
        """Plain lines for the preview, e.g. 'Uses 300 m of bigger roads'."""
        out = []
        for k in profile.PREFS:
            m = self.avoided.get(k, 0.0)
            if m >= NOTE_MIN_M:
                out.append("Uses %s of %s" % (fmt_m(m), profile.PREF_NOUNS[k]))
        m = self.avoided.get(profile.GUESS, 0.0)
        if m >= NOTE_MIN_M:
            out.append("%s may be unpaved" % fmt_m(m))
        m = self.kinds.get("on foot", 0.0)
        if m >= NOTE_MIN_M:
            out.append("%s on foot" % fmt_m(m))
        if self.start_gap_m >= END_GAP_M:
            out.append("Starts %s away" % fmt_m(self.start_gap_m))
        if self.end_gap_m >= END_GAP_M:
            out.append("Ends %s from the destination" % fmt_m(self.end_gap_m))
        if self.steps_m > 0:
            out.append("Includes steps")
        if self.ferry_m > 0:
            out.append("Includes a ferry")
        return out


def fmt_m(m):
    if m < 1000:
        return "%d m" % (int(m / 10.0 + 0.5) * 10)
    return "%.1f km" % (m / 1000.0)


def node_profile(route):
    """Profile from the elevations of the nodes the route passes, smoothed
    as a DEM profile is; None when the pack has no elevations."""
    total = route.length_dm / 10.0
    if total <= 0 or len(route.node_d) < 2:
        return None
    step = PR.step_for(total)
    dist = [d / 10.0 for d in route.node_d]
    raw = PR.resample(dist, route.node_e, total, step)
    if raw is None:
        return None
    return PR.Profile(PR.smooth_road(raw, step, "dem"), step, total)


def summarise(route, prefs, speed_kmh=profile.SPEED_KMH):
    """speed_kmh: the rider's average (profile.speed_kmh of the ride
    history's), for the estimated time."""
    s = Summary()
    prefs = profile.check(prefs)
    guess = bool(getattr(route, "surf_guess", False))
    s.end_gap_m = getattr(route, "end_gap_m", 0.0) or 0.0
    s.start_gap_m = getattr(route, "start_gap_m", 0.0) or 0.0
    # a route has a few dozen different attr words: metres per word first
    by = {}
    e_attr = route.e_attr
    e_len = route.e_len
    for i in range(len(e_attr)):
        a = e_attr[i] & F.COST_MASK
        by[a] = by.get(a, 0) + e_len[i]
    for a in by:
        m = by[a] / 10.0
        s.length_m += m
        k = profile.kind(a)
        s.kinds[k] = s.kinds.get(k, 0.0) + m
        sf = SURFACES[(a >> F.SURF_SHIFT) & 3]
        s.surfaces[sf] = s.surfaces.get(sf, 0.0) + m
        if (a & F.CLS_MASK) == F.CLS_STEPS:
            s.steps_m += m
        elif (a & F.CLS_MASK) == F.CLS_FERRY:
            s.ferry_m += m
        for p in profile.avoided(a, prefs, guess):
            s.avoided[p] = s.avoided.get(p, 0.0) + m
        s.seconds += profile.seconds(a, m, speed_kmh)
    s.profile = node_profile(route)
    if s.profile is not None:
        s.ascent_m = s.profile.ascent_total()
    return s
