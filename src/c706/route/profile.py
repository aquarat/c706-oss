# SPDX-License-Identifier: GPL-3.0-or-later
"""Elevation profile of a route: resampling, smoothing for road grades,
ascent.

A Profile holds elevations at a fixed distance step (array 'f'), from the
start of the route; at() and up_at() interpolate. The step is chosen so a
route has at most MAX_SAMPLES samples (20 m for routes up to 80 km).

Smoothing (smooth_road): elevations along a road from a DEM carry spikes
and dips where the road leaves the terrain (bridges, cuttings, embankments,
buildings and trees in a surface model) and noise of a few metres. A running
median over MEDIAN_M removes features shorter than about half that window
(short bridges and cuttings); excursions() replaces longer humps and dips
that leave and rejoin the road's level steeper than MAX_GRADE (tunnels,
viaducts) by a straight line; then two passes of a running mean over MEAN_M
smooth the noise; road grades change slowly, so little real detail is lost.
A real ramp steeper than MAX_GRADE that ends in a flat comes out spread
over a longer stretch at a lower grade (same gain). Recorded elevations
(GPX <ele>, FIT altitude) get the same mean but a short median and no
excursion bridging. Measured on the owner's rides in docs/design/dem.md.
"""

from array import array

MAX_SAMPLES = 4000
MIN_STEP = 20.0
MEDIAN_M = {"dem": 200.0, "track": 60.0}
MEAN_M = {"dem": 100.0, "track": 60.0}
MAX_GRADE = {"dem": 0.15}     # tunnels and bridges: excursions() above this grade
EXCURSION_M = 2000.0


def step_for(total_m):
    s = MIN_STEP
    while total_m / s > MAX_SAMPLES - 2:
        s *= 2.0
    return s


def resample(dist, ele, total, step, none=None):
    """Elevations at 0, step, 2 step ... from points at dist[i] (m) with
    ele[i] (m; None or the value `none` when missing). Missing values are
    interpolated linearly, ends held. None when no point has an elevation."""
    n = int(total / step) + 2
    out = array("f", bytearray(4 * n))
    m = len(dist)
    # first point with an elevation
    j = 0
    while j < m and (ele[j] is None or ele[j] == none):
        j += 1
    if j >= m:
        return None
    pd = dist[j]
    pe = ele[j]
    k = 0
    # before the first known point: hold it
    while k < n and k * step <= pd:
        out[k] = pe
        k += 1
    i = j + 1
    while i < m and k < n:
        e = ele[i]
        if e is None or e == none:
            i += 1
            continue
        d = dist[i]
        while k < n and k * step <= d:
            x = k * step
            if d > pd:
                out[k] = pe + (e - pe) * (x - pd) / (d - pd)
            else:
                out[k] = e
            k += 1
        pd = d
        pe = e
        i += 1
    while k < n:
        out[k] = pe
        k += 1
    return out


def median(a, w):
    """Running median of odd window w (shrinking at the ends), new array."""
    n = len(a)
    h = w // 2
    out = array("f", bytearray(4 * n))
    if n <= w:
        for i in range(n):
            out[i] = a[i]
        return out
    for i in range(n):
        # a full window shifted inside at the ends, so a spike in the first
        # or last sample is removed too
        lo = i - h
        if lo < 0:
            lo = 0
        if lo + w > n:
            lo = n - w
        win = list(a[lo:lo + w])
        win.sort()
        out[i] = win[h]
    return out


def mean(a, h):
    """Running mean over i-h..i+h (symmetric, shrinking at the ends)."""
    # direct sums (windows are short): no prefix sums, which lose
    # precision in 32-bit floats over a long route
    n = len(a)
    out = array("f", bytearray(4 * n))
    for i in range(n):
        r = h
        if i < r:
            r = i
        if n - 1 - i < r:
            r = n - 1 - i
        s = 0.0
        for j in range(i - r, i + r + 1):
            s += a[j]
        out[i] = s / (2 * r + 1)
    return out


def excursions(a, step, g, max_m=EXCURSION_M):
    """Bridge humps and dips that no road has (new array): where the
    profile leaves its level steeper than g (a fraction) and comes back,
    within max_m, to a level reachable at grade g from where it left, the
    stretch is replaced by a straight line. That is a tunnel under a ridge
    or a bridge over a valley in a terrain model. A real steep road that
    keeps climbing is not touched (it does not come back)."""
    n = len(a)
    out = array("f", a)
    k = g * step
    mx = int(max_m / step)
    i = 0
    while i < n - 1:
        s = out[i + 1] - out[i]
        if s > k or s < -k:
            sign = 1.0 if s > 0 else -1.0
            j = i + 2
            end = i + mx if i + mx < n else n
            hit = -1
            while j < end:
                dv = out[j] - out[i]
                if dv * sign <= k * (j - i) * 0.5 and (dv if dv > 0 else -dv) <= k * (j - i):
                    hit = j
                    break
                j += 1
            if hit > 0:
                a0 = out[i]
                d = (out[hit] - a0) / (hit - i)
                for m in range(i + 1, hit):
                    out[m] = a0 + d * (m - i)
                i = hit
                continue
        i += 1
    return out


def smooth_road(a, step, kind="dem"):
    """Smoothed copy of a profile sampled every `step` m (kind 'dem' or 'track')."""
    w = int(MEDIAN_M[kind] / step + 0.5)
    if w % 2 == 0:
        w += 1
    if w >= 3:
        a = median(a, w)
    g = MAX_GRADE.get(kind)
    if g:
        a = excursions(a, step, g)
    h = int(MEAN_M[kind] / step / 2 + 0.5)
    if h >= 1:
        a = mean(a, h)
        a = mean(a, h)
    return a


def ascent(a, hyst=0.0):
    """(ascent, descent) in m, counting changes beyond hyst."""
    up = 0.0
    down = 0.0
    if not len(a):
        return 0.0, 0.0
    ref = a[0]
    for i in range(1, len(a)):
        v = a[i]
        if v >= ref + hyst:
            up += v - ref
            ref = v
        elif v <= ref - hyst:
            down += ref - v
            ref = v
    return up, down


class Profile:
    """ele: array('f') every `step` m from the start; total: route length (m)."""

    def __init__(self, ele, step, total):
        self.ele = ele
        self.step = step
        self.total = total
        self.n = len(ele)
        cu = array("f", bytearray(4 * self.n))
        s = 0.0
        lo = hi = ele[0] if self.n else 0.0
        for i in range(1, self.n):
            d = ele[i] - ele[i - 1]
            if d > 0:
                s += d
            cu[i] = s
            if ele[i] < lo:
                lo = ele[i]
            if ele[i] > hi:
                hi = ele[i]
        self.cum_up = cu
        self.lo = lo
        self.hi = hi

    def _interp(self, arr, d):
        if self.n == 0:
            return None
        x = d / self.step
        if x <= 0:
            return arr[0]
        i = int(x)
        if i >= self.n - 1:
            return arr[self.n - 1]
        f = x - i
        return arr[i] + (arr[i + 1] - arr[i]) * f

    def at(self, d):
        """Elevation (m) at distance d (m) along the route."""
        return self._interp(self.ele, d)

    def up_at(self, d):
        """Ascent (m) from the start to distance d."""
        return self._interp(self.cum_up, d)

    def ascent_total(self):
        return self.cum_up[self.n - 1] if self.n else 0.0

    def grade(self, d0, d1):
        """Average grade (%) between two distances."""
        if d1 <= d0:
            return 0.0
        return (self.at(d1) - self.at(d0)) * 100.0 / (d1 - d0)
