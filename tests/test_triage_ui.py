# SPDX-License-Identifier: GPL-3.0-or-later
"""Regression tests for the confirmed prompt, touch lock and set-up findings of
the external review (docs/reviews/261230-external-review-triage.md, findings
23 and 24). Each test states the wanted behaviour. A test of an open finding
would be marked xfail(strict=True) (decision 261230-110000-118); every finding
tested here is fixed, so none carries a mark."""

import json

import pytest

import test_ui_helpers as H
from c706 import input as I
from c706.telemetry import profile
from c706.ui import alerts as A

needs_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")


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


def frames(app, seconds, kmh=None):
    """seconds of UI at 4 Hz and the 1 Hz ride tick; kmh None: no speed at all."""
    for _ in range(seconds):
        if kmh is not None:
            app.tel.put("speed", kmh / 3.6)
        app.tel.put("power", 180)
        app.tel.put("hr", 135)
        for _ in range(4):
            app.clock.advance(250)
            app.frame()
        app.ride.tick()


@pytest.fixture
def app(tmp_path):
    a = H.make_app(tmp_path)
    H.settle(a)
    return a


# ---------------------------------------------------------------- finding 23

@needs_gfx
def test_press_c_prompt_means_c_starts_the_ride(app):
    """Finding 23a, fixed: the reminder is held back while a menu is open."""
    key(app, I.KEY_B)                          # the page menu; no ride, so it never times out
    assert app.stack
    frames(app, A.START_S + 2, 20)             # riding off with the menu still open
    b = app.banner
    if b is not None and b.line1 == "Press C to start":
        # the prompt is on screen: the key it names must do what it says
        key(app, I.KEY_C)
        assert app.ride.state == "running"
        assert app.settings.get("sounds") is True


@needs_gfx
def test_touch_off_ignores_a_tap_on_save_while_moving(app):
    """Finding 23d, fixed: with touch_ride "off" the lock holds for the whole
    ride, the pause of the End ride popup included."""
    app.settings.set("touch_ride", "off")
    key(app, I.KEY_C)
    frames(app, 5, 20)
    assert app.touch_locked()
    app.on_key(I.KEY_C, I.RAW_LONG)            # C hold: End ride?
    app.clock.advance(100)
    app.frame()
    p = app.popup
    assert p is not None
    frames(app, 2, 20)                         # past the 1 s arming delay, still at 20 km/h
    touch(app, [(160, p.y + 70 + 20), None])   # a drop of rain on "Save ride"
    assert app.ride.state != "stopped"


@needs_gfx
def test_touch_stays_locked_when_the_speed_reading_is_lost(app):
    """Finding 23e, fixed: without a speed reading the lock stays as it was."""
    key(app, I.KEY_C)
    frames(app, 5, 20)
    assert app.touch_locked()
    frames(app, 20, None)                      # the speed goes stale; the ride still runs
    assert app.ride.state == "running" and app.tel.get("speed") is None
    assert app.touch_locked()


# ---------------------------------------------------------------- finding 24

@needs_gfx
def test_setup_cut_short_is_offered_again(tmp_path):
    """Finding 24a, fixed: setup_done is saved when the list is left."""
    from c706.app import App
    hal = H.FakeHal(str(tmp_path))
    hal.board = None                           # a device: no board default for setup_done
    first = App(hal)
    assert first.stack and first.top().title == "Set up"
    # no Done, no A / B: the unit resets with the list still open
    hal2 = H.FakeHal(str(tmp_path))
    hal2.board = None
    second = App(hal2)
    assert second.stack and second.top().title == "Set up"


@needs_gfx
def test_a_key_lights_the_screen_after_backlight_zero(app):
    """Finding 24d, fixed: the day level has a floor of 5 %."""
    app.set_backlight(0)
    key(app, I.KEY_D)
    assert app.hal.display.level > 0


def test_negative_time_zone_survives_a_reload(tmp_path):
    """Finding 24e, fixed with the triage (one line in profile._check): every
    negative number was refused, so a time zone west of Greenwich (tz_min
    -300) was saved and read back as 0."""
    path = profile.profile_path(str(tmp_path))
    p = profile.Profile()
    p.tz_min = -300
    p.save(path)
    with open(path) as f:
        assert json.load(f)["tz_min"] == -300  # the file is right
    assert profile.Profile.load(path).tz_min == -300


# ---------------------------------------------------------------- beside the fixes

@needs_gfx
def test_start_reminder_comes_once_the_menu_is_closed(app):
    key(app, I.KEY_B)
    frames(app, A.START_S + 2, 20)
    assert app.stack and (app.banner is None or app.banner.line1 != "Press C to start")
    app.close_menus()
    frames(app, A.START_S + 2, 20)
    assert app.banner is not None and app.banner.line1 == "Press C to start"
    key(app, I.KEY_C)
    assert app.ride.state == "running"


@needs_gfx
def test_touch_lock_follows_the_speed_reading_and_the_ride(app):
    key(app, I.KEY_C)
    frames(app, 5, 20)
    assert app.touch_locked()
    frames(app, 3, 1)                          # a reading that says slow: unlocked
    assert not app.touch_locked()
    frames(app, 3, 20)
    assert app.touch_locked()
    app.ride.pause()                           # default "map": a paused ride takes touch
    assert not app.touch_locked()
    app.settings.set("touch_ride", "off")      # "off": locked while the ride is on
    frames(app, 2, 20)
    assert app.touch_locked()
    app.ride.stop()
    assert not app.touch_locked()


@needs_gfx
def test_setup_left_by_the_rider_is_not_offered_again(tmp_path):
    from c706.app import App
    hal = H.FakeHal(str(tmp_path))
    hal.board = None
    first = App(hal)
    assert first.top().title == "Set up" and first.settings.get("setup_done") is False
    first.pop()                                # Done, A, B and a swipe all pop it
    assert first.settings.get("setup_done") is True
    hal2 = H.FakeHal(str(tmp_path))
    hal2.board = None
    assert not App(hal2).stack


@needs_gfx
def test_stored_backlight_zero_loads_as_the_floor(tmp_path):
    from c706 import config
    s = config.Settings(None, {"backlight": 0})
    assert s.get("backlight") == config.BACKLIGHT_MIN
    a = H.make_app(tmp_path)
    a.set_backlight(40)
    assert a.settings.get("backlight") == 40


def test_north_up_map_ignores_a_small_heading_change():
    from c706.ui.pages import map as M
    p = M.MapPage.__new__(M.MapPage)
    p._map_dirty = False
    p._last_map_ms = None
    p.zoom = 12
    p.orient = "north"
    p._mlat = 10.0
    p._mlon = 20.0
    p._mhead = 0.0
    assert not p._need_map(5000, 10.0, 20.0, 12.0)
    assert p._need_map(5000, 10.0, 20.0, 25.0)
    p.orient = "heading"
    assert p._need_map(5000, 10.0, 20.0, 6.0)
