# SPDX-License-Identifier: GPL-3.0-or-later
"""Byte taps on HAL streams and size-capped capture files.

TapStream(inner) has the HAL stream methods (async read, write, set_baud)
and passes everything through; every received chunk goes to the `on_rx`
callbacks and every written chunk to `on_tx`, each with the tick time. The
self-test counts bytes and NMEA sentence types through it, the capture
modes write the raw traffic to files.

CapFile(path, cap) writes text lines until `cap` bytes, then drops further
lines (counted) and closes with a "# cap reached" line. Lines are flushed
every FLUSH_LINES lines or FLUSH_MS, so a crash loses at most that much.
"""

from c706 import compat
from c706.compat import ticks_diff

FLUSH_LINES = 64
FLUSH_MS = 2000


class TapStream:
    def __init__(self, inner, clock=None):
        self.inner = inner
        self.clock = clock
        self.on_rx = []
        self.on_tx = []
        self.rx_bytes = 0
        self.tx_bytes = 0

    def _now(self):
        if self.clock is not None:
            return self.clock.ticks_ms()
        return compat.ticks_ms()

    async def read(self, n):
        d = await self.inner.read(n)
        if d:
            self.rx_bytes += len(d)
            if self.on_rx:
                t = self._now()
                for cb in self.on_rx:
                    cb(t, d)
        return d

    def write(self, b):
        self.tx_bytes += len(b)
        if self.on_tx:
            t = self._now()
            for cb in self.on_tx:
                cb(t, b)
        return self.inner.write(b)

    def set_baud(self, b):
        fn = getattr(self.inner, "set_baud", None)
        if fn is not None:
            fn(b)
        for cb in self.on_rx:
            mark = getattr(cb, "baud_changed", None)
            if mark is not None:
                mark(b)

    @property
    def baud(self):
        return getattr(self.inner, "baud", None)

    def any(self):
        fn = getattr(self.inner, "any", None)
        return fn() if fn is not None else 0


def hexs(b):
    return " ".join(["%02X" % x for x in b])


class CapFile:
    """Text capture file with a size cap."""

    def __init__(self, path, cap=1024 * 1024, clock=None, header=None):
        self.path = path
        self.cap = cap
        self.clock = clock
        self.size = 0
        self.lines = 0
        self.dropped = 0
        self.full = False
        self._pending = 0
        self._flush_ms = None
        d = path.rsplit("/", 1)[0]
        compat.makedirs(d)
        self.f = open(path, "w")
        if header:
            for h in header:
                self.write("# " + h)

    def _now(self):
        if self.clock is not None:
            return self.clock.ticks_ms()
        return compat.ticks_ms()

    def write(self, line):
        if self.f is None:
            return False
        if self.full:
            self.dropped += 1
            return False
        n = len(line) + 1
        if self.size + n > self.cap:
            self.full = True
            self.dropped += 1
            msg = "# cap of %d bytes reached; later lines dropped\n" % self.cap
            self.f.write(msg)
            self.size += len(msg)
            self.f.flush()
            return False
        self.f.write(line)
        self.f.write("\n")
        self.size += n
        self.lines += 1
        self._pending += 1
        now = self._now()
        if self._flush_ms is None:
            self._flush_ms = now
        if self._pending >= FLUSH_LINES or ticks_diff(now, self._flush_ms) >= FLUSH_MS:
            self.flush()
        return True

    def flush(self):
        if self.f is not None:
            self.f.flush()
            self._pending = 0
            self._flush_ms = self._now()

    def close(self, footer=None):
        if self.f is None:
            return
        if footer:
            self.f.write("# " + footer + "\n")
        if self.dropped:
            self.f.write("# %d lines dropped at the cap\n" % self.dropped)
        try:
            compat.fsync(self.f)
        except OSError:
            pass
        self.f.close()
        self.f = None

    def info(self):
        return {"path": self.path, "bytes": self.size, "lines": self.lines,
                "dropped": self.dropped, "cap": self.cap}


class NmeaStats:
    """rx tap for the GNSS stream: sentence types (talker + type), counts,
    first-sentence time, bytes that are not NMEA text."""

    def __init__(self):
        self.types = {}
        self.first_ms = None
        self.lines = 0
        self.binary = 0
        self._line = bytearray()
        self.samples = []

    def __call__(self, t, data):
        for c in data:
            if c == 10:
                self._end(t)
            elif c == 13:
                continue
            elif c < 32 or c > 126:
                self.binary += 1
                self._line = bytearray()
            elif len(self._line) < 120:
                self._line.append(c)

    def baud_changed(self, b):
        self._line = bytearray()

    def _end(self, t):
        ln = self._line
        self._line = bytearray()
        if len(ln) < 6 or ln[0] != 0x24:
            return
        try:
            s = bytes(ln).decode()
        except UnicodeError:
            return
        star = s.find("*")
        if star < 0:
            return
        x = 0
        for ch in s[1:star]:
            x ^= ord(ch)
        try:
            if int(s[star + 1:star + 3], 16) != x:
                return
        except ValueError:
            return
        name = s[1:star].split(",", 1)[0]
        if name.startswith("PAIR") or name.startswith("P"):
            key = name[:7]
        else:
            key = name[:5]
        self.types[key] = self.types.get(key, 0) + 1
        self.lines += 1
        if self.first_ms is None:
            self.first_ms = t
        if len(self.samples) < 12 and key not in [k for k, _ in self.samples]:
            self.samples.append((key, s[:100]))
