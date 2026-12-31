# SPDX-License-Identifier: GPL-3.0-or-later
"""End to end in the headless simulator: the real app finds the emulated BLE
sensors, pairs them (search screen + key C, and the manager API), receives
their data through Central -> profile clients -> arbiter -> telemetry,
loses and regains a sensor, calibrates the power meter and reconnects after
a reboot from sensors.json."""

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

from sim import ble_emu  # noqa: E402
from sim import run as simrun  # noqa: E402
from sim.testing import flat_tape, run_virtual  # noqa: E402


def _need_app():
    try:
        importlib.import_module("c706.main")
    except ImportError as e:
        pytest.skip("c706.main not importable: %s" % e)
    try:
        import gfx
        gfx.Surface(4, 4)
    except (ImportError, OSError) as e:
        pytest.skip("host gfx library not built: %s" % e)


async def _wait(cond, seconds, step=0.25):
    t = 0.0
    while t < seconds:
        if cond():
            return True
        await asyncio.sleep(step)
        t += step
    return cond()


def test_pair_flow_data_loss_calibration_reboot(tmp_path):
    _need_app()
    from sim.world import Simulator

    async def body(clock):
        s = Simulator(flat_tape(900, hr=140, power=200, cadence=90, speed=8.0), clock,
                      workdir=str(tmp_path), app="main", seed_sensors=False, gnss_fix_delay_s=2.0)
        radio = ble_emu.attach(s)
        s.start()
        assert await _wait(lambda: getattr(s.hal, "app", None) is not None, 10)
        app = s.hal.app
        sm = app.sensors
        assert sm is not None
        assert await _wait(lambda: sm.ble is not None and sm.ant is not None, 3)

        # search screen: scans both radios; key C pairs the selected (strongest) result
        from c706.ui import sensors_menu
        app.push(sensors_menu.SearchMenu(app))
        assert await _wait(lambda: len([d for d in sm.found() if d["radio"] == "BLE"]) == 3, 15)
        found = sm.found()
        kinds = sorted(d["kind"] for d in found if d["radio"] == "BLE")
        assert kinds == ["csc", "hr", "power"]
        await asyncio.sleep(1.5)                    # list refreshed on screen
        first = app.top().items[0].label
        await s.nrf.click(2, 0.1)                   # C: pair the highlighted result
        assert await _wait(lambda: len(sm.ble_sensors) == 1, 3)
        assert sm.ble_sensors[0].display_name == first
        for d in sm.found():
            if d["radio"] == "BLE":
                assert sm.pair(d["id"])
        assert len(sm.ble_sensors) == 3
        app.close_menus()
        assert not sm.searching and "search" not in sm.ble.scan_owners()

        # all three connect and deliver
        assert await _wait(lambda: all(x.state == "connected" for x in sm.ble_sensors), 30), \
            [(x.kind, x.state) for x in sm.ble_sensors]
        await asyncio.sleep(5)
        tel = app.tel
        assert tel.get("hr") == 140
        assert abs(tel.get("power") - 200) <= 1
        assert abs(tel.get("cadence") - 90) < 3
        assert abs(tel.get("wheel_speed") - 8.0) < 0.3
        assert abs(tel.get("balance") - 52) < 0.6
        assert tel.get("rr") in (428, 429)
        assert tel.get("bat_hr") == 87 and tel.get("bat_power") == 64 and tel.get("bat_speed") == 93
        csc = [x for x in sm.ble_sensors if x.kind == "csc"][0]
        pm = [x for x in sm.ble_sensors if x.kind == "power"][0]
        assert sm.arb.owner("cadence") == csc.src          # dedicated sensor beats the meter
        assert sm.arb.owner("wheel_revs") == csc.src
        assert pm.info.get("manufacturer") == "Emulated"
        assert sm.cps_connection() is pm.conn

        # zero offset over the CPS control point
        assert sm.can_calibrate(pm.id)
        ok, off, text = await sm.calibrate(pm.id)
        assert ok and off == -25 and text == "Offset -25"
        from c706.ble import quarq                  # the AXS/Quarq BLE fallback path
        assert await quarq.zero(sm) == (True, -25, "Offset -25")
        assert radio.find("power").calibrations == 2

        # drop the speed/cadence sensor: lost, the power meter's cadence takes over; back again
        radio.drop("csc")
        assert await _wait(lambda: csc.state == "lost", 6)
        assert await _wait(lambda: sm.arb.owner("cadence") == pm.src, 6)
        assert abs(tel.get("cadence") - 90) < 3
        radio.drop("csc", False)
        assert await _wait(lambda: csc.state == "connected", 15)
        assert await _wait(lambda: sm.arb.owner("cadence") == csc.src, 5)

        doc = json.load(open(os.path.join(str(tmp_path), "sd", "c706", "config", "sensors.json")))
        assert doc["version"] == 2
        assert sorted(e["kind"] for e in doc["sensors"] if e.get("radio") == "ble") == ["csc", "hr", "power"]

        # reboot: the new app reconnects the paired sensors from sensors.json
        await s.restart_app("test restart")
        assert await _wait(lambda: getattr(s.hal, "app", None) is not app and getattr(s.hal, "app", None) is not None, 10)
        sm2 = s.hal.app.sensors
        assert sm2 is not sm and len(sm2.ble_sensors) == 3
        assert await _wait(lambda: all(x.state == "connected" for x in sm2.ble_sensors), 30), \
            [(x.kind, x.state) for x in sm2.ble_sensors]
        assert s.app_error is None
        await s.shutdown()
    run_virtual(body)


def test_headless_script_drops_ble_sensor(tmp_path):
    _need_app()
    wd = tmp_path / "wd"
    cfg = wd / "sd" / "c706" / "config"
    cfg.mkdir(parents=True)
    (cfg / "sensors.json").write_text(json.dumps({"version": 2, "imported": True, "sensors": [
        {"radio": "ble", "addr": "c7:06:b1:e0:00:01", "addr_type": 1, "kind": "hr"}]}))
    out = tmp_path / "out"
    rc = simrun.main(["--headless", "--app", "main", "--duration", "40", "--synth-minutes", "5",
                      "--out", str(out), "--workdir", str(wd), "--no-paired-sensors",
                      "--script", "20:bledrop:hr"])
    assert rc == 0
    st = json.loads((out / "summary.json").read_text())
    hr = [p for p in st["ble"]["peripherals"] if p["kind"] == "hr"][0]
    assert hr["connects"] == 1 and hr["dropped"] and not hr["connected"]
