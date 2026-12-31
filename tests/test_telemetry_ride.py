# SPDX-License-Identifier: GPL-3.0-or-later
"""Ride statistics against synthetic 1 Hz rides with known answers.

make_ride() is also used by tests/test_record_fit.py.
"""

import math
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

import pytest  # noqa: E402

from c706.compat import ManualClock  # noqa: E402
from c706.telemetry import ride as ride_mod, store, zones  # noqa: E402
from c706.telemetry.profile import Profile  # noqa: E402

T0 = 1767261600  # 2026-01-01 10:00:00 UTC
LAT0 = 51.5
LON0 = -0.12
M_PER_DEG_LAT = 111194.9


def schedule():
    """Per-second (power, cadence, speed m/s, d_alt m) for a 2 h ride.

    10 min warm-up, 5 x (5 min hard / 5 min easy), a 60 s stop, a 10 min
    climb (+0.5 m/s), a 5 min descent coasting (-1 m/s), then steady riding.
    """
    out = []
    for _ in range(600):
        out.append((150, 85, 7.0, 0.0))
    for _ in range(5):
        for _ in range(300):
            out.append((300, 95, 9.0, 0.0))
        for _ in range(300):
            out.append((150, 85, 7.0, 0.0))
    for _ in range(60):
        out.append((0, 0, 0.0, 0.0))
    for _ in range(600):
        out.append((260, 75, 4.0, 0.5))
    for _ in range(300):
        out.append((0, 0, 12.0, -1.0))
    while len(out) < 7200:
        out.append((200, 90, 8.0, 0.0))
    return out


def hr_for(power):
    return 100 + power * 0.25


class Sim:
    """Feeds a schedule into a Telemetry/Ride pair, like the sensor tasks would."""

    def __init__(self, profile=None, gnss=True, wheel=True, baro=True):
        self.clock = ManualClock(utc=T0, ticks=(1 << 30) - 5000)  # wraps early on
        self.tel = store.Telemetry(self.clock)
        self.profile = profile or Profile()
        self.ride = ride_mod.Ride(self.tel, self.profile)
        self.ride.raise_listener_errors = True
        self.gnss = gnss
        self.wheel = wheel
        self.baro = baro
        self.lat = LAT0
        self.alt = 100.0
        self.revs = 0.0
        self.samples = []   # what was fed while the timer was running

    def step(self, power, cadence, speed, dalt, extra=None):
        tel = self.tel
        self.alt += dalt
        if power is not None:
            tel.put("power", power)
            tel.put("hr", hr_for(power))
            tel.put("cadence", cadence)
        if self.wheel:
            self.revs += speed / (self.profile.wheel_mm / 1000.0)
            tel.put("wheel_revs", int(self.revs))
            tel.put("wheel_speed", speed)
        self.lat += speed / M_PER_DEG_LAT
        if self.gnss:
            tel.put("lat", self.lat)
            tel.put("lon", LON0)
            tel.put("gnss_speed", speed)
            tel.put("gnss_alt", self.alt + 3.0)
        if self.baro:
            tel.put("baro_alt", self.alt)
        tel.put("temp", 18.0)
        if extra:
            for k in extra:
                tel.put(k, extra[k])
        self.clock.advance(1000)
        self.ride.tick()
        # tick() decides auto-pause first, then accumulates if still running
        if self.ride.state == ride_mod.RUNNING and self.samples is not None:
            self.samples.append((power, cadence, speed))


def make_ride(profile=None, listeners=(), stop=True, sched=None, **kw):
    sim = Sim(profile, **kw)
    for fn in listeners:
        sim.ride.listeners.append(fn)
    sim.ride.start()
    for s in (sched or schedule()):
        sim.step(*s)
    if stop:
        sim.ride.stop()
    return sim


def np_reference(powers):
    """Coggan NP: 30 s rolling mean, 4th power mean, 4th root."""
    roll = []
    acc = []
    for p in powers:
        roll.append(p)
        if len(roll) > 30:
            roll.pop(0)
        if len(roll) == 30:
            m = sum(roll) / 30.0
            acc.append(m ** 4)
    return (sum(acc) / len(acc)) ** 0.25


@pytest.fixture(scope="module")
def full():
    return make_ride()


def test_timer_and_autopause(full):
    r = full.ride
    assert r.state == ride_mod.STOPPED
    # the 60 s stop: 3 s below 1.5 km/h then paused until speed returns
    t = r.total
    assert t.elapsed_s == pytest.approx(7200, abs=1)
    assert 7200 - 60 <= t.timer_s <= 7200 - 60 + 3
    assert t.moving_s <= t.timer_s


def test_averages(full):
    t = full.ride.total
    ps = [s[0] for s in full.samples]
    cs = [s[1] for s in full.samples]
    assert t.pwr_avg() == pytest.approx(sum(ps) / len(ps), rel=1e-3)
    nz = [p for p in ps if p]
    assert t.pwr_avg_nz() == pytest.approx(sum(nz) / len(nz), rel=1e-3)
    cnz = [c for c in cs if c]
    assert t.cad_avg() == pytest.approx(sum(cnz) / len(cnz), rel=1e-3)
    assert t.cad_avg0() == pytest.approx(sum(cs) / len(cs), rel=1e-3)
    assert t.pwr_max == 300
    assert t.hr_max == int(hr_for(300) + 0.5)
    assert t.speed_max == pytest.approx(12.0)
    assert t.kj() == pytest.approx(sum(ps) / 1000.0, rel=1e-3)


def test_normalised_power(full):
    ps = [s[0] for s in full.samples]
    assert full.ride.total.np() == pytest.approx(np_reference(ps), rel=2e-3)
    assert full.ride.total.np() > full.ride.total.pwr_avg()
    assert full.ride.get("if") == pytest.approx(full.ride.total.np() / 200.0)


def test_distance_from_wheel(full):
    # wheel revolutions are integers: distance within one wheel turn of the truth
    true = sum(s[2] for s in full.samples)
    assert full.ride.total.distance == pytest.approx(true, abs=10 * 2.105)


def test_distance_from_gnss_only():
    sim = make_ride(wheel=False)
    true = sum(s[2] for s in sim.samples)
    # GNSS steps below 2 km/h are dropped; within 0.5 %
    assert sim.ride.total.distance == pytest.approx(true, rel=5e-3)


def test_ascent_descent(full):
    t = full.ride.total
    assert t.ascent == pytest.approx(300.0, abs=5.0)
    assert t.descent == pytest.approx(300.0, abs=5.0)
    assert t.alt_max == pytest.approx(400.0, abs=3.0)


def test_grade_on_climb():
    sched = [(200, 90, 8.0, 0.0)] * 60 + [(260, 75, 4.0, 0.4)] * 120
    sim = make_ride(sched=sched, stop=False)
    assert sim.ride.grade == pytest.approx(10.0, abs=0.5)
    assert sim.tel.get("grade") == pytest.approx(10.0, abs=0.5)
    assert sim.ride.vam == pytest.approx(0.4 * 3600, rel=0.05)


def test_time_in_zone(full):
    p = full.profile
    t = full.ride.total
    hz = [0] * 6
    pz = [0] * 8
    for pw, cad, spd in full.samples:
        hz[zones.zone_of("hr", int(hr_for(pw) + 0.5), p)] += 1
        pz[zones.zone_of("power", pw, p)] += 1
    assert list(t.hr_zone_s) == hz
    assert list(t.power_zone_s) == pz
    assert sum(t.power_zone_s) == len(full.samples)


def test_calories_power(full):
    ps = [s[0] for s in full.samples]
    assert full.ride.total.kcal() == pytest.approx(sum(ps) / 990.0, rel=1e-3)


def test_calories_hr_and_speed_fallbacks():
    p = Profile({"weight_kg": 70, "birth_year": 1986, "sex": "f"})
    sim = Sim(p)
    sim.ride.start()
    for _ in range(60):
        sim.tel.put("hr", 150)
        sim.tel.put("wheel_speed", 8.0)
        sim.clock.advance(1000)
        sim.ride.tick()
    age = p.age(sim.tel.utc())
    per_min = (-20.4022 + 0.4472 * 150 - 0.1263 * 70 + 0.0740 * age) / 4.184
    assert sim.ride.kcal_source == "hr"
    assert sim.ride.total.kcal() == pytest.approx(per_min, rel=1e-2)
    sim2 = Sim(Profile({"weight_kg": 80}))
    sim2.ride.start()
    for _ in range(3600):
        sim2.tel.put("wheel_speed", 25 / 3.6)   # 25 km/h: MET 10.5
        sim2.clock.advance(1000)
        sim2.ride.tick()
    assert sim2.ride.kcal_source == "speed"
    assert sim2.ride.total.kcal() == pytest.approx(10.5 * 80, rel=1e-2)


def test_manual_and_auto_laps():
    laps = []
    p = Profile({"auto_lap_m": 1000})

    def on(ev, r):
        if ev == "lap":
            laps.append((r.prev_lap.trigger, r.prev_lap.distance, r.prev_lap.timer_s))
    sched = [(200, 90, 10.0, 0.0)] * 450
    sim = make_ride(profile=p, listeners=[on], sched=sched, stop=False)
    # 4500 m at 10 m/s: 4 auto laps of 1000 m
    assert [l[0] for l in laps] == ["distance"] * 4
    for l in laps:
        assert l[1] == pytest.approx(1000.0, abs=0.01)
    assert sim.ride.get("laps") == 5
    sim.ride.lap()
    assert laps[-1][0] == "manual"
    assert laps[-1][1] == pytest.approx(500.0, abs=25)
    assert sim.ride.get("lap_distance") == 0
    assert sim.ride.get("prev_lap_distance") == pytest.approx(laps[-1][1])
    sim.ride.stop()
    assert laps[-1][0] == "session_end"
    total = sum(l[1] for l in laps)
    assert total == pytest.approx(sim.ride.total.distance, abs=0.01)


def test_manual_pause_not_auto_resumed():
    sim = Sim()
    sim.ride.start()
    sim.step(200, 90, 8.0, 0)
    sim.ride.pause()
    for _ in range(10):
        sim.step(200, 90, 8.0, 0)
    assert sim.ride.state == ride_mod.PAUSED
    t = sim.ride.total.timer_s
    sim.ride.resume()
    sim.step(200, 90, 8.0, 0)
    assert sim.ride.total.timer_s == t + 1
    assert sim.ride.total.elapsed_s == 12


def test_autopause_events():
    evs = []
    sim = Sim()
    sim.ride.listeners.append(lambda ev, r: evs.append(ev) if ev != "tick" else None)
    sim.ride.start()
    for s in [(200, 90, 8.0, 0)] * 5 + [(0, 0, 0.0, 0)] * 10 + [(200, 90, 8.0, 0)] * 5:
        sim.step(*s)
    assert evs == ["start", "autopause", "autoresume"]


def test_rolling_power_from_history():
    sim = Sim()
    for i in range(40):
        sim.step(100 if i < 30 else 400, 90, 8.0, 0)
    h = sim.tel.history("power")
    assert h.mean(3) == 400
    assert h.mean(10) == 400
    assert h.mean(30) == pytest.approx((20 * 100 + 10 * 400) / 30.0)


def test_memory_does_not_grow():
    import tracemalloc
    sim = Sim(Profile({"auto_lap_m": 500}))
    sim.samples = None
    sim.ride.start()
    for _ in range(600):
        sim.step(200, 90, 8.0, 0.1)
    tracemalloc.start()
    a = tracemalloc.take_snapshot()
    for _ in range(3000):
        sim.step(200, 90, 8.0, 0.1)
    b = tracemalloc.take_snapshot()
    tracemalloc.stop()
    grown = sum(s.size_diff for s in b.compare_to(a, "filename") if "c706" in str(s.traceback))
    assert grown < 4096


def test_sun_position_and_times():
    from c706.telemetry import sun
    # London, 2026-06-21: sunrise ~03:43 UTC, sunset ~20:21 UTC
    r = sun.compute(1782043200, 51.5, -0.12)
    assert r[2] == sun.NORMAL
    rise = r[0] % 86400
    sset = r[1] % 86400
    assert abs(rise - (3 * 3600 + 43 * 60)) < 180
    assert abs(sset - (20 * 3600 + 21 * 60)) < 180
    assert sun.compute(1782043200, 80.0, 0)[2] == sun.POLAR_DAY
    assert sun.compute(1766232000, 80.0, 0)[2] == sun.POLAR_NIGHT


def test_haversine():
    d = ride_mod.haversine_m(51.5, 0, 51.5 + 1 / M_PER_DEG_LAT * 1000, 0)
    assert d == pytest.approx(1000.0, rel=1e-3)
    assert math.isfinite(ride_mod.haversine_m(0, 0, 0, 0))
