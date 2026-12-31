# SPDX-License-Identifier: GPL-3.0-or-later
"""Zero offset with an ANT+ and a BLE power meter connected at once: the
power meter screen and c706.ble.quarq.zero() act on the meter `power` comes
from (the arbiter's owner, SensorManager.power_source()), not always the
ANT+ one."""

import asyncio

import pytest

import test_ui_helpers as H
from c706.ble import adv, quarq
from c706.devices import ant, nrf
from c706.hal.base import ByteStream
from c706.sensors import manager as M

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")


class FakeCps:
    """Stands in for the BLE Cycling Power client of one meter."""
    kind = "power"

    def __init__(self, offset):
        self.offset = offset
        self.calls = 0

    def can_calibrate(self):
        return True

    async def calibrate(self):
        self.calls += 1
        return True, self.offset, "Offset %d" % self.offset


def rig(tmp_path):
    app = H.make_app(tmp_path)
    s = ByteStream()
    link = nrf.NrfLink(s, app.tel, clock=app.clock)
    am = ant.AntManager(link, app.tel, root=str(tmp_path), clock=app.clock)
    link.feed(nrf.build_frame(4, 0x10, bytes.fromhex("E2020000FF0400FF")))  # valid reason 4
    app.clock.advance(nrf.ANT_HOLDOFF_MS)
    app.ant = am
    sm = app.sensors
    sm.attach_ant(am)
    assert am.pair(11, 2001, 5)
    link.feed(nrf.build_frame(2, 0x01, bytes((0x17, 11, 2001 & 0xFF, 2001 >> 8, 5, 3, 0, 0))))
    ble = []
    for addr, off in (("c7:06:b1:e0:00:02", -25), ("c7:06:b1:e0:00:09", -40)):
        b = M.Sensor("ble", "power", "ble:" + addr)
        b.addr = adv.addr_bytes(addr)
        b.addr_type = 1
        b.default_name = "QUARQ " + addr[-2:]
        b.state = "connected"
        b.clients = [FakeCps(off)]
        sm.ble_sensors.append(b)
        ble.append(b)
    return app, link, s, am, sm, ble


def ant_power(link, n=1):
    link.feed(nrf.build_frame(4, 11, bytes((0x10, n, 0xB2, 90, 0xC8 * n & 0xFF, 0, 0xC8, 0))))


def sent_zero_pages(am, s, app):
    for _ in range(5):
        app.clock.advance(ant.CLOSE_GAP_MS)
        am.pump()
    return [f for f in nrf.FrameParser().feed(s.take()) if f[2] == 11 and f[3][:2] == b"\x01\xaa"]


def run(coro):
    return asyncio.run(coro)


def frame(app):
    app.clock.advance(100)
    app.frame()


def zero_from_menu(app):
    from c706.ui import remote_menu as R
    pm = R.power_menu(app)

    async def body():
        app.push(pm)
        frame(app)
        zi = [i for i, it in enumerate(pm.items) if it.label == "Zero offset now"][0]
        pm.activate(zi)
        for _ in range(3):
            await asyncio.sleep(0)
        frame(app)
    run(body())
    return pm


def test_ant_meter_feeding_power_is_zeroed(tmp_path):
    app, link, s, am, sm, ble = rig(tmp_path)
    ant_power(link)
    assert sm.arb.owner("power") == "ant:11"
    sm.arb.put(ble[0].src, "power", 300, 3)           # equal prio: ANT+ keeps the channel
    assert sm.power_source().id == "ant:11:2001:5"
    s.take()
    pm = zero_from_menu(app)
    assert pm.items[0].label.startswith("ANT+ ")
    assert len(sent_zero_pages(am, s, app)) == 1
    assert ble[0].clients[0].calls == 0 and ble[1].clients[0].calls == 0


def test_ble_meter_feeding_power_is_zeroed_not_the_ant_one(tmp_path):
    app, link, s, am, sm, ble = rig(tmp_path)
    ant_power(link)
    assert am.find(11).state == "connected"
    app.clock.advance(3500)                            # ANT+ meter silent (still connected)
    assert sm.arb.put(ble[1].src, "power", 310, 3)     # the second BLE meter takes over
    assert sm.arb.put(ble[0].src, "power", 300, 3) is False
    assert sm.power_source() is ble[1]
    assert quarq.ble_power_sensor(sm) is ble[1]
    s.take()
    pm = zero_from_menu(app)
    assert pm.items[0].label == "Bluetooth QUARQ 09"
    assert ble[1].clients[0].calls == 1 and ble[0].clients[0].calls == 0
    assert pm.msg == "Done, Offset -40"
    assert sent_zero_pages(am, s, app) == []           # nothing to the ANT+ meter
    assert run(quarq.zero(sm)) == (True, -40, "Offset -40")
    # ANT+ comes back: the screen follows the source
    app.clock.advance(3500)
    ant_power(link, 2)
    assert sm.power_source().radio == "ant"
    frame(app)
    assert app.top().items[0].label.startswith("ANT+ ")


def test_no_fresh_owner_prefers_ant_then_ble(tmp_path):
    app, link, s, am, sm, ble = rig(tmp_path)
    assert sm.arb.owner("power") is None
    assert sm.power_source().radio == "ant"
    am.forget(11)
    assert sm.power_source() is ble[0]
    for b in ble:
        b.state = "lost"
    assert sm.power_source() is None
