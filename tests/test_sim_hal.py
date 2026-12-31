# SPDX-License-Identifier: GPL-3.0-or-later
"""Simulator HAL: contract members (c706/hal/base.py) and display behaviour."""

import asyncio
import inspect
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from c706.devices.nrf import NrfLink  # noqa: E402

from sim import hal_sim  # noqa: E402
from sim.testing import flat_tape, run_virtual  # noqa: E402
from sim.world import Simulator  # noqa: E402


def test_contract_members(tmp_path):
    async def body(clock):
        s = Simulator(flat_tape(), clock, workdir=str(tmp_path), app="demo")
        hal = s.hal
        assert hal.board == "sim" and hal.safe_mode is False
        from c706.ble.central import Central
        from sim.hal_sim import SimNet
        assert isinstance(hal.ble, Central) and hal.ble is hal.ble
        assert isinstance(hal.net, SimNet) and not hal.net.active      # the hotspot, off
        assert hal.ble.radio is hal.radio() is s.ble_radio
        # the default world has the three emulated BLE sensors (discoverable, not paired)
        assert sorted(p.kind for p in s.ble_radio.peripherals) == ["csc", "hr", "power"]
        assert hal.ble.secrets.path == os.path.join(str(tmp_path), "sd", "c706", "config",
                                                    "ble_secrets.json")
        assert hal.storage_root == os.path.join(str(tmp_path), "sd")
        assert isinstance(hal.clock.utc(), int) and abs(hal.clock.utc() - clock.utc()) <= 1
        hal.clock.set_rtc(5)
        hal.clock.set_gnss(6, fix=True)
        hal.clock.set_net(7)
        assert isinstance(hal.clock.utc(), int)
        for name in ("read", "write"):
            assert hasattr(hal.nrf_uart, name) and hasattr(hal.gnss_uart, name)
        assert hasattr(hal.gnss_uart, "set_baud")
        assert hal.display.surface.width == 320 and hal.display.surface.height == 480
        assert inspect.iscoroutinefunction(hal.start)
    run_virtual(body)


def test_display_ready_only_after_start_and_backlight_after_first_flush(tmp_path):
    async def body(clock):
        s = Simulator(flat_tape(), clock, workdir=str(tmp_path), app="demo")
        s.nrf.start()
        d = s.display
        d.backlight(500)
        assert d.flush(0, 0, 320, 480) == 0 and d.not_ready == 1 and s.panel.flushes == 0
        assert s.panel.level == 0
        link = NrfLink(s.nrf_uart, clock=clock)
        t = asyncio.ensure_future(link.run())
        await s.hal.start(link)
        assert link.alive and s.panel.resets == 1 and d.ready
        assert s.panel.level == 0                       # not before the first flush
        d.surface.fill(0xF800)
        d.flush(1, 1, 5, 5)                             # rounded out to 4 px
        assert s.panel.level == 500 != hal_sim.BACKLIGHT_DEFAULT   # the level set before start()
        def px(x, y):
            o = (y * 320 + x) * 2
            return bytes(s.panel.gram[o:o + 2])
        assert px(0, 0) == b"\x00\xf8" and px(7, 7) == b"\x00\xf8"     # x/y 1..5 -> 0..7
        assert px(8, 8) == b"\x00\x00" and px(0, 8) == b"\x00\x00"
        d.power(False)
        assert not s.panel.display_on
        t.cancel()
        s.nrf.stop()
    run_virtual(body)


def test_reset_restarts_app(tmp_path):
    async def body(clock):
        s = Simulator(flat_tape(), clock, workdir=str(tmp_path), app="demo")
        s.start()
        await asyncio.sleep(3.0)
        assert s.boots == 1 and s.display.ready
        s._soft_reset_requested()
        await asyncio.sleep(3.0)
        assert s.boots == 2 and s.app_running and s.display.ready and s.app_error is None
        s.power_button_off()
        await asyncio.sleep(1.0)
        assert not s.app_running and not s.nrf.esp_on and s.panel.level == 0
        await s.nrf.click(0, 1.5)                        # hold A: power on
        await asyncio.sleep(3.0)
        assert s.boots == 3 and s.app_running
        await s.shutdown()
    run_virtual(body)
