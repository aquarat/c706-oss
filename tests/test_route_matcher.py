# SPDX-License-Identifier: GPL-3.0-or-later
"""Progress along a route: out-and-back, loops, figure-of-eight, leaving
and rejoining (ahead, behind, on the other leg), starting mid-route, GNSS
noise, a GNSS gap, and the cost per fix."""

from array import array
import math
import random
import time

import test_route_helpers as H

from c706.route import geo
from c706.route.matcher import Matcher


def matcher(segs, spacing=10.0):
    pts = H.walk(segs, spacing=spacing)
    d = H.cumdist(pts)
    m = Matcher(array("i", [p[0] for p in pts]), array("i", [p[1] for p in pts]),
                array("i", [int(x * 10 + 0.5) for x in d]))
    return m, pts, d


def ride(m, path, noise=0.0, seed=1, speed=8.0, acc=5.0, every=None):
    """Feed fixes along path (points ~speed m apart); returns [(along, state)]."""
    rng = random.Random(seed)
    kx = H.M_PER_E7 * math.cos(math.radians(path[0][0] * 1e-7))
    out = []
    for i in range(len(path)):
        la, lo = path[i]
        j = i + 1 if i + 1 < len(path) else i
        k = i if j != i else i - 1
        dy = (path[j][0] - path[k][0]) * H.M_PER_E7
        dx = (path[j][1] - path[k][1]) * kx
        hd = geo.bearing(dx, dy)
        if noise:
            la += int(rng.gauss(0, noise) / H.M_PER_E7)
            lo += int(rng.gauss(0, noise) / kx)
        m.update(la, lo, hd, speed, acc)
        out.append((m.along, m.state))
        if every is not None:
            every(i, m)
    return out


def test_out_and_back_follows_the_way_back():
    m, pts, d = matcher([(90, 3000), ("arc", 90, 180, 15), (270, 3000)])
    total = d[-1]
    path = H.walk([(90, 3000), ("arc", 90, 180, 15), (270, 3000)], spacing=8.0)
    res = ride(m, path, noise=4.0)
    al = [a for a, s in res if a is not None]
    assert res[-1][1] == "on" and abs(res[-1][0] - total) < 30
    # never jumps between legs: progress only grows (bar GNSS jitter)
    for i in range(1, len(al)):
        assert al[i] >= al[i - 1] - 15, (i, al[i - 1], al[i])
    # 1 km before the end (on the way back, 2 km from the start)
    i = len(path) - int(1000 / 8)
    assert abs(res[i][0] - (total - 1000)) < 30


def test_loop_start_and_end():
    m, pts, d = matcher([("arc", 0, 359.9, 800)])
    path = H.walk([("arc", 0, 359.9, 800)], spacing=8.0)
    res = ride(m, path, noise=3.0)
    assert res[2][0] < 40                       # starts at the start, not at the end
    assert abs(res[-1][0] - d[-1]) < 30


def test_figure_of_eight():
    segs = [("arc", 0, 360, 600), ("arc", 0, -360, 600)]
    m, pts, d = matcher(segs)
    path = H.walk(segs, spacing=8.0)
    res = ride(m, path, noise=3.0)
    half = len(path) // 2
    assert abs(res[half][0] - d[-1] / 2) < 40   # through the crossing on the first lap
    assert abs(res[-1][0] - d[-1]) < 40
    al = [a for a, s in res if a is not None]
    assert all(al[i] >= al[i - 1] - 15 for i in range(1, len(al)))


def test_leave_and_rejoin_ahead():
    m, pts, d = matcher([(90, 6000)])
    path = H.walk([(90, 2000), (0, 300), (90, 1500), (180, 300), (90, 2500)], spacing=8.0)
    states = ride(m, path, noise=2.0)
    i_off = int((2000 + 300) / 8)               # at the far side of the detour
    assert states[i_off][1] == "off" and abs(states[i_off][0] - 2000) < 60
    i_back = int((2000 + 300 + 1500 + 300 + 100) / 8)
    assert states[i_back][1] == "on" and abs(states[i_back][0] - 3600) < 60
    assert abs(m.off_m - 0) < 10
    assert abs(states[-1][0] - 6000) < 30


def test_rejoin_behind_after_turning_back():
    m, pts, d = matcher([(90, 4000)])
    path = H.walk([(90, 3000), (0, 200), (270, 1500), (180, 200), (90, 2500)], spacing=8.0)
    res = ride(m, path)
    i = int((3000 + 200 + 1500 + 200 + 80) / 8)  # back on the route at 1.5 km
    assert res[i][1] == "on" and abs(res[i][0] - 1580) < 60


def test_start_mid_route_and_heading_picks_the_leg():
    segs = [(90, 3000), ("arc", 90, 180, 5), (270, 3000)]   # legs 10 m apart
    m, pts, d = matcher(segs)
    total = d[-1]
    # join the return leg 1 km from the start, riding west: progress is on the way back
    start = H.walk([(90, 1000)])[-1]
    path = H.walk([(270, 500)], start=start, spacing=8.0)
    res = ride(m, path)
    assert res[-1][1] == "on" and abs(res[-1][0] - (total - 500)) < 40
    # riding east from the same place: the outbound leg
    m2, _p, _d = matcher(segs)
    res = ride(m2, H.walk([(90, 500)], start=start, spacing=8.0))
    assert abs(res[-1][0] - 1500) < 40


def test_gnss_gap_resumes_further_on():
    m, pts, d = matcher([(90, 5000)])
    path = H.walk([(90, 5000)], spacing=8.0)
    ride(m, path[:100])
    assert abs(m.along - 800) < 20
    ride(m, path[400:])                          # 2.4 km later (a tunnel)
    assert m.state == "on" and abs(m.along - d[-1]) < 20


def test_noise_does_not_fall_off():
    m, pts, d = matcher([("arc", 0, 180, 400), (180, 2000), ("arc", 180, -90, 100), (90, 2000)])
    path = H.walk([("arc", 0, 180, 400), (180, 2000), ("arc", 180, -90, 100), (90, 2000)],
                  spacing=8.0)
    res = ride(m, path, noise=8.0, acc=10.0)
    assert sum(1 for a, s in res[5:] if s != "on") == 0


def test_cost_per_fix():
    # 120 km of winding road, about 12,000 points
    segs = []
    for k in range(60):
        segs.append(("arc", (k * 37) % 360, 90 if k % 2 else -90, 300))
        segs.append(((k * 37 + 90) % 360, 1500))
    m, pts, d = matcher(segs)
    path = H.walk(segs, spacing=8.0)[:3000]
    m.checks = 0
    t0 = time.perf_counter()
    ride(m, path, noise=4.0)
    dt = (time.perf_counter() - t0) / len(path)
    per_fix = m.checks / len(path)
    assert per_fix < 80, per_fix
    assert dt < 0.002, dt
    print("matcher: %d points, %.1f segment checks and %.0f us per fix (CPython)" % (
        len(pts), per_fix, dt * 1e6))
