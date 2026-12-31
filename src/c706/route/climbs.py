# SPDX-License-Identifier: GPL-3.0-or-later
"""Climbs on a route profile: detection, categories, and where the rider is.

Rules (decision 261228-134258-32-climb-detection-rules; like Garmin ClimbPro's
published ones):

- a climb is at least MIN_LEN (500 m) long with an average grade of at least
  MIN_GRADE (3 %) and a score of at least 1500, score = length (m) x average
  grade (%); the size setting shows climbs from 1500 (all), 3500 (medium) or
  8000 (large);
- candidates run from a low point to the highest point reached before the
  road drops more than max(DIP_MIN, min(DIP_MAX, DIP_FRAC x gain so far))
  below it or stays below it for FLAT_MAX: short dips and flat stretches
  inside a climb are merged into it;
- a candidate starts at the first point from which the average grade to the
  top is at least 3 %, and then where the next TRIM_M first rises by
  TRIM_GRADE (a gentle approach is cut off; the cut-off part is searched for
  an earlier climb of its own); the top is moved back while the last
  END_TRIM_M is flatter than END_TRIM_GRADE;
- max grade: the steepest MAXG_M stretch; category from the score (Cat 4 from
  8000, Cat 3 16000, Cat 2 32000, Cat 1 64000, HC 80000; 0 = no category).

detect(ele, step) works on a smoothed Profile array (route.profile).
"""

MIN_LEN = 500.0
MIN_GRADE = 3.0
MIN_SCORE = 1500.0
SIZES = {"all": 1500.0, "medium": 3500.0, "large": 8000.0}
CAT_SCORES = (8000.0, 16000.0, 32000.0, 64000.0, 80000.0)
DIP_MIN = 10.0
DIP_MAX = 40.0
DIP_FRAC = 0.15
FLAT_MAX = 1000.0
TRIM_M = 200.0
TRIM_GRADE = 1.5
END_TRIM_M = 100.0
END_TRIM_GRADE = 1.0
MAXG_M = 200.0


def category(score):
    c = 0
    for t in CAT_SCORES:
        if score >= t:
            c += 1
    return c


class Climb:
    """start, end (m along the route), gain (m), grade (average %),
    max_grade (%), score, cat; i0, i1 profile sample indices."""

    def __init__(self, start, end, gain, grade, max_grade, cat, i0=0, i1=0):
        self.start = start
        self.end = end
        self.gain = gain
        self.grade = grade
        self.max_grade = max_grade
        self.cat = cat
        self.i0 = i0
        self.i1 = i1

    @property
    def length(self):
        return self.end - self.start

    @property
    def score(self):
        return self.length * self.grade

    def __repr__(self):
        return "<Climb %.0f-%.0f m %.0f m %.1f%% max %.1f%% cat %d>" % (
            self.start, self.end, self.gain, self.grade, self.max_grade, self.cat)


def _avg(e, step, a, b):
    return (e[b] - e[a]) * 100.0 / ((b - a) * step)


def _max_grade(e, step, a, b):
    w = int(MAXG_M / step + 0.5)
    if w < 1:
        w = 1
    if b - a <= w:
        return _avg(e, step, a, b)
    m = -1e9
    for i in range(a, b - w + 1):
        g = e[i + w] - e[i]
        if g > m:
            m = g
    return m * 100.0 / (w * step)


def _evaluate(e, step, lo, hi, out):
    stack = [(lo, hi)]
    w_end = int(END_TRIM_M / step + 0.5) or 1
    w_start = int(TRIM_M / step + 0.5) or 1
    while stack:
        lo, hi = stack.pop()
        if hi - lo < 2:
            continue
        while hi - w_end > lo and _avg(e, step, hi - w_end, hi) < END_TRIM_GRADE:
            hi -= 1
        k = lo
        while k < hi and _avg(e, step, k, hi) < MIN_GRADE:
            k += 1
        while k + w_start < hi and _avg(e, step, k, k + w_start) < TRIM_GRADE:
            k += 1
        if k < hi:
            length = (hi - k) * step
            gain = e[hi] - e[k]
            grade = gain * 100.0 / length
            if length >= MIN_LEN and grade >= MIN_GRADE and length * grade >= MIN_SCORE:
                out.append(Climb(k * step, hi * step, gain, grade, _max_grade(e, step, k, hi),
                                 category(length * grade), k, hi))
                if k - lo >= 2:
                    # the approach that was cut off may hold a climb of its own
                    m = lo
                    for i in range(lo, k):
                        if e[i] > e[m]:
                            m = i
                    low = lo
                    for i in range(lo, m):
                        if e[i] < e[low]:
                            low = i
                    if m > low:
                        stack.append((low, m))


def detect(e, step):
    """Climbs (sorted by start) on elevations e sampled every step metres."""
    n = len(e)
    out = []
    i = 0
    while i < n - 1:
        lo = i
        hi = i
        j = i + 1
        while j < n:
            v = e[j]
            if v > e[hi]:
                hi = j
            elif hi == lo:
                if v <= e[lo]:
                    lo = j
                    hi = j
            else:
                gain = e[hi] - e[lo]
                allow = DIP_FRAC * gain
                if allow > DIP_MAX:
                    allow = DIP_MAX
                if allow < DIP_MIN:
                    allow = DIP_MIN
                if e[hi] - v > allow or (j - hi) * step > FLAT_MAX:
                    break
            j += 1
        if hi > lo:
            _evaluate(e, step, lo, hi, out)
        i = hi if hi > i else n
    out.sort(key=lambda c: c.start)
    return out


def filter_size(climbs, size):
    """Climbs with a score at or above the size setting ('all', 'medium', 'large')."""
    t = SIZES.get(size, MIN_SCORE)
    return [c for c in climbs if c.score >= t - 0.5]


class Tracker:
    """Which climb the rider is on (or comes to next) at a distance along."""

    def __init__(self, climbs, profile):
        self.climbs = climbs
        self.prof = profile
        self.cur = -1        # index of the climb the rider is on, -1 none
        self.next = -1       # index of the next climb ahead, -1 none
        self.along = None

    def update(self, along):
        self.along = along
        cur = -1
        nxt = -1
        cl = self.climbs
        for i in range(len(cl)):
            c = cl[i]
            if c.start <= along <= c.end:
                cur = i
            if c.start > along:
                nxt = i
                break
        self.cur = cur
        self.next = nxt
        return cur

    def to_top(self):
        """(distance m, ascent m, average grade % of the rest) of the current climb."""
        if self.cur < 0 or self.along is None:
            return None
        c = self.climbs[self.cur]
        p = self.prof
        d = c.end - self.along
        if d < 0:
            d = 0.0
        up = p.up_at(c.end) - p.up_at(self.along)
        g = (p.at(c.end) - p.at(self.along)) * 100.0 / d if d > 1.0 else 0.0
        return d, up, g

    def to_next(self):
        """Distance (m) to the start of the next climb, or None."""
        if self.next < 0 or self.along is None:
            return None
        return self.climbs[self.next].start - self.along
