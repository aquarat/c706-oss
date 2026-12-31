# SPDX-License-Identifier: GPL-3.0-or-later
"""The GNSS reader task carries on after an exception (reliability review 2
R14 and R4's per-sentence catch; external review 261230 finding 07a): one
from the UART costs the bytes in hand, one from the parser costs one
sentence; both are counted and logged. Positions are synthetic."""

import asyncio

from test_gnss_helpers import nmea

from c706.compat import ManualClock
from c706.devices import gnss as G
from c706.telemetry.store import Telemetry

RMC = "GNRMC,1200%02d.000,A,1000.0000,N,02000.0000,E,3.0,270.0,170926,,,A"


class Uart:
    """read() returns queued chunks; an exception instance in the queue is raised."""

    def __init__(self):
        self.q = asyncio.Queue()
        self.calls = 0

    async def read(self, n):
        self.calls += 1
        item = await self.q.get()
        if isinstance(item, BaseException):
            raise item
        return item

    def write(self, b):
        return len(b)

    def set_baud(self, b):
        pass


def rig():
    c = ManualClock(ticks=1000)
    tel = Telemetry(c)
    logs = []
    u = Uart()
    return c, tel, logs, u, G.Gnss(u, tel, clock=c, log=logs.append)


def run(body):
    return asyncio.run(body())


def test_reader_goes_on_after_uart_exceptions_and_logs_them(monkeypatch):
    monkeypatch.setattr(G, "READ_RETRY_MS", 1)
    c, tel, logs, u, g = rig()

    async def body():
        t = asyncio.create_task(g.reader())
        u.q.put_nowait(nmea(RMC % 0))
        await asyncio.sleep(0.02)
        assert g.reads == 1 and tel.get("lat") == 10.0
        u.q.put_nowait(OSError(5))
        u.q.put_nowait(MemoryError("memory allocation failed"))
        await asyncio.sleep(0.05)
        assert not t.done()
        c.advance(5000)                                  # the first position is stale by now
        assert tel.get("lat") is None
        u.q.put_nowait(nmea(RMC % 6))
        await asyncio.sleep(0.02)
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass
        return t.cancelled()

    assert run(body)                                     # a cancel still ends the reader
    assert g.reads == 2 and tel.get("lat") == 10.0       # parsing went on
    assert g.read_errors == 2 and g.parse_errors == 0
    assert logs[-2:] == ["gnss: read error 1: OSError(5)",
                         "gnss: read error 2: MemoryError('memory allocation failed')"]
    assert g.last_error.startswith("read: MemoryError")


def test_uart_exception_drops_the_half_sentence_in_the_buffer(monkeypatch):
    monkeypatch.setattr(G, "READ_RETRY_MS", 1)
    c, tel, logs, u, g = rig()
    s = nmea(RMC % 1)

    async def body():
        t = asyncio.create_task(g.reader())
        u.q.put_nowait(s[:20])                           # half a sentence, then the error
        u.q.put_nowait(OSError(5))
        await asyncio.sleep(0.03)
        assert g.fill == 0
        u.q.put_nowait(s[20:])                           # its tail alone is no sentence
        u.q.put_nowait(nmea(RMC % 2))
        await asyncio.sleep(0.03)
        t.cancel()

    run(body)
    assert tel.get("lat") == 10.0 and g.read_errors == 1


def test_one_failing_sentence_costs_only_that_sentence():
    c, tel, logs, u, g = rig()
    real = g._rmc
    n = [0]

    def rmc(now):
        n[0] += 1
        if n[0] == 2:
            raise MemoryError("a sentence handler failed")
        return real(now)

    g._rmc = rmc
    g.feed(nmea(RMC % 0) + nmea(RMC % 1) + nmea(RMC % 2))     # one read, three sentences
    assert n[0] == 3 and g.parse_errors == 1 and g.read_errors == 0
    assert g.utc_s is not None and int(g.utc_s) % 60 == 2     # the third was parsed
    assert g.fill == 0
    assert logs[-1] == "gnss: sentence error 1: MemoryError('a sentence handler failed')"


def test_repeated_errors_are_counted_but_not_all_logged(monkeypatch):
    monkeypatch.setattr(G, "READ_RETRY_MS", 0)
    c, tel, logs, u, g = rig()

    async def body():
        t = asyncio.create_task(g.reader())
        for _ in range(250):
            u.q.put_nowait(OSError(5))
        while u.calls < 251:
            await asyncio.sleep(0.001)
        t.cancel()

    run(body)
    assert g.read_errors == 250
    said = [m for m in logs if "read error" in m]
    assert [m.split(":")[1].split()[-1] for m in said] == ["1", "2", "3", "100", "200"]


def test_run_starts_the_reader_again_if_it_ever_ends(monkeypatch):
    """The second line of defence: run() looks at its reader task."""
    c, tel, logs, u, g = rig()
    g.baud = 115200                                      # locked: no probing
    g.gsv_slow = 0
    started = []
    real = g.reader

    async def reader():
        started.append(1)
        if len(started) == 1:
            return                                       # ended, whatever the reason
        await real()

    g.reader = reader

    async def nothing():
        return None

    g.apply_gsv_rate = nothing

    async def sleep(_s):
        await real_sleep(0.001)

    real_sleep = asyncio.sleep
    monkeypatch.setattr(G.asyncio, "sleep", sleep)

    async def body():
        t = asyncio.create_task(g.run())
        for _ in range(20):
            await real_sleep(0.001)
        u.q.put_nowait(nmea(RMC % 3))
        for _ in range(20):
            await real_sleep(0.001)
        t.cancel()

    run(body)
    assert len(started) == 2 and g.reads == 1 and tel.get("lat") == 10.0
    assert [m for m in logs if "reader ended" in m]
