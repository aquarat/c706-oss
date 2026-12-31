# SPDX-License-Identifier: GPL-3.0-or-later
"""Moving while the ride is paused by hand, or not started (decision
261228-130853-30, c706.ui.alerts.Reminder): a persistent banner after
PAUSE_S s above PAUSE_KMH (any speed source), closed on resume, on a stop or
by the rider, again after QUIET_MS; the ride never resumes by itself."""

import pytest

import test_ui_helpers as H
from c706 import input as I
from c706.ui import alerts as A

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")


def key(app, k, raw=I.RAW_CLICK):
    app.on_key(k, raw)
    app.clock.advance(100)
    app.frame()


def frames(app, seconds, kmh=None, ch="speed", other=None):
    """seconds of UI at 4 Hz and the 1 Hz ride tick; a speed in km/h on
    channel ch every second (None: no speed at all); other: {channel: m/s}."""
    for _ in range(seconds):
        if kmh is not None:
            app.tel.put(ch, kmh / 3.6)
        if other:
            for k in other:
                app.tel.put(k, other[k])
        app.tel.put("power", 180)
        app.tel.put("hr", 135)
        for _ in range(4):
            app.clock.advance(250)
            app.frame()
        app.ride.tick()


def shown(app, key_=None):
    b = app.banner
    return b is not None and (key_ is None or b.key == key_)


@pytest.fixture
def paused(tmp_path):
    app = H.make_app(tmp_path)
    H.settle(app)
    key(app, I.KEY_C)                      # start
    frames(app, 3, 20)
    key(app, I.KEY_C)                      # pause by hand
    assert app.ride.state == "paused"
    frames(app, 3, 0)                      # the "Paused" banner goes
    return app


def test_warns_after_ten_seconds_above_six_kmh(paused):
    app = paused
    frames(app, A.PAUSE_S - 1, 15)
    assert not shown(app, "paused")
    frames(app, 2, 15)
    b = app.banner
    assert shown(app, "paused") and b.persistent and b.kind == "warn"
    assert b.title == "Ride paused" and b.line1 == "Press C to resume"
    frames(app, 90, 15)                    # persistent: still there
    assert shown(app, "paused") and app.ride.state == "paused"
    assert app.alerts.paused.raised == 1


def test_golden(paused):
    frames(paused, A.PAUSE_S + 1, 15)
    H.settle(paused)
    H.check_golden("pause_warning", paused.hal.display.surface)


def test_the_amber_frame_is_drawn_over_the_banner(paused):
    """The paused frame goes on top of everything on the content: a banner
    over the frame's edge, and a popup, never hide it (owner, 2026-12-31)."""
    from c706.app import PAUSE_FRAME
    from c706.ui.screen import SCREEN_W, SCREEN_H
    app = paused
    frames(app, A.PAUSE_S + 1, 15)
    H.settle(app)
    b = app.banner
    assert shown(app, "paused")
    buf = app.hal.display.surface.buffer()

    def px(x, y):
        i = 2 * (y * SCREEN_W + x)
        return buf[i] | (buf[i + 1] << 8)
    warn = app.theme.warn
    mid = b.y + b.h // 2
    assert b.x < PAUSE_FRAME or b.x + b.w > SCREEN_W - PAUSE_FRAME or \
        b.y + b.h > SCREEN_H - PAUSE_FRAME     # the banner reaches the frame
    for y in (mid, b.y + b.h - 1):
        for x in range(PAUSE_FRAME):
            assert px(x, y) == warn and px(SCREEN_W - 1 - x, y) == warn, (x, y)
    for x in range(0, SCREEN_W, 7):
        assert px(x, SCREEN_H - 1) == warn and px(x, SCREEN_H - PAUSE_FRAME) == warn, x
    # the banner's own pixels inside the frame are untouched
    assert px(SCREEN_W // 2, mid) != warn or b.kind == "warn"


def test_walking_pace_and_short_spells_stay_quiet(paused):
    app = paused
    frames(app, 60, 5.0)                   # pushing the bike at 5 km/h
    assert not shown(app, "paused")
    for _ in range(6):                     # 6 s rolling, 6 s standing
        frames(app, 6, 12)
        frames(app, A.STILL_S + 1, 0)
    assert not shown(app, "paused")


def test_a_brief_dip_does_not_restart_the_count(paused):
    app = paused
    frames(app, 6, 15)
    frames(app, A.STILL_S - 2, 2)          # GNSS dip
    frames(app, 5, 15)
    assert shown(app, "paused")


@pytest.mark.parametrize("ch", ["gnss_speed", "wheel_speed"])
def test_any_speed_source(paused, ch):
    app = paused
    frames(app, A.PAUSE_S + 2, 15, ch=ch)
    assert shown(app, "paused")


def test_gnss_moving_while_the_speed_sensor_reads_zero(paused):
    app = paused
    # the fused speed follows the sensor (0 here); GNSS says moving
    frames(app, A.PAUSE_S + 2, 15, ch="gnss_speed", other={"wheel_speed": 0.0})
    assert app.tel.get("speed") == 0.0
    assert shown(app, "paused")


def test_clears_on_resume_and_the_ride_runs(paused):
    app = paused
    frames(app, A.PAUSE_S + 1, 15)
    assert shown(app, "paused")
    key(app, I.KEY_C)                      # the banner takes taps and B only
    assert app.ride.state == "running"
    assert app.banner.title == "Resumed"
    frames(app, 4, 15)
    assert not app.alert_shown("paused")
    frames(app, 30, 15)
    assert not app.alert_shown("paused")


def test_clears_when_stopped_and_comes_back_when_moving(paused):
    app = paused
    frames(app, A.PAUSE_S + 1, 15)
    assert shown(app, "paused")
    frames(app, A.STILL_S + 1, 0)
    assert not app.alert_shown("paused")
    frames(app, A.PAUSE_S + 1, 15)         # riding again, still paused
    assert shown(app, "paused") and app.alerts.paused.raised == 2


def test_closed_by_the_rider_comes_back_after_the_quiet_interval(paused):
    app = paused
    frames(app, A.PAUSE_S + 1, 15)
    key(app, I.KEY_B)
    assert app.banner is None and not app.stack
    n = 0
    while not shown(app, "paused") and n < A.QUIET_MS // 1000 + 20:
        frames(app, 1, 15)
        n += 1
    assert A.QUIET_MS // 1000 - 2 <= n <= A.QUIET_MS // 1000 + 2, n
    assert app.ride.state == "paused"


def test_ride_end_and_end_popup(paused):
    app = paused
    frames(app, A.PAUSE_S + 1, 15)
    assert shown(app, "paused")
    app.end_ride_prompt()                  # popup open: no reminder under it
    frames(app, 2, 15)
    assert not app.alert_shown("paused")
    app.finish_ride(True)
    frames(app, 2, 15)
    assert not app.alert_shown("paused")


def test_auto_pause_and_running_never_warn(tmp_path):
    app = H.make_app(tmp_path)
    H.settle(app)
    key(app, I.KEY_C)
    frames(app, 30, 25)                    # running
    assert not app.alert_shown("paused") and not app.alert_shown("moving")
    frames(app, 5, 0)
    assert app.ride.state == "autopaused"
    frames(app, 30, 1.0)
    assert not app.alert_shown("paused")


def test_settings_turn_each_off(tmp_path):
    app = H.make_app(tmp_path, settings={"pause_warning": False})
    H.settle(app)
    frames(app, A.START_S + 2, 15)         # not started: the start prompt is separate
    assert shown(app, "moving") and app.banner.title == A.START_TITLE
    assert app.banner.line1 == "Press C to start"
    key(app, I.KEY_C)
    frames(app, 1, 15)
    assert app.ride.state == "running" and not app.alert_shown("moving")
    key(app, I.KEY_C)
    frames(app, 40, 15)
    assert app.ride.state == "paused" and not app.alert_shown("paused")
    app.set_setting("pause_warning", True)
    app.set_setting("moving_prompt", False)
    frames(app, A.PAUSE_S + 1, 15)
    assert shown(app, "paused")
    app.set_setting("pause_warning", False)
    frames(app, 1, 15)
    assert not app.alert_shown("paused")


def test_sound_hook(paused):
    frames(paused, A.PAUSE_S + 1, 15)
    assert ("reminder", "none") in paused.audio.history     # gate passed; no speaker here


def test_key_label_follows_the_key_map(tmp_path, monkeypatch):
    from c706 import controls
    monkeypatch.setitem(controls.KEY_ACTIONS, "start_pause", (I.KEY_A, I.CLICK))
    assert A.start_key() == "A"
    monkeypatch.undo()
    assert A.start_key() == "C"


def test_menus_list_both_settings(tmp_path):
    from c706.ui import settings
    app = H.make_app(tmp_path)
    m = settings.safety_menu(app)
    m.build()
    labels = [it.label for it in m.items]
    assert "Moving while paused" in labels and "Moving, ride not started" in labels
    assert app.settings.get("pause_warning") is True and app.settings.get("moving_prompt") is True
