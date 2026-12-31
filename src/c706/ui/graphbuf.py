# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-cell graph columns resampled from a telemetry History ring.

gfx.graph draws one sample per pixel column, but a field's graph window
(30..600 s) is independent of the cell's width, so each graphing cell keeps
its own ring of `w` columns. Every new 1 Hz History sample is added to an
accumulator; a column is pushed each time `window / w` seconds have
accumulated (integer arithmetic: each sample adds `w`, a column costs
`window`). Short windows repeat a sample over several columns.

The vertical range follows the data with a smoothed auto-range: it grows at
once when a sample would clip and shrinks by 1/8 of the gap per column, with
floors per channel (power from 0 to at least FTP, heart rate from half of max
HR to at least 85 % of it, speed to at least 30 km/h, cadence to at least
100 rpm, altitude a span of at least 30 m) so a quiet start does not blow up
noise.
"""

from array import array

from c706.telemetry import zones

NO_DATA = -32768


class GraphBuf:
    def __init__(self, w, window, hist, channel, zone_kind=None, profile=None):
        self.w = w
        self.window = window
        self.hist = hist
        self.channel = channel
        self.zone_kind = zone_kind
        self.profile = profile
        self.scale = hist.scale if hist is not None else 1
        self.values = array("h", [NO_DATA] * w)
        self.zones = bytearray(w)
        self.head = w - 1
        self.vmin = 0
        self.vmax = 1
        self._t = 0
        self._acc = 0
        self._accn = 0
        self._seen = 0
        self._first = True
        self.reset()

    def reset(self):
        """Rebuild the columns from the History (page entry, window change)."""
        vals = self.values
        for i in range(self.w):
            vals[i] = NO_DATA
            self.zones[i] = 0
        self.head = self.w - 1
        self._t = 0
        self._acc = 0
        self._accn = 0
        self._first = True
        h = self.hist
        if h is None:
            self._seen = 0
            self._range()
            return
        k = h.count
        if k > h.n:
            k = h.n
        if k > self.window:
            k = self.window
        self._seen = h.count - k
        self.sync()
        self._range()

    def sync(self):
        """Consume new History samples; True when a column was pushed."""
        h = self.hist
        if h is None:
            return False
        new = h.count - self._seen
        if new <= 0:
            return False
        if new > h.n:
            self._seen = h.count - h.n
            new = h.n
        pushed = False
        back = new - 1
        while back >= 0:
            if self._sample(h.at(back)):
                pushed = True
            back -= 1
        self._seen = h.count
        if pushed:
            self._range()
        return pushed

    def _sample(self, s):
        if s != NO_DATA:
            self._acc += s
            self._accn += 1
        self._t += self.w
        pushed = False
        if self._t >= self.window:
            v = NO_DATA
            if self._accn:
                v = int(self._acc / self._accn)
            z = 0
            if v != NO_DATA and self.zone_kind is not None and self.profile is not None:
                zz = zones.zone_of(self.zone_kind, v / self.scale, self.profile)
                if zz is not None:
                    z = zz
            while self._t >= self.window:
                self._t -= self.window
                hd = self.head + 1
                if hd >= self.w:
                    hd = 0
                self.values[hd] = v
                self.zones[hd] = z
                self.head = hd
            self._acc = 0
            self._accn = 0
            pushed = True
        return pushed

    def _range(self):
        lo = 32767
        hi = -32767
        found = False
        for v in self.values:
            if v != NO_DATA:
                found = True
                if v < lo:
                    lo = v
                if v > hi:
                    hi = v
        tlo, thi = self._targets(lo, hi, found)
        if self._first:
            self.vmin = tlo
            self.vmax = thi
            self._first = False
            return
        if thi > self.vmax:
            self.vmax = thi
        elif thi < self.vmax:
            self.vmax -= (self.vmax - thi + 7) // 8
        if tlo < self.vmin:
            self.vmin = tlo
        elif tlo > self.vmin:
            self.vmin += (tlo - self.vmin + 7) // 8
        if self.vmax <= self.vmin:
            self.vmax = self.vmin + 1

    def _targets(self, lo, hi, found):
        s = self.scale
        ch = self.channel
        p = self.profile
        if ch == "power":
            ftp = int(getattr(p, "ftp", 0) or 250) if p is not None else 250
            top = ftp * s
            if found and hi + hi // 10 > top:
                top = hi + hi // 10
            return 0, top
        if ch == "hr":
            mx = int(getattr(p, "max_hr", 0) or 185) if p is not None else 185
            bot = (mx // 2) // 10 * 10 * s
            top = (mx * 85 // 100) * s
            if found:
                if lo - 5 * s < bot:
                    bot = (lo - 5 * s) // (10 * s) * 10 * s
                if hi + 5 * s > top:
                    top = hi + 5 * s
            return bot, top
        if ch == "speed":
            top = int(8.34 * s)          # 30 km/h
            if found and hi + hi // 10 > top:
                top = hi + hi // 10
            return 0, top
        if ch == "cadence":
            top = 100 * s
            if found and hi + hi // 10 > top:
                top = hi + hi // 10
            return 0, top
        if not found:
            return 0, 30 * s
        if ch == "alt" or lo < 0:
            span = hi - lo
            if span < 30 * s:
                mid = (hi + lo) // 2
                lo = mid - 15 * s
                hi = mid + 15 * s
                span = 30 * s
            pad = span // 8
            return lo - pad, hi + pad
        top = hi + hi // 10
        if top <= 0:
            top = 1
        return 0, top
