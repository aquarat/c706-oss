# SPDX-License-Identifier: GPL-3.0-or-later
"""The power policy with the real app (c706.main) on the simulator HAL:
boot backlight level (battery review H1), dimming, and the critical-battery
path driven by the nRF emulator's battery drain (H4): the ride is saved, the
GNSS is parked and the nRF switches the ESP off."""

import asyncio
import importlib
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from sim.testing import flat_tape, run_virtual  # noqa: E402
from sim.world import Simulator  # noqa: E402


def _need_app():
    try:
        importlib.import_module("c706.main")
        import gfx
        gfx.Surface(4, 4)
    except (ImportError, OSError) as e:
        pytest.skip("app or host gfx library not available: %s" % e)


def _settings(workdir, values):
    d = os.path.join(workdir, "sd", "c706", "config")
    os.makedirs(d, exist_ok=True)
    with open(os.path.join(d, "settings.json"), "w") as f:
        json.dump(values, f)


def test_boot_level_and_dimming_in_the_simulator(tmp_path):
    _need_app()
    wd = str(tmp_path)
    _settings(wd, {"backlight": 40, "backlight_timeout": 15, "backlight_dim": 10})
    out = {}

    async def body(clock):
        s = Simulator(flat_tape(120, speed=0.0), clock, workdir=wd, app="main")
        s.start()
        await asyncio.sleep(8.0)
        out["boot"] = s.panel.level
        await asyncio.sleep(12.0)
        out["dim"] = s.panel.level
        await s.nrf.click(3, 0.1)              # key D
        await asyncio.sleep(1.0)
        out["wake"] = s.panel.level
        out["error"] = s.app_error
        await s.shutdown()
    run_virtual(body)
    assert out["error"] is None
    assert out["boot"] == 40 * 1023 // 100     # the saved setting, not the HAL default 716
    assert out["dim"] == 10 * 1023 // 100
    assert out["wake"] == 40 * 1023 // 100


def test_critical_battery_saves_the_ride_and_powers_off(tmp_path):
    """Battery at 3 %, draining 1 %/min: a "Battery low" banner, then below
    CRIT_MV (2.5 % in the emulator's curve) for 30 s: ride saved, GNSS parked,
    ESP switched off by the nRF."""
    _need_app()
    wd = str(tmp_path)
    _settings(wd, {"auto_off_min": 0})
    out = {"banners": []}

    async def body(clock):
        s = Simulator(flat_tape(900), clock, workdir=wd, app="main", battery_pct=3.2,
                      drain_pct_per_h=60.0)
        s.start()
        for k in range(200):
            await asyncio.sleep(1.0)
            if k == 12:
                await s.nrf.click(2, 0.1)      # key C: start recording
            app = getattr(s.hal, "app", None)
            if app is not None and app.banner is not None:
                t = app.banner.title
                if not out["banners"] or out["banners"][-1] != t:
                    out["banners"].append(t)
            if not s.nrf.esp_on:
                break
        app = s.hal.app
        out["state"] = app.ride.state
        out["reason"] = app.power.reason
        out["esp_on"] = s.nrf.esp_on
        out["gnss"] = s.gnss.state
        out["pct"] = s.nrf.status()["battery_pct"]
        out["error"] = s.app_error
        await s.shutdown()
    run_virtual(body)
    assert out["error"] is None
    assert "Battery low" in out["banners"] and "Battery empty" in out["banners"]
    assert out["reason"] == "battery" and out["state"] == "stopped"
    assert out["esp_on"] is False and out["gnss"] == "parked"
    assert out["pct"] > 0                      # off well before the pack is empty
    rides = os.path.join(wd, "sd", "c706", "rides")
    fits = [f for f in os.listdir(rides) if f.endswith(".fit")]
    assert fits, os.listdir(rides)
