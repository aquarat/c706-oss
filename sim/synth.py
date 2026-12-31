# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic ride tapes.

A rider does laps of a closed loop around a centre point: two climbs per lap
with their descents (coasting on the steep parts), a warm-up, steady riding,
a block of 2-minute intervals, three stops (traffic lights and a longer cafe
stop, so auto-pause triggers) and a cool-down. Speed comes from a simple
power/grade/drag model, HR follows power with lag, cadence follows power.
Output is byte-reproducible for a given seed.

    python -m sim.synth -o ride.tape.jsonl [--minutes 60] [--seed 1]
        [--lat 52.6675 --lon -0.72] [--loop-km 10]
"""

import argparse
import math
import random

from sim import tape as tapemod

# Default area: Oakham, so the 10 km default loop stays inside the maps test
# pack (tests/data/maps/oakham.json, bounds -0.76..-0.68 E, 52.645..52.69 N).
# Change with --lat/--lon. The loop is a smooth shape, not real roads.
DEFAULT_LAT = 52.6675
DEFAULT_LON = -0.72
DEFAULT_START_UTC = 1782028800.0   # 2026-06-21 08:00:00 UTC

G = 9.81


class Course:
    """A closed loop of `length_m` with an elevation profile."""

    def __init__(self, lat0, lon0, length_m, base_alt=110.0, seed=1):
        self.lat0 = lat0
        self.lon0 = lon0
        rnd = random.Random(seed)
        phase = rnd.uniform(0, 2 * math.pi)
        # shape r(theta) in units of R, then scale R to the requested length
        pts = []
        n = 720
        for i in range(n):
            th = 2 * math.pi * i / n
            r = 1.0 + 0.22 * math.sin(3 * th + phase) + 0.08 * math.sin(5 * th)
            pts.append((r * math.cos(th), r * math.sin(th)))
        per = 0.0
        for i in range(n):
            a = pts[i]
            b = pts[(i + 1) % n]
            per += math.hypot(b[0] - a[0], b[1] - a[1])
        scale = length_m / per
        self.xy = [(x * scale, y * scale) for x, y in pts]
        self.cum = [0.0]
        for i in range(n):
            a = self.xy[i]
            b = self.xy[(i + 1) % n]
            self.cum.append(self.cum[-1] + math.hypot(b[0] - a[0], b[1] - a[1]))
        self.length = self.cum[-1]
        self.base_alt = base_alt
        # climbs: (centre as a fraction of the lap, height m, half-width m)
        self.hills = [(0.22, 85.0, 1700.0), (0.66, 40.0, 900.0)]
        # stops: (fraction of the lap, seconds), applied on the first lap only
        self.stops = [(0.10, 35.0), (0.45, 150.0), (0.83, 45.0)]

    def alt(self, s):
        s = s % self.length
        h = self.base_alt
        for c, height, half in self.hills:
            d = s - c * self.length
            # periodic distance to the hill centre
            d = (d + self.length / 2) % self.length - self.length / 2
            if abs(d) < half:
                h += height * 0.5 * (1 + math.cos(math.pi * d / half))
        return h

    def grade(self, s):
        return (self.alt(s + 5.0) - self.alt(s - 5.0)) / 10.0

    def latlon(self, s):
        s = s % self.length
        lo = 0
        hi = len(self.cum) - 1
        while hi - lo > 1:
            mid = (lo + hi) // 2
            if self.cum[mid] <= s:
                lo = mid
            else:
                hi = mid
        seg = self.cum[lo + 1] - self.cum[lo]
        f = (s - self.cum[lo]) / seg if seg > 0 else 0.0
        a = self.xy[lo]
        b = self.xy[(lo + 1) % len(self.xy)]
        x = a[0] + (b[0] - a[0]) * f
        y = a[1] + (b[1] - a[1]) * f
        lat = self.lat0 + math.degrees(y / tapemod.EARTH_R)
        lon = self.lon0 + math.degrees(x / (tapemod.EARTH_R * math.cos(math.radians(self.lat0))))
        return lat, lon


def plan_power(t, total, ftp):
    """Target power (W) for time t of a ride lasting `total` seconds."""
    if t < 600:
        return 0.48 * ftp + 0.24 * ftp * t / 600
    if t > total - 300:
        return 0.52 * ftp
    ib = 0.42 * total            # interval block start
    if ib <= t < ib + 5 * 240:
        k = (t - ib) % 240
        return 1.22 * ftp if k < 120 else 0.5 * ftp
    return 0.74 * ftp


def speed_step(v, p, grade, dt=1.0, mass=80.0, crr=0.005, cda=0.32, rho=1.2):
    th = math.atan(grade)
    f_res = mass * G * (crr * math.cos(th) + math.sin(th)) + 0.5 * rho * cda * v * v
    f_drive = p / max(v, 1.5)
    a = (f_drive - f_res) / mass
    v = max(0.0, v + a * dt)
    return min(v, 16.0)          # brakes on long descents


def generate(minutes=60.0, seed=1, lat=DEFAULT_LAT, lon=DEFAULT_LON, loop_km=10.0,
             ftp=250.0, start_utc=DEFAULT_START_UTC, name="synthetic loop"):
    rnd = random.Random(seed)
    course = Course(lat, lon, loop_km * 1000.0, seed=seed)
    total = int(minutes * 60)
    s = 0.0
    v = 0.0
    hr = 62.0
    stops = [(f * course.length, d) for f, d in course.stops]
    stop_left = 0.0
    recs = []
    for t in range(total + 1):
        grade = course.grade(s)
        target = plan_power(t, total, ftp)
        if grade > 0.025:
            target = max(target, 1.02 * ftp)
        coasting = grade < -0.035
        stopping = False
        if stops and stop_left <= 0:
            dist = stops[0][0] - s
            if 0 <= dist < max(6.0, v * v / 3.0):   # braking at ~1.5 m/s^2
                stopping = True
                if v < 0.6 or dist < 2.0:
                    stop_left = stops[0][1]
                    stops.pop(0)
                    v = 0.0
        if stop_left > 0:
            stop_left -= 1
            p = 0.0
            v = 0.0
        elif stopping:
            p = 0.0
            v = max(0.0, v - 1.5)
        elif coasting:
            p = 0.0
            v = speed_step(v, 0.0, grade)
        else:
            p = max(0.0, target * (1 + rnd.gauss(0, 0.07)))
            v = speed_step(v, p, grade)
        s += v
        # heart rate: first-order lag towards a power-dependent target, slow drift
        hr_target = 60 + 102 * min(1.25, p / ftp) ** 0.8 + t / 600.0
        tau = 25.0 if hr_target > hr else 70.0
        hr += (hr_target - hr) / tau
        cad = 0.0
        if p > 0 and v > 1.0:
            cad = 86 + 10 * (p / ftp - 0.75) - 120 * max(0.0, grade) + rnd.gauss(0, 1.5)
            cad = max(55.0, min(110.0, cad))
        la, lo = course.latlon(s)
        alt = course.alt(s)
        temp = 18.0 + 2.5 * math.sin(t / 2400.0) - 0.0065 * (alt - course.base_alt)
        recs.append({
            "t": float(t),
            "lat": round(la, 7), "lon": round(lo, 7), "alt": round(alt, 1),
            "speed": round(v, 2),
            "hr": int(round(hr + rnd.gauss(0, 0.6))),
            "power": int(round(p)),
            "cadence": int(round(cad)),
            "temp": round(temp, 1),
        })
    header = {
        "v": 1, "kind": "c706-tape", "name": name, "source": "synth",
        "start_utc": start_utc,
        "meta": {"seed": seed, "minutes": minutes, "loop_m": round(course.length, 1),
                 "centre": [lat, lon], "ftp": ftp},
    }
    return tapemod.Tape(header, recs)


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m sim.synth", description=__doc__.split("\n")[0])
    ap.add_argument("-o", "--out", required=True)
    ap.add_argument("--minutes", type=float, default=60.0)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--lat", type=float, default=DEFAULT_LAT)
    ap.add_argument("--lon", type=float, default=DEFAULT_LON)
    ap.add_argument("--loop-km", type=float, default=10.0)
    ap.add_argument("--ftp", type=float, default=250.0)
    ap.add_argument("--start-utc", type=float, default=DEFAULT_START_UTC)
    a = ap.parse_args(argv)
    t = generate(a.minutes, a.seed, a.lat, a.lon, a.loop_km, a.ftp, a.start_utc)
    tapemod.save(a.out, t)
    print("wrote %s: %d records, %.1f km loop" % (a.out, len(t.records), t.header["meta"]["loop_m"] / 1000))


if __name__ == "__main__":
    main()
