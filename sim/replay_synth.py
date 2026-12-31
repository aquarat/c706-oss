# SPDX-License-Identifier: GPL-3.0-or-later
"""Real-ride replay, part 5: synthetic rides with the shape of real ones.

The committed replay tests cannot use the owner's rides (they hold home and
routes), so these rides copy their statistical shape, not their positions:
stops of every length (traffic lights, cafes, a night's sleep), standing
recordings and recordings with gaps (auto-paused source devices), climbs and
descents up to 18 m/s with hairpins, walking pace around the auto-pause
thresholds, sensor gaps, GNSS gaps, single-sample spikes (2100 W, 248 rpm)
and the time of day (a start before local midnight). Positions are a path
drawn from the segments' headings around the simulator's default area
(sim.synth, Oakham), not real roads.

    build(segments, start_utc, seed) -> Tape
    scenario_tape(name) -> Tape (normalised, with the lead-in)
    soak_tape(hours) -> Tape
    SCENARIOS: name -> {"about", "faults", "profile", "expect", "run"}

Segments: dicts with "kind":
  ride     seconds, speed (m/s), grade (%), turn (deg/s), drop (fields left out)
  climb    gain (m), grade (%), speed, hairpins (count)
  descent  loss (m), grade (%), vmax (m/s), hairpins
  stop     seconds, every (s between standing samples; default 1), hr
  gap      seconds (no samples at all: the source device was paused)
  spike    field, value (one sample)
"""

import math
import random

from sim import synth
from sim import tape as tapemod
from sim.replay import normalise

M_PER_DEG = 111195.0
MASS = 82.0
CRR = 0.005
CDA = 0.32
RHO = 1.2


def power_for(v, grade_pct):
    """Rider power (W) to hold v (m/s) on the grade; 0 when coasting."""
    g = grade_pct / 100.0
    p = v * (MASS * 9.81 * (g + CRR) + 0.5 * RHO * CDA * v * v)
    return max(0.0, p)


class _Rider:
    def __init__(self, start_utc, seed, lat0, lon0, alt0=110.0, temp0=16.0):
        self.rnd = random.Random(seed)
        self.t = 0.0
        self.lat = lat0
        self.lon = lon0
        self.alt = alt0
        self.heading = 30.0
        self.hr = 95.0
        self.temp = temp0
        self.recs = []
        self.start_utc = start_utc

    def _move(self, v, turn):
        self.heading = (self.heading + turn) % 360.0
        h = math.radians(self.heading)
        self.lat += v * math.cos(h) / M_PER_DEG
        self.lon += v * math.sin(h) / (M_PER_DEG * math.cos(math.radians(self.lat)))

    def _hr_toward(self, target, k=0.04):
        self.hr += (target - self.hr) * k + self.rnd.gauss(0, 0.4)

    def emit(self, v, power, cadence, drop=(), extra=None):
        r = {"t": round(self.t, 3), "lat": round(self.lat, 7), "lon": round(self.lon, 7),
             "alt": round(self.alt, 2), "speed": round(max(0.0, v), 3),
             "hr": int(round(self.hr)), "power": int(round(power)) if power is not None else None,
             "cadence": int(round(cadence)) if cadence is not None else None,
             "temp": round(self.temp, 1)}
        for k in drop:
            r[k] = None
        if extra:
            r.update(extra)
        self.recs.append(dict((k, v_) for k, v_ in r.items() if v_ is not None or k == "t"))

    def ride(self, seconds, speed, grade=0.0, turn=0.0, drop=(), power_scale=1.0, cad=88.0,
             vmax=None):
        n = int(seconds)
        for _ in range(n):
            v = speed + self.rnd.gauss(0, 0.15 * max(0.3, speed / 8.0))
            if vmax is not None:
                v = min(v, vmax)
            v = max(0.0, v)
            p = power_for(v, grade) * power_scale
            if p > 0:
                p *= 1.0 + self.rnd.gauss(0, 0.08)
            c = 0.0 if p < 15 else cad + self.rnd.gauss(0, 3)
            self._hr_toward(95 + p * 0.26)
            self._move(v, turn + self.rnd.gauss(0, 0.8))
            self.alt += v * grade / 100.0
            self.emit(v, p, c, drop)
            self.t += 1.0

    def climb(self, gain, grade=7.0, speed=4.5, hairpins=0, drop=()):
        dist = gain / (grade / 100.0)
        secs = int(dist / speed)
        self._with_hairpins(secs, hairpins, lambda s, turn: self.ride(
            s, speed, grade, turn, drop, cad=78.0))

    def descent(self, loss, grade=-7.0, vmax=18.0, hairpins=0, drop=()):
        dist = loss / (-grade / 100.0)
        v_avg = vmax * 0.95
        secs = int(dist / v_avg)
        self._with_hairpins(secs, hairpins, lambda s, turn: self.ride(
            s, v_avg, grade, turn, drop, power_scale=0.0, vmax=vmax))

    def _with_hairpins(self, secs, hairpins, go):
        if hairpins <= 0:
            go(secs, 0.0)
            return
        part = max(1, secs // (hairpins + 1))
        for i in range(hairpins):
            go(part, 0.0)
            # a hairpin: 180 degrees in 12 s at walking-ish speed
            go(12, 15.0 if i % 2 == 0 else -15.0)
        go(max(0, secs - part * hairpins - 12 * hairpins), 0.0)

    def stop(self, seconds, every=1.0, hr=None):
        end = self.t + seconds
        while self.t < end - 1e-6:
            self._hr_toward(hr if hr is not None else 75.0, 0.02)
            self.emit(0.0, 0, 0)
            self.t += every

    def gap(self, seconds):
        self.t += seconds

    def spike(self, field, value):
        if self.recs:
            self.recs[-1][field] = value


def build(segments, start_utc=synth.DEFAULT_START_UTC, seed=5, name="synthetic",
          lat0=synth.DEFAULT_LAT, lon0=synth.DEFAULT_LON):
    r = _Rider(start_utc, seed, lat0, lon0)
    for seg in segments:
        seg = dict(seg)
        k = seg.pop("kind")
        getattr(r, k)(**seg)
    header = {"v": 1, "kind": "c706-tape", "name": name, "source": "replay-synth",
              "start_utc": start_utc, "meta": {"seed": seed}}
    return tapemod.Tape(header, r.recs)


def _midnight_local(tz_min, minutes_before):
    """A start time `minutes_before` local midnight (2026-06-21, tz_min east)."""
    midnight_utc = 1782086400 - tz_min * 60       # 2026-06-22 00:00 local
    return float(midnight_utc - minutes_before * 60)


SCENARIOS = {
    "short": {
        "about": "90 s ride, no positions (GNSS-free), power/HR/cadence spikes",
        "segments": [dict(kind="ride", seconds=8, speed=3.0, drop=("lat", "lon")),
                     dict(kind="ride", seconds=40, speed=9.0, drop=("lat", "lon")),
                     dict(kind="spike", field="power", value=997),
                     dict(kind="ride", seconds=40, speed=9.0, drop=("lat", "lon"))],
        "expect": {"check_totals": True},
    },
    "alpine": {
        "about": "1.25 h: climb 600 m with hairpins, cafe stop, descent to 18 m/s, sensor gaps",
        "segments": [dict(kind="ride", seconds=600, speed=8.5, grade=0.5),
                     dict(kind="climb", gain=300, grade=7.0, speed=4.4, hairpins=6),
                     dict(kind="spike", field="power", value=2100),
                     dict(kind="climb", gain=300, grade=8.0, speed=3.9, hairpins=6,
                          drop=("hr",)),
                     dict(kind="stop", seconds=420),
                     dict(kind="descent", loss=600, grade=-7.5, vmax=18.0, hairpins=10),
                     dict(kind="spike", field="cadence", value=248),
                     dict(kind="ride", seconds=900, speed=9.0, grade=-0.3)],
        "expect": {},
    },
    "stops": {
        "about": "2.5 h with 25 short stops, a 30 min cafe stop and a 40 min paused gap",
        "segments": [],      # filled below
        "expect": {},
    },
    "midnight": {
        "about": "starts 23:35 local, crosses midnight, 6 h overnight stop, walking pace",
        "start": _midnight_local(120, 25),
        "profile": {"tz_min": 120},
        "segments": [dict(kind="ride", seconds=1200, speed=6.0),
                     dict(kind="stop", seconds=6 * 3600, every=20.0, hr=55),
                     dict(kind="ride", seconds=900, speed=1.1),
                     dict(kind="ride", seconds=300, speed=0.6),
                     dict(kind="ride", seconds=900, speed=5.0)],
        "expect": {},
    },
    "mtb": {
        "about": "1.5 h MTB: slow, walking with no cadence, GNSS gaps under trees",
        "segments": [dict(kind="ride", seconds=900, speed=4.0, grade=2.0, turn=2.0),
                     dict(kind="ride", seconds=240, speed=1.2, grade=12.0, cad=0.0,
                          power_scale=0.0),
                     dict(kind="ride", seconds=600, speed=3.5, grade=3.0, turn=3.0,
                          drop=("lat", "lon")),
                     dict(kind="descent", loss=150, grade=-9.0, vmax=11.0, hairpins=4),
                     dict(kind="ride", seconds=1200, speed=3.0, grade=1.0, turn=4.0),
                     dict(kind="gap", seconds=120),
                     dict(kind="ride", seconds=1500, speed=4.5)],
        "expect": {},
    },
    "sensorfaults": {
        "about": "1 h ride: ANT+ HR/power/speed dropouts, GNSS loss 5 min, cold restart",
        "segments": [dict(kind="ride", seconds=3600, speed=8.0, turn=0.3)],
        "faults": ["antdrop:hr@600+120", "antdrop:power@900+40", "antdrop:speed@1200+300",
                   "gnssloss@1800+300", "gnsscold@2400", "gnssreset@3000"],
        "expect": {"tol": {"distance_m": (0.03, 50.0)}},
    },
    "blefaults": {
        "about": "40 min ride on BLE sensors: link losses and notification floods",
        "segments": [dict(kind="ride", seconds=2400, speed=8.0, turn=0.3)],
        "faults": ["bledrop:hr@500+60", "bledrop:power@800+200", "bleflood:hr:200@1200+20",
                   "bleflood:power:400@1500+20", "bledrop:all@1800+30"],
        "run": {"sensors": "ble"},
        "expect": {"tol": {"distance_m": (0.03, 50.0)}},
    },
    "linefaults": {
        "about": "40 min ride: duplicate and garbled NMEA, duplicate and garbled nRF frames",
        "segments": [dict(kind="ride", seconds=2400, speed=8.0, turn=0.3)],
        "faults": ["nmeadup@400+120", "nmeagarble@700+120", "nrfdup@1000+60",
                   "nrfgarble@1300+60"],
        "expect": {},
    },
    "storagefaults": {
        "about": "40 min ride: one write error, then the eMMC full for 5 minutes",
        "segments": [dict(kind="ride", seconds=2400, speed=8.0, turn=0.3)],
        "faults": ["writeerr@600", "emmcfull@1200+300"],
        "expect": {"recorder_error_ok": True},
    },
    "powercut": {
        "about": "1 h ride, power lost at 25 min (torn write), boot, ride on",
        "segments": [dict(kind="ride", seconds=3600, speed=8.0, turn=0.3)],
        "faults": ["powercut:5@1500"],
        "expect": {"check_totals": False},
    },
    "clockjump": {
        "about": "RTC 1 h fast, GNSS fix only after 6 min: the clock jumps back mid-ride",
        "segments": [dict(kind="ride", seconds=1800, speed=8.0, turn=0.3)],
        "run": {"rtc_offset": 3600.0, "fix_delay": 360.0},
        "expect": {"tol": {"elapsed_s": (0.0, 40.0)}},
    },
    "clockunset": {
        "about": "RTC never set, GNSS fix only after 6 min: no time at the start",
        "segments": [dict(kind="ride", seconds=1800, speed=8.0, turn=0.3)],
        "run": {"rtc_unset": True, "fix_delay": 360.0},
        "expect": {},
    },
}


def _stops_segments():
    rnd = random.Random(9)
    segs = []
    for i in range(25):
        segs.append(dict(kind="ride", seconds=rnd.randint(120, 420), speed=rnd.uniform(6.5, 9.5),
                         turn=rnd.uniform(-1, 1)))
        segs.append(dict(kind="stop", seconds=rnd.randint(15, 75)))
        if i == 10:
            segs.append(dict(kind="stop", seconds=1800))
        if i == 18:
            segs.append(dict(kind="gap", seconds=2400))
    return segs


SCENARIOS["stops"]["segments"] = _stops_segments()


def scenario_tape(name, lead_in_s=60.0):
    sc = SCENARIOS[name]
    raw = build(sc["segments"], start_utc=sc.get("start", synth.DEFAULT_START_UTC),
                name="scenario " + name)
    return normalise(raw, lead_in_s)


def soak_tape(hours=24.0, seed=21):
    """`hours` of riding: blocks of riding, stops, climbs and descents, a gap."""
    rnd = random.Random(seed)
    segs = []
    total = 0.0
    while total < hours * 3600:
        kind = rnd.random()
        if kind < 0.55:
            s = rnd.randint(600, 2400)
            segs.append(dict(kind="ride", seconds=s, speed=rnd.uniform(5, 10), turn=rnd.uniform(-1, 1)))
        elif kind < 0.7:
            g = rnd.randint(80, 400)
            segs.append(dict(kind="climb", gain=g, grade=rnd.uniform(4, 9), speed=4.5,
                             hairpins=rnd.randint(0, 6)))
            s = g / (rnd.uniform(4, 9) / 100.0) / 4.5
            segs.append(dict(kind="descent", loss=g, grade=-rnd.uniform(4, 9), vmax=16.0))
            s *= 1.3
        elif kind < 0.92:
            s = rnd.choice((20, 40, 90, 300, 900))
            segs.append(dict(kind="stop", seconds=s, every=1.0 if s < 300 else 10.0))
        else:
            s = rnd.choice((120, 600, 1800))
            segs.append(dict(kind="gap", seconds=s))
        total += s
    raw = build(segs, name="soak %g h" % hours, seed=seed)
    return normalise(raw)
