# SPDX-License-Identifier: GPL-3.0-or-later
"""End to end: the real app (c706.main) on the simulator HAL, headless."""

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

from sim import run as simrun  # noqa: E402
from sim.testing import run_virtual  # noqa: E402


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


def test_headless_ride(tmp_path):
    _need_app()
    out = tmp_path / "out"
    rc = simrun.main(["--headless", "--app", "main", "--duration", "90", "--screenshot-every", "30",
                      "--synth-minutes", "10", "--out", str(out), "--workdir", str(tmp_path / "wd"),
                      "--script", "15:C,30:axs:2,31:axs:1:long,32:axs:x,33:axs:2:triple"])
    assert rc == 0
    st = json.loads((out / "summary.json").read_text())
    assert st["app"]["running"] and st["app"]["error"] is None
    # by default: the AXS groupset (ANT+, paired from the vendor list) and three BLE sensors
    assert st["axs"] is True
    assert sorted(p["kind"] for p in st["ble"]["peripherals"]) == ["csc", "hr", "power"]
    log = "\n".join(st["log"])
    assert "AXS function 2 single" in log and "AXS function 1 long" in log
    assert log.count("script: axs needs") == 2
    assert st["app"]["name"].startswith("c706.main")
    chans = st["nrf"]["channels"]
    assert len([c for c in chans.values() if c["state"] == "connected"]) >= 3, chans
    assert st["nrf"]["kills"] == 0 and not st["nrf"]["ant_silent"]
    assert st["gnss"]["fix"] and st["gnss"]["state"] == "on"
    assert st["panel"]["flushes"] > 50 and st["panel"]["backlight"] > 0
    assert st["uart"]["nrf_overruns"] == 0 and st["uart"]["gnss_overruns"] == 0
    for name in ("shot-0030.png", "shot-0060.png", "shot-0090.png", "final.png"):
        data = (out / name).read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) > 3000
    assert os.path.exists(tmp_path / "wd" / "sd" / "CONFIG" / "sensor_list.json")


def test_world_flags_turn_sensors_off_and_pick_a_quarq(tmp_path):
    from sim import ant_pages, synth

    def world(argv):
        a = simrun.build_parser().parse_args(argv + ["--workdir", str(tmp_path)])
        tape = synth.generate(minutes=2)
        out = {}

        async def body(clock):
            s = simrun.make_sim(a, clock, tape)
            out["ble"] = sorted(p.kind for p in s.ble_radio.peripherals)
            out["ant"] = sorted(type(x).__name__ for x in s.nrf.sensors)
            out["axs"] = s.status()["axs"]
            out["ble_hal"] = s.hal.ble is not None
        run_virtual(body)
        return out

    d = world([])
    assert d["ble"] == ["csc", "hr", "power"] and d["axs"] and "AxsGroupset" in d["ant"]
    assert "Quarq" not in d["ant"]
    d = world(["--ble-sensors", "", "--no-axs", "--quarq"])
    assert d["ble"] == [] and not d["axs"] and "AxsGroupset" not in d["ant"]
    assert "Quarq" in d["ant"] and d["ble_hal"]
    d = world(["--ble-sensors", "hr"])
    assert d["ble"] == ["hr"]
    assert ant_pages.T_SHIFTING == 34


def test_restart_reconnects_without_kills(tmp_path):
    _need_app()
    from sim import synth
    from sim.world import Simulator

    async def body(clock):
        s = Simulator(synth.generate(minutes=5), clock, workdir=str(tmp_path), app="main",
                      gnss_fix_delay_s=2.0)
        s.start()
        await asyncio.sleep(20.0)
        assert s.app_running and s.app_error is None
        n0 = sum(ch.pages for ch in s.nrf.channels.values())
        assert n0 > 0
        await s.restart_app("test restart")
        await asyncio.sleep(25.0)
        assert s.boots == 2 and s.app_running and s.app_error is None
        conn = [t for t, ch in s.nrf.channels.items() if ch.state == "connected"]
        assert len(conn) >= 3
        assert s.nrf.kills == 0
        await s.shutdown()
        import c706.compat as compat
        assert compat._mono_ns != clock.monotonic_ns       # unpatched for other tests
    run_virtual(body)


def test_radar_bar_in_the_simulator(tmp_path):
    """--radar: the simulated rear radar's cars reach the app through the nRF
    emulator and the ANT+ decoder, and the radar bar comes and goes on the
    panel (c706.ui.radar)."""
    _need_app()
    from sim import ant_pages, synth
    from sim.world import Simulator

    async def body(clock):
        s = Simulator(synth.generate(minutes=5), clock, workdir=str(tmp_path), app="main",
                      gnss_fix_delay_s=2.0, radar=True)
        for x in s.nrf.sensors:
            if isinstance(x, ant_pages.Radar):
                x.mean_gap_s = 8.0           # cars sooner than the default 45 s
        s.start()
        seen = set()
        strip = False
        for _ in range(160):
            await asyncio.sleep(0.25)
            app = getattr(s.hal, "app", None)
            if app is None:
                continue
            seen.add(app.radar.state)
            if app.radar.drawn and not app.stack:
                o = (200 * 320 + 310) * 2       # the panel's memory, RGB565 LE
                g = s.panel.gram
                strip = strip or (g[o] | (g[o + 1] << 8)) == app.radar.tint
        assert s.app_error is None
        await s.shutdown()
        return seen, strip
    seen, strip = run_virtual(body)
    from c706.ui import radar
    assert radar.THREAT in seen and strip, seen
