# SPDX-License-Identifier: GPL-3.0-or-later
"""The emulated AXS groupset and Quarq meter, byte level and with the whole
app on the simulator (headless): gears on a climb, remote buttons paging,
batteries, the zero offset round trip."""

import asyncio
import importlib
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from c706.devices import ant_profiles as prof  # noqa: E402
from c706.devices import axs  # noqa: E402
from sim import ant_pages  # noqa: E402
from sim.testing import run_virtual  # noqa: E402


class Out:
    def __init__(self):
        self.v = {}
        self.events = []

    def __call__(self, ch, value, prio=0):
        self.v[ch] = value


def feed(sensor, decoder, seconds, sample, t0=0.0):
    t = t0
    while t < t0 + seconds:
        t += sensor.period
        decoder.page(sensor.page(t, sample), int(t * 1000))
    return t


def test_groupset_shifts_down_on_a_climb_and_up_on_the_flat():
    g = ant_pages.AxsGroupset()
    o = Out()
    d = axs.AxsShifting(o)
    t = feed(g, d, 30, {"speed": 11.0, "cadence": 90})
    flat = o.v["gears"]
    assert flat[0] == 2 and flat[1] == 8                # 48/14: 90 rpm at 40 km/h
    feed(g, d, 30, {"speed": 3.5, "cadence": 75}, t)
    climb = o.v["gears"]
    assert climb[1] < flat[1] - 4                         # bigger sprockets
    assert d.shifts > 4 and o.v["gear_counts"] == (2, 12)
    assert g.shift_count == d.shifts or abs(g.shift_count - d.shifts) <= 1


def test_groupset_buttons_batteries_and_requests():
    g = ant_pages.AxsGroupset()
    o = Out()
    d = axs.AxsShifting(o)
    d.on_event = lambda k, x: o.events.append((k, x))
    s = {"speed": 8.0, "cadence": 85}
    t = feed(g, d, 3, s)
    g.press(2, "single")
    g.press(1, "long")
    t = feed(g, d, 2, s, t)
    assert o.events == [("button", (2, "single")), ("button", (1, "long"))]
    assert d.fs_config[1] == (True, False, True)
    t = feed(g, d, 62, s, t)
    assert d.api_level == 1
    assert "bat_shift" in o.v                             # the weakest one, unprompted
    for cid in (1, 2, 3, 4):
        g.receive(axs.request_page(0x52, cid))
    feed(g, d, 2, s, t)
    assert sorted(b[0] for b in o.v["shift_batteries"]) == ["fd", "left", "rd", "right"]
    assert o.v["bat_axs_left"] == 50 and o.v["bat_axs_rd"] == 80


def test_quarq_pages_and_calibration():
    q = ant_pages.Quarq()
    o = Out()
    d = prof.BikePower(o)
    s = {"power": 250, "cadence": 90}
    t = feed(q, d, 40, s)
    assert abs(o.v["power"] - 250) <= 2
    assert o.v["balance"] == 48
    assert d.manufacturer == 7
    pages = {}
    for _ in range(8):
        t += q.period
        p = q.page(t, s)
        pages[p[0]] = pages.get(p[0], 0) + 1
    assert pages[0x12] == 6 and pages[0x10] == 2
    q.receive(prof.BikePower.zero_request())
    t += q.period
    d.page(q.page(t, s), int(t * 1000))
    assert d.cal_ok and abs(d.cal_offset - 312) < 10
    q.receive(prof.BikePower.auto_zero_request(False))
    t += q.period
    d.page(q.page(t, s), int(t * 1000))
    assert d.auto_zero_supported and d.auto_zero is False


def _need_app():
    try:
        importlib.import_module("c706.main")
        import gfx
        gfx.Surface(4, 4)
    except (ImportError, OSError) as e:
        pytest.skip("app or host gfx not available: %s" % e)


def test_whole_app_axs_buttons_and_quarq_zero(tmp_path):
    _need_app()
    from sim import synth
    from sim.world import Simulator

    async def body(clock):
        s = Simulator(synth.generate(minutes=5), clock, workdir=str(tmp_path), app="main",
                      gnss_fix_delay_s=2.0)
        for i, sen in enumerate(s.nrf.sensors):
            if sen.devtype == 11:
                s.nrf.sensors[i] = ant_pages.Quarq()
        s.start()
        await asyncio.sleep(25.0)
        assert s.app_running and s.app_error is None
        app = s.hal.app
        assert s.nrf.channels[34].state == "connected"
        assert app.tel.get("gears") is not None
        bats = app.tel.get("shift_batteries")       # asked for each component through the nRF
        assert sorted(b[0] for b in bats) == ["fd", "left", "rd", "right"]
        assert app.tel.get("bat_shift") == 50
        i0 = app.page_index
        assert s.nrf.remote_press(2, "single")
        await asyncio.sleep(2.0)
        assert app.page_index == (i0 + 1) % len(app.pages)
        s.nrf.remote_press(1, "single")
        s.nrf.remote_press(1, "single")
        await asyncio.sleep(2.0)
        assert app.page_index == (i0 - 1) % len(app.pages)
        # zero offset through the power menu, the nRF and the emulated meter
        from c706.ui import remote_menu as R
        pm = R.power_menu(app)
        app.push(pm)
        await asyncio.sleep(0.5)
        zi = [i for i, it in enumerate(pm.items) if it.label == "Zero offset now"][0]
        pm.activate(zi)
        await asyncio.sleep(3.0)
        assert pm.msg == "Done", pm.msg
        d = app.ant.find(11).decoder
        assert d.cal_ok and abs(d.cal_offset - 312) < 10
        assert app.banner is not None and app.banner.title == "Power meter zeroed"
        await s.shutdown()
    run_virtual(body)
