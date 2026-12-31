# SPDX-License-Identifier: GPL-3.0-or-later
"""The ride pipeline (Telemetry, Ride, Recorder) over a replay tape, for the
MicroPython unix port (and CPython, to compare). Run by `tools/replay.sh mpy`:

    micropython tools/replay_mpy.py SRC_DIR TAPE.csv OUT_DIR START_UTC

TAPE.csv is sim.replay.write_csv() output: one row per second, the rider's
state as the simulator's player gives it. Each second the script puts what
the device's sensors would put (wheel revolutions and speed from the speed
sensor, position and GNSS speed, barometric altitude, HR, power, cadence,
temperature), advances a ManualClock by 1 s (ticks start 5 s before the 2^30
wrap) and calls ride.tick(); the ride starts at the first second with speed
and stops at the end. Every 600 s it records gc.mem_free() after a collect
(MicroPython only). Prints one line "RESULT {json}".

This is the closest to the device's heap behaviour available before the
hardware: single-precision floats, MicroPython's allocator and GC; it does
not run the UI, the drivers or asyncio.
"""

import gc
import sys

sys.path.insert(0, sys.argv[1])
CSV = sys.argv[2]
OUT = sys.argv[3]
START = int(sys.argv[4]) if len(sys.argv) > 4 else 1782028800

import json  # noqa: E402

from c706 import compat  # noqa: E402
from c706.record import recorder  # noqa: E402
from c706.telemetry import profile, ride, store  # noqa: E402

MPY = compat.MICROPYTHON


def num(s):
    return float(s) if s else None


CLOCK = sys.argv[5] if len(sys.argv) > 5 else "manual"


class GnssClock:
    """The device's clock logic (c706.hal.base.UtcClock) fed with the GNSS
    time every second, over the manual tick counter."""

    def __init__(self, clk):
        from c706.hal.base import UtcClock
        self.clk = clk
        self.u = UtcClock(ticks=clk.ticks_ms)

    def ticks_ms(self):
        return self.clk.ticks_ms()

    def utc(self):
        return self.u.utc()


def main():
    clk = compat.ManualClock(START, (1 << 30) - 5000)
    gclk = GnssClock(clk) if CLOCK == "utc" else None
    tel = store.Telemetry(gclk if gclk is not None else clk)
    utc_bad = 0
    pd = {"auto_lap_m": 10000, "weight_kg": 72, "ftp": 250}
    if len(sys.argv) > 6:
        pd.update(json.loads(sys.argv[6]))
    p = profile.Profile(pd)
    r = ride.Ride(tel, p)
    rec = recorder.Recorder(tel, r, OUT, 10, 7)
    f = open(CSV)
    f.readline()
    revs = 0.0
    seconds = 0
    mem = [0] * 1000          # mem_free every 600 s, up to 166 h
    nmem = 0
    started = False
    peak_buf = 0
    for line in f:
        v = line.rstrip("\n").split(",")
        if len(v) < 9:
            continue
        lat = num(v[1])
        lon = num(v[2])
        alt = num(v[3])
        spd = num(v[4])
        if spd is not None:
            revs += spd / 2.105
            tel.put("wheel_revs", int(revs))
            tel.put("wheel_speed", spd)
        if lat is not None:
            tel.put("lat", lat)
            tel.put("lon", lon)
            tel.put("gnss_speed", spd if spd is not None else 0.0)
        if alt is not None:
            tel.put("baro_alt", alt)
        for k, i in (("hr", 5), ("power", 6), ("cadence", 7), ("temp", 8)):
            x = num(v[i])
            if x is not None:
                tel.put(k, x)
        clk.advance(1000)
        if gclk is not None:
            gclk.u.set_gnss(clk.utc(), True)
            u = tel.utc()
            if u is None or int(u) != clk.utc():
                utc_bad += 1          # the clock does not give the time it was set to
        if not started and spd:
            r.start()
            started = True
        r.tick()
        seconds += 1
        if rec.w is not None:
            n = rec.w.pending()
            if n > peak_buf:
                peak_buf = n
        if seconds % 600 == 0 and nmem < len(mem):
            gc.collect()
            mem[nmem] = gc.mem_free() if MPY else -1      # preallocated: no growth here
            nmem += 1
    f.close()
    r.stop()
    gc.collect()
    tot = r.total
    res = {
        "seconds": seconds, "timer": tot.timer_s, "elapsed": tot.elapsed_s, "dist": tot.distance,
        "pavg": tot.pwr_avg(), "np": tot.np(), "hr": tot.hr_avg(), "asc": tot.ascent,
        "kcal": tot.kcal(), "laps": r.laps_done, "records": rec.records, "path": rec.last_path,
        "error": repr(rec.error) if rec.error else None,
        "mem_free": [((i + 1) * 600, mem[i] if mem[i] >= 0 else None) for i in range(nmem)],
        "peak_fit_buffer": peak_buf, "micropython": MPY, "clock": CLOCK,
        "utc_wrong_s": utc_bad,
        "end_mem_free": gc.mem_free() if MPY else None,
    }
    print("RESULT " + json.dumps(res))


main()
