# SPDX-License-Identifier: GPL-3.0-or-later
"""UX review fixes (docs/reviews/261228-ux-review.md, decision 26): recording
failures, ride-state feedback, digit sizing, accidental presses, alerts, the
touch lock, banners, the map page, first-run setup, menu timeout, remote page
keys, the self-test entry and running without storage."""

import os

import pytest

import test_ui_helpers as H
from c706 import config
from c706 import input as I
from c706.ui import alerts as A
from c706.ui.popups import Banner, Confirm, EndRide

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")


def key(app, k, raw=I.RAW_CLICK):
    app.on_key(k, raw)
    app.clock.advance(100)
    app.frame()


def touch(app, pts):
    for p in pts:
        app.hal.touch.pt = p
        app.clock.advance(33)
        app.poll_touch(app.clock.ticks_ms())
    app.frame()


def long_press(app, x, y):
    pts = [(x, y)] * 24 + [None]           # 24 x 33 ms > 650 ms
    touch(app, pts)


def frames(app, seconds, data=True, speed=8.3, gnss=True):
    """Run the UI at 4 Hz for `seconds`, feeding fresh data every second."""
    for _ in range(seconds):
        if data:
            app.tel.put("speed", speed)
            app.tel.put("power", 200)
            app.tel.put("hr", 140)
            if gnss:
                app.tel.put("lat", 51.5)
                app.tel.put("lon", -0.12)
        for _ in range(4):
            app.clock.advance(250)
            app.frame()


@pytest.fixture
def app(tmp_path):
    a = H.make_app(tmp_path)
    H.settle(a)
    return a


# ---------------------------------------------------------------- 1 storage

def test_no_storage_runs_with_defaults_and_says_so():
    from c706.app import App
    hal = H.FakeHal(None)
    app = App(hal)
    assert app.recorder is None and app.settings.root is None
    assert config.load_pages(None)["pages"] == app.pages_doc["pages"]
    app.settings.set("theme", "night")
    app.settings.save()                    # no storage: nothing to write, no error
    app.pages_changed()
    frames(app, 2)
    b = app.banner
    assert b is not None and b.persistent and b.title == A.NO_STORAGE
    key(app, I.KEY_C)                      # ride without a file
    frames(app, 3)
    assert app.storage_problem() == A.NO_STORAGE
    assert not app.recording_ok()
    assert app.status._ride & 4            # struck-through record mark
    app.finish_ride(True)
    s = app.top()
    assert s.title == "Ride not saved" and "No storage" in s.note


def test_settings_load_without_root():
    s = config.Settings.load(None, "test")
    assert s.get("theme") == "day" and s.root is None
    s.save()
    config.save_pages(None, config.default_pages())


def test_recorder_failure_is_never_silent(app):
    key(app, I.KEY_C)
    frames(app, 3)
    assert app.recording_ok() and app.banner is None or app.banner.key != "storage"
    rec = app.recorder
    rec.lost = True                        # the recorder gave up (eMMC full)
    rec.error = OSError(28, "No space left on device")
    w = rec.w
    rec.w = None
    frames(app, 2)
    b = app.banner
    assert b is not None and b.key == "storage" and b.persistent
    assert b.title == A.NOT_RECORDING
    assert app.status._ride & 4
    key(app, I.KEY_B)                      # B closes the banner (no menu)
    assert app.banner is None and not app.stack
    frames(app, 5)
    assert app.banner is None              # not again at once
    app.clock.advance(A.STORAGE_REPEAT_MS)
    frames(app, 2)
    assert app.banner is not None and app.banner.key == "storage"
    rec.w = w
    rec.lost = False
    rec.error = None
    app.recorder = None                    # nothing written at all
    app.finish_ride(True)
    s = app.top()
    assert s.title == "Ride not saved" and s.note
    H.settle(app)
    H.check_golden("summary_not_saved", app.hal.display.surface)


def test_summary_says_saved_only_with_a_file(app):
    key(app, I.KEY_C)
    frames(app, 5)
    H.ride(app, 5, start=False)
    app.finish_ride(True)
    s = app.top()
    assert s.title == "Ride saved" and s.note is None
    assert app.recorder.last_path and os.path.exists(app.recorder.last_path)
    assert app.last_save.state == "complete" and app.last_save.records == 5


def test_ride_without_a_second_is_not_saved(app):
    # started and ended at once: no record, so no file and no "Ride saved"
    # (decision 261230-121500-120)
    key(app, I.KEY_C)
    frames(app, 5)
    app.finish_ride(True)
    s = app.top()
    assert s.title == "Ride not saved" and s.note == "Nothing was recorded"
    assert app.last_save.state == "failed" and app.recorder.last_path is None
    d = os.path.join(app.root, "c706", "rides")
    assert [n for n in os.listdir(d) if ".fit" in n] == []


def test_free_space_warning_at_start(app):
    app.free_warn_bytes = 1 << 62
    key(app, I.KEY_C)
    frames(app, 1)
    seen = [app.banner.title] + [n[0] for n in app._notes]
    assert "Storage almost full" in seen


# ---------------------------------------------------------------- 2 ride state

def test_ride_state_banners_frame_and_pill(app):
    key(app, I.KEY_C)
    assert app.banner is not None and app.banner.title == "Ride started"
    H.settle(app)
    assert app.status._ride == 1
    app.clock.advance(2100)
    app.frame()
    assert app.banner is None
    key(app, I.KEY_C)
    assert app.banner.title == "Paused" and app.banner.kind == "warn"
    H.settle(app)
    assert app.status._ride == 2
    surf = app.hal.display.surface
    warn = app.theme.warn
    buf = surf.buffer()

    def px(x, y):
        i = 2 * (y * 320 + x)
        return buf[i] | (buf[i + 1] << 8)
    assert px(2, 300) == warn and px(317, 300) == warn      # amber frame
    H.check_golden("ride_paused", surf)
    key(app, I.KEY_C)
    assert app.banner.title == "Resumed"
    H.settle(app)
    assert px(2, 300) != warn


def test_moving_not_recording_prompt(app):
    # decision 261228-130853-30: persistent until started, stopped or closed;
    # closed by B, again after START_QUIET_MS while still moving
    frames(app, A.START_S + 2)
    b = app.banner
    assert b is not None and b.title == A.START_TITLE and "C to start" in b.line1
    assert b.persistent
    H.check_golden("moving_not_started", app.hal.display.surface)
    key(app, I.KEY_B)
    n = 0
    while app.banner is None and n < A.START_QUIET_MS // 1000 + 30:
        frames(app, 1)
        n += 1
    assert A.START_QUIET_MS // 1000 - 2 <= n <= A.START_QUIET_MS // 1000 + 2, n
    assert app.banner.title == A.START_TITLE


def test_moving_prompt_setting_and_slow_speed(app):
    frames(app, 30, speed=1.5)             # 5.4 km/h: walking
    assert app.banner is None
    app.set_setting("moving_prompt", False)
    frames(app, 30)
    assert app.banner is None


def test_moving_prompt_after_manual_pause(app):
    key(app, I.KEY_C)
    key(app, I.KEY_C)                      # paused by hand
    frames(app, A.PAUSE_S + 2)
    assert app.banner is not None and app.banner.title == A.PAUSED_TITLE
    assert "C to resume" in app.banner.line1
    assert app.ride.state == "paused"      # never resumed by itself


# ---------------------------------------------------------------- 3 digits

def _pages(*pages):
    return {"version": 1, "pages": list(pages)}


def test_one_size_per_row_and_power_template(tmp_path):
    app = H.make_app(tmp_path, pages=_pages(
        {"type": "data", "layout": "6", "fields": [
            {"src": "power_3s"}, {"src": "hr"}, {"src": "speed"}, {"src": "distance"},
            {"src": "ride_time"}, {"src": "cadence"}]}))
    c = app.page.cells
    for a, b in ((0, 1), (2, 3), (4, 5)):
        assert c[a].font is c[b].font
    from c706 import fonts
    # condensed digits: half-width cells get 70+ px tall digits for power and HR
    assert c[0].font.ascent >= 70 and c[0].font is c[1].font
    assert fonts.NUM[0] == "num200" and len(fonts.NUM) == 12


def test_long_values_step_down_with_hysteresis(tmp_path):
    app = H.make_app(tmp_path, pages=_pages(
        {"type": "data", "layout": "4", "fields": [
            {"src": "power"}, {"src": "hr"}, {"src": "speed"}, {"src": "distance"}]}))
    cell = app.page.cells[0]
    base = cell.font
    app.tel.put("power", 1105)
    H.settle(app, 2)
    assert cell._wide is not None and cell._wide.height < base.height
    app.tel.put("power", 300)
    H.settle(app, 2)
    assert cell._wide is not None         # kept for WIDE_HOLD_MS
    for _ in range(12):
        app.tel.put("power", 301 + _ % 2)
        app.clock.advance(1000)
        app.frame()
    assert cell._wide is None


def test_duration_past_an_hour_keeps_its_size(tmp_path):
    app = H.make_app(tmp_path, pages=_pages(
        {"type": "data", "layout": "10", "fields": [{"src": "ride_time"}] + [
            {"src": "speed"}] * 9}))
    H.ride(app, 3700)
    H.settle(app)
    cell = app.page.cells[0]
    assert cell.text.count(":") == 2
    drawn = []
    real = cell._draw_hm

    def spy(surf, t, font, c):
        r = real(surf, t, font, c)
        drawn.append((font, r))
        return r
    cell._draw_hm = spy
    cell.invalidate()
    H.settle(app)
    assert drawn and drawn[-1][1] and drawn[-1][0] is cell.font


def test_badge_shows_zone_number(tmp_path):
    app = H.make_app(tmp_path, pages=_pages(
        {"type": "data", "layout": "2", "fields": [{"src": "hr", "style": "solid"},
                                                   {"src": "power_3s", "style": "graph"}]}))
    H.ride(app, 120)
    H.settle(app)
    assert app.page.cells[0].badge and app.page.cells[0].zone > 0
    H.check_golden("zone_badges", app.hal.display.surface)
    app.set_setting("zone_badge", False)
    assert not app.page.cells[0].badge


# ---------------------------------------------------------------- 4 presses

def test_power_off_at_once_when_stopped(app):
    app._t_start -= 10000                 # past the power-on hold window (app.BOOT_HOLD_MS)
    app.on_key(I.KEY_A, I.RAW_LONG)
    app.frame()
    assert app.popup is not None and app.popup.arm_ms == 0


def test_end_ride_tap_waits_and_resume_is_safe(app):
    app.settings.set("touch_ride", "on")
    key(app, I.KEY_C)
    frames(app, 3)
    app.on_key(I.KEY_C, I.RAW_LONG)
    app.frame()
    p = app.popup
    assert isinstance(p, EndRide) and p.sel == 2
    touch(app, [(160, p.y + 75), None])    # "Save ride" tapped at once: ignored
    assert app.ride.state != "stopped"
    app.clock.advance(1000)
    touch(app, [(160, p.y + 75), None])
    assert app.ride.state == "stopped"


# ---------------------------------------------------------------- 5 alerts

class FakeSensors:
    def __init__(self):
        self.lst = [{"id": "hr1", "kind": "hr", "name": "Chest strap", "state": "connected",
                     "low": False}]

    def summary(self):
        return {"sensors": self.lst}


def test_sensor_lost_and_back(app):
    app.settings.set("moving_prompt", False)   # rolling at 30 km/h, not started
    app.sensors = FakeSensors()
    frames(app, 2)
    assert app.banner is None
    app.sensors.lst[0]["state"] = "lost"
    frames(app, A.SENSOR_GRACE_S - 2)
    assert app.banner is None              # not yet: short dropouts stay quiet
    frames(app, 3)
    assert app.banner is not None and app.banner.title == "Chest strap lost"
    assert app.banner.kind == "alert"
    app.sensors.lst[0]["state"] = "connected"
    frames(app, 2)
    seen = [app.banner.title] + [n[0] for n in app._notes]
    assert "Chest strap connected" in seen
    while app.banner is not None:
        app.close_popup(app.banner)
    app.sensors.lst[0]["state"] = "lost"   # again within 5 minutes: rate-limited
    frames(app, A.SENSOR_GRACE_S + 2)
    assert app.banner is None
    app.sensors.lst[0]["state"] = "connected"
    frames(app, 2)
    assert app.banner is None              # no "connected" without a "lost" banner


def test_sensor_dropping_in_and_out_raises_nothing(app):
    # owner's ride, 2026-12-29: intermittent sensors raised many banners
    app.settings.set("moving_prompt", False)   # rolling at 30 km/h, not started
    app.sensors = FakeSensors()
    frames(app, 2)
    for _ in range(10):
        app.sensors.lst[0]["state"] = "lost"
        frames(app, A.SENSOR_GRACE_S - 4)
        app.sensors.lst[0]["state"] = "connected"
        frames(app, 3)
    assert app.banner is None and not app._notes


def test_standby_is_not_a_loss(app):
    app.settings.set("moving_prompt", False)   # rolling at 30 km/h, not started
    app.sensors = FakeSensors()
    frames(app, 2)
    app.sensors.lst[0]["state"] = "lost"
    frames(app, 2)
    app.sensors.lst[0]["state"] = "standby"   # another sensor of the type took the channel
    frames(app, A.SENSOR_GRACE_S + 2)
    assert app.banner is None


def test_gnss_lost_and_back_while_riding(app):
    key(app, I.KEY_C)
    frames(app, 3)
    while app.banner is not None:
        app.close_popup(app.banner)
    frames(app, A.GNSS_LOST_S + 6, gnss=False)
    seen = ([app.banner.title] if app.banner else []) + [n[0] for n in app._notes]
    assert "GNSS signal lost" in seen
    while app.banner is not None:
        app.close_popup(app.banner)
    frames(app, 3)
    assert app.banner is not None and app.banner.title == "GNSS signal back"


def test_alert_sound_hook_and_queue(app):
    app.alert("a", "First", "one")
    app.alert("b", "Second", "two")
    assert app.banner.title == "First" and app._notes[0][0] == "Second"
    assert app.audio.history == []           # no sound asked for: none
    app.close_popup(app.banner)
    assert app.banner.title == "Second"


def test_alert_sound_goes_to_the_sound_queue(app):
    from sim.hal_sim import SimAudio
    app.alert("x", "Title", sound="storage")
    assert app.audio.history[-1] == ("storage", "none")     # no speaker on this HAL
    app.hal.audio = SimAudio()
    app.audio.last.clear()
    app.alert("y", "Title", sound="storage")
    assert app.audio.history[-1] == ("storage", "queued")


# ---------------------------------------------------------------- 6 touch lock

def test_touch_lock_while_riding(app):
    key(app, I.KEY_C)
    frames(app, 3)
    assert app.touch_locked()
    touch(app, [(250, 250), (180, 250), (100, 250), None])     # swipe: ignored
    assert app.page_index == 0
    long_press(app, 80, 100)
    assert app.popup is None and not app.stack
    assert app.status._icons & 64          # padlock
    frames(app, 3, speed=0.0)              # standing: touch works
    assert not app.touch_locked()


def test_long_press_needs_confirmation_during_ride(app):
    app.settings.set("touch_ride", "on")
    key(app, I.KEY_C)
    frames(app, 3)
    long_press(app, 80, 100)
    assert isinstance(app.popup, Confirm) and app.popup.title == "Edit this field?"
    key(app, I.KEY_C)                      # too soon
    assert app.popup is not None
    app.clock.advance(1000)
    key(app, I.KEY_C)
    assert app.stack and app.top().title


def test_map_buttons_stay_live_under_the_lock(app):
    from test_ui_app import FakeView
    app.map_view = FakeView()
    key(app, I.KEY_C)
    app.set_page(2)
    frames(app, 3)
    mp = app.page
    assert app.touch_locked() and mp.drawn
    z = mp.zoom
    plus, _ = mp.btn_rects()
    touch(app, [(plus[0] + 20, plus[1] + 20), None])
    assert mp.zoom == z + 1
    app.settings.set("touch_ride", "off")
    touch(app, [(plus[0] + 20, plus[1] + 20), None])
    assert mp.zoom == z + 1


# ---------------------------------------------------------------- 8 map

def test_scale_bar_lengths():
    from c706.ui.pages.map import scale_bar
    px, lab = scale_bar(2.39)              # z16 at 51.5 N
    assert lab == "200 m" and 80 <= px <= 96
    px, lab = scale_bar(38.2)
    assert lab == "2 km"
    px, lab = scale_bar(2.39, True)
    assert lab.endswith("ft") and px <= 96


def test_map_heading_kept_at_a_standstill(app):
    from test_ui_app import FakeView
    v = FakeView()
    app.map_view = v
    app.set_page(2)
    app.tel.put("heading", 30.0)
    frames(app, 2)
    assert v.calls[-1][6] == 30.0
    app.tel.put("heading", 90.0)
    frames(app, 3, speed=0.2)
    assert v.calls[-1][6] == 30.0          # standing: the course is noise
    app.tel.put("heading", 90.0)
    frames(app, 2)
    assert v.calls[-1][6] == 90.0


def test_map_and_track_use_integer_coordinates(app):
    from test_ui_app import FakeView

    class G:
        lat_e7 = 515000000
        lon_e7 = -1200000
    app.gnss = G()
    v = FakeView()
    app.map_view = v
    key(app, I.KEY_C)
    got = []
    real = app.track.append

    def spy(lat, lon):
        got.append((lat, lon))
        real(lat, lon)
    app.track.append = spy
    app.set_page(2)
    for _ in range(4):
        frames(app, 1)
        app.ride.tick()
    assert v.calls[-1][4] == 515000000     # MapView got the integers
    assert got and got[0] == (515000000, -1200000)


def test_map_view_uses_the_canvas(tmp_path):
    import shutil
    pack = os.path.join(H.HERE, "data", "maps", "oakham.c7m")
    if not os.path.exists(pack):
        pytest.skip("test pack missing")
    d = tmp_path / "c706" / "maps"
    d.mkdir(parents=True)
    shutil.copy(pack, str(d / "t.c7m"))
    app = H.make_app(tmp_path)
    app.set_page(2)
    app._test_origin = (52.660, -0.735)
    H.ride(app, 5)
    H.settle(app)
    assert app.map_view is not None and app.map_view.margin == 48


# ---------------------------------------------------------------- 9 first run

def test_first_run_setup_once(tmp_path):
    from c706.app import App
    from c706.ui.setup import tz_from_lon
    hal = H.FakeHal(str(tmp_path))
    hal.board = None                       # a device: no board default for setup_done
    app = App(hal)
    assert app.stack and app.top().title == "Set up"
    app.top().enter()
    labels = [it.label for it in app.top().items]
    for want in ("Units", "Time zone", "Max heart rate", "FTP", "Done"):
        assert want in labels
    app.top().activate(labels.index("Done"))
    assert not app.stack
    app2 = App(H.FakeHal(str(tmp_path)))
    assert not app2.stack
    assert tz_from_lon(-0.12) == 0 and tz_from_lon(28.0) == 120 and tz_from_lon(-75) == -300


# ---------------------------------------------------------------- 10 menus

def test_menus_time_out_while_riding(app):
    app.settings.set("moving_prompt", False)   # (its banner would take the B below)
    key(app, I.KEY_C)
    key(app, I.KEY_B)                      # the first B closes "Ride started"
    assert not app.stack and app.banner is None
    key(app, I.KEY_B)
    assert app.stack
    frames(app, 25)
    assert app.stack
    frames(app, 6)
    assert not app.stack
    key(app, I.KEY_C)                      # paused still counts as riding
    app.finish_ride(True)
    key(app, I.KEY_C)                      # summary Done
    key(app, I.KEY_B)
    frames(app, 40)
    assert app.stack                       # no ride: no timeout


def test_remote_page_button_closes_menu_and_zoom_mode(app):
    from c706 import controls
    key(app, I.KEY_B)
    assert app.stack
    app.handle((controls.EV_REMOTE, "axs:f2", controls.SINGLE))
    assert not app.stack and app.page_index == 1
    app.set_page(2)
    app.page.start_zoom_mode()
    app.handle((controls.EV_REMOTE, "axs:f2", controls.SINGLE))
    assert app.page_index == 3


# ---------------------------------------------------------------- 11 banners

def test_banner_placement_avoids_power_and_hr(tmp_path):
    app = H.make_app(tmp_path, pages=_pages(
        {"type": "data", "layout": "6", "fields": [
            {"src": "power_3s"}, {"src": "hr"}, {"src": "speed"}, {"src": "distance"},
            {"src": "ride_time"}, {"src": "cadence"}]},
        {"type": "data", "layout": "6", "fields": [
            {"src": "speed"}, {"src": "distance"}, {"src": "ride_time"}, {"src": "cadence"},
            {"src": "power"}, {"src": "hr"}]},
        {"type": "map", "fields": [{"src": "speed"}]}))
    assert app.banner_y(60) == 480 - 60
    app.set_page(1)
    assert app.banner_y(60) == 32
    app.set_page(2)
    assert app.banner_y(60) == 32
    app.ride.start()
    app.lap()
    app.frame()
    b = app.banner
    assert b.h == Banner.H1 and b.timeout_ms == 3000


# ---------------------------------------------------------------- 12 self-test

def test_selftest_menu_entry(app):
    from c706.ui import settings as S
    app.open_menu()
    labels = [it.label for it in app.top().items]
    assert "Self-test (restarts)" in labels
    S.selftest_prompt(app)
    assert isinstance(app.popup, Confirm)
    app.popup.ok()
    assert app.banner is not None and app.banner.title == "Not available in this build"
    app.close_popup(app.banner)
    app.ride.start()
    S.selftest_prompt(app)
    assert app.popup is None and app.banner.title == "End the ride first"
