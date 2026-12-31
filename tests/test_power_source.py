# SPDX-License-Identifier: GPL-3.0-or-later
"""Power source model and low-voltage protection (c706.power): raw nRF F0, its
age, the USB host, the charge indication and the confirmed supply are separate,
and a sustained low battery saves the ride and powers off whatever F0 says.

F0 meaning (companion spec §6, offline analysis of N74 1.156 / N73 1.967,
2026-12-28; unverified on this unit): the stock ESP shows "Chargeing"
(charging or full) for raw 0 and "No Charge" for any other value; raw 1 also
occurs while plugged in; neither value proves a cable."""

import os

import pytest

import test_ui_helpers as H
from c706 import power as PW

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")


class Link:
    """Stands in for NrfLink (the nrf/power interface: status_f0, status_f0_ms,
    battery_ms, alive, phase)."""

    def __init__(self):
        self.status_f0 = None
        self.status_f0_ms = None
        self.battery_ms = None
        self.alive = True
        self.phase = "ready"
        self.silent = False          # stop sending (battery_ms stops moving)


def make(tmp_path, settings=None, link=True, usb=None):
    s = {"backlight": 60, "auto_off_min": 0}
    if settings:
        s.update(settings)
    app = H.make_app(tmp_path, settings=s)
    app.power.enabled = True
    if link:
        app.devices = Link()
    if usb is not None:
        app.hal.usb_host = lambda: usb[0]
    H.settle(app)
    return app


def f0(app, raw):
    """The nRF sends F0 now."""
    app.devices.status_f0 = raw
    app.devices.status_f0_ms = app.clock.ticks_ms()


def run(app, seconds, mv=None, pct=None, step_ms=250, every_ms=250, speed=None):
    """mv / pct: a number or fn(elapsed s) -> value; reported every every_ms."""
    t = 0
    for _ in range(int(seconds * 1000 // step_ms)):
        app.clock.advance(step_ms)
        t += step_ms
        if t % every_ms == 0:
            now = app.clock.ticks_ms()
            link = app.devices
            if link is not None and not link.silent:
                link.battery_ms = now
            if mv is not None:
                app.tel.put("battery_mv", mv(t / 1000.0) if callable(mv) else mv)
            if pct is not None:
                app.tel.put("battery", pct(t / 1000.0) if callable(pct) else pct)
        if speed is not None:
            app.tel.put("speed", speed)
        app.frame()


def off(app):
    return app.power.reason == "battery"


# ---- predicates -------------------------------------------------------------------


def test_raw_f0_age_and_charge_state(tmp_path):
    app = make(tmp_path)
    p = app.power
    assert p.f0() == (None, None, False) and p.charge_state() == "unknown"
    f0(app, 0)
    run(app, 3, mv=3900)
    raw, age, fresh = p.f0()
    assert raw == 0 and 2900 <= age <= 3100 and fresh
    assert p.charge_state() == "charging"
    f0(app, 1)
    assert p.charge_state() == "no_charge"
    f0(app, 2)                                   # any other value: "No Charge" to the stock ESP
    assert p.charge_state() == "no_charge"
    # F0 is event-driven: an old value stays fresh while the link keeps reporting
    f0(app, 0)
    run(app, 120, mv=3900)
    assert p.f0()[2] and p.charge_state() == "charging"


def test_stale_f0_is_unknown(tmp_path):
    app = make(tmp_path)
    p = app.power
    f0(app, 0)
    run(app, 2, mv=3900)
    app.devices.silent = True                    # the nRF stops sending
    run(app, PW.LINK_SILENT_MS // 1000 + 1)
    assert p.f0()[0] == 0 and not p.f0()[2] and p.charge_state() == "unknown"
    app.devices.silent = False
    run(app, 1, mv=3900)
    assert p.charge_state() == "charging"
    for phase in ("unknown", "loader"):          # link restarted / in the loader
        app.devices.phase = phase
        assert p.charge_state() == "unknown"
    app.devices.phase = "ready"
    app.devices.alive = False
    assert p.charge_state() == "unknown"
    app.devices.alive = True
    app.devices.status_f0_ms = None              # an nrf.py without receive times
    assert p.f0() == (0, None, False) and p.charge_state() == "unknown"


def test_usb_host_is_separate_from_f0(tmp_path):
    usb = [True]
    app = make(tmp_path, usb=usb)
    p = app.power
    f0(app, 1)                                   # USB host with raw 1 ("No Charge")
    run(app, 2, mv=3900)
    assert p.usb_host() is True and p.charge_state() == "no_charge" and p.supply() == "usb"
    usb[0] = False
    assert p.usb_host() is False and p.supply() is None
    del app.hal.usb_host
    assert p.usb_host() is None


def test_charger_without_usb_host_needs_a_voltage(tmp_path):
    app = make(tmp_path, usb=[False])
    p = app.power
    f0(app, 0)
    run(app, 10, mv=3800)
    assert p.charge_state() == "charging" and p.supply() is None     # trend not known yet
    run(app, 60, mv=lambda s: 3800 + int(s))                          # rising
    assert p.mv_trend() >= PW.TREND_MV and p.supply() == "charger"
    app2 = make(tmp_path, usb=[False])
    f0(app2, 0)
    run(app2, 130, mv=4300)                                           # full: steady and high
    assert app2.power.supply() == "charger"
    run(app2, 60, mv=lambda s: 4300 - int(s))                         # unplugged, 0 not cleared
    assert app2.power.supply() is None
    app3 = make(tmp_path, usb=[False])
    f0(app3, 0)
    run(app3, 130, mv=3900)                                           # steady, not full
    assert app3.power.supply() is None


# ---- low-voltage protection ------------------------------------------------------


@pytest.mark.parametrize("raw", [0, 1, None, "stale"])
def test_low_voltage_powers_off_whatever_f0_says(tmp_path, raw):
    app = make(tmp_path, usb=[False])
    if raw == "stale":
        f0(app, 0)
        app.devices.status_f0_ms = app.clock.ticks_ms()
        app.devices.phase = "unknown"            # received before a link restart
    elif raw is not None:
        f0(app, raw)
    app.ride.start()
    H.ride(app, 20, start=False)
    run(app, 25, mv=3080, pct=4)
    assert not off(app) and app.ride.state == "running"
    run(app, 8, mv=3080, pct=4)
    assert off(app) and app.ride.state == "stopped"
    assert app.banner is not None and app.banner.title == "Battery empty"
    run(app, 6, mv=3080, pct=4)
    assert app.powered_off and app.hal.off


def test_stale_f0_zero_does_not_confirm_a_charger(tmp_path):
    def rising(s):
        return 3060 + int(s)

    app = make(tmp_path, usb=[False])            # fresh raw 0, rising: deferred
    f0(app, 0)
    run(app, 60, mv=rising)
    assert not off(app) and app.power.crit == "deferred" and app.power.supply() == "charger"
    app = make(tmp_path, usb=[False])            # the same with F0 from before a restart
    f0(app, 0)
    app.devices.status_f0_ms = None
    run(app, 60, mv=rising)
    assert off(app)


def test_charger_connected_but_not_charging(tmp_path):
    """Raw 0 and a rising voltage defer; once the voltage falls, the shutdown wins
    (with raw 0 still reported, and with raw 1 while plugged)."""
    for later in (0, 1):
        app = make(tmp_path, usb=[False])
        f0(app, 0)
        run(app, 60, mv=lambda s: 3060 + int(s))
        assert not off(app) and app.power.crit == "deferred"
        f0(app, later)
        run(app, 60, mv=lambda s: 3095 - int(s))
        assert off(app), later


def test_usb_host_rising_or_steady_defers_falling_wins(tmp_path):
    app = make(tmp_path, usb=[True])
    f0(app, 1)                                   # host connected, "No Charge"
    run(app, 90, mv=3080)
    assert not off(app) and app.power.crit == "deferred"
    run(app, 60, mv=lambda s: 3080 - int(s))
    assert off(app)
    app = make(tmp_path, usb=[True])
    run(app, 90, mv=lambda s: 3070 + int(s // 3))
    assert not off(app)
    # below the floor nothing defers
    app = make(tmp_path, usb=[True])
    run(app, 40, mv=2980)
    assert off(app)


def test_hysteresis_and_sample_count(tmp_path):
    app = make(tmp_path)
    run(app, 20, mv=3080)
    run(app, 2, mv=3150)                         # between threshold and release: run kept
    run(app, 10, mv=3080)
    assert off(app)
    app = make(tmp_path)
    run(app, 20, mv=3080)
    run(app, 2, mv=PW.CRIT_RELEASE_MV)           # at the release level: run ends
    run(app, 20, mv=3080)
    assert not off(app)
    app = make(tmp_path)                         # mostly in between: not low enough
    run(app, 40, mv=lambda s: 3080 if int(s) % 3 == 0 else 3150)
    assert not off(app) and app.power.mid_n > app.power.low_n // 3
    app = make(tmp_path)                         # one report every 5 s: needs CRIT_SAMPLES
    run(app, 40, mv=3080, every_ms=5000)
    assert not off(app) and app.power.low_n in (7, 8)       # 30 s passed, 8 reports
    run(app, 14, mv=3080, every_ms=5000)
    assert off(app)


def test_one_report_held_is_one_sample(tmp_path):
    app = make(tmp_path)
    run(app, 1, mv=3080, every_ms=1000)
    run(app, 14)                                 # still fresh in telemetry, never repeated
    assert app.power.low_n == 1 and not off(app)


def test_missing_voltage_pauses_the_run_and_percent_fallback(tmp_path):
    app = make(tmp_path)
    run(app, 15, mv=3080)
    run(app, 1)                                  # the last report is counted
    n = app.power.low_n
    run(app, 60)                                 # telemetry gone: unknown, not "supply"
    assert app.power.low_n == n and app.power.crit_since is not None and not off(app)
    run(app, 10, mv=3080)
    assert off(app)
    app = make(tmp_path)                         # no voltage at all: the gauge
    run(app, 32, pct=3)
    assert off(app)
    app = make(tmp_path)                         # implausible voltage: the gauge
    run(app, 32, mv=0, pct=3)
    assert off(app)
    app = make(tmp_path)
    run(app, 40, mv=3900, pct=3)                 # the gauge is primary (review hwsw-2 HS5)
    assert off(app)
    app = make(tmp_path)
    run(app, 40, mv=3900, pct=30)                # neither low: no shutdown
    assert not off(app)


def test_ride_is_saved_before_the_power_off(tmp_path):
    app = make(tmp_path)
    f0(app, 1)
    order = []
    fin = app.finish_ride
    pof = app.power_off
    app.finish_ride = lambda save: order.append("save") or fin(save)
    app.power_off = lambda: order.append("off") or pof()
    app.ride.start()
    H.ride(app, 30, start=False)
    run(app, 45, mv=3000, pct=2)
    assert order == ["save", "off"] and app.powered_off
    rec = app.recorder
    assert rec is not None and rec.last_path and os.path.exists(rec.last_path)


# ---- idle power-off, warnings, icon, log ------------------------------------------


def test_idle_power_off_not_blocked_by_raw_1_on_battery(tmp_path):
    app = make(tmp_path, {"auto_off_min": 1}, usb=[False])
    f0(app, 1)
    run(app, 62, mv=3900, step_ms=500, every_ms=500)
    assert app.popup is not None and app.power.warning is app.popup
    run(app, 31, mv=3900, step_ms=500, every_ms=500)
    assert app.powered_off and app.power.reason == "idle"


def test_idle_power_off_held_by_a_confirmed_supply(tmp_path):
    app = make(tmp_path, {"auto_off_min": 1}, usb=[False])
    f0(app, 0)
    run(app, 130, mv=lambda s: 3800 + int(s), step_ms=500, every_ms=500)
    assert app.popup is None                     # charger confirmed
    app = make(tmp_path, {"auto_off_min": 1}, usb=[False])
    f0(app, 0)
    run(app, 70, mv=3900, step_ms=500, every_ms=500)
    assert app.popup is not None                 # raw 0 at a steady 3.9 V: not confirmed


def test_battery_warnings_quiet_only_on_a_confirmed_supply(tmp_path):
    app = make(tmp_path, usb=[False])
    f0(app, 0)
    run(app, 60, mv=lambda s: 3600 + int(s), pct=50)      # charger confirmed by the voltage
    run(app, 2, mv=3662, pct=9)
    assert app.power.supply() == "charger" and app.banner is None
    app = make(tmp_path, usb=[False])
    f0(app, 0)                                             # raw 0 alone: still warned
    run(app, 2, mv=3600, pct=9)
    assert app.banner is not None and app.banner.title == "Battery low"
    app = make(tmp_path, usb=[False])
    f0(app, 1)
    run(app, 2, mv=3600, pct=9)
    assert app.banner is not None and app.banner.title == "Battery low"


def test_charging_icon_only_for_fresh_raw_0(tmp_path):
    app = make(tmp_path)
    bar = app.statusbar if hasattr(app, "statusbar") else None
    run(app, 2, mv=3900)
    assert app.tel.get("charging") is None
    f0(app, 1)
    run(app, 2, mv=3900)
    assert app.tel.get("charging") is None
    f0(app, 0)
    run(app, 2, mv=3900)
    assert app.tel.get("charging") is True
    if bar is not None:
        assert bar._state()[2] & 32
    app.devices.silent = True
    run(app, PW.LINK_SILENT_MS // 1000 + 2)
    assert app.tel.get("charging") is None


def test_statusbar_icon_bit(tmp_path):
    from c706.ui.statusbar import StatusBar
    app = make(tmp_path)
    sb = StatusBar(app)
    app.tel.put("charging", True)
    assert sb._state()[2] & 32
    app.tel.put("charging", None)
    assert not sb._state()[2] & 32


def test_log_columns(tmp_path):
    import csv
    app = make(tmp_path, {"power_log": True}, usb=[False])
    f0(app, 1)
    run(app, 65, mv=3600, pct=20, step_ms=500, every_ms=500)
    path = os.path.join(str(tmp_path), PW.LOG_FILE)
    with open(path) as f:
        rows = list(csv.DictReader(f))
    r = rows[0]
    assert r["f0"] == "1" and r["usb"] == "0" and r["charge"] == "no_charge"
    assert r["supply"] == "" and r["ext"] == "0" and int(r["f0_age_s"]) >= 59
    assert r["low"] == "" and r["mv_trend"] == "0"
    run(app, 10, mv=3080, pct=4, step_ms=500, every_ms=500)
    app.hal.usb_host = lambda: True
    cols = dict(zip(PW.LOG_HEADER.strip().split(","),
                    app.power.log_line(app.clock.ticks_ms()).strip().split(",")))
    assert len(cols) == len(PW.LOG_HEADER.strip().split(","))
    assert cols["low"].startswith("run:") and cols["usb"] == "1" and cols["supply"] == "usb"
    assert cols["ext"] == "1" and int(cols["mv_trend"]) < 0
