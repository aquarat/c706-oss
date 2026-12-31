# SPDX-License-Identifier: GPL-3.0-or-later
"""A route found on the device as the app's active route (docs/design/
routing.md, "Destinations, re-routing, crow-flies").

ComputedRoute has the members of nav.ActiveRoute (matcher, path, profile,
climbs, tracker, total, along, state), built from a c706.routing.router.Route
in memory: nothing is written to the routes folder (decision
261230-134000-128). It also carries the route's turn cues and the line's
world points, which a re-route or a re-join reads.

The route's points are Z21 world units; c706.routing.line.geometry() gives
the matcher its local metric plane and the distances along the line.

Runs on MicroPython 1.29 and CPython 3.11+.
"""

from c706.route import climbs as CL
from c706.route import profile as PR
from c706.route.matcher import Matcher
from c706.route.nav import ActiveRoute
from c706.routing.line import Line, geometry

class ComputedRoute(ActiveRoute):
    """A found route, ready to be the app's active route. route: a
    routing.router.Route; cues: its cues (routing.cues.make), placed here."""

    computed = True

    def __init__(self, route, name, size="all", rid="dest", cues=None, summary=None):
        self.id = rid
        self.meta = {}
        self.name = name
        pts = route.pts
        n = len(pts) // 2
        self.n = n
        x, y, d, loc = geometry(pts)
        self.total = d[n - 1] if n else 0.0
        self.matcher = Matcher(None, None, None, xy=(x, y, d, loc))
        self.line = Line(pts, d, n)
        self.end = (pts[2 * n - 2], pts[2 * n - 1]) if n else None
        self.path = None
        try:
            from c706.maps.overlay import Path
            p = Path()
            p.extend_world(pts)
            self.path = p
        except ImportError:
            pass
        self.marks = None
        self.summary = summary
        self.join_d = None             # a detour: metres along the route where it joins
        self.profile = None
        self.all_climbs = []
        ln = route.length_dm / 10.0
        sp = summary.profile if summary is not None else None
        if sp is not None and self.total > 0 and ln > 0 and sp.n >= 2:
            # the summary's profile (the preview's), not smoothed a second
            # time (0.5 s on the C706 for 13 km). Its samples follow the
            # edges' stored lengths; the matcher follows the line: the step
            # is scaled so both end together.
            step = sp.step * (self.total / ln)
            self.profile = PR.Profile(sp.ele, step, self.total)
            self.all_climbs = CL.detect(sp.ele, step)
        # (a way back has no summary: its profile is not shown anywhere)
        self.cues = []
        if cues is not None:
            from c706.routing import cues as CU
            self.cues = CU.place(cues, d)
        self.set_size(size)
