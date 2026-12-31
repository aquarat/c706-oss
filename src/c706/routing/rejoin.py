# SPDX-License-Identifier: GPL-3.0-or-later
"""Targets for getting back onto a route the rider has left (docs/design/
routing.md, "Re-routing"; owner, 2026-12-30).

targets(router, line, along) gives the search its ends: points of the
route from BACK_M behind where the rider left it to AHEAD_M ahead, every
STEP_M (at most MAX_TARGETS), each snapped to the network and given the
cost of the route still to ride from it to the end of that window. The
search then picks the cheapest way to the window's end: riding back is
chosen only when it is cheaper than any way forward, and the route is never
cut short beyond the window (it never skips further ahead by itself).

`line` is anything with point_at(metres) -> world (x, y) and total (metres):
c706.routing.line.Line.

Runs on MicroPython 1.29 and CPython 3.11+.
"""

AHEAD_M = 3000.0
BACK_M = 200.0
STEP_M = 150.0
MAX_TARGETS = 30
SNAP_TOL_M = 30.0              # a route point further from the network is no target
# The heuristic aims at the window's end, which is a lower bound for every
# target only unweighted: with the usual weight the first target reached
# wins, and that is the one behind the rider. A re-join is a small search,
# so it runs unweighted first (Router.epsilons = EPSILONS).
EPSILONS = (1.0, 1.5)


def targets(router, line, along, ahead=AHEAD_M, back=BACK_M, step=STEP_M,
            max_targets=MAX_TARGETS, tol=SNAP_TOL_M):
    """-> ([(Snap, extra cost dm)], aim (x, y), [metres along the route of
    each target]). Empty when no point of the window lies on the network."""
    total = line.total
    d0 = along - back
    if d0 < 0.0:
        d0 = 0.0
    d1 = along + ahead
    if d1 > total:
        d1 = total
    n = int((d1 - d0) / step) + 1
    if n > max_targets:
        n = max_targets
    if n < 2:
        n = 2
    out = []
    ds = []
    seen = {}
    for i in range(n):
        # the window's end is always a target
        d = d1 - (d1 - d0) * i / (n - 1)
        x, y = line.point_at(d)
        s = router.snap(x, y, tol, False)
        if s is None or s.dist_m > tol:
            continue
        key = (s.tx, s.ty, s.edge, int(s.frac * 64))
        if key in seen:
            continue
        seen[key] = True
        out.append((s, int((d1 - d) * 10.0)))
        ds.append(d)
    return out, line.point_at(d1), ds
