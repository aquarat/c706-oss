# SPDX-License-Identifier: GPL-3.0-or-later
"""Run-time counters for a normal boot: asyncio loop lateness and the time
the GNSS and nRF readers spend parsing, read over the USB console while the
app runs, with no bench wrappers (docs/design/diag.md, "Run-time counters").

    C706:PERF       on the USB console (c706.main.maint_command): prints one
                    line "PERF {json}" for the window since the last one and
                    starts the next window

The first C706:PERF starts the lateness probe: a task that sleeps PROBE_MS
and records how late it woke (the pass of whatever else ran in between). It
stops by itself IDLE_STOP_MS after the last query, so a unit on a ride never
pays for it unless a host is asking. The parser counters (`busy_us`,
`busy_max_us`, `line_max_us` on Gnss and NrfLink) are always kept: two
ticks_us() calls per UART read and per NMEA line.

Report fields: win_ms; lag_n / lag_p50 / lag_p90 / lag_max (ms late, probe
only); gnss_ms (time in Gnss.feed), gnss_pct (of the window), gnss_max_ms
(longest feed), gnss_line_max_ms (longest single line), gnss_reads,
gnss_bytes, gnss_sentences; nrf_ms, nrf_max_ms; frames; gc_runs, gc_max_ms
(c706.main.gc_task); mem_free; repairing (a ride repair thread runs).
tools/perf_watch.py resets the unit, lets the app boot normally and collects
the lines.
"""

from array import array

from c706 import compat
from c706.compat import const, ticks_diff

PROBE_MS = const(10)
RING = const(2048)               # lateness samples kept per window (the newest)
IDLE_STOP_MS = const(600000)

_perf = None


def get():
    return _perf


class Perf:
    def __init__(self, app, clock=None):
        self.app = app
        self._tick = clock.ticks_ms if clock is not None else compat.ticks_ms
        self.lags = array("H", [0] * RING)
        self.n = 0                       # samples in this window (may exceed RING)
        self.lag_max = 0
        self.active = False
        self.t0 = self._tick()
        self.last_query = self.t0
        self._base = {}
        self._snap_base()

    def _snap_base(self):
        app = self.app
        g = getattr(app, "gnss", None)
        b = self._base
        b["sentences"] = g.sentences if g is not None else 0
        b["frames"] = getattr(app, "frames", 0)
        b["gc_runs"] = getattr(app, "gc_runs", 0) or 0

    def note(self, late):
        if late < 0:
            late = 0
        elif late > 65535:
            late = 65535
        self.lags[self.n % RING] = late
        self.n += 1
        if late > self.lag_max:
            self.lag_max = late

    async def run(self):
        import asyncio
        self.active = True
        try:
            while ticks_diff(self._tick(), self.last_query) < IDLE_STOP_MS:
                t = self._tick()
                await asyncio.sleep(PROBE_MS / 1000)
                self.note(ticks_diff(self._tick(), t) - PROBE_MS)
        finally:
            self.active = False

    def report(self, reset=True):
        """The window's counters as a dict; starts a new window (reset)."""
        app = self.app
        now = self._tick()
        win = ticks_diff(now, self.t0)
        k = self.n if self.n < RING else RING
        s = sorted(self.lags[i] for i in range(k))
        d = {"win_ms": win, "lag_n": self.n,
             "lag_p50": s[k // 2] if k else None,
             "lag_p90": s[k * 9 // 10] if k else None,
             "lag_max": self.lag_max if k else None}
        g = getattr(app, "gnss", None)
        if g is not None:
            d["gnss_ms"] = g.busy_us // 1000
            d["gnss_pct"] = round(g.busy_us / 10 / win, 1) if win > 0 else None
            d["gnss_max_ms"] = g.busy_max_us // 1000
            d["gnss_line_max_ms"] = g.line_max_us // 1000
            d["gnss_reads"] = g.reads
            d["gnss_bytes"] = g.read_bytes
            d["gnss_sentences"] = g.sentences - self._base["sentences"]
            d["gnss_fix"] = g.fix_type
        n = getattr(app, "devices", None)
        if n is not None and hasattr(n, "busy_us"):
            d["nrf_ms"] = n.busy_us // 1000
            d["nrf_max_ms"] = n.busy_max_us // 1000
        d["frames"] = getattr(app, "frames", 0) - self._base["frames"]
        d["gc_runs"] = (getattr(app, "gc_runs", 0) or 0) - self._base["gc_runs"]
        d["gc_max_ms"] = getattr(app, "gc_max_ms", None)
        d["repairing"] = bool(getattr(app, "repairing", False))
        try:
            import gc
            d["mem_free"] = gc.mem_free()
        except (ImportError, AttributeError):
            pass
        if reset:
            self.t0 = now
            self.n = 0
            self.lag_max = 0
            for o in (g, n):
                if o is not None and hasattr(o, "busy_us"):
                    o.busy_us = 0
                    o.busy_max_us = 0
                    if hasattr(o, "line_max_us"):
                        o.line_max_us = 0
                        o.reads = 0
                        o.read_bytes = 0
            self._snap_base()
        return d


def query(app, clock=None):
    """C706:PERF: the report since the last query; starts the probe task the
    first time (and again after it stopped). Returns the report."""
    global _perf
    p = _perf
    if p is None or p.app is not app:
        p = _perf = Perf(app, clock)
    p.last_query = p._tick()
    d = p.report()
    if not p.active:
        try:
            import asyncio
            asyncio.create_task(p.run())
            p.active = True
        except (ImportError, RuntimeError):
            pass
    return d
