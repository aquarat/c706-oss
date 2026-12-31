# SPDX-License-Identifier: GPL-3.0-or-later
"""End to end in the headless simulator: the real app with the emulated nRF
(heart rate, Quarq, AXS groupset, speed/cadence, radar from the vendor list),
the sensor debug log switched on from the setting, five minutes of riding,
then tools/sensorlog.py on the file: every sensor at its rate, no gaps, the
UART clean, HEALTH every second, and the size per hour."""

import asyncio
import importlib
import importlib.util
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from sim.testing import flat_tape, run_virtual  # noqa: E402

_spec = importlib.util.spec_from_file_location("sensorlog_tool", os.path.join(ROOT, "tools", "sensorlog.py"))
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)

RIDE_S = 300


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


def test_sensor_log_on_a_simulated_ride(tmp_path):
    _need_app()
    from sim.world import Simulator
    from c706.diag import sensorlog

    async def body(clock):
        s = Simulator(flat_tape(RIDE_S + 120, hr=140, power=200, cadence=90, speed=8.0), clock,
                      workdir=str(tmp_path), app="main", radar=True, quarq=True, gnss_fix_delay_s=2.0)
        s.start()
        assert await _wait(lambda: getattr(s.hal, "app", None) is not None, 10)
        app = s.hal.app
        assert await _wait(lambda: app.ant is not None and len(
            [x for x in app.ant.sensors if x.state == "connected"]) >= 5, 40)
        app.set_setting("sensor_log", True)
        sl = sensorlog.get()
        assert sl is not None and app.ant.slog is sl and app.devices.rx_stats
        await asyncio.sleep(RIDE_S)
        app.set_setting("sensor_log", False)
        assert sensorlog.get() is None and app.ant.slog is None
        return sl

    sl = run_virtual(body)
    logs = os.path.join(str(tmp_path), "sd", "c706", "logs")
    size = os.path.getsize(os.path.join(logs, "sensors.slg"))
    dec = tool.decode_files([logs])
    res = tool.analyse(dec, 2.5)
    s = res["sensors"]
    types = sorted(k[1] for k in s if k[0] == "ant")
    assert types == [11, 34, 40, 120, 121], types
    for k, v in s.items():
        assert v["gaps"][1] == 0, (k, v)
        assert v["rate_hz"] > 1.5, (k, v)
    assert res["gaps"] == [] and res["tel_gaps"] == []
    tot = res["health_total"]
    n_health = sum(1 for r in dec.recs if r.kind == 5)
    assert abs(n_health - RIDE_S) <= 2
    assert tot[0] > RIDE_S * 15 and tot[1] == 0 and tot[2] == 0 and res["health_total"][12] == 0
    assert sl.dropped == 0 and sl.errors == 0 and dec.skipped == 0
    per_hour = size * 3600 // RIDE_S
    print("sensor log: %d bytes in %d s, %d KB per hour; %s" % (
        size, RIDE_S, per_hour // 1024,
        ", ".join("%s %.2f Hz" % (tool.sensor_name(k), v["rate_hz"]) for k, v in sorted(s.items()))))
    # five ANT+ sensors at about 4 Hz (the radar faster): well under 2 MB an hour
    assert per_hour < 2 * 1024 * 1024
