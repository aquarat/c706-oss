# SPDX-License-Identifier: GPL-3.0-or-later
"""Virtual clock and event loop; UART wire timing."""

import asyncio
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from sim import clock as clockmod  # noqa: E402
from sim import streams  # noqa: E402
from sim.testing import run_virtual  # noqa: E402


def test_max_speed_jumps_to_timers():
    async def body(clock):
        t0 = clock.monotonic()
        await asyncio.sleep(3600.0)
        return clock.monotonic() - t0
    r0 = time.monotonic()
    dt = run_virtual(body)
    assert abs(dt - 3600.0) < 1e-6
    assert time.monotonic() - r0 < 1.0


def test_scaled_speed():
    async def body(clock):
        r0 = time.monotonic()
        await asyncio.sleep(2.0)
        return time.monotonic() - r0
    real = run_virtual(body, speed=20.0)
    assert 0.08 < real < 0.4


def test_speed_change_keeps_time_continuous():
    c = clockmod.SimClock(speed=1.0)
    a = c.monotonic()
    c.set_speed(50.0)
    b = c.monotonic()
    assert 0 <= b - a < 0.05
    assert c.real_to_virtual(0.5) == 25.0


def test_compat_follows_virtual_clock():
    async def body(clock):
        import c706.compat as compat
        assert clockmod.patch_compat(clock)
        t0 = compat.ticks_ms()
        await asyncio.sleep(12.5)
        d = compat.ticks_diff(compat.ticks_ms(), t0)
        assert 12490 <= d <= 12510
        assert abs(compat.utc_now() - clock.utc()) < 1e-6
        assert abs(compat.SystemClock().utc() - clock.utc()) < 1e-6
        # undo for other tests
        import importlib
        importlib.reload(compat)
    run_virtual(body)


def test_wire_timing_buffer_and_order():
    async def body(clock):
        w = streams.Wire(clock, baud=115200, rx_buffer=100)
        w.put(b"a" * 60)
        w.put(b"b" * 60)                  # only 40 fit
        assert w.overruns == 20
        assert w.read_ready(200) == b""  # still on the line
        await asyncio.sleep(60 * 10 / 115200 + 1e-6)
        assert w.read_ready(200) == b"a" * 60
        got = await w.read(200)
        assert got == b"b" * 40
        assert clock.monotonic() >= 100 * 10 / 115200
    run_virtual(body)


def test_uart_writes_arrive_in_order_after_line_time():
    async def body(clock):
        got = []
        w = streams.Wire(clock)
        u = streams.SimUart(w, lambda b, baud: got.append((round(clock.monotonic() * 1e6), b)))
        u.write(b"x" * 100)
        u.write(b"y")
        await asyncio.sleep(0.1)
        assert [b for _, b in got] == [b"x" * 100, b"y"]
        assert got[0][0] >= 8680 and got[1][0] > got[0][0]
    run_virtual(body)
