# SPDX-License-Identifier: GPL-3.0-or-later
"""Per-second sums follow the time between ticks (external review 261230
finding 20b; decision 261230-220100-174): work, averages, calories, zone
times and normalised power count a tick's samples for the whole seconds of
running time since the tick before, at most 5 s a tick."""

import pytest

import test_ui_helpers as H  # noqa: F401 - sets up the paths
from test_telemetry_ride import Sim


def _rig():
    sim = Sim(gnss=False, wheel=False, baro=False)
    sim.ride.tick()                  # the tick before the start: the first one has a dt
    sim.ride.start()
    return sim


def _tick(sim, ms, watts=200, hr=140, cad=90):
    """ms after the tick before (the sensors' values fresh at the tick)."""
    tel = sim.tel
    sim.clock.advance(ms)
    tel.put("power", watts)
    tel.put("hr", hr)
    tel.put("cadence", cad)
    tel.put("speed", 8.0)
    sim.ride.tick()


def test_jitter_of_a_few_ms_counts_one_second_a_tick():
    sim = _rig()
    for i in range(600):
        _tick(sim, 995 if i % 2 else 1005)
    a = sim.ride.total
    assert a.timer_ms == 600000
    assert a.pwr_n == a.hr_n == a.cad_n == 600
    assert sum(a.power_zone_s) == sum(a.hr_zone_s) == 600
    assert a.kj() == pytest.approx(120.0)


def test_steady_lateness_adds_up_to_the_running_time():
    """Ticks 3 ms late each: after 1000 of them 3 s more were ridden."""
    sim = _rig()
    for _ in range(1000):
        _tick(sim, 1003)
    a = sim.ride.total
    assert a.timer_ms == 1003000
    assert sum(a.power_zone_s) == 1003 and a.pwr_n == 1003
    assert a.kj() == pytest.approx(200.6)


def test_a_stalled_tick_counts_at_most_five_seconds():
    """A tick 30 s late: its one sample stands for 5 s, as for the other
    per-sample sums (TICK_CAP_MS); the timer counts the 30 s."""
    sim = _rig()
    for _ in range(10):
        _tick(sim, 1000)
    _tick(sim, 30000)
    a = sim.ride.total
    assert a.timer_ms == 40000
    assert sum(a.power_zone_s) == 15 and a.pwr_n == 15
    assert a.kj() == pytest.approx(3.0)


def test_averages_weigh_each_value_by_its_time():
    sim = _rig()
    for _ in range(10):
        _tick(sim, 1000, watts=100, hr=120, cad=80)
    for _ in range(10):
        _tick(sim, 2000, watts=300, hr=160, cad=100)
    a = sim.ride.total
    assert a.pwr_avg() == pytest.approx(7000 / 30.0)    # (10 x 100 + 20 x 300) / 30
    assert a.hr_avg() == pytest.approx(440 / 3.0)
    assert a.cad_avg0() == pytest.approx(280 / 3.0)
    lap = sim.ride.lap_acc
    assert lap.pwr_avg() == pytest.approx(7000 / 30.0) and sum(lap.power_zone_s) == 30


def test_normalised_power_with_late_ticks_matches_on_time_ticks():
    on_time = _rig()
    late = _rig()
    for _ in range(120):
        _tick(on_time, 1000, watts=250)
    for _ in range(60):
        _tick(late, 2000, watts=250)
    assert on_time.ride.total.np() == pytest.approx(250, abs=0.5)
    assert late.ride.total.np() == pytest.approx(250, abs=0.5)
    # NP counts from its 30th second: in the late ride that second's tick counts two
    assert abs(late.ride.total.np_n - on_time.ride.total.np_n) <= 1


def test_calories_follow_the_time():
    a = _rig()
    b = _rig()
    for _ in range(60):
        _tick(a, 1000)
    for _ in range(30):
        _tick(b, 2000)
    assert b.ride.total.kcal() == pytest.approx(a.ride.total.kcal(), rel=0.01)
