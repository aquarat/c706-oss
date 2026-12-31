# SPDX-License-Identifier: GPL-3.0-or-later
"""Climb detection on synthetic profiles: thresholds (500 m, 3 %, score
1500), merging across short dips and flats, splitting at real descents,
cutting a gentle approach (and finding an earlier climb in it), categories,
size filter, the tracker along a route, and the live climb without a route."""

from array import array

import test_route_helpers as H

from c706.route import climbs as CL, profile as PR
from c706.route.live import LiveClimb

STEP = 20.0


def prof(spec, base=100.0, step=STEP):
    f = H.profile_fn(spec, base)
    total = sum(s[0] for s in spec)
    n = int(total / step) + 1
    return array("f", [f(i * step) for i in range(n)])


def det(spec):
    return CL.detect(prof(spec), STEP)


def test_thresholds():
    assert det([(1000, 0), (500, 3.2), (1000, 0)])[0].length == 500
    assert det([(1000, 0), (440, 5), (1000, 0)]) == []          # too short
    assert det([(1000, 0), (2000, 2.5), (1000, 0)]) == []       # too gentle
    c = det([(1000, 0), (600, 3.0), (1000, 0)])                 # score 1800
    assert len(c) == 1 and abs(c[0].grade - 3.0) < 0.05 and abs(c[0].start - 1000) <= STEP


def test_merge_across_short_dip_and_flat():
    c = det([(500, 0), (2000, 6), (300, -2), (2000, 6), (1000, 0)])
    assert len(c) == 1 and abs(c[0].length - 4300) <= 2 * STEP
    c = det([(500, 0), (1500, 6), (800, 0), (1500, 6), (1000, 0)])   # flat 800 m: merged
    assert len(c) == 1


def test_split_at_real_descent_or_long_flat():
    c = det([(500, 0), (2000, 6), (800, -6), (2000, 6), (1000, 0)])   # 48 m down
    assert len(c) == 2
    c = det([(500, 0), (1500, 6), (1500, 0), (1500, 6), (1000, 0)])   # 1.5 km flat
    assert len(c) == 2


def test_gentle_approach_is_cut_and_searched():
    # 600 m at 4 %, 900 m flat, 5 km at 2 %, then 1.5 km at 7 %
    c = det([(500, 0), (600, 4), (900, 0), (5000, 2), (1500, 7), (1000, 0)])
    assert len(c) >= 2
    first, last = c[0], c[-1]
    assert abs(first.start - 500) <= 2 * STEP and abs(first.gain - 24) < 2
    # the 2 % drag and the steep part are one climb (as ClimbPro), ending at the top
    assert last.grade >= 3.0 and abs(last.end - 8500) <= 2 * STEP and last.start > first.end


def test_max_grade_and_category():
    c = det([(1000, 0), (3000, 5), (400, 12), (3000, 5), (1000, 0)])[0]
    assert 11.0 < c.max_grade <= 12.2
    assert CL.category(1500) == 0 and CL.category(8000) == 1 and CL.category(20000) == 2
    assert CL.category(40000) == 3 and CL.category(70000) == 4 and CL.category(90000) == 5
    big = det([(1000, 0), (10000, 7), (1000, 0)])[0]
    assert big.cat == 4                         # 70000: Cat 1


def test_size_filter():
    # scores 1800, 5000, 12000, separated by real descents
    cl = det([(500, 0), (600, 3), (600, -5), (1000, 5), (600, -5), (2000, 6), (1000, 0)])
    scores = [round(c.score) for c in cl]
    assert len(cl) == 3, scores
    assert len(CL.filter_size(cl, "all")) == 3
    assert len(CL.filter_size(cl, "medium")) == 2
    assert len(CL.filter_size(cl, "large")) == 1


def test_descent_only_and_flat_routes():
    assert det([(3000, -6), (3000, 0)]) == []
    assert det([(5000, 0)]) == []


def test_smoothing_keeps_climbs_and_removes_spikes():
    e = prof([(1000, 0), (3000, 6), (1000, 0)])
    noisy = array("f", e)
    for i in range(0, len(noisy), 7):
        noisy[i] += 4.0 if (i // 7) % 2 else -4.0
    for i in range(30, 35):                     # a 100 m hump of 60 m (a short tunnel)
        noisy[i] += 60.0
    sm = PR.smooth_road(noisy, STEP, "dem")
    c = CL.detect(sm, STEP)
    assert len(c) == 1 and abs(c[0].gain - 180) < 8 and abs(c[0].length - 3000) < 300
    up, _ = PR.ascent(sm)
    assert abs(up - 180) < 15


def test_excursions_bridge_tunnels_and_viaducts():
    e = prof([(1000, 0), (2000, 5), (1000, 0)])
    t = array("f", e)
    for i in range(70, 90):            # a 400 m tunnel under a 120 m ridge, climbing
        t[i] += 120.0
    for i in range(160, 175):          # a 300 m viaduct over an 80 m valley
        t[i] -= 80.0
    out = PR.excursions(t, STEP, 0.15)
    assert max(abs(out[i] - e[i]) for i in range(len(e))) < 1.0
    g = prof([(500, 0), (2000, 12.0), (500, 0)])       # a real 12 % road: untouched
    assert list(PR.excursions(g, STEP, 0.15)) == list(g)
    up = prof([(500, 0), (300, 20.0), (1500, 0)])      # a real 20 % ramp: same gain
    o = PR.excursions(up, STEP, 0.15)
    assert abs(o[-1] - up[-1]) < 0.01 and abs(max(o) - max(up)) < 0.01


def test_tracker():
    e = prof(H.SPEC)
    p = PR.Profile(e, STEP, (len(e) - 1) * STEP)
    cl = CL.detect(e, STEP)
    assert len(cl) == 2
    t = CL.Tracker(cl, p)
    assert t.update(500) == -1 and t.next == 0 and abs(t.to_next() - (cl[0].start - 500)) < 1
    assert t.update(3000) == 0
    d, up, g = t.to_top()
    assert abs(d - (cl[0].end - 3000)) < 1 and abs(up - d * 0.06) < 3 and abs(g - 6.0) < 0.3
    assert t.update(5500) == -1 and t.next == 1
    t.update(cl[1].start + 100)
    assert t.cur == 1
    t.update(20000)
    assert t.cur == -1 and t.next == -1 and t.to_next() is None


def test_live_climb():
    lv = LiveClimb()
    f = H.profile_fn([(1000, 0), (1500, 6), (300, 0), (1000, -6), (500, 0)])
    on_at = None
    off_at = None
    d = 0.0
    while d < 4300:
        lv.feed(d, f(d))
        if lv.on and on_at is None:
            on_at = d
        if on_at is not None and not lv.on and off_at is None:
            off_at = d
        if 2000 < d < 2100:
            assert lv.on and 50 < lv.gain() < 70 and 5.0 < lv.grade() < 6.5
            assert abs(lv.length() - (d - 1000)) < 250
        d += 7.0                                  # 25 km/h at 1 Hz
    assert on_at is not None and 1100 < on_at < 1400
    assert off_at is not None and lv.last is not None
    ln, gain, g = lv.last
    assert abs(gain - 90) < 8 and 4.5 < g < 6.5
    lv.feed(10.0, 100.0)                          # distance reset: a new ride
    assert not lv.on
