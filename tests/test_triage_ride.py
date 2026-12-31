# SPDX-License-Identifier: GPL-3.0-or-later
"""Regression tests for confirmed findings of the external review, ride part
(docs/reviews/261230-external-review-triage.md, findings 08, 09, 10, 20).

Every test states the wanted behaviour. Those of open findings are marked
xfail(strict=True): the suite stays green while the finding is open, and the
test turns into a failure ("XPASS(strict)") when a fix lands, so the marker is
then removed (decision 261230-110000-118). The tests of fixed findings carry
no mark (20a came with the triage).
"""

import os

import pytest

import test_ui_helpers as H
from test_telemetry_ride import Sim
from c706 import compat
from c706.record import recorder
from c706.telemetry import ride as R
from c706.telemetry.profile import DEFAULTS, Profile, profile_path

needs_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")


def _moving(app, seconds, swallow=False):
    """`seconds` of a rider at 8 m/s with a speed source only (no power, no
    heart rate), one ride tick and four frames a second. swallow=True takes a
    failing tick the way the task supervisor does (c706.main.Supervisor logs
    it and starts the stats task again)."""
    for _ in range(seconds):
        app.tel.put("speed", 8.0)
        app.tel.put("wheel_speed", 8.0)
        app.clock.advance(1000)
        try:
            app.ride.tick()
        except Exception:               # noqa: BLE001 - what the supervisor does
            if not swallow:
                raise
        app.frame()


# ---------------------------------------------------------------- finding 08

# finding 08a, fixed: a profile.json weight of 1e999 loaded as infinity; a number that is not
# finite, or is out of range, is now refused and the default kept (profile._check)
def test_profile_refuses_a_weight_that_is_not_finite(tmp_path):
    path = profile_path(str(tmp_path))
    os.makedirs(os.path.dirname(path))
    with open(path, "w") as f:
        f.write('{"version": 2, "weight_kg": 1e999}')
    w = Profile.load(path).weight_kg
    assert w == DEFAULTS["weight_kg"] or 20.0 <= w <= 400.0


# finding 08b, fixed twice over: with an infinite weight and no power meter the calorie step
# raised in Ride.tick before the recorder was told, so no record was written. The profile no
# longer loads such a weight (08a), and the calorie step no longer raises (next test)
@needs_gfx
def test_ride_records_despite_an_infinite_weight(tmp_path):
    path = profile_path(str(tmp_path))
    os.makedirs(os.path.dirname(path))
    with open(path, "w") as f:
        f.write('{"version": 2, "weight_kg": 1e999}')
    app = H.make_app(tmp_path)
    H.settle(app)
    app.ride.start()
    _moving(app, 20, swallow=True)
    assert app.recorder.records >= 19
    assert app.ride.total.timer_s >= 19


def test_calorie_step_cannot_stop_the_tick():
    """The other half of 08b: with a weight that is not finite set past the
    check (in memory), a ride on wheel speed alone still accumulates and
    tells its listeners every second; that second has no calories."""
    sim = Sim(gnss=False, baro=False)
    sim.profile.weight_kg = float("inf")
    ticks = []
    sim.ride.listeners.append(lambda ev, r: ticks.append(ev) if ev == "tick" else None)
    sim.ride.start()
    for _ in range(20):
        sim.tel.put("wheel_speed", 8.0)
        sim.clock.advance(1000)
        sim.ride.tick()
    assert len(ticks) == 20 and sim.ride.total.timer_s == 20
    assert sim.ride.total.kcal() == 0 and sim.ride.kcal_source is None
    sim.profile.weight_kg = 75.0
    sim.tel.put("wheel_speed", 8.0)
    sim.clock.advance(1000)
    sim.ride.tick()
    assert sim.ride.kcal_source == "speed" and sim.ride.total.mkcal > 0


# finding 08c, fixed: a ride whose 1 Hz tick fails every second writes no record and used to
# end with 'Ride saved'. The save result is now read back from the file (no record: 'Ride not
# saved'), and after five seconds without a recorded second the "Not recording" alert shows
@needs_gfx
def test_a_ride_without_records_is_not_called_saved(tmp_path, monkeypatch):
    app = H.make_app(tmp_path)
    H.settle(app)
    app.ride.start()

    def broken(*a):
        raise ValueError("a calculation in the ride tick failed")

    monkeypatch.setattr(app.ride, "_accumulate", broken)
    _moving(app, 20, swallow=True)
    assert app.recorder.records == 0            # the fault this test is about
    warned = not app.recording_ok() or app.banner is not None
    app.finish_ride(True)
    assert warned or app.top().title != "Ride saved"


# ---------------------------------------------------------------- finding 09

def test_switching_auto_pause_off_while_auto_paused_resumes():
    """Finding 09a, fixed: Ride._auto_pause resumes an auto-paused ride when
    the setting is off."""
    sim = Sim()
    sim.ride.start()
    for _ in range(10):
        sim.step(150, 80, 6.0, 0.0)
    for _ in range(5):
        sim.step(0, 0, 0.0, 0.0)
    assert sim.ride.state == R.AUTOPAUSED
    t0 = sim.ride.total.timer_ms
    sim.profile.auto_pause = False              # Menu > Ride > Auto pause: off
    for _ in range(6):
        sim.step(150, 80, 6.0, 0.0)
    assert sim.ride.state == R.RUNNING
    assert sim.ride.total.timer_ms - t0 >= 5000


def test_auto_pause_off_resumes_at_a_standstill_and_tells_the_listeners():
    """The same switch with the rider still standing: the timer runs again on
    the next tick (auto-pause off means the timer follows the rider's own
    start and pause only), with one `autoresume` event for the recorder and
    the banner; a manual pause is left alone."""
    sim = Sim()
    events = []
    sim.ride.listeners.append(lambda ev, r: events.append(ev))
    sim.ride.start()
    for _ in range(10):
        sim.step(150, 80, 6.0, 0.0)
    for _ in range(5):
        sim.step(0, 0, 0.0, 0.0)
    assert sim.ride.state == R.AUTOPAUSED
    t0 = sim.ride.total.timer_ms
    sim.profile.auto_pause = False
    for _ in range(4):
        sim.step(0, 0, 0.0, 0.0)
    assert sim.ride.state == R.RUNNING and events.count("autoresume") == 1
    assert sim.ride.total.timer_ms - t0 >= 3000
    sim.ride.pause()
    for _ in range(4):
        sim.step(0, 0, 0.0, 0.0)
    assert sim.ride.state == R.PAUSED


# ---------------------------------------------------------------- finding 10

class _Engine:
    """Stands in for c706.link.engine.Engine behind AppDevice."""

    def __init__(self):
        self.saved = []
        self.events = []

    def event(self, d):
        self.events.append(d)

    def ride_saved(self, path):
        self.saved.append(path)


# finding 10a, fixed: a discarded ride was announced to the phone link as ride_saved before its
# file was deleted. The recorder now discards before the ride stops
@needs_gfx
def test_discard_does_not_announce_ride_saved(tmp_path):
    from c706.link.device import AppDevice
    app = H.make_app(tmp_path)
    H.settle(app)
    eng = _Engine()
    AppDevice(app, "test").attach(eng)
    app.ride.start()
    _moving(app, 5)
    app.finish_ride(False)
    left = [n for n in os.listdir(os.path.join(str(tmp_path), recorder.RIDES_DIR))
            if n.endswith(".fit") or n.endswith(recorder.PART)]
    assert left == []                           # the discard itself works
    assert eng.saved == []


# finding 10b, fixed: when the final rename failed (or the recorder had given the file up),
# Discard left the .fit.part and the next start recovered the discarded ride. Recorder.discard()
# removes the file, its checkpoint and earlier parts
@needs_gfx
def test_discard_after_a_failed_rename_leaves_nothing_to_recover(tmp_path, monkeypatch):
    app = H.make_app(tmp_path)
    H.settle(app)
    app.ride.start()
    _moving(app, 20)
    real = compat.rename

    def rename(src, dst):
        if src.endswith(recorder.PART):
            raise OSError(5, "EIO")
        return real(src, dst)

    monkeypatch.setattr(compat, "rename", rename)
    app.finish_ride(False)
    monkeypatch.setattr(compat, "rename", real)
    assert recorder.recover(str(tmp_path)) == []


# ---------------------------------------------------------------- finding 20

def _effort(sim, watts, seconds):
    sim.ride.start()
    for _ in range(seconds):
        sim.step(watts, 90, 8.0, 0.0)
    sim.ride.stop()
    return sim.ride.total


def test_normalised_power_starts_clean_on_the_second_ride():
    """Finding 20a, fixed with the triage (one line in Ride.start): the
    normalised-power sum was zeroed but not its 30 s ring, so the next ride's
    NP, IF and TSS were off by the last 30 s of the ride before."""
    sim = Sim()
    first = _effort(sim, 200, 60).np()
    assert first == pytest.approx(200, abs=1)
    second = _effort(sim, 200, 60)
    assert second.np() == pytest.approx(200, abs=1)
    assert sim.ride.get("tss") > 0
    third = _effort(sim, 50, 60)
    assert third.np() == pytest.approx(50, abs=1)


def test_work_and_zone_time_follow_the_time_between_ticks():
    """Finding 20b, fixed: a tick's samples count for the seconds since the
    tick before (decision 261230-220100-174; more in
    tests/test_ride_time_weighted.py)."""
    sim = Sim(gnss=False, wheel=False, baro=False)
    tel = sim.tel
    sim.ride.start()

    def tick(watts, ms):
        tel.put("power", watts)
        tel.put("speed", 8.0)
        sim.clock.advance(ms)
        sim.ride.tick()

    for _ in range(10):
        tick(100, 1000)
    for _ in range(20):
        tick(300, 2000)                 # the stats task ran late every time
    a = sim.ride.total
    assert a.timer_s == 50
    assert a.kj() == pytest.approx(13.0, rel=0.05)          # 10 x 100 J + 40 x 300 J
    assert a.pwr_avg() == pytest.approx(260, rel=0.05)
    assert sum(a.power_zone_s) == pytest.approx(50, abs=1)
