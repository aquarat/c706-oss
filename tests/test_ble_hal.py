# SPDX-License-Identifier: GPL-3.0-or-later
"""hal.ble from the HAL (c706.hal.device.make_ble over a stand-in `bluetooth`
module; the simulator's SimHal), the sensor manager taking it from the HAL,
and main.py's order: phone GATT services registered before the sensor
manager's task, which main starts itself (not the UI task)."""

import asyncio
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
from sim import clock as clockmod  # noqa: E402
from sim.testing import run_virtual  # noqa: E402

import test_ui_helpers as H  # noqa: E402
from c706 import compat  # noqa: E402
from c706.ble.central import Central  # noqa: E402


class FakeBLE:
    """bluetooth.BLE stand-in: records what is called on it."""

    def __init__(self):
        self.calls = []

    def irq(self, fn):
        self.calls.append("irq")

    def active(self, on=None):
        self.calls.append(("active", on))
        return bool(on)

    def config(self, *a, **kw):
        self.calls.append("config")


class FakeBluetooth:
    BLE = FakeBLE

    @staticmethod
    def UUID(u):
        return ("uuid", u)


def test_device_make_ble(monkeypatch, tmp_path):
    from c706.hal import device
    monkeypatch.setitem(sys.modules, "bluetooth", FakeBluetooth)
    b = device.make_ble(str(tmp_path), log=None)
    assert isinstance(b, Central) and isinstance(b.radio, FakeBLE)
    assert b.radio.calls == []                       # radio stays off until start()
    assert b.secrets.path == os.path.join(str(tmp_path), "c706/config/ble_secrets.json")
    assert b.uuid(0x180D) == ("uuid", 0x180D)
    assert device.make_ble(None).secrets.path is None
    monkeypatch.setitem(sys.modules, "bluetooth", None)          # no BLE in this build
    assert device.make_ble(str(tmp_path)) is None


def test_central_has_no_from_hal():
    from c706.ble import central
    assert not hasattr(central, "from_hal")


def _virtual(fn):
    def body(clock):
        undo = []
        clockmod.patch_compat(clock, undo)

        async def go():
            try:
                return await fn(clock)
            finally:
                clockmod.unpatch(undo)
        return go()
    return run_virtual(body)


@pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")
def test_main_registers_phone_services_then_starts_sensors(tmp_path, monkeypatch):
    from c706 import main
    root = str(tmp_path)
    os.makedirs(os.path.join(root, "c706", "config"))
    with open(os.path.join(root, "c706", "config", "sensors.json"), "w") as f:
        json.dump({"version": 2, "imported": True, "sensors": [
            {"radio": "ble", "addr": "c7:06:b1:e0:00:01", "addr_type": 1, "kind": "hr"}]}, f)
    seen = {}

    def phone(app, hal):
        # what the phone link will do: register before any central activity
        seen["registered"] = hal.ble.register_services(((0x1812, ()),))
        seen["sensor_ble_started"] = hal.ble._task is not None
        return []
    monkeypatch.setattr(main, "register_phone_services", phone)

    async def go(clock):
        from c706.app import App
        hal = H.FakeHal(root)
        hal.clock = compat.SystemClock()
        radio = ble_emu.Radio(ble_emu.default_peripherals(lambda: {"hr": 150}, ("hr",)))
        hal.ble = Central(radio, None)
        app = App(hal)
        # the UI task alone does not start the sensor manager any more
        ui = asyncio.ensure_future(app.ui_task())
        await asyncio.sleep(1.0)
        assert hal.ble._task is None and not radio.scans
        ui.cancel()
        t = asyncio.ensure_future(main.main(hal, app, devices=False))
        await asyncio.sleep(8.0)
        assert seen == {"registered": ((),), "sensor_ble_started": False}
        sm = app.sensors
        assert sm.ble is hal.ble and hal.ble._task is not None
        assert sm.ble_sensors[0].state == "connected"
        assert app.tel.get("hr") == 150
        with pytest.raises(OSError):                 # too late now: central activity ran
            hal.ble.register_services(((0x1812, ()),))
        app.powered_off = True
        await asyncio.wait_for(t, 2.0)
    _virtual(go)


def test_sim_hal_always_has_ble(tmp_path):
    from sim.testing import flat_tape
    from sim.world import Simulator

    async def body(clock):
        s = Simulator(flat_tape(), clock, workdir=str(tmp_path), app="demo", ble_sensors=())
        assert s.ble_radio.peripherals == []
        b = s.hal.ble
        assert isinstance(b, Central) and b.radio is s.ble_radio
        radio = ble_emu.attach(s, ("hr", "hr", "power"))
        assert radio is s.ble_radio and [p.kind for p in radio.peripherals] == ["hr", "power"]
        ble_emu.attach(s, ("hr",))                   # not added twice
        assert len(radio.peripherals) == 2
        assert s.status()["ble"]["peripherals"][0]["kind"] == "hr"
    run_virtual(body)


class _DeadRadio(ble_emu.Radio):
    """A controller that does not start (QEMU has none; a real one can fail)."""

    def active(self, on=None):
        if on:
            raise OSError(5)
        return False


def test_radio_that_does_not_start_leaves_the_app_running(tmp_path):
    # QEMU, 2026-12-28: link.setup -> configure_security -> active(True) raised
    # EIO and the app crash-looped at start-up
    from c706 import main
    root = str(tmp_path)
    logs = []

    async def go(clock):
        from c706.app import App
        hal = H.FakeHal(root)
        hal.clock = compat.SystemClock()
        hal.log = logs.append
        radio = _DeadRadio(ble_emu.default_peripherals(lambda: {"hr": 150}, ("hr",)))
        hal.ble = Central(radio, None)
        assert hal.ble.active(True) is False and isinstance(hal.ble.error, OSError)
        assert hal.ble.configure_security() is False
        with pytest.raises(OSError):
            hal.ble.register_services(((0x1812, ()),))
        assert hal.ble.advertise(None) is None
        app = App(hal)
        t = asyncio.ensure_future(main.main(hal, app, devices=False))
        await asyncio.sleep(5.0)
        assert not t.done(), t
        assert app.frames > 10
        app.powered_off = True
        await asyncio.wait_for(t, 2.0)
    _virtual(go)
