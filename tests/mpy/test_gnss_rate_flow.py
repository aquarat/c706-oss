# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for the GSV rate (decision 261230-034619-110) and the
run-time counters (c706.diag.perf, decision 261230-034619-111): $PAIR062
sent and acknowledged under the unix port's asyncio, want_sky() and the
reader's counters, a C706:PERF report that json can write, and the counters
cost no allocation per NMEA line. Run by tests/test_build_mpunix.py under
the unix port (plain asserts) and by pytest on CPython (budget skipped).
Synthetic NMEA only."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")

import asyncio  # noqa: E402
import gc  # noqa: E402
import json  # noqa: E402

from c706 import compat  # noqa: E402
from c706.devices import gnss, gnss_aid  # noqa: E402
from c706.diag import perf  # noqa: E402
from c706.hal.base import ByteStream  # noqa: E402

MPY = sys.implementation.name == "micropython"
GGA = gnss_aid.pair_frame("GNGGA,100000.000,,,,,0,00,99.9,,M,,M,,")
GSV = gnss_aid.pair_frame("GPGSV,1,1,04,04,14,151,30,09,57,196,41,10,33,078,35,12,13,329,22,1")


class App:
    def __init__(self, g):
        self.gnss = g
        self.frames = 0
        self.gc_runs = 0
        self.gc_max_ms = 0


def _rig():
    c = compat.ManualClock(ticks=0)
    s = ByteStream()
    g = gnss.Gnss(s, None, clock=c)
    sent = []

    def on_write(b):
        sent.append(bytes(b))
        if bytes(b).startswith(b"$PAIR062"):
            s.feed(gnss_aid.pair_frame("PAIR001,062,0"))
    s.on_write = on_write
    return c, s, g, sent


def test_rate_set_and_restored_for_the_sky_view():
    c, s, g, sent = _rig()
    g.feed(GGA)

    async def body():
        t = asyncio.create_task(g.reader())
        try:
            r1 = await g.apply_gsv_rate()
            g.want_sky()
            r2 = await g.apply_gsv_rate()
            c.advance(gnss.SKY_HOLD_MS)
            r3 = await g.apply_gsv_rate()
        finally:
            t.cancel()
        return r1, r2, r3
    assert asyncio.run(body()) == (0, 0, 0)
    got = [w[:12] for w in sent if w.startswith(b"$PAIR062")]
    assert got == [b"$PAIR062,3,5", b"$PAIR062,3,1", b"$PAIR062,3,5"], got
    assert g.gsv_rate == 5


def test_sky_on_demand_keeps_the_count_only():
    c, s, g, sent = _rig()
    g.sky_on_demand = True
    g.feed(GGA + GSV)
    assert g.sats_view == 4 and g.sky.n == 0
    g.want_sky()
    g.feed(GSV)
    assert g.sky.n == 4 and g.sky.count_tracked() == 4


def test_counters_report_and_no_allocation_per_line():
    c, s, g, sent = _rig()
    app = App(g)
    perf._perf = None

    async def body():
        s.feed(GGA * 3)
        t = asyncio.create_task(g.reader())
        await asyncio.sleep(0.02)
        first = perf.query(app)
        await asyncio.sleep(0.05)
        d = perf.query(app)
        t.cancel()
        return first, d
    first, d = asyncio.run(body())
    perf._perf = None
    assert first["gnss_reads"] >= 1 and first["gnss_bytes"] == 3 * len(GGA)
    assert first["gnss_line_max_ms"] >= 0
    assert d["lag_n"] >= 1
    assert "PERF " + json.dumps(d)
    if MPY:
        g.feed(GGA)                          # warm
        gc.collect()
        gc.disable()
        try:
            a0 = gc.mem_alloc()
            for _ in range(10):
                g.feed(GGA)
            a1 = gc.mem_alloc()
        finally:
            gc.enable()
        per = (a1 - a0) // 10
        # one memoryview per feed() and the float of HDOP; the counters add nothing
        assert per <= 96, per
