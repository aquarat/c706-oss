# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for the power policy (c706.power) and the GNSS / nRF
power-off frames: run by tests/test_build_mpunix.py under the unix port
(plain asserts, no pytest). A stand-in app without the UI: levels, timeout,
wake, battery warnings, critical shutdown and the power-off sequence."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")

from c706 import compat, config, power  # noqa: E402
from c706.devices import gnss_aid, nrf  # noqa: E402
from c706.hal import base  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402


class Ride:
    def __init__(self):
        self.state = "stopped"
        self.listeners = []

    def stop(self):
        self.state = "stopped"


class Display:
    def __init__(self):
        self.level = None
        self.on = True

    def backlight(self, v):
        self.level = v

    def power(self, on):
        self.on = on


class Hal:
    board = "sim"

    def __init__(self, clock):
        self.clock = clock
        self.display = Display()
        self.off = 0

    def power_off_ready(self):
        self.off += 1


class App:
    def __init__(self):
        self.clock = compat.ManualClock(utc=1767268800, ticks=1000)
        self.hal = Hal(self.clock)
        self.tel = Telemetry(self.clock)
        self.ride = Ride()
        self.settings = config.Settings(None, {"backlight": 50, "backlight_dim": 10,
                                               "backlight_timeout": 5, "power_log": False})
        self.backlight_on = True
        self.banner = None
        self.popup = None
        self.devices = None
        self.root = None
        self.frames = 0
        self.notes = []
        self.saved = 0
        self.powered = False
        self.power = power.PowerPolicy(self)

    def notify(self, title, text="", timeout_ms=6000):
        self.notes.append(title)

    def finish_ride(self, save):
        self.saved += 1
        self.ride.stop()

    def power_off(self):
        self.powered = True

    def run(self, s, mv=None, pct=None):
        for _ in range(s * 4):
            self.clock.advance(250)
            if mv is not None:
                self.tel.put("battery_mv", mv)
            if pct is not None:
                self.tel.put("battery", pct)
            self.power.tick()


def test_levels_and_dim():
    a = App()
    a.power.apply()
    assert a.hal.display.level == 50 * 1023 // 100
    a.run(6)
    assert a.power.dimmed and a.hal.display.level == 10 * 1023 // 100
    a.power.note_input()
    assert a.hal.display.level == 50 * 1023 // 100


def test_battery_and_critical():
    a = App()
    a.run(2, pct=9)
    assert a.notes == ["Battery low"]
    a.ride.state = "running"
    a.run(31, mv=3300, pct=1)
    assert a.saved == 1 and a.ride.state == "stopped" and a.power.reason == "battery"
    assert "Battery empty" in a.notes and not a.powered
    a.run(6, mv=3300, pct=1)
    assert a.powered


class Link:
    def __init__(self, raw, t):
        self.status_f0 = raw
        self.status_f0_ms = t
        self.battery_ms = t
        self.alive = True
        self.phase = "ready"


def test_raw_f0_does_not_block_the_critical_shutdown():
    # companion spec §6: raw 1 = "No Charge", raw 0 = charging or full; neither proves a cable
    for raw in (0, 1, None):
        a = App()
        a.devices = Link(raw, a.clock.ticks_ms())
        a.ride.state = "running"
        for _ in range(40):
            a.devices.battery_ms = a.clock.ticks_ms()
            a.run(1, mv=3080)
        assert a.saved == 1 and a.power.reason == "battery", raw
        exp = "unknown" if raw is None else ("charging" if raw == 0 else "no_charge")
        assert a.power.charge_state() == exp and a.power.supply() is None


def test_usb_host_defers_until_the_voltage_falls():
    a = App()
    a.hal.usb_host = lambda: True
    a.run(90, mv=3080)
    assert a.power.reason is None and a.power.crit == "deferred"
    for k in range(60):
        a.run(1, mv=3080 - k)
    assert a.power.reason == "battery"


def test_shutdown_frames():
    a = App()
    s = base.ByteStream()
    link = nrf.NrfLink(s)
    a.devices = link
    steps = power.shutdown(a)
    assert steps == ["display", "storage", "nrf"] and a.hal.display.level == 0
    assert not a.hal.display.on and a.hal.off == 1
    assert s.take() == nrf.POWER_OFF_FRAME
    assert gnss_aid.pair_frame("PAIR650,0") == b"$PAIR650,0*25\r\n"
