# SPDX-License-Identifier: GPL-3.0-or-later
"""A wheel counter that restarts inside a silence (independent review 261230
sens-8; decision 261230-220200-175). GNSS is the witness for a wheel gap
when its speed followed the wheel before the gap and it kept its fix through
it: a returning count far above what GNSS saw is refused. Without such a
witness (a trainer by a window, a tunnel) the count stands, as decision
261230-121200-124 has it."""

import test_ui_helpers as H  # noqa: F401 - sets up the paths

from c706.compat import ManualClock
from c706.devices import ant_profiles as AP
from c706.sensors.arbiter import Arbiter
from c706.telemetry import profile, ride
from c706.telemetry.store import Telemetry

M_PER_DEG = 111195.0
WHEEL_M = 2.105


class Bike:
    """An ANT+ speed sensor (type 123) through its decoder, the arbiter and
    the ride; GNSS gives speed and positions unless told otherwise."""

    def __init__(self, revs=0):
        self.c = ManualClock(ticks=1000)
        self.tel = Telemetry(self.c)
        self.arb = Arbiter(self.tel, self.c.ticks_ms)
        self.ride = ride.Ride(self.tel, profile.Profile({"wheel_mm": 2105, "auto_pause": False}))
        self.dec = AP.SpeedCadence(lambda ch, v, prio=0: self.arb.put("ant:123", ch, v, prio),
                                   WHEEL_M, AP.SPEED)
        self.revs = revs
        self.t = 0
        self.lat = 10.0
        self.ride.start()

    def second(self, rev_s=4, heard=True, gnss_mps=None, moves=True, fix=True):
        """One second at rev_s revolutions a second (8.42 m/s for 4)."""
        mps = rev_s * WHEEL_M
        self.revs += rev_s
        if rev_s:
            self.t += 1024
        if heard:
            r = self.revs & 0xFFFF
            t = self.t & 0xFFFF
            self.dec.data(bytes((0, 0, 0, 0, t & 0xFF, t >> 8, r & 0xFF, r >> 8)),
                          self.c.ticks_ms())
        if fix:
            gs = mps if gnss_mps is None else gnss_mps
            if moves:
                self.lat += gs / M_PER_DEG
            self.tel.put("gnss_speed", gs)
            self.tel.put("lat", self.lat)
            self.tel.put("lon", 20.0)
        self.c.advance(1000)
        self.ride.tick()

    def restart(self, rev_s=4, seconds=5, **kw):
        """The sensor starts again with count and event time from 0."""
        self.revs = 0
        self.t = 0
        for _ in range(seconds):
            self.second(rev_s, **kw)

    def m(self):
        return self.ride.total.dist_mm / 1000.0


# 400 revolutions short of the wrap after 30 s: a restart after 20 s adds 842 m,
# under the 40 m/s bound of decision 261230-121200-124 (1,000 m for 25 s)
NEAR_WRAP = 65536 - 400 - 4 * 30


def _ride_to_the_wrap(b, n=30):
    for _ in range(n):
        b.second()


def test_restart_while_riding_outdoors_counts_what_gnss_saw():
    """Silent for 20 s while riding at 8.4 m/s, then restarted from 0 with the
    count 400 short of its wrap: the gap is GNSS's 200 m or so, not the
    count's 842 m."""
    b = Bike(revs=NEAR_WRAP)
    _ride_to_the_wrap(b)
    d0 = b.m()
    for _ in range(20):
        b.second(heard=False)
    b.restart()
    gained = b.m() - d0
    assert 150.0 < gained < 260.0, gained               # 25 s at 8.4 m/s
    assert b.ride.wheel_refused == 1


def test_healthy_dropout_outdoors_keeps_the_wheels_count():
    b = Bike()
    _ride_to_the_wrap(b)
    d0 = b.m()
    for _ in range(10):
        b.second(heard=False)
    for _ in range(5):
        b.second()
    gained = b.m() - d0
    assert abs(gained - 15 * 4 * WHEEL_M) < 10.0, gained
    assert b.ride.wheel_refused == 0


def test_trainer_by_a_window_keeps_the_count_of_a_dropout():
    """A fix that never moves and a GNSS speed of 0 while the wheel turns:
    GNSS is no witness, and a 10 s dropout keeps the wheel's distance."""
    b = Bike()
    for _ in range(30):
        b.second(gnss_mps=0.0, moves=False)
    d0 = b.m()
    for _ in range(10):
        b.second(heard=False, gnss_mps=0.0, moves=False)
    for _ in range(5):
        b.second(gnss_mps=0.0, moves=False)
    gained = b.m() - d0
    assert abs(gained - 15 * 4 * WHEEL_M) < 10.0, gained


def test_restart_in_a_tunnel_is_not_judged():
    """GNSS lost its fix in the gap: it saw nothing, so it is no witness and
    the count stands (the bound of decision 261230-121200-124 remains)."""
    b = Bike(revs=NEAR_WRAP)
    _ride_to_the_wrap(b)
    d0 = b.m()
    for _ in range(20):
        b.second(heard=False, fix=False)
    b.restart()
    assert b.m() - d0 > 842.0
    assert b.ride.wheel_refused == 0


def test_witness_is_lost_when_gnss_stops_following_the_wheel():
    """Outdoors, then on a trainer by the window: the witness fades within a
    few seconds and a dropout on the trainer keeps its count."""
    b = Bike()
    _ride_to_the_wrap(b)
    for _ in range(10):
        b.second(gnss_mps=0.0, moves=False)
    d0 = b.m()
    for _ in range(10):
        b.second(heard=False, gnss_mps=0.0, moves=False)
    for _ in range(5):
        b.second(gnss_mps=0.0, moves=False)
    assert abs(b.m() - d0 - 15 * 4 * WHEEL_M) < 10.0
    assert b.ride.wheel_refused == 0
