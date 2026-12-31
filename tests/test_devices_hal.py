# SPDX-License-Identifier: GPL-3.0-or-later
"""HAL helpers: 4 px rounding, the UTC clock's source priority, NullHAL."""
import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from c706.compat import ManualClock  # noqa: E402
from c706.hal import base  # noqa: E402


def test_round_rect():
    assert base.round_rect(0, 0, 320, 480) == (0, 0, 320, 480)
    assert base.round_rect(5, 7, 10, 1) == (4, 4, 12, 4)
    assert base.round_rect(318, 478, 10, 10) == (316, 476, 4, 4)
    assert base.round_rect(-3, -3, 5, 5) == (0, 0, 4, 4)
    assert base.round_rect(10, 10, 0, 5) is None
    assert base.round_rect(400, 0, 10, 10) is None
    for x in range(0, 40, 3):
        r = base.round_rect(x, x, 7, 9)
        assert all(v % 4 == 0 for v in r)
        assert r[0] <= x and r[0] + r[2] >= x + 7


def test_utc_clock_priorities_and_rtc_offset():
    c = ManualClock(ticks=0)
    clk = base.UtcClock(c.ticks_ms)
    assert clk.utc() is None and clk.source is None
    clk.set_gnss(1000, fix=False)
    assert clk.utc() == 1000 and clk.source == "gnss_nofix"
    clk.set_rtc(5000)                       # the RTC wins over a date without a fix
    assert clk.utc() == 5000 and clk.source == "rtc"
    c.advance(1500)
    assert clk.utc() == 5001
    clk.set_gnss(5300.5, fix=True)          # GNSS fix: RTC is ~300 s behind
    # the setters keep whole seconds as ints (decision 261230-114500-119)
    assert clk.utc() == 5300 and isinstance(clk.utc(), int) and clk.source == "gnss"
    c.advance(2500)                         # fix stale: RTC + learned offset (299 s)
    assert clk.utc() == 5004 + 299 and clk.source == "rtc"
    clk.set_rtc(9000)                       # someone set the RTC: offset void
    assert clk.utc() == 9000
    clk.set_net(7000)
    assert clk.utc() == 7000 and clk.source == "net"
    c.advance(6 * 3600 * 1000)              # network time expires after 6 h
    assert clk.utc() == 9000 + 6 * 3600 and clk.source == "rtc"


def test_bytestream_and_nullhal():
    hal = base.NullHAL(root="/tmp/x")
    assert hal.board == "null" and hal.storage_root == "/tmp/x"
    hal.display.backlight(5000)
    assert hal.display.level == 1023 and hal.display.flush(0, 0, 4, 4) == 0
    assert hal.touch.read() is None
    s = hal.gnss_uart
    s.feed(b"hello")

    async def go():
        a = await s.read(3)
        b = await s.read(10)
        await hal.start(None)
        return a, b

    assert asyncio.run(go()) == (b"hel", b"lo")
    s.set_baud(9600)
    assert s.bauds == [9600]
    s.write(b"x")
    assert s.take() == b"x" and s.take() == b""
    hal.reset()
    assert hal.resets == 1


def test_device_module_imports_without_machine():
    from c706.hal import device
    assert device.SD_DATA == (16, 17, 18, 15) and device.NRF_TX == 42
