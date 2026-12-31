# SPDX-License-Identifier: GPL-3.0-or-later
"""Cost and size of the sensor debug log (c706.diag.sensorlog).

    build/mpunix/micropython tools/sensorlog_bench.py [SECONDS]
    .venv/bin/python tools/sensorlog_bench.py [SECONDS]

A ride of SECONDS (default 3600) of virtual time through the real nRF frame
path: NrfLink.feed() -> AntManager -> decoders, with four paired ANT+
sensors sending a page every 250 ms each (heart rate, power, radar, AXS
shifting), the nRF's battery report once a second, AntManager.tick() and the
log's once-a-second probe() and its writes as on the device. One run with
the log on gives the size; one with the log attached on every other step
gives the time and allocation with and without it on the same heap. Prints the time per page of the whole receive path in
microseconds for both runs (and the difference: the log's cost), the bytes
the log wrote for the hour, the bytes one page allocated with the log
on and off (MicroPython heap; 0 under CPython), then a
"RESULT {json}" line. Files go to build/sensorlog-bench/. Synthetic sensor
numbers only.
"""

import gc
import json
import sys

MPY = sys.implementation.name == "micropython"
if MPY:
    _here = sys.argv[0].rsplit("/", 1)[0] if "/" in sys.argv[0] else "."
    ROOT = _here + "/.."
else:
    import os
    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT + "/src")

import time  # noqa: E402

from c706 import compat  # noqa: E402
from c706.devices import ant, nrf  # noqa: E402
from c706.diag import sensorlog as SL  # noqa: E402
from c706.hal.base import ByteStream  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402

WORK = ROOT + "/build/sensorlog-bench"
SENSORS = ((120, 0x1001), (11, 0x2002), (40, 0x3003), (34, 0x4004))


def _us():
    if MPY:
        return time.ticks_us()
    return int(time.perf_counter() * 1000000)


def _pages(k):
    """One page per sensor for step k (250 ms)."""
    bt = (1024 * k) & 0xFFFF
    w = 200 + (k % 50)
    return (
        (120, bytes((0x04, 0xFF, 0xFF, 0xFF, bt & 0xFF, bt >> 8, k & 0xFF, 140))),
        (11, bytes((0x10, k & 0xFF, 0xFF, 90, (k * w) & 0xFF, ((k * w) >> 8) & 0xFF, w & 0xFF, w >> 8))),
        (40, bytes((0x30, 0, 0, 0, 0, 0, 0, 0))),
        (34, bytes((0x01, k & 0xFF, 0, 0x23, 0x0B, 0xFF, 0xFF, 0x00))),
    )


class App:
    pass


def run(seconds, ab=False):
    """The log on all the time (ab False: size), or attached to the ANT
    manager on every other step only (ab True: time and allocation of the
    same receive path with and without it, interleaved so that heap and cache
    state are the same for both)."""
    for n in SL.NAMES:
        compat.remove(WORK + "/c706/logs/" + n)
    c = compat.ManualClock(utc=1767020591, ticks=1000)
    tel = Telemetry(c)
    s = ByteStream()
    link = nrf.NrfLink(s, tel, clock=c)
    am = ant.AntManager(link, tel, root=None, clock=c)
    link.feed(nrf.reason_frame())
    c.advance(nrf.ANT_HOLDOFF_MS)
    for t, num in SENSORS:
        am.pair(t, num, 1)
    am.start()
    for _ in range(10):
        am.pump()
        c.advance(500)
    s.take()
    for t, num in SENSORS:
        link.feed(nrf.build_frame(4, 1, bytes((0x17, t, num & 0xFF, num >> 8, 1, 3, 0xFF, 0xFF))))
    app = App()
    app.root = WORK
    app.clock = c
    app.devices = link
    app.ant = am
    app.tel = tel
    app.sensors = None
    app.hal = None
    sl = SL.start(app, spawn=False)
    batt = nrf.build_frame(4, 0, bytes((0x52, 0xFF, 0, 0, 0x10, 0x0F, 80, 0xFF)))
    steps = seconds * 4
    # frames built up front: the bench measures the receive path, not the sensor
    frames = []
    for k in range(4):
        frames.append([nrf.build_frame(4, t, p) for t, p in _pages(k)])
    spent = [0, 0]
    pages = [0, 0]
    alloc = [0, 0]
    for k in range(steps):
        fr = frames[k & 3]
        j = 1
        if ab:
            j = k & 1
            am.slog = sl if j else None
        if k % 100 == 0:
            # collections outside the timed part (the device collects between
            # UI frames, main.gc_task); allocation counted with the collector off
            gc.collect()
            gc.disable()
        a0 = gc.mem_alloc() if MPY else 0
        t0 = _us()
        for f in fr:
            link.feed(f)
        t1 = _us()
        if MPY:
            alloc[j] += gc.mem_alloc() - a0
        spent[j] += t1 - t0
        pages[j] += len(fr)
        if k % 100 == 99:
            gc.enable()
        if k % 4 == 0:
            link.feed(batt)
            am.tick()
            sl.probe()
            if sl.due():
                sl.flush()
        c.advance(250)
    gc.enable()
    sl.flush()
    out = {"bytes": sl.bytes_written, "records": sl.records, "dropped": sl.dropped}
    for j, name in ((0, "off"), (1, "on")):
        if pages[j]:
            out["us_" + name] = spent[j] / pages[j]
            out["alloc_" + name] = alloc[j] // pages[j]
    SL.stop(app)
    return out


def main():
    seconds = int(sys.argv[1]) if len(sys.argv) > 1 else 3600
    run(min(seconds, 300), True)          # warm-up
    t = run(seconds, True)
    on = run(seconds, False)
    per_hour = on["bytes"] * 3600 // seconds
    res = {"seconds": seconds, "us_page_off": t["us_off"], "us_page_on": t["us_on"],
           "us_log": t["us_on"] - t["us_off"], "bytes": on["bytes"],
           "bytes_per_hour": per_hour, "alloc_page_off": t["alloc_off"],
           "alloc_page_on": t["alloc_on"], "records": on["records"],
           "dropped": on["dropped"], "impl": sys.implementation.name}
    print("receive path per page: %.1f us without the log, %.1f us with it (+%.1f us)"
          % (t["us_off"], t["us_on"], res["us_log"]))
    print("log: %d bytes (%d records) for %d s of 4 sensors at 4 Hz = %d KB per hour, "
          "%d records dropped" % (on["bytes"], on["records"], seconds, per_hour // 1024, on["dropped"]))
    print("allocated per page: %d bytes without the log, %d with it"
          % (t["alloc_off"], t["alloc_on"]))
    print("RESULT " + json.dumps(res))


main()
