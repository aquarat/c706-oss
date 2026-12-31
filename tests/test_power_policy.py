# SPDX-License-Identifier: GPL-3.0-or-later
"""Power policy (c706.power) on the fake HAL: backlight levels, timeout, wake,
night level, auto power-off, battery warnings and the critical shutdown, CPU
and GNSS mode requests (battery review H1, H2, H4, M3)."""

import os

import pytest

import test_ui_helpers as H
from c706 import input as I
from c706 import power as PW
from c706.compat import ManualClock

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")

T_NIGHT = 1767304800       # 2026-01-01 22:00 UTC (London: dark)
T_DAY = 1767268800         # 2026-01-01 12:00 UTC


def lvl(pct):
    return pct * 1023 // 100


def make(tmp_path, settings=None, enabled=True, utc=None):
    s = {"backlight": 60}
    if settings:
        s.update(settings)
    app = H.make_app(tmp_path, settings=s)
    if utc is not None:
        app.clock.set_utc(utc)
    app.power.enabled = enabled
    H.settle(app)
    return app


def run(app, seconds, step_ms=250, speed=None, mv=None, pct=None):
    for _ in range(int(seconds * 1000 // step_ms)):
        app.clock.advance(step_ms)
        if speed is not None:
            app.tel.put("speed", speed)
        if mv is not None:
            app.tel.put("battery_mv", mv)
        if pct is not None:
            app.tel.put("battery", pct)
        app.frame()


def key(app, k):
    app.on_key(k, I.RAW_CLICK)
    app.clock.advance(100)
    app.frame()


def test_boot_level_is_the_users_setting(tmp_path):
    app = make(tmp_path, {"backlight": 40}, enabled=False)
    assert app.hal.display.level == lvl(40)
    # the HAL contract fix: a level set before the panel is up survives start()
    from c706.hal import base
    hal = base.NullHAL()
    hal.display.backlight(300)
    assert hal.display.level == 300


def test_dims_after_timeout_and_wakes_on_input(tmp_path):
    app = make(tmp_path, {"backlight_timeout": 15, "backlight_dim": 10})
    run(app, 14)
    assert app.hal.display.level == lvl(60) and not app.power.dimmed
    run(app, 2)
    assert app.power.dimmed and app.hal.display.level == lvl(10)
    key(app, I.KEY_D)                       # a key wakes it (and still acts)
    assert app.hal.display.level == lvl(60) and app.page_index == 1
    run(app, 16)
    assert app.hal.display.level == lvl(10)
    app.hal.touch.pt = (100, 300)
    app.clock.advance(33)
    app.poll_touch(app.clock.ticks_ms())
    app.hal.touch.pt = None
    app.clock.advance(33)
    app.poll_touch(app.clock.ticks_ms())
    app.frame()
    assert app.hal.display.level == lvl(60)


def test_no_timeout_and_dim_never_brighter(tmp_path):
    app = make(tmp_path, {"backlight_timeout": 0})
    run(app, 300)
    assert not app.power.dimmed and app.hal.display.level == lvl(60)
    app = make(tmp_path, {"backlight": 10, "backlight_dim": 30, "backlight_timeout": 5})
    run(app, 6)
    assert app.power.dimmed and app.hal.display.level == lvl(10)


def test_alerts_and_ride_events_wake(tmp_path):
    app = make(tmp_path, {"backlight_timeout": 5, "backlight_dim": 10})
    run(app, 6)
    assert app.power.dimmed
    app.notify("Message", "text")
    app.frame()
    assert not app.power.dimmed and app.hal.display.level == lvl(60)
    run(app, 12)
    assert app.power.dimmed
    app.ride.start()                         # e.g. from a remote button
    app.frame()
    assert not app.power.dimmed
    run(app, 6)
    app.power.wake("cue")                    # turn cues call this
    assert not app.power.dimmed


def test_rider_off_is_kept_until_a_key(tmp_path):
    app = make(tmp_path, {"backlight_timeout": 5})
    app.toggle_backlight()
    assert app.hal.display.level == 0
    app.notify("Message", "text")
    run(app, 2)
    assert app.hal.display.level == 0        # alerts do not override the rider's "off"
    key(app, I.KEY_D)
    assert app.hal.display.level == lvl(60)


def test_night_level_from_sunset(tmp_path):
    app = make(tmp_path, {"backlight": 70, "backlight_night": 25}, utc=T_NIGHT)
    run(app, 2)
    assert app.hal.display.level == lvl(70)          # no position yet: day
    app.tel.put("lat", 51.5)
    app.tel.put("lon", -0.12)
    run(app, 1.5)
    assert app.power.night and app.hal.display.level == lvl(25)
    app.clock.set_utc(T_DAY)
    app.tel.put("lat", 51.5)
    app.tel.put("lon", -0.12)
    run(app, 1.5)
    assert not app.power.night and app.hal.display.level == lvl(70)
    app.settings.set("auto_night", False)
    app.clock.set_utc(T_NIGHT)
    run(app, 1.5)
    assert app.power.night and app.hal.display.level == lvl(70)
    # night is never brighter than the day level
    app.settings.set("auto_night", True)
    app.settings.set("backlight", 20)
    app.apply_backlight()
    assert app.hal.display.level == lvl(20)


def test_auto_power_off_warns_then_powers_off(tmp_path):
    app = make(tmp_path, {"auto_off_min": 1})
    run(app, 59, step_ms=500)
    assert app.popup is None
    run(app, 2, step_ms=500)
    w = app.popup
    assert w is not None and w.title == "Powering off" and app.power.warning is w
    key(app, I.KEY_D)                        # any key keeps it on
    assert app.popup is None and not app.powered_off
    run(app, 61, step_ms=500)
    assert app.popup is not None
    run(app, 31, step_ms=500)
    assert app.powered_off and app.hal.off and app.power.reason == "idle"


def test_auto_power_off_conditions(tmp_path):
    app = make(tmp_path, {"auto_off_min": 1})
    app.ride.start()
    run(app, 70, step_ms=500, speed=0.0)
    assert app.popup is None                 # recording
    app.ride.stop()
    run(app, 70, step_ms=500, speed=3.0)
    assert app.popup is None                 # moving
    app.hal.usb_host = lambda: True
    run(app, 70, step_ms=500, speed=0.0)
    assert app.popup is None                 # USB host: a confirmed supply
    app.hal.usb_host = lambda: False

    # Revised 2026-12-28: this test used to expect raw F0 1 to hold the unit on as "charger".
    # Companion spec §6 (offline analysis of N74 1.156, unverified on this unit): the stock ESP
    # reads raw 1 as "No Charge", so on battery it must not block the idle power-off
    # (tests/test_power_source.py has the charger cases).
    class Link:
        status_f0 = 1
        status_f0_ms = app.clock.ticks_ms()
        battery_ms = None
        alive = True
    app.devices = Link()
    run(app, 2, step_ms=500)
    assert app.popup is not None             # raw 1, no USB host: idle power-off proceeds
    app.settings.set("auto_off_min", 0)
    run(app, 2, step_ms=500)
    assert app.popup is None                 # setting off: the warning closes
    assert not app.powered_off


def test_auto_power_off_warning_closes_when_moving(tmp_path):
    app = make(tmp_path, {"auto_off_min": 1})
    run(app, 61, step_ms=500)
    assert app.popup is not None
    run(app, 2, step_ms=500, speed=4.0)
    assert app.popup is None and not app.powered_off


def test_low_battery_banners(tmp_path):
    app = make(tmp_path, {"backlight_timeout": 5})
    run(app, 2, pct=50)
    assert app.banner is None
    run(app, 2, pct=19)
    assert app.banner is not None and app.banner.title == "Battery low"
    app.close_popup(app.banner)
    run(app, 5, pct=18)
    assert app.banner is None                # once per threshold
    run(app, 2, pct=9)
    assert app.banner is not None
    assert sorted(app.power.warned) == [10, 20]
    app.close_popup(app.banner)
    run(app, 2, pct=26)                      # charged: re-armed
    assert app.power.warned == []
    app.settings.set("alert_battery", False)
    run(app, 2, pct=3)
    assert app.banner is None


def test_one_banner_when_starting_low(tmp_path):
    app = make(tmp_path)
    run(app, 2, pct=4)
    assert app.banner is not None and sorted(app.power.warned) == [5, 10, 20]


def test_critical_battery_saves_the_ride_and_powers_off(tmp_path):
    app = make(tmp_path)
    app.ride.start()
    H.ride(app, 30, start=False)
    run(app, 20, mv=3380, pct=1)
    assert app.ride.state == "running"        # not yet 30 s below the threshold
    run(app, 12, mv=3380, pct=1)
    assert app.ride.state == "stopped" and app.power.reason == "battery"
    assert app.banner is not None and app.banner.title == "Battery empty"
    assert not app.powered_off
    rec = app.recorder
    assert rec is not None and rec.last_path and os.path.exists(rec.last_path)
    run(app, 6, mv=3380, pct=1)
    assert app.powered_off and app.hal.off


def test_critical_needs_a_sustained_low_voltage(tmp_path):
    app = make(tmp_path)
    run(app, 20, mv=3350)
    run(app, 2, mv=3700)                      # a sag under load, then back
    run(app, 20, mv=3350)
    assert app.power.reason is None and not app.powered_off
    app.hal.usb_host = lambda: True
    run(app, 40, mv=3350)
    assert app.power.reason is None           # on USB power


def test_cpu_scaling_on_the_device_board(tmp_path):
    calls = []
    app = H.make_app(tmp_path)
    app.hal.board = "c706"
    app.hal.cpu_pm = lambda mx, mn: calls.append((mx, mn)) or True
    from c706.power import PowerPolicy
    app.power = PowerPolicy(app)
    run(app, 2)
    assert calls == [(240, 80)] and app.power.cpu_ok
    app.settings.set("cpu_power_save", False)
    run(app, 2)
    assert calls[-1] == (240, 240)
    # elsewhere nothing is called
    app2 = make(tmp_path)
    app2.hal.cpu_pm = lambda mx, mn: calls.append("sim")
    run(app2, 3)
    assert "sim" not in calls


def test_gnss_power_mode_requests(tmp_path):
    app = make(tmp_path)

    class G:
        power_mode_want = None
        power_mode = None
        wants = []

        def request_power_mode(self, m):
            self.power_mode_want = m
            self.wants.append(m)
    app.gnss = G()
    run(app, 2)
    assert app.gnss.wants == ["normal"]
    app.set_setting("gnss_power", "save")
    run(app, 2)
    assert app.gnss.wants == ["normal", "save"]


def test_power_menu_and_display_items(tmp_path):
    app = make(tmp_path)
    m = PW.power_menu(app)
    m.build()
    labels = [it.label for it in m.items]
    assert labels[:2] == ["Battery", "Auto power off"] and "GNSS power" in labels
    assert m.items[0].value() == "No data"
    app.tel.put("battery", 80)
    app.tel.put("battery_mv", 3950)
    assert m.items[0].value() == "80 %  3.95 V"
    items = PW.backlight_items(app)
    assert [it.label for it in items] == ["Backlight timeout", "Dimmed level", "Night level",
                                          "Night level after sunset"]
    items[0].put(30)
    assert app.settings.get("backlight_timeout") == 30
    from c706.ui import settings as S
    main = S.main_menu(app)
    main.build()
    assert "Power" in [it.label for it in main.items]
    disp = S.display_menu(app)
    disp.build()
    assert "Backlight timeout" in [it.label for it in disp.items]


def test_settings_defaults_and_clamps(tmp_path):
    from c706 import config
    s = config.Settings(str(tmp_path), {"backlight_timeout": 9999, "backlight_dim": -5,
                                        "gnss_power": "turbo", "auto_off_min": 15.0})
    assert s.get("backlight_timeout") == 600 and s.get("backlight_dim") == 0
    assert s.get("gnss_power") == "normal" and s.get("auto_off_min") == 15
    d = config.SETTINGS_DEFAULTS
    assert d["backlight_timeout"] == 15 and d["backlight_dim"] > 0 and d["auto_off_min"] == 15
    assert d["gnss_power"] == "normal" and d["cpu_power_save"] is True


def test_manual_clock_helper():
    c = ManualClock(utc=T_DAY, ticks=0)
    c.advance(1000)
    assert c.utc() == T_DAY + 1
