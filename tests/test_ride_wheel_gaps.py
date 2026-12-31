# SPDX-License-Identifier: GPL-3.0-or-later
"""Ride distance across gaps in the wheel sensor's data (external review
261230 findings 19a and 19b, decision 261230-121200-124): the gap's distance
is counted once, from the wheel's revolution count when it survived the gap
and from GNSS when it did not. Positions are synthetic."""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from c706.compat import ManualClock  # noqa: E402
from c706.telemetry import profile, ride  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402

M_PER_DEG = 111195.0
WHEEL_MM = 2000


class W:
    """A ride fed like the sensor manager feeds it: `wheel_revs` (a running
    total, put only when it grows), `wheel_speed`, and GNSS at `v` m/s."""

    def __init__(self, v=10.0, auto_pause=True):
        self.c = ManualClock(ticks=1000)
        self.tel = Telemetry(self.c)
        self.ride = ride.Ride(self.tel, profile.Profile({"wheel_mm": WHEEL_MM,
                                                         "auto_pause": auto_pause}))
        self.v = v
        self.revs = 0
        self.pos = 0.0

    def second(self, revs=None, speed="auto", gnss=True, v=None):
        """revs: revolutions the sensor reports this second (None: not heard);
        speed: wheel_speed put ("auto": from revs; None: none); gnss: a fix."""
        v = self.v if v is None else v
        self.c.advance(1000)
        if revs:
            self.revs += revs
            self.tel.put("wheel_revs", self.revs)
        if speed == "auto":
            speed = None if revs is None else revs * WHEEL_MM / 1000.0
        if speed is not None:
            self.tel.put("wheel_speed", speed)
        if gnss:
            self.pos += v / M_PER_DEG
            self.tel.put("gnss_speed", v)
            self.tel.put("lat", 10.0 + self.pos)
            self.tel.put("lon", 20.0)
        self.ride.tick()

    def start(self, seconds=10):
        self.second(5)
        self.ride.start()
        for _ in range(seconds):
            self.second(5)
        return self.m()

    def m(self):
        return self.ride.total.dist_mm / 1000.0


def test_gap_with_the_count_recovered_uses_the_wheel_distance():
    w = W()
    d0 = w.start()
    assert d0 == 100.0
    for _ in range(7):                                   # 7 s not heard
        w.second(None)
    w.second(40)                                         # the count of the gap and this second
    assert w.m() - d0 == 80.0                            # the wheel's figure, GNSS not added
    for _ in range(9):
        w.second(5)
    assert w.m() - d0 == 170.0


@pytest.mark.parametrize("gap", [4, 5, 8, 12, 14, 15, 16, 20, 40])
def test_any_gap_length_counts_the_distance_once(gap):
    w = W()
    d0 = w.start()
    for _ in range(gap):
        w.second(None)
    w.second(5 * (gap + 1))                              # the count survived
    for _ in range(5):
        w.second(5)
    assert w.m() - d0 == pytest.approx(10.0 * (gap + 6), abs=1.0)


def test_gap_without_the_count_uses_the_gnss_distance():
    """A sensor that reconnects starts its count again: the first step after
    the gap is one second's worth, so GNSS covers the gap."""
    w = W()
    d0 = w.start()
    for _ in range(10):
        w.second(None)
    w.second(5)                                          # heard again, 10 m of revolutions
    # the 100 m GNSS saw of the gap; the second of the return itself is the
    # one the rule gives up (its revolutions may overlap the GNSS distance)
    assert w.m() - d0 == pytest.approx(100.0, abs=1.0)
    for _ in range(5):
        w.second(5)
    assert w.m() - d0 == pytest.approx(150.0, abs=1.0)


def test_sensor_that_never_returns_hands_over_to_gnss_with_the_gap():
    w = W()
    d0 = w.start()
    seen = []
    for _ in range(40):
        w.second(None)
        seen.append(w.m() - d0)
    assert seen[10] == 0.0                               # kept back at first
    assert seen[-1] == pytest.approx(400.0, abs=2.0)     # nothing of the gap is lost
    assert seen[-1] - seen[-2] == pytest.approx(10.0, abs=0.5)


def test_long_gap_then_the_count_returns_is_not_counted_twice():
    w = W()
    d0 = w.start()
    for _ in range(30):                                  # GNSS has taken over by now
        w.second(None)
    assert w.m() - d0 > 250.0
    w.second(5 * 31)                                     # and the count covers all of it
    assert w.m() - d0 == pytest.approx(310.0, abs=2.0)


def test_count_after_a_silence_of_more_than_a_minute_is_a_new_baseline():
    """A sensor back after 70 s may have restarted its counter: the jump in
    the count is not distance; GNSS covered the gap."""
    w = W()
    d0 = w.start()
    for _ in range(70):
        w.second(None)
    assert w.m() - d0 == pytest.approx(700.0, abs=2.0)
    w.second(5000)                                       # a count that restarted somewhere
    assert w.m() - d0 == pytest.approx(700.0, abs=2.0)
    w.second(5)
    assert w.m() - d0 == pytest.approx(710.0, abs=2.0)


def test_first_revolutions_after_a_long_stop_count():
    """Standing for two minutes with the sensor heard (speed 0): the baseline
    stays, so the first second of riding is not lost."""
    w = W()
    d0 = w.start()
    for _ in range(120):
        w.second(0, speed=0.0, v=0.0)
    w.second(5)
    assert w.m() - d0 == 10.0


def test_stop_then_sensor_asleep_adds_nothing_from_gnss_drift():
    w = W()
    d0 = w.start()
    for _ in range(60):                                  # standing: heard, no revolutions,
        w.second(0, speed=0.0, v=1.0)                    # GNSS drifting at 1 m/s
    assert w.m() - d0 == 0.0
    for _ in range(10):                                  # the sensor sleeps; GNSS settles
        w.second(None, v=0.2)
    assert w.m() - d0 == 0.0
    w.second(5)                                          # off again
    w.second(5)
    assert w.m() - d0 == pytest.approx(20.0, abs=0.1)


def test_stop_inside_a_gap_keeps_what_gnss_saw():
    w = W()
    d0 = w.start()
    for _ in range(8):
        w.second(None)                                   # 80 m unheard
    for _ in range(3):
        w.second(0, speed=0.0, v=0.0)                    # heard again, standing
    assert w.m() - d0 == pytest.approx(80.0, abs=2.0)


def test_impossible_revolution_step_adds_nothing_and_is_counted():
    w = W()
    d0 = w.start()
    w.second(5 + 60)                                     # 130 m in a second
    assert w.m() - d0 == 0.0 and w.ride.wheel_refused == 1
    w.second(5)
    assert w.m() - d0 == 10.0
    w.second(35)                                         # 70 m: two late seconds at 35 m/s
    assert w.m() - d0 == 80.0 and w.ride.wheel_refused == 1


def test_slow_wheel_counts_each_revolution_once():
    """One revolution every 5 s (the count goes stale in between), GNSS at
    the same walking pace."""
    w = W(v=0.4, auto_pause=False)                       # under the auto-pause speed
    w.second(1)
    w.ride.start()
    for i in range(50):
        w.second(1 if i % 5 == 4 else 0, speed=0.4)
    assert w.m() == pytest.approx(20.0, abs=0.01)        # 10 revolutions


def test_speed_only_source_integrates_and_bridges_a_gap():
    w = W()
    w.second(None, speed=10.0)
    w.ride.start()
    for _ in range(10):
        w.second(None, speed=10.0)
    assert w.m() == pytest.approx(100.0, abs=0.1)
    for _ in range(10):                                  # 10 s unheard
        w.second(None)
    for _ in range(5):
        w.second(None, speed=10.0)
    assert w.m() == pytest.approx(250.0, abs=12.0)


def test_rider_without_a_wheel_sensor_is_unchanged():
    w = W()
    w.second(None)
    w.ride.start()
    for _ in range(20):
        w.second(None)
    assert w.m() == pytest.approx(200.0, abs=1.0)
    for _ in range(5):
        w.second(None, v=0.3)                            # below 2 km/h: standing
    assert w.m() == pytest.approx(200.0, abs=1.0)


def test_gap_without_gnss_and_without_the_count_is_the_only_loss():
    w = W()
    d0 = w.start()
    for _ in range(10):
        w.second(None, gnss=False)                       # a tunnel, sensor unheard
    w.second(5)
    assert w.m() - d0 == 10.0
