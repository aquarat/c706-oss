# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for the sensor debug log (c706.diag.sensorlog): records
written and read back on the unix port's file system, rotation, and the
allocation budget: a page, status, event, BLE, GC or HEALTH record allocates
nothing, and a page through NrfLink -> AntManager allocates the same with
the log attached as without it. Run by tests/test_build_mpunix.py under the
unix port (plain asserts) and by pytest on CPython (budgets skipped there).
Synthetic sensor numbers only."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")

import gc  # noqa: E402

from c706 import compat  # noqa: E402
from c706.devices import ant, nrf  # noqa: E402
from c706.diag import sensorlog as SL  # noqa: E402
from c706.hal.base import ByteStream  # noqa: E402

MPY = sys.implementation.name == "micropython"
WORK = "build/mpy-sensorlog"
PAGE = b"\x10\x01\xff\x5a\x10\x20\xc8\x00"
STATUS = b"\x17\x0b\x02\x20\x01\x04\xff\xff"


def _fresh(name):
    root = WORK + "/" + name
    for n in SL.NAMES:
        compat.remove(root + "/" + SL.LOG_DIR + "/" + n)
    return root


def _read(path):
    try:
        with open(path, "rb") as f:
            return f.read()
    except OSError:
        return b""


def test_written_and_rotated():
    root = _fresh("rw")
    c = compat.ManualClock(utc=1767020591, ticks=5000)
    sl = SL.SensorLog(root, c, file_max=600)
    for i in range(40):
        sl.page(11, PAGE)
        c.advance(250)
    assert sl.flush()
    data = _read(root + "/c706/logs/sensors.slg")
    assert data[:8] == SL.HEADER and data[8:12] == SL.SYNC_MAGIC
    assert data[24] == SL.K_PAGE and data[27] == 11 and data[28:36] == PAGE
    assert len(data) == 8 + 16 + 40 * 12
    for i in range(40):
        sl.page(11, PAGE)
        c.advance(250)
    sl.flush()
    assert sl.rotations == 1 and len(_read(root + "/c706/logs/sensors.1.slg")) == len(data)


def _rig():
    c = compat.ManualClock(ticks=1000)
    link = nrf.NrfLink(ByteStream(), None, clock=c)
    am = ant.AntManager(link, None, root=None, clock=c)
    link.feed(nrf.reason_frame())
    c.advance(nrf.ANT_HOLDOFF_MS)
    am.pair(11, 0x2002, 1)
    am.start()
    am.pump()
    link.feed(nrf.build_frame(4, 1, STATUS[:5] + b"\x03\xff\xff"))
    return c, link, am


def test_allocation_budgets():
    if not MPY:
        return
    c = compat.ManualClock(ticks=0)
    sl = SL.SensorLog(_fresh("alloc"), c)
    h = [1] * SL.H_FIELDS
    note = b"\x00\x8c"
    for _ in range(3):
        sl.page(11, PAGE)
        sl.status(STATUS)
        sl.ant_event(SL.EV_LOST_STATUS, 11, 3000)
        sl.ble(1, 40, note)
        sl.gc(12)
        sl.health(h)
    gc.collect()
    gc.disable()
    try:
        a0 = gc.mem_alloc()
        for _ in range(50):
            c.advance(250)
            sl.page(11, PAGE)
            sl.status(STATUS)
            sl.ant_event(SL.EV_LOST_STATUS, 11, 3000)
            sl.ble(1, 40, note)
            sl.gc(12)
            sl.health(h)
        a1 = gc.mem_alloc()
    finally:
        gc.enable()
    assert a1 - a0 == 0, a1 - a0
    # the receive path: the same allocation with the log attached as without
    c, link, am = _rig()
    f = nrf.build_frame(4, 11, PAGE)
    sl2 = SL.SensorLog(_fresh("alloc2"), c)
    out = []
    for attach in (False, True, False, True):
        am.slog = sl2 if attach else None
        link.feed(f)
        gc.collect()
        gc.disable()
        try:
            a0 = gc.mem_alloc()
            for _ in range(20):
                c.advance(250)
                link.feed(f)
            out.append(gc.mem_alloc() - a0)
        finally:
            gc.enable()
    assert out[1] <= out[0] and out[3] <= out[2], out
    assert sl2.pages >= 40
