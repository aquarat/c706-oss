# SPDX-License-Identifier: GPL-3.0-or-later
"""Run-time counters (c706.diag.perf) and C706:PERF on the USB console: the
lateness probe starts on the first query and records how late it woke, the
GNSS and nRF readers' parse time is counted per window, and the summary of
tools/perf_watch.py. Synthetic NMEA only."""

import asyncio
import json
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (os.path.join(ROOT, "src"), os.path.join(ROOT, "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

from c706 import compat  # noqa: E402
from c706.devices import gnss as G  # noqa: E402
from c706.devices import gnss_aid  # noqa: E402
from c706.diag import perf as P  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402

RMC = gnss_aid.pair_frame("GNRMC,100000.000,V,,,,,,,010126,,,N,V")


class Uart:
    def __init__(self, chunks):
        self.chunks = list(chunks)

    async def read(self, n):
        while not self.chunks:
            await asyncio.sleep(0.001)
        return self.chunks.pop(0)


class App:
    def __init__(self, gnss=None):
        self.gnss = gnss
        self.frames = 0
        self.gc_runs = 0
        self.gc_max_ms = 0


def test_reader_counts_parse_time():
    g = G.Gnss(Uart([RMC * 3, RMC]), Telemetry(compat.SystemClock()))

    async def go():
        t = asyncio.create_task(g.reader())
        await asyncio.sleep(0.05)
        t.cancel()
    asyncio.run(go())
    assert g.reads == 2 and g.read_bytes == 4 * len(RMC)
    assert g.sentences == 4
    assert g.busy_us > 0 and g.busy_max_us <= g.busy_us
    assert 0 < g.line_max_us <= g.busy_max_us


def test_probe_starts_on_first_query_and_windows_reset():
    g = G.Gnss(None, Telemetry(compat.SystemClock()))
    app = App(g)
    P._perf = None

    async def go():
        first = P.query(app)
        assert first["lag_n"] == 0 and first["lag_p50"] is None
        g.busy_us = 250000
        g.busy_max_us = 120000
        g.line_max_us = 60000
        g.feed(RMC)
        await asyncio.sleep(0.15)
        # a blocking pass: the probe wakes about 80 ms late once
        compat.sleep_ms(80)
        await asyncio.sleep(0.05)
        return P.query(app)
    d = asyncio.run(go())
    assert d["lag_n"] >= 5
    assert d["lag_max"] >= 60
    assert d["lag_p50"] < 40
    assert d["gnss_ms"] == 250 and d["gnss_max_ms"] == 120 and d["gnss_line_max_ms"] == 60
    assert d["gnss_sentences"] == 1
    assert d["gnss_pct"] > 0
    assert g.busy_us == 0 and g.busy_max_us == 0 and g.line_max_us == 0
    json.dumps(d)
    P._perf = None


def test_probe_stops_after_idle(monkeypatch):
    monkeypatch.setattr(P, "IDLE_STOP_MS", 30)
    app = App()
    P._perf = None

    async def go():
        P.query(app)
        await asyncio.sleep(0.1)
        return P.get().active
    assert asyncio.run(go()) is False
    P._perf = None


def test_perf_console_command(tmp_path, capsys):
    import test_ui_helpers as H
    if not H.HAVE_GFX:
        pytest.skip("host gfx library not built")
    from c706 import main as M
    app = H.make_app(tmp_path)
    P._perf = None

    async def go():
        return M.maint_command(app, "C706:PERF\r")
    assert asyncio.run(go()) == "perf"
    out = capsys.readouterr().out
    line = [ln for ln in out.splitlines() if ln.startswith("PERF ")][0]
    d = json.loads(line[5:])
    assert "win_ms" in d and "frames" in d
    # allowed during a ride (it only reads counters)
    app.ride.start()
    assert asyncio.run(go()) == "perf"
    P._perf = None


def test_watch_summary():
    import perf_watch as W
    reps = [(1.0, {"lag_n": 0, "win_ms": 1000}),
            (6.0, {"lag_n": 400, "win_ms": 5000, "lag_p50": 3, "lag_p90": 9, "lag_max": 40,
                   "gnss_ms": 100, "gnss_pct": 2.0, "gnss_max_ms": 12, "gnss_bytes": 6000,
                   "gnss_sentences": 100}),
            (11.0, {"lag_n": 400, "win_ms": 5000, "lag_p50": 5, "lag_p90": 11, "lag_max": 80,
                    "gnss_ms": 300, "gnss_pct": 6.0, "gnss_max_ms": 30, "gnss_bytes": 6000,
                    "gnss_sentences": 100})]
    s = W.summary(reps)
    assert s["windows"] == 2
    assert s["lag_max"]["max"] == 80
    assert s["gnss_pct_overall"] == 4.0
    assert s["gnss_bytes_per_s"] == 1200
    assert W.summary(reps, skip_s=10)["windows"] == 1
