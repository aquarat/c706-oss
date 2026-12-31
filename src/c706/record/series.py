# SPDX-License-Identifier: GPL-3.0-or-later
"""Ride graphs: a finished ride's records reduced to one value per screen
column (docs/design/telemetry.md "Ride graphs", decision 261229-172517-84).

`Build(path, rid, size, timer, dist)` walks the FIT file's records once, a
BLOCK of bytes per step() (fit.scan in raw mode, a few fields unpacked per
record), and averages every channel into W columns twice: by ride time (the
record's index: the recorder writes one record per running second, so N =
the summary's timer time) and by distance (the record's distance over the
ride's). It also keeps each channel's minimum, mean and maximum over all
records. The result is a `Series`, saved as a sidecar
<root>/c706/rides/graphs/<id>.c7g (written atomically; valid while the FIT
file keeps its size and W is the same) so the work is done once per ride.

Channels and stored units (int16, NO_DATA for a column without data):
  hr     bpm          power  W            alt    0.5 m
  temp   0.1 degC     speed  cm/s
plus, per axis, the other axis: on the time axis the distance in 10 m, on
the distance axis the ride time in 10 s (the crosshair's readout).

Sidecar (little-endian): "C7G1", u16 W, u16 channel mask, u32 FIT size,
u32 records, u32 N (s), u32 distance (m), then per channel (5) min, mean,
max, spare as i16, then per present channel the time and (when the ride
has a distance) the distance columns, then the two axis columns.
"""

import struct
from array import array

from c706 import compat
from c706.record import fit

CHANNELS = ("hr", "power", "alt", "temp", "speed")
SCALE = (1, 1, 2, 10, 100)      # stored = base unit x SCALE (alt m, temp degC, speed m/s)
W = 268                         # columns: the graph screen's plot width
NO_DATA = -32768
BLOCK = 2048                    # bytes of records per step
MAX_LEFT = 4096
GRAPHS_DIR = "c706/rides/graphs"
EXT = ".c7g"
MAGIC = b"C7G1"
HEAD = 24 + 8 * len(CHANNELS)

# record fields read: timestamp is not needed (one record per running second)
_F_DIST = 5
_WANT = {3: 0, 7: 1, 2: 2, 13: 3, 6: 4, 5: 5}      # FIT field -> slot (5: distance)


def path_of(root, rid):
    return compat.join(compat.join(root, GRAPHS_DIR), rid + EXT)


class Series:
    """The columns of one ride: t[c] / d[c] (array('h') of w, or None when
    channel c was not recorded / the ride has no distance), stats[c] =
    (min, mean, max) in stored units or None, t_dist / d_time the other axis."""

    def __init__(self, w):
        self.w = w
        self.size = 0
        self.records = 0
        self.n = 0
        self.dist = 0
        self.t = [None] * len(CHANNELS)
        self.d = [None] * len(CHANNELS)
        self.stats = [None] * len(CHANNELS)
        self.t_dist = None
        self.d_time = None

    def has(self, c):
        return self.t[c] is not None

    def mask(self):
        m = 0
        for c in range(len(CHANNELS)):
            if self.t[c] is not None:
                m |= 1 << c
        return m

    # ---- sidecar ----

    def to_bytes(self):
        dist_on = self.dist > 0 and self.d_time is not None
        out = bytearray(struct.pack("<4sHHIIII", MAGIC, self.w, self.mask() | (0x8000 if dist_on else 0),
                                    self.size, self.records, self.n, self.dist))
        for c in range(len(CHANNELS)):
            st = self.stats[c] or (NO_DATA, NO_DATA, NO_DATA)
            out.extend(struct.pack("<hhhh", st[0], st[1], st[2], 0))
        for c in range(len(CHANNELS)):
            if self.t[c] is not None:
                out.extend(bytes(self.t[c]))
                if dist_on:
                    out.extend(bytes(self.d[c]))
        out.extend(bytes(self.t_dist))
        if dist_on:
            out.extend(bytes(self.d_time))
        return out

    @staticmethod
    def from_bytes(b, w=W):
        if len(b) < HEAD or b[0:4] != MAGIC:
            return None
        sw, mask, size, records, n, dist = struct.unpack_from("<HHIIII", b, 4)
        if sw != w:
            return None
        dist_on = bool(mask & 0x8000)
        s = Series(w)
        s.size = size
        s.records = records
        s.n = n
        s.dist = dist
        p = 24
        for c in range(len(CHANNELS)):
            mn, av, mx, _ = struct.unpack_from("<hhhh", b, p)
            p += 8
            if mask & (1 << c):
                s.stats[c] = (mn, av, mx)
        need = 2 * w
        for c in range(len(CHANNELS)):
            if mask & (1 << c):
                if p + need > len(b):
                    return None
                s.t[c] = _arr(b, p, w)
                p += need
                if dist_on:
                    s.d[c] = _arr(b, p, w)
                    p += need
        if p + need * (2 if dist_on else 1) > len(b):
            return None
        s.t_dist = _arr(b, p, w)
        p += need
        if dist_on:
            s.d_time = _arr(b, p, w)
        return s


def _arr(b, p, w):
    a = array("h", bytes(b[p:p + 2 * w]))
    return a


def load(root, rid, size, w=W):
    """The cached Series of ride `rid`, or None (missing, stale, damaged)."""
    try:
        f = open(path_of(root, rid), "rb")
    except OSError:
        return None
    try:
        b = f.read()
    except OSError:
        return None
    finally:
        f.close()
    s = Series.from_bytes(b, w)
    if s is None or s.size != size:
        return None
    return s


def save(root, rid, s):
    try:
        compat.makedirs(compat.join(root, GRAPHS_DIR))
        compat.atomic_write(path_of(root, rid), bytes(s.to_bytes()))
        return True
    except OSError:
        return False


def drop(root, rid):
    """Remove a ride's graph sidecar (the ride was deleted)."""
    compat.remove(path_of(root, rid))


def sweep(root, ids):
    """Remove sidecars of rides not in `ids` (deleted over USB); -> count."""
    d = compat.join(root, GRAPHS_DIR)
    n = 0
    for name in compat.listdir(d):
        if name.endswith(EXT) and name[:-len(EXT)] not in ids:
            if compat.remove(compat.join(d, name)):
                n += 1
    return n


class Build:
    """Reduces one ride's records to a Series in steps: step() -> True while
    work is left; `progress()` 0..1; then `result` (None for a file that is
    not FIT or has no records)."""

    def __init__(self, path, rid, size, timer, dist, w=W):
        self.path = path
        self.rid = rid
        self.size = size
        self.w = w
        self.n = timer if timer and timer > 0 else 1
        self.dist_cm = dist * 100 if dist and dist > 0 else 0
        self.result = None
        self.done = False
        self.f = None
        self.pos = 0
        self.start = 0
        self.end = 0
        self.records = 0
        self._plans = {}
        nc = len(CHANNELS)
        self.ts = [array("i", [0] * w) for _ in range(nc + 1)]   # + distance in 10 m
        self.tc = [array("H", [0] * w) for _ in range(nc + 1)]
        if self.dist_cm:
            self.ds = [array("i", [0] * w) for _ in range(nc + 1)]  # + time in 10 s
            self.dc = [array("H", [0] * w) for _ in range(nc + 1)]
        else:
            self.ds = self.dc = None
        self.mn = [32767] * nc
        self.mx = [-32768] * nc
        self.sm = [0] * nc
        self.cnt = [0] * nc
        self._dist = 0
        self._vals = [None] * 6
        self._fin = None          # finishing: the next channel to make columns of
        self._s = None

    def progress(self):
        if self.done:
            return 1.0
        span = self.end - self.start
        if span <= 0:
            return 0.0
        return (self.pos - self.start) / span

    def step(self):
        if self.done:
            return False
        try:
            if self._fin is not None:
                return self._finish_step()
            if self.f is None:
                return self._open()
            return self._scan()
        except (OSError, ValueError, IndexError, KeyError, TypeError):
            self.close()
            self._finish()
            return False

    def _open(self):
        f = open(self.path, "rb")
        self.f = f
        h = f.read(fit.HEADER_SIZE)
        if len(h) < 12 or h[8:12] != b".FIT":
            self.close()
            self.done = True
            return False
        hs = h[0]
        declared = struct.unpack_from("<I", h, 4)[0]
        end = self.size
        if declared and hs + declared + 2 <= end:
            end = hs + declared
        f.seek(hs)
        self.pos = self.start = hs
        self.end = end
        self.defs = {}
        self.left = b""
        return True

    def _scan(self):
        n = self.end - self.pos
        if n > BLOCK:
            n = BLOCK
        b = self.f.read(n) if n > 0 else b""
        if b:
            self.pos += len(b)
            data = self.left + b if self.left else b
            good = fit.scan(data, self._msg, self.defs, True)
            self.left = data[good:]
        if not b or self.pos >= self.end or len(self.left) > MAX_LEFT:
            self.close()
            return self._start_finish()       # the columns: one channel per step
        return True

    def _plan(self, fields):
        """[(slot, offset, struct code, invalid)] of the record fields we read."""
        out = []
        off = 0
        for num, size, btype, arch in fields:
            slot = _WANT.get(num)
            if slot is not None and not arch:
                base = fit._BASE.get(btype & 0x9F)
                if base is not None and base[1] == size and base[0] != "s":
                    out.append((slot, off, "<" + base[0], base[2]))
            off += size
        return out

    def _msg(self, gnum, data, off, fields):
        if gnum != 20:
            return
        k = id(fields)
        plan = self._plans.get(k)
        if plan is None:
            plan = self._plan(fields)
            self._plans[k] = plan
        v = self._vals
        for i in range(6):
            v[i] = None
        for slot, o, code, inv in plan:
            x = struct.unpack_from(code, data, off + o)[0]
            if x != inv:
                v[slot] = x
        i = self.records
        self.records = i + 1
        w = self.w
        tb = i * w // self.n
        if tb >= w:
            tb = w - 1
        if v[5] is not None:
            self._dist = v[5]
        db = -1
        if self.dist_cm:
            db = self._dist * w // self.dist_cm
            if db >= w:
                db = w - 1
        # stored units: hr, power as they are; alt raw (m + 500) x 5 -> 0.5 m;
        # temp degC -> 0.1; speed mm/s -> cm/s
        if v[2] is not None:
            v[2] = (v[2] * 2 + 2) // 5 - 1000
        if v[3] is not None:
            v[3] = v[3] * 10
        if v[4] is not None:
            v[4] = v[4] // 10
        ts = self.ts
        tc = self.tc
        ds = self.ds
        dc = self.dc
        for c in range(5):
            x = v[c]
            if x is None:
                continue
            ts[c][tb] += x
            tc[c][tb] += 1
            if db >= 0:
                ds[c][db] += x
                dc[c][db] += 1
            if x < self.mn[c]:
                self.mn[c] = x
            if x > self.mx[c]:
                self.mx[c] = x
            self.sm[c] += x
            self.cnt[c] += 1
        ts[5][tb] += self._dist // 1000          # cm -> 10 m
        tc[5][tb] += 1
        if db >= 0:
            ds[5][db] += i // 10                 # s -> 10 s
            dc[5][db] += 1

    def _start_finish(self):
        if self.records == 0:
            self.done = True
            return False
        s = Series(self.w)
        s.size = self.size
        s.records = self.records
        s.n = self.n
        s.dist = self.dist_cm // 100
        self._s = s
        self._fin = 0
        return True

    def _finish_step(self):
        """One channel's columns (or, last, the two axis columns)."""
        w = self.w
        s = self._s
        tail = w // self.records + 1 if self.records < w else 0
        c = self._fin
        self._fin = c + 1
        if c < len(CHANNELS):
            if self.cnt[c]:
                avg = self.sm[c] // self.cnt[c] if self.sm[c] >= 0 else \
                    -((-self.sm[c]) // self.cnt[c])
                s.stats[c] = (self.mn[c], avg, self.mx[c])
                s.t[c] = _columns(self.ts[c], self.tc[c], w, tail)
                if self.ds is not None:
                    s.d[c] = _columns(self.ds[c], self.dc[c], w, tail)
            return True
        s.t_dist = _columns(self.ts[5], self.tc[5], w, tail)
        if self.ds is not None:
            s.d_time = _columns(self.ds[5], self.dc[5], w, tail)
        self.result = s
        self.done = True
        return False

    def _finish(self):
        """All that is left at once (after an error: what was read counts)."""
        if self._fin is None and not self._start_finish():
            return
        while self._finish_step():
            pass

    def close(self):
        f = self.f
        self.f = None
        if f is not None:
            try:
                f.close()
            except OSError:
                pass


def _columns(sums, counts, w, tail=0):
    """Column means; a column without data between two with data takes the
    one before (a short ride has fewer records than columns), and so do up
    to `tail` columns at the end (the last record's share); the start stays
    NO_DATA."""
    out = array("h", [NO_DATA] * w)
    first = -1
    last = -1
    for i in range(w):
        n = counts[i]
        if n:
            s = sums[i]
            m = s // n if s >= 0 else -((-s) // n)
            out[i] = -32767 if m < -32767 else 32767 if m > 32767 else m
            if first < 0:
                first = i
            last = i
    if first >= 0:
        end = last + tail if last + tail < w else w - 1
        prev = out[first]
        for i in range(first, end + 1):
            if counts[i]:
                prev = out[i]
            else:
                out[i] = prev
    return out


def build_all(path, rid, size, timer, dist, w=W):
    """Blocking: the whole pass (tools and tests)."""
    b = Build(path, rid, size, timer, dist, w)
    while b.step():
        pass
    return b.result


# ---- the one series kept in RAM -------------------------------------------------------

class Graphs:
    """The Series of one ride for the graph screens: from the sidecar when it
    is current, else built in steps (`step(budget_ms)`), then saved. One ride
    at a time (opening another drops the first)."""

    def __init__(self):
        self.key = None
        self.series = None
        self.job = None
        self.failed = False

    def want(self, root, s):
        """Start on summary `s` (a ride of history): True when ready."""
        key = (root, s["id"], s.get("size"))
        if key == self.key:
            return self.series is not None
        self.cancel()
        self.key = key
        self.failed = False
        size = s.get("size")
        if root is None or not size:
            self.failed = True
            return False
        ser = load(root, s["id"], size)
        if ser is not None:
            self.series = ser
            return True
        p = compat.join(compat.join(root, "c706/rides"), s["id"] + ".fit")
        self.job = Build(p, s["id"], size, s.get("timer"), s.get("dist"))
        return False

    def step(self, budget_ms=15, clock=None):
        """Work on the build for about budget_ms; True when the series is ready."""
        j = self.job
        if j is None:
            return self.series is not None
        t0 = compat.ticks_ms() if clock is None else clock.ticks_ms()
        while j.step():
            now = compat.ticks_ms() if clock is None else clock.ticks_ms()
            if compat.ticks_diff(now, t0) >= budget_ms:
                return False
        self.job = None
        self.series = j.result
        if self.series is None:
            self.failed = True
            return False
        save(self.key[0], self.key[1], self.series)
        return True

    def progress(self):
        if self.series is not None:
            return 1.0
        return self.job.progress() if self.job is not None else 0.0

    def cancel(self):
        if self.job is not None:
            self.job.close()
        self.job = None
        self.series = None
        self.key = None


GRAPHS = Graphs()
