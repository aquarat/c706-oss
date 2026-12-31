# SPDX-License-Identifier: GPL-3.0-or-later
"""A synthetic ride as a FIT file, fast: header messages, one record per
second written straight through the recorder's messages, a lap and the
session and activity from a ride.Acc filled from the same samples. Runs on
CPython and the MicroPython unix port (tests, tools/ride_graphs_bench.py).
No real ride data: everything is made from sines and ramps."""

import math

from c706.record import fit, recorder
from c706.telemetry.ride import Acc

T0 = 1798538400                 # 2026-12-29 10:00:00 UTC


def sample(t):
    """(hr, power, alt m, temp degC, speed m/s) at second t of the ride: each
    hour 20 min flat, a 20 min climb of 180 m, a 20 min descent."""
    seg = t % 3600
    if seg < 1200:
        alt, spd, pwr = 80.0, 9.0, 190
    elif seg < 2400:
        alt, spd, pwr = 80.0 + (seg - 1200) * 0.15, 5.5, 265
    else:
        alt, spd, pwr = 260.0 - (seg - 2400) * 0.15, 12.0, 90
    spd += 0.8 * math.sin(t / 97.0)
    pwr = int(pwr + 20 * math.sin(t / 240.0) + 30 * math.sin(t / 2.3) + 15 * math.sin(t / 0.9))
    if pwr < 0:
        pwr = 0
    hr = int(110 + 0.15 * pwr + 20 * (1 - math.exp(-t / 600.0)) + 3 * math.sin(t / 60.0))
    temp = 14 + int(6 * math.sin(t / 9000.0))
    return hr, pwr, alt, temp, spd


def write(path, seconds, t0=T0, tz_min=60, power=True, temp=True, alt=True, stop_at=None):
    """Write the ride; -> the Acc of its totals. stop_at: a pause of 300 s
    (no records) after that second, as a cafe stop."""
    w = fit.Writer(path)
    recorder.write_header_messages(w, t0, None)
    w.write(recorder.L_EVENT, recorder.EVENT, (fit.ts(t0), 0, 0, 0, 0))
    a = Acc()
    a.reset(t0)
    ring = [0] * 30
    dist_mm = 0
    ts = t0
    alt0 = None
    for t in range(seconds):
        if stop_at is not None and t == stop_at:
            ts += 300
        hr, pwr, al, tc, spd = sample(t)
        dist_mm += int(spd * 1000)
        w.write(recorder.L_RECORD, recorder.RECORD, (
            fit.ts(ts), None, None, (dist_mm + 5) // 10, recorder._alt(al) if alt else None,
            int(spd * 1000), hr, 88, pwr if power else None, tc if temp else None, None, None))
        a.timer_ms += 1000
        a.moving_ms += 1000
        a.hr_sum += hr
        a.hr_n += 1
        a.hr_max = max(a.hr_max, hr)
        if power:
            ring[t % 30] = pwr
            if t >= 29:
                m = sum(ring) / 30.0
                a.np_n += 1
                a.np_mean4 += (m * m * m * m - a.np_mean4) / a.np_n
            a.pwr_sum += pwr
            a.pwr_n += 1
            a.pwr_max = max(a.pwr_max, pwr)
            a.work_j += pwr
        if spd > a.speed_max:
            a.speed_max = spd
        if alt:
            if alt0 is not None and al > alt0:
                a.ascent += al - alt0
            alt0 = al
            a.alt_max = al if a.alt_max is None or al > a.alt_max else a.alt_max
            a.alt_min = al if a.alt_min is None or al < a.alt_min else a.alt_min
        if temp:
            a.temp_sum += tc
            a.temp_n += 1
            a.temp_max = tc if a.temp_max is None or tc > a.temp_max else a.temp_max
        ts += 1
        if t % 600 == 599:
            w.flush(False)
    a.dist_mm = dist_mm
    a.elapsed_ms = (ts - t0) * 1000
    a.end_utc = ts
    a.trigger = 7
    w.write(recorder.L_LAP, recorder.LAP, recorder.lap_values(a, ts))
    recorder.write_end_messages(w, a, ts, 1, None, tz_min)
    w.close()
    return a
