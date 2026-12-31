# SPDX-License-Identifier: GPL-3.0-or-later
"""Regression tests for the external review of 2026-12-30, power and start-up
part: findings 04 (critical battery), 11 (shutdown), 25 (boot and repair),
29 (menus and idle) and 30 (power-off fallbacks). The triage is in
docs/reviews/261230-external-review-triage.md.

Every test states the behaviour wanted. Those of open findings are marked
xfail(strict=True) and flip when a fix lands; the mark goes with the fix
(decision 261230-110000-118)."""

import asyncio
import os
import sys

import pytest

import test_ui_helpers as H
import test_power_shutdown as TS
import test_power_source as PS
import test_robust_supervision as RS
from test_robust_boot import BootDevice, Timer
from c706 import main as M
from c706 import power as PW

needs_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")

REVIEW = "external review 261230 finding "


def _until_critical(app, max_s, **kw):
    """Run 1 Hz battery reports until the critical shutdown starts; -> seconds."""
    n = 0
    while app.power.reason != "battery" and n < max_s:
        PS.run(app, 1, step_ms=1000, every_ms=1000, **kw)
        n += 1
    return n


# ---- 04: critical battery -------------------------------------------------------


# finding 04a (ux-review-2 U14), fixed: the critical-battery banner said 'Ride saved' when no ride
# file was written; it now words the recorder's SaveResult (decision 261230-121500-120)
@needs_gfx
def test_critical_banner_does_not_claim_a_save_that_failed(tmp_path, monkeypatch):
    from c706 import compat
    from c706.record import fit, recorder
    from sim.replay_faults import StorageFaults
    sf = StorageFaults()
    app = PS.make(tmp_path)
    for mod in (fit, recorder, compat):
        monkeypatch.setattr(mod, "open", sf.open, raising=False)
    sf.full = True                           # no space from the start of the ride
    notes = []
    real = app.notify
    app.notify = lambda title, text="", timeout_ms=6000: \
        notes.append((title, text)) or real(title, text, timeout_ms)
    app.ride.start()
    H.ride(app, 25, start=False)
    assert not app.recording_ok()
    PS.run(app, 40, mv=3000, pct=2)
    assert app.power.reason == "battery" and app.recorder.last_path is None
    said = [text for title, text in notes if title == "Battery empty"]
    assert said and "Ride saved" not in said[0]


@needs_gfx
def test_critical_banner_shows_over_another_banner(tmp_path):
    """Finding 04b, fixed: a banner raised during the critical shutdown is
    shown at once."""
    app = PS.make(tmp_path)
    PS.run(app, 29, mv=3000, pct=2)
    assert app.power.reason is None
    app.notify("Message", "text")            # 6 s; the power-off comes 5 s after the warning
    assert _until_critical(app, 5, mv=3000, pct=2) <= 5 and app.power.reason == "battery"
    assert not app.powered_off
    assert app.banner is not None and app.banner.title == "Battery empty"


@needs_gfx
def test_critical_shutdown_is_not_held_up_by_old_in_between_reports(tmp_path):
    """Finding 04c, fixed: the low and in-between counts are taken over the
    run's newest 40 reports, and a run with no low report left among them
    is over."""
    app = PS.make(tmp_path)
    PS.run(app, 1, mv=3080, pct=5, step_ms=1000, every_ms=1000)       # one low report
    PS.run(app, 120, mv=3150, pct=7, step_ms=1000, every_ms=1000)     # two minutes in between
    assert app.power.reason is None
    # the cell is now empty (0 % in the stock table); a fresh unit needs 31 s of this
    assert _until_critical(app, 400, mv=3000, pct=0) <= 60


@needs_gfx
def test_critical_run_ends_after_a_window_of_in_between_reports(tmp_path):
    app = PS.make(tmp_path)
    PS.run(app, 3, mv=3080, pct=5, step_ms=1000, every_ms=1000)
    assert app.power.crit_since is not None and app.power.low_n == 3
    PS.run(app, PW.CRIT_WINDOW - 1, mv=3150, pct=7, step_ms=1000, every_ms=1000)
    assert app.power.crit_since is not None            # a low report is still among the 40
    PS.run(app, 3, mv=3150, pct=7, step_ms=1000, every_ms=1000)
    assert app.power.crit_since is None and app.power.low_n == 0 and app.power.mid_n == 0
    assert app.power.reason is None
    # the next run needs its own 30 s
    assert 30 <= _until_critical(app, 100, mv=3080, pct=5) <= 32


@needs_gfx
def test_critical_counts_follow_a_gauge_that_flickered_then_fell(tmp_path):
    """Three minutes on the edge (5 % and 6 % in turn: half the reports low,
    never three in four), then the gauge falls: the shutdown comes when the
    newest 40 reports are three in four low, not after three times the old
    in-between count."""
    app = PS.make(tmp_path)
    PS.run(app, 180, mv=3150, pct=lambda s: 5 if int(s) % 2 else 6, step_ms=1000, every_ms=1000)
    assert app.power.reason is None and app.power.crit_since is not None
    assert app.power.low_n + app.power.mid_n == PW.CRIT_WINDOW
    assert _until_critical(app, 200, mv=3150, pct=4) <= 25


@needs_gfx
def test_failing_banner_does_not_cancel_the_critical_power_off(tmp_path):
    """Finding 04g, fixed: PowerPolicy._battery sets the power-off deadline
    before critical() does any UI work."""
    app = PS.make(tmp_path)

    def broken(title, text="", timeout_ms=6000):
        raise RuntimeError("banner")

    app.notify = broken
    for _ in range(45 * 4):
        app.clock.advance(250)
        app.devices.battery_ms = app.clock.ticks_ms()
        app.tel.put("battery_mv", 3000)
        app.tel.put("battery", 2)
        try:
            app.frame()
        except RuntimeError:
            pass                             # c706.main restarts the UI task
    assert app.powered_off


# ---- 11: shutdown ---------------------------------------------------------------


# finding 11a, fixed in another shape than this test first assumed (the triage said so): the
# wait is in the HAL's unmount (hal.power_off_ready -> storage_idle), not in power.shutdown, so
# it also covers a reset and USB maintenance. The repair's thread clears hal.storage_busy
# itself; app.repairing is cleared by an asyncio task that cannot run while the shutdown blocks.
def test_shutdown_waits_for_a_running_ride_repair(monkeypatch):
    import os as _os
    from c706 import compat
    from c706.hal import device
    rec = TS.Rec()
    app = TS.FakeApp(rec)
    hal = device.DeviceHAL.__new__(device.DeviceHAL)      # the real unmount, no hardware
    hal.storage_root = None
    hal.storage_busy = True                  # main.recover_task: a repair step is in its thread
    app.hal = hal
    slept = [0]

    def sleep_ms(ms):
        slept[0] += ms
        if slept[0] >= 1000:
            hal.storage_busy = False         # the thread finished its file (main._busy_step)

    seen = []
    monkeypatch.setattr(compat, "sleep_ms", sleep_ms)
    monkeypatch.setattr(_os, "sync", lambda: seen.append(hal.storage_busy))
    steps = PW.shutdown(app, None)
    assert "storage" in steps and seen == [False] and 1000 <= slept[0] < 1200
    # a repair that does not end is not waited for without limit
    hal.storage_busy = True
    slept[0] = -10 ** 9
    seen[:] = []
    t0 = slept[0]
    hal.power_off_ready()
    assert slept[0] - t0 == 5000


# ---- 25: boot and repair --------------------------------------------------------


# finding 25b, fixed (with 08a): a non-finite max_hr in profile.json raised OverflowError out of
# Profile.load(), so every start failed and the third stayed in the REPL
def test_profile_with_a_non_finite_max_hr_loads(tmp_path):
    """A number that is not finite is refused before int() can raise; the
    other values of the file are kept."""
    from c706.telemetry import profile as P
    path = str(tmp_path / "profile.json")
    with open(path, "w") as f:
        f.write('{"max_hr": 1e999, "ftp": 250}')
    try:
        p = P.Profile.load(path)
    except OverflowError as e:
        pytest.fail("Profile.load raised %r" % (e,))
    assert p.max_hr == P.DEFAULTS["max_hr"] and p.ftp == 250


def test_hal_start_memory_error_is_recorded_not_fatal():
    """Finding 25a, fixed: _start_hal catches any exception from hal.start()."""
    class Disp:
        ready = False

        def init(self):
            self.ready = True

    class Hal:
        display = Disp()

        async def start(self, link):
            raise MemoryError("lcd: no internal DMA memory")

    app = RS.MiniApp()
    app.devices = object()

    async def go():
        return await M._start_hal(app, Hal(), None)

    try:
        ok = asyncio.run(go())
    except MemoryError as e:
        pytest.fail("hal.start() failure ended main(): %r" % (e,))
    assert ok is False and app.start_error


def test_failure_soon_after_the_first_frame_is_still_counted(monkeypatch):
    """Finding 25e, fixed: mark_ok() clears the count only after 60 s of run."""
    dev = BootDevice()

    def app():
        dev.mod.mark_ok()                    # the first full frame was drawn
        dev.now += 5000
        raise ValueError("fails five seconds after the first frame")

    dev.app = app
    results = [dev.boot(monkeypatch) for _ in range(8)]
    assert "failed" in results or "too-many-failures" in results, results


def test_touch_that_missed_its_first_probe_is_retried(monkeypatch):
    """Finding 25f, fixed: the recovery task probes a controller that never
    answered, every 10 s, without a panel reset."""
    import types
    from test_devices_touch import FakeI2C
    from c706.hal import device

    i2c = FakeI2C()
    i2c.fail = True                          # the bus error at start-up
    machine = types.ModuleType("machine")
    machine.I2C = lambda *a, **kw: i2c
    machine.Pin = lambda *a, **kw: None
    monkeypatch.setitem(sys.modules, "machine", machine)
    monkeypatch.setattr(M, "TOUCH_CHECK_MS", 1)

    class Disp:
        def init(self):
            pass

    class Hal:
        touch = device.Touch()
        display = Disp()

    hal = Hal()
    assert hal.touch.init() is False
    i2c.fail = False                         # the controller answers from now on
    app = RS.MiniApp()
    app.devices = None
    clock = RS.M.compat.ManualClock(0, 0)

    async def go():
        task = asyncio.create_task(M.touch_recover_task(app, hal, clock))
        for _ in range(200):                 # ten minutes: the UI polls, the task checks
            clock.advance(3000)
            for _ in range(50):
                hal.touch.read()
            await asyncio.sleep(0.002)
        app.powered_off = True
        await task

    asyncio.run(go())
    assert hal.touch.dev is not None and hal.touch.read() is not None


# finding 25g, fixed: 'Ride recovered' was announced over an open Rides list that still said 'No
# rides yet'. The repair now tells the history (History.found)
@needs_gfx
def test_recovered_ride_shows_in_an_open_rides_list(tmp_path, monkeypatch):
    from c706.ui.rides import rides_menu
    first = H.make_app(tmp_path)
    first.ride.start()
    H.ride(first, 60, start=False)           # never stopped: the power was cut
    parts = M.pending_parts(first.root)
    assert len(parts) == 1
    app = H.make_app(tmp_path)               # the next start
    H.settle(app)
    menu = rides_menu(app)
    app.push(menu)
    H.settle(app)
    assert menu.items.n == 0
    monkeypatch.setattr(M, "RECOVER_DELAY_MS", 0)
    done = asyncio.run(M.recover_task(app, parts))
    assert len(done) == 1 and os.path.exists(done[0])
    for _ in range(40):                      # ten seconds with the list open
        app.clock.advance(250)
        app.frame()
    assert app.top() is menu and menu.items.n == 1


# ---- 29: menus and idle ---------------------------------------------------------


@needs_gfx
def test_open_confirmation_does_not_block_auto_power_off(tmp_path):
    """Finding 29a, fixed: a popup left open for the whole idle time is closed
    unanswered and the auto power-off warning shows."""
    from c706.ui.settings import maint_prompt
    app = PS.make(tmp_path, {"auto_off_min": 5}, usb=[False])
    PS.f0(app, 1)
    maint_prompt(app)                        # "USB maintenance?", ride stopped
    assert app.popup is not None
    PS.run(app, 7 * 60, mv=3900, step_ms=500, every_ms=500)
    assert app.powered_off or app.power.warning is not None


# ---- 30: power-off fallbacks ----------------------------------------------------


def test_shutdown_closes_every_ant_channel(tmp_path):
    """Finding 30b, fixed: the shutdown pumps the ANT+ queue until every
    close is out."""
    import test_ant_channels as AC
    r = AC.Rig(root=str(tmp_path))
    r.ant.pair(120, 6898, 1)
    r.ant.pair(11, 2001, 5)
    r.ant.start()
    r.drain()
    for t, n, tr in ((120, 6898, 1), (11, 2001, 5)):
        r.status(t, n, tr, 3)
    r.c.advance(60000)                       # a minute into the ride: nothing waits to be sent
    r.ant.pump()
    r.sent()
    app = TS.FakeApp(TS.Rec())
    app.gnss = None
    app.ant = r.ant
    app.devices = r.link
    PW.shutdown(app, r.c.advance)
    closed = set(p[1] for _, cmd, p in r.sent()
                 if cmd == 0x01 and len(p) == 8 and p[0] == 0x17 and p[5] == 1)
    assert 0 in closed or closed >= {120, 11}, closed      # close-all, or one close each


def test_maintenance_repl_powers_off_without_a_usb_host(monkeypatch):
    """Finding 30e, fixed: the requested REPL gets the crash-loop REPL's
    power-off (10 min without a USB host)."""
    dev = BootDevice()
    dev.app = lambda: None
    dev.boot(monkeypatch)
    dev.mod.request_repl()                   # Menu > System > USB maintenance
    assert dev.boot(monkeypatch) == "repl-requested"
    assert Timer.made, "no REPL timer: nothing will ever power the unit off"
    dev.tick(30 * 60000)
    assert dev.powered_off >= 1


# ---- beside the fixes -----------------------------------------------------------


def test_mark_ok_clears_the_count_after_a_minute_of_running(monkeypatch):
    dev = BootDevice()
    seen = []

    def app():
        seen.append(dev.mod.mark_ok())           # the first frame: too early
        seen.append(dev.mod.failures())
        dev.now += dev.mod.FRESH_FAIL_MS
        seen.append(dev.mod.mark_ok())           # asked again a minute later
        seen.append(dev.mod.failures())
        dev.now += 5000
        raise ValueError("fails after a minute of running")

    dev.app = app
    assert dev.boot(monkeypatch) == "reset"
    assert seen == [False, 1, True, 0]
    assert dev.mod.failures() == 1               # counted as the first, as before


def test_short_runs_that_end_on_purpose_are_not_failed_starts(monkeypatch):
    """Three starts that each end within the minute: the app returns (a
    power-off) or is stopped from the console. The fourth still starts."""
    dev = BootDevice()
    runs = []

    def app():
        runs.append(1)
        dev.now += 5000
        if len(runs) == 2:
            raise KeyboardInterrupt
        return "off" if len(runs) == 3 else None

    dev.app = app
    assert [dev.boot(monkeypatch) for _ in range(4)] == ["exited", "interrupted", "off", "exited"]
    assert len(runs) == 4 and dev.mod.failures() == 0


def test_maintenance_repl_stays_while_a_usb_host_is_connected(monkeypatch):
    dev = BootDevice()
    dev.app = lambda: None
    dev.boot(monkeypatch)
    dev.mod.request_repl()
    dev.usb = True
    assert dev.boot(monkeypatch) == "repl-requested"
    dev.tick(60 * 60000)
    assert dev.powered_off == 0
    dev.usb = False                              # unplugged: ten minutes from now
    dev.tick(9 * 60000)
    assert dev.powered_off == 0
    dev.tick(2 * 60000)
    assert dev.powered_off >= 1
