# SPDX-License-Identifier: GPL-3.0-or-later
"""The current climb without a route: from the altitude (barometric when the
nRF delivers it) and the distance ridden, once a second.

Without a route nothing is known about what lies ahead, so there is no
distance or ascent "to the top": only how far and how high the climb has
gone so far, its average grade and the current grade (docs/design/routes.md).

Rules: a climb starts when the altitude is START_GAIN above the lowest point
of the last LOOKBACK_M ridden, at an average grade of START_GRADE or more
over at least START_LEN; it runs from that low point. It ends when the
altitude drops more than max(END_DROP_MIN, min(END_DROP_MAX, 0.15 x gain))
below its highest point, or after FLAT_M without a new high. The last
finished climb stays available (last_*) for the climb field.
"""

from array import array

START_GAIN = 8.0
START_GRADE = 3.0
START_LEN = 150.0
LOOKBACK_M = 1000.0
SAMPLE_M = 20.0
END_DROP_MIN = 8.0
END_DROP_MAX = 30.0
FLAT_M = 500.0
ALPHA = 0.3            # altitude smoothing per second


class LiveClimb:
    def __init__(self):
        n = int(LOOKBACK_M / SAMPLE_M) + 1
        self._d = array("f", bytearray(4 * n))
        self._a = array("f", bytearray(4 * n))
        self._n = n
        self.reset()

    def reset(self):
        self._k = 0           # samples stored
        self._i = 0           # next ring slot
        self._last_d = None
        self.alt = None
        self.on = False
        self.start_d = self.start_alt = 0.0
        self.top_d = self.top_alt = 0.0
        self.d = 0.0
        self.last = None      # (length m, gain m, grade %) of the last finished climb

    def feed(self, dist, alt):
        """dist: metres ridden (ride distance), alt: metres; either may be None."""
        if dist is None or alt is None:
            return
        if self.alt is None:
            self.alt = float(alt)
        else:
            self.alt += ALPHA * (alt - self.alt)
        a = self.alt
        self.d = dist
        if self._last_d is None or dist - self._last_d >= SAMPLE_M or dist < self._last_d:
            if self._last_d is not None and dist < self._last_d:
                self._k = 0           # distance reset (new ride)
                self._i = 0
                self.on = False
            self._d[self._i] = dist
            self._a[self._i] = a
            self._i = (self._i + 1) % self._n
            if self._k < self._n:
                self._k += 1
            self._last_d = dist
        if self.on:
            if a > self.top_alt:
                self.top_alt = a
                self.top_d = dist
            gain = self.top_alt - self.start_alt
            allow = 0.15 * gain
            if allow > END_DROP_MAX:
                allow = END_DROP_MAX
            if allow < END_DROP_MIN:
                allow = END_DROP_MIN
            if self.top_alt - a > allow or dist - self.top_d > FLAT_M:
                ln = self.top_d - self.start_d
                self.last = (ln, gain, gain * 100.0 / ln if ln > 0 else 0.0)
                self.on = False
                # the look-back window starts again, count and cursor: with the
                # cursor left where it was, the scan over the first _k slots read
                # samples of the climb just ended (finding 18a)
                self._k = 0
                self._i = 0
            return
        # lowest point of the look-back window (the latest of equal lows, so
        # a flat run-up is not counted into the climb)
        lo_a = None
        lo_d = 0.0
        for j in range(self._k):
            v = self._a[j]
            if lo_a is None or v < lo_a or (v <= lo_a + 0.3 and self._d[j] > lo_d):
                if lo_a is None or v < lo_a:
                    lo_a = v
                lo_d = self._d[j]
        if lo_a is None:
            return
        run = dist - lo_d
        gain = a - lo_a
        if gain >= START_GAIN and run >= START_LEN and gain * 100.0 / run >= START_GRADE:
            self.on = True
            self.start_d = lo_d
            self.start_alt = lo_a
            self.top_d = dist
            self.top_alt = a

    def length(self):
        return self.d - self.start_d if self.on else None

    def gain(self):
        return self.top_alt - self.start_alt if self.on else None

    def grade(self):
        ln = self.d - self.start_d
        if not self.on or ln <= 0:
            return None
        return (self.alt - self.start_alt) * 100.0 / ln
