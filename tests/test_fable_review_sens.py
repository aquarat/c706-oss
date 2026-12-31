# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent review of 2026-12-30, track `sens` (sensor, alert, power and
start-up fixes): defects confirmed by the review, each as the behaviour
wanted. They fail today for the reason in their mark and flip when a fix
lands; the mark goes with the fix (decision 261230-110000-118). All inputs
are synthetic."""

import asyncio
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

import test_robust_supervision as RS  # noqa: E402
from test_robust_boot import BootDevice  # noqa: E402

from c706 import main as M  # noqa: E402
from c706.compat import ManualClock  # noqa: E402
from c706.telemetry import profile, ride  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402

REVIEW = "fable review 261230 "


# sens-1, fixed: the display retry caught OSError only, so the MemoryError that finding 25a
# is about ended the retry task at its first try and the unit ran on with a dark screen
def test_display_retry_survives_the_memory_error_it_is_there_for(monkeypatch):
    """Finding 25a made _start_hal carry on after lcd.init() raised
    MemoryError (no DMA memory). The retries that follow must take the same
    error: before the fix the start failed and the reset that followed
    brought the display up with a fresh heap."""
    monkeypatch.setattr(M, "DISPLAY_RETRY_S", (0, 0, 0, 0))

    class Disp:
        ready = False
        tries = 0

        def init(self):
            self.tries += 1
            if self.tries < 3:
                raise MemoryError("lcd: no internal DMA memory")
            self.ready = True

    class Hal:
        display = Disp()
        touch = None

    app = RS.MiniApp()
    app.devices = None
    hal = Hal()

    async def go():
        return await M._retry_display(app, hal)

    try:
        ok = asyncio.run(go())
    except MemoryError as e:
        pytest.fail("the display retry ended at its first try: %r" % (e,))
    assert ok is True and hal.display.ready and hal.display.tries == 3


class _Reset(BaseException):
    """machine.reset(): c706_boot.start() does not return."""


# sens-2, fixed: since finding 25e a restart the app asked for within 60 s of its start (USB
# maintenance, the self-test, the installer's restart) left the start-failure count raised;
# three in a row and the next start stayed in the REPL with "app did not start 3 times"
def test_restarts_the_app_asks_for_are_not_failed_starts(monkeypatch):
    dev = BootDevice()

    def app():
        dev.mod.mark_ok()                # the first frame, as c706.main does
        dev.now += 20000                 # 20 s after the start: Menu > USB maintenance
        dev.mod.mark_ok()                # c706.main asks again every 5 s
        dev.mod.request_repl()
        raise _Reset()

    dev.app = app
    seq = []
    for _ in range(8):
        try:
            seq.append(dev.boot(monkeypatch))
        except _Reset:
            seq.append("restart")
    assert "too-many-failures" not in seq, seq
    assert seq == ["restart", "repl-requested"] * 4


@pytest.mark.parametrize("ask", ["request_diag", "planned_reset"])
def test_other_restarts_the_app_asks_for_are_not_failed_starts(monkeypatch, ask):
    """The self-test (key E at start, Menu > Self-test) and a plain restart
    the app asks for (the map installer's, through hal.reset())."""
    dev = BootDevice()

    def app():
        dev.now += 20000
        getattr(dev.mod, ask)()
        raise _Reset()

    dev.app = app
    seq = []
    for _ in range(8):
        try:
            seq.append(dev.boot(monkeypatch))
        except _Reset:
            seq.append("restart")
        assert dev.mod.failures() == 0, seq
    assert "too-many-failures" not in seq, seq
    assert seq.count("restart") == (4 if ask == "request_diag" else 8)


def test_a_start_that_fails_after_asking_nothing_still_counts(monkeypatch):
    """Finding 25e stays: an app that fails within a minute of each start,
    without asking for the restart, is given up on at the third."""
    dev = BootDevice()

    def app():
        dev.mod.mark_ok()
        dev.now += 20000
        raise RuntimeError("boom")

    dev.app = app
    seq = [dev.boot(monkeypatch) for _ in range(4)]
    assert seq[:3] == ["reset", "reset", "failed"], seq


# sens-3, fixed: since finding 22c a gap of every altitude source (4 s here) dropped the
# smoothed altitude and, when it returned, the ascent reference with it: what was climbed
# since the last counted step and during the gap was not counted (177 m of these 300 m)
def test_ascent_is_kept_across_a_short_gap_in_altitude():
    """A steady 5 % climb at 5 m/s for 20 min (300 m), the barometer the only
    altitude source and not heard for 4 s in every 30. On main this counted
    297.9 m; grade may stop during the gap, the climb must not be lost."""
    c = ManualClock(ticks=1000)
    tel = Telemetry(c)
    r = ride.Ride(tel, profile.Profile({"auto_pause": False}))
    r.start()
    for t in range(1200):
        c.advance(1000)
        tel.put("speed", 5.0)
        if t % 30 >= 4:
            tel.put("baro_alt", 100.0 + 0.25 * t)
        r.tick()
    assert r.get("ascent") >= 290.0, r.get("ascent")


def _alt_ride(samples, start_at=0):
    """A ride fed one (baro_alt, gnss_alt) pair a second (None: not heard);
    -> the ride."""
    c = ManualClock(ticks=1000)
    tel = Telemetry(c)
    r = ride.Ride(tel, profile.Profile({"auto_pause": False}))
    for t, (b, g) in enumerate(samples):
        if t == start_at:
            r.start()
        c.advance(1000)
        tel.put("wheel_speed", 5.0)
        if b is not None:
            tel.put("baro_alt", b)
        if g is not None:
            tel.put("gnss_alt", g)
        r.tick()
    return r


def test_a_long_gap_counts_the_climb_between_its_ends():
    """The barometer is not heard for 2 min of a climb: the 60 m between
    its last and its next value are climbed, and grade starts again at the
    new value instead of following the filter up."""
    s = [(100.0 + 0.5 * t, None) for t in range(60)]
    s += [(None, None)] * 120
    s += [(100.0 + 0.5 * t, None) for t in range(180, 240)]
    r = _alt_ride(s)
    assert 115.0 <= r.get("ascent") <= 120.0, r.get("ascent")
    assert r.total.descent == 0.0
    assert 8.0 <= r.grade <= 12.0, r.grade             # 0.5 m in 5 m: 10 %, no spike


def test_a_gap_that_ends_on_the_other_source_counts_no_offset():
    """Finding 22c's other half: the barometer goes, GNSS altitude (40 m
    higher here) takes over after a gap, the barometer returns after another.
    The offset between the two is not a climb, in either direction."""
    s = [(100.0, 140.0)] * 30                            # level road, both heard
    s += [(None, None)] * 6
    s += [(None, 140.0)] * 30                            # GNSS altitude only
    s += [(None, None)] * 6
    s += [(100.0, None)] * 30                            # the barometer again
    r = _alt_ride(s)
    assert r.get("ascent") == 0.0 and r.total.descent == 0.0, (r.get("ascent"), r.total.descent)


def test_gnss_altitude_noise_after_gaps_is_not_ascent():
    """GNSS altitude only, level road, lost for 4 s in every 20, and the
    first value after each gap up to 12 m out: the filter goes on from its
    value before the gap, so that value is smoothed like any other and is
    not a step up followed by a step down."""
    noise = (12.0, -10.0, 8.0, -12.0, 10.0, -8.0, 0.0, 9.0, -9.0, 11.0)
    s = []
    for t in range(600):
        if t % 20 >= 16:
            s.append((None, None))
        elif t >= 20 and t % 20 == 0:
            s.append((None, 200.0 + noise[(t // 20) % 10]))
        else:
            s.append((None, 200.0 + noise[t % 10] / 6))
    r = _alt_ride(s)
    assert r.get("ascent") == 0.0 and r.total.descent == 0.0, (r.get("ascent"), r.total.descent)


def test_a_barometer_calibration_in_a_gap_is_not_ascent(tmp_path):
    """The QNH calibration re-initialises the filter (dem.baro): its step is
    not counted, also when it falls into a gap."""
    c = ManualClock(ticks=1000)
    tel = Telemetry(c)
    r = ride.Ride(tel, profile.Profile({"auto_pause": False}))
    r.start()
    for t in range(40):
        c.advance(1000)
        tel.put("speed", 5.0)
        if t < 15:
            tel.put("baro_alt", 100.0)
        elif t == 20:
            r.altitude_reset()                           # as BaroCal does, in the gap
        elif t >= 25:
            tel.put("baro_alt", 135.0)                   # the calibrated scale
        r.tick()
    assert r.get("ascent") == 0.0 and r.total.descent == 0.0


def test_a_ride_started_in_a_gap_counts_nothing_from_before():
    s = [(100.0, None)] * 10 + [(None, None)] * 10 + [(130.0, None)] * 20
    r = _alt_ride(s, start_at=15)
    assert r.get("ascent") == 0.0


# sens-4, fixed: since decision 122 a BLE speed sensor that went quiet at a standstill no
# longer held the ride paused: 5 s of GNSS drift at 2.9 km/h resumed it (decision 155: the
# assumed zero gives way to GNSS travel, speed with ground covered, not to the speed alone)
def test_stop_with_a_quiet_ble_speed_sensor_stays_paused_through_gnss_drift():
    """A real stop: the sensor's link is up and it sends nothing (as most do
    with the wheel standing), GNSS reports 0.8 m/s for 5 s in every 30 (a
    poor sky view). On main the ride stayed auto-paused for the whole stop."""
    from c706 import compat
    from c706.ble import csc
    from c706.sensors.arbiter import Arbiter

    class Conn:
        connected = True

    c = ManualClock(ticks=1000)
    real = compat.ticks_ms
    compat.ticks_ms = c.ticks_ms
    try:
        tel = Telemetry(c)
        arb = Arbiter(tel, c.ticks_ms)
        r = ride.Ride(tel, profile.Profile({"wheel_mm": 2105}))
        r.start()
        sp = csc.CscClient(Conn(), None, lambda ch, v, p=0: arb.put("ble:csc", ch, v, p))
        revs = wt = 0
        pos = 0.0
        resumed = 0
        dist0 = None
        for s in range(60 + 240):
            c.advance(1000)
            if s < 60:                           # riding at 8.4 m/s
                revs += 4
                wt = (wt + 1024) & 0xFFFF
                sp.value(bytes((0x01, revs & 0xFF, (revs >> 8) & 0xFF, 0, 0, wt & 0xFF, wt >> 8)))
                gs = 8.4
            else:                                # standing: the sensor is quiet, GNSS drifts
                gs = 0.8 if s % 30 < 5 else 0.1
            pos += gs / 111195.0
            tel.put("gnss_speed", gs)
            tel.put("lat", 10.0 + pos)
            tel.put("lon", 20.0)
            sp.tick(c.ticks_ms())
            before = r.state
            r.tick()
            if s == 59:
                dist0 = r.total.dist_mm
            if s > 66 and before == "autopaused" and r.state == "running":
                resumed += 1
    finally:
        compat.ticks_ms = real
    assert resumed == 0 and r.total.dist_mm == dist0, (resumed, r.total.dist_mm - dist0)


# sens-5, fixed: finding 24d gave the day backlight a floor; "Night level" still went to 0 %
# (menu lo=0, range (0, 100)) and with auto_night (on by default) the unit was dark after
# sunset and no key lit it. The night level has the same 5 % floor now.
def test_a_key_lights_the_screen_at_night_after_night_level_zero(tmp_path):
    import test_ui_helpers as H
    if not H.HAVE_GFX:
        pytest.skip("host gfx library not built")
    import test_power_policy as PP
    from c706 import input as I
    app = PP.make(tmp_path, {"backlight": 60, "auto_night": True}, utc=PP.T_NIGHT)
    app.set_setting("backlight_night", 0)        # Display > Night level, lowest step
    for _ in range(8):                           # after sunset at the GNSS position
        app.tel.put("lat", 51.5)
        app.tel.put("lon", -0.12)
        app.clock.advance(250)
        app.frame()
    assert app.power.night
    app.on_key(I.KEY_D, I.RAW_CLICK)
    app.clock.advance(100)
    app.frame()
    assert app.hal.display.level > 0


def test_a_stored_night_level_of_zero_loads_as_the_floor(tmp_path):
    """settings.json written by an earlier build, or by hand."""
    from c706 import config
    s = config.Settings(None, {"backlight_night": 0})
    assert s.get("backlight_night") == config.BACKLIGHT_MIN


def test_night_level_menu_starts_at_the_floor_and_dimming_still_goes_dark(tmp_path):
    """The floor is for the level a key cannot leave; the dimmed level may
    still be 0 (any key undims)."""
    import test_ui_helpers as H
    if not H.HAVE_GFX:
        pytest.skip("host gfx library not built")
    import test_power_policy as PP
    from c706 import config, power
    app = PP.make(tmp_path, {"backlight": 60, "auto_night": True, "backlight_dim": 0},
                  utc=PP.T_NIGHT)
    items = dict((i.label, i) for i in power.backlight_items(app))
    assert items["Night level"].lo == config.BACKLIGHT_MIN
    assert items["Dimmed level"].lo == 0
    app.power.night = True
    app.power.dimmed = True
    assert app.power.target() == 0
    app.power.dimmed = False
    app.settings.set("backlight_night", 0)
    assert app.power.target() == config.BACKLIGHT_MIN * 1023 // 100


# ---- sens-6: the unmount waits for the route import's thread too --------------------------
# (fixed; by reading in the review: only the ride repair's thread set hal.storage_busy)


def _import_rig(board):
    from c706.hal import base
    from c706.route import nav

    class Hal(base.HAL):
        pass

    class App:
        pass

    class Job:
        progress = 0.0

    hal = Hal()
    hal.board = board
    app = App()
    app.hal = hal
    n = nav.Nav.__new__(nav.Nav)
    n.app = app
    n.importing = None
    return hal, n, Job()


def test_route_import_thread_step_marks_storage_busy():
    """On the device each import step runs in a thread and writes the route's
    files: hal.import_busy is True meanwhile and the thread clears it itself,
    so an unmount that blocks the loop can wait for it."""
    hal, n, job = _import_rig("c706")
    seen = []

    def steps():
        for p in (0.3, 0.7):
            seen.append((hal.import_busy, hal.storage_idle(100, lambda ms: None)))
            yield p

    asyncio.run(n._run_steps(steps(), "loop", job))
    assert seen == [(True, False), (True, False)]
    assert hal.import_busy is False and hal.storage_idle(sleep_ms=lambda ms: None) is True
    assert job.progress == 0.7


def test_route_import_flag_is_cleared_when_a_step_raises():
    hal, n, job = _import_rig("c706")

    def steps():
        yield 0.5
        raise ValueError("not a route")

    with pytest.raises(ValueError):
        asyncio.run(n._run_steps(steps(), "loop", job))
    assert hal.import_busy is False


def test_inline_route_import_leaves_the_flag_alone():
    """Off the device the steps run on the loop's own thread: nothing else
    can unmount meanwhile."""
    hal, n, job = _import_rig("sim")
    seen = []

    def steps():
        seen.append(hal.import_busy)
        yield 1.0

    asyncio.run(n._run_steps(steps(), "loop", job))
    assert seen == [False]


def test_unmount_waits_for_a_running_route_import(monkeypatch):
    """The real unmount (DeviceHAL.power_off_ready) with an import step in its
    thread: it syncs only once the thread is done, and waits 5 s at most. The
    ride repair's flag and the import's are separate: one ending does not
    hide the other."""
    import os as _os
    from c706 import compat
    from c706.hal import device
    hal = device.DeviceHAL.__new__(device.DeviceHAL)      # no hardware
    hal.storage_root = None
    hal.storage_busy = True                  # a ride repair step ...
    hal.import_busy = True                   # ... and a route import step
    slept = [0]

    def sleep_ms(ms):
        slept[0] += ms
        if slept[0] >= 500:
            hal.storage_busy = False         # the repair's thread is done first
        if slept[0] >= 1000:
            hal.import_busy = False

    seen = []
    monkeypatch.setattr(compat, "sleep_ms", sleep_ms)
    monkeypatch.setattr(_os, "sync", lambda: seen.append((hal.storage_busy, hal.import_busy)))
    hal.power_off_ready()
    assert seen == [(False, False)] and 1000 <= slept[0] < 1200
    hal.import_busy = True                   # an import that does not end
    slept[0] = -10 ** 9
    t0 = slept[0]
    hal.power_off_ready()
    assert slept[0] - t0 == 5000


# ---- a wheel counter that restarts inside a short silence (was an unconfirmed suspicion) ----


def test_a_restarted_wheel_counter_adds_no_distance_at_a_standstill():
    """sens-8, fixed (decision 261230-220200-175): an ANT+ speed sensor
    (device type 123) at count 65,236 when the bike stops; it is silent for
    40 s (its battery is reseated) and starts again from 0. The bike has not
    moved and GNSS has had a fix all along, and its speed followed the wheel
    before the stop, so it is a witness: the 300 revolutions are refused.
    More in tests/test_ride_wheel_restart.py."""
    from c706.devices import ant_profiles as AP
    from c706.sensors.arbiter import Arbiter
    c = ManualClock(ticks=1000)
    tel = Telemetry(c)
    arb = Arbiter(tel, c.ticks_ms)
    r = ride.Ride(tel, profile.Profile({"wheel_mm": 2105, "auto_pause": False}))
    dec = AP.SpeedCadence(lambda ch, v, prio=0: arb.put("ant:123", ch, v, prio), 2.105,
                          AP.SPEED)

    def page(t, revs):
        t &= 0xFFFF
        revs &= 0xFFFF
        dec.data(bytes((0, 0, 0, 0, t & 0xFF, t >> 8, revs & 0xFF, revs >> 8)), c.ticks_ms())

    def second(gs):
        tel.put("gnss_speed", gs)
        tel.put("lat", 10.0)
        tel.put("lon", 20.0)
        c.advance(1000)
        r.tick()

    r.start()
    revs = 65236 - 4 * 30
    t = 0
    for _ in range(30):                                  # 30 s at 8.4 m/s
        revs += 4
        t += 1024
        page(t, revs)
        second(8.4)
    assert revs == 65236
    rode = r.total.dist_mm
    assert rode > 200000
    for _ in range(40):                                  # standing, the sensor silent
        second(0.0)
    for i in range(5):                                   # restarted: count and time from 0
        page(300 + i, 0)
        second(0.0)
    assert r.total.dist_mm - rode < 5000, (r.total.dist_mm - rode) / 1000.0
