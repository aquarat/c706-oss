# SPDX-License-Identifier: GPL-3.0-or-later
"""SRAM AXS on ANT+ (shifting Rev 2 pages), power meter calibration, the BLE
helpers for AXS adverts and the CPS zero offset."""

import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from c706.compat import ManualClock  # noqa: E402
from c706.devices import ant, axs, nrf  # noqa: E402
from c706.devices import ant_profiles as prof  # noqa: E402
from c706.hal.base import ByteStream  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402


def h(s):
    return bytes.fromhex(s.replace(" ", ""))


class Out:
    def __init__(self):
        self.v = {}
        self.events = []

    def __call__(self, ch, value, prio=0):
        self.v[ch] = value


def dec():
    o = Out()
    d = axs.AxsShifting(o)
    d.on_event = lambda k, x: o.events.append((k, x))
    return d, o


def status_page(front, rear, nf=2, nr=12, count=0, fails=0):
    return bytes((0x01, count, 0xFF, (rear & 0x1F) | (front << 5), nr | (nf << 5), 0, 0, fails))


def event_page(count, events):
    b = list(events) + [0] * (5 - len(events))
    return bytes([0x02, count] + b + [0xFF])


def ev(fs, kind):
    return (fs & 0x0F) | (kind << 4)


def test_factory_gives_axs_decoder():
    d = prof.make_decoder(prof.SHIFTING, Out())
    assert isinstance(d, axs.AxsShifting) and isinstance(d, prof.Shifting)


def test_page1_gears_with_teeth_and_failures():
    axs.set_drivetrain((35, 48), (33, 28, 24, 21, 19, 17, 15, 14, 13, 12, 11, 10))
    try:
        d, o = dec()
        changes = []
        d.on_change = lambda f, r, fc, rc: changes.append((f, r, fc, rc))
        d.page(status_page(1, 6), 0)
        assert o.v["gears"] == (2, 7, 48, 15)
        assert o.v["gear_counts"] == (2, 12)
        d.page(status_page(0, 9, fails=0x21), 250)
        assert o.v["gears"] == (1, 10, 35, 12)
        assert o.v["shift_failures"] == (1, 2)
        assert changes[-1] == (1, 10, True, True) and d.shifts == 1
    finally:
        axs.set_drivetrain((), ())
    d, o = dec()
    d.page(status_page(1, 6), 0)
    assert o.v["gears"] == (2, 7, 0, 0)


def test_events_single_double_long_and_dedup():
    d, o = dec()
    d.page(event_page(7, [ev(2, 0), ev(1, 0)]), 0)
    assert o.events == []                       # already there before we listened
    d.page(event_page(7, [ev(2, 0), ev(1, 0)]), 250)
    assert o.events == []                       # repeat of the same page
    d.page(event_page(8, [ev(1, 2), ev(2, 0)]), 500)
    assert o.events == [("button", (1, "long"))]
    o.events.clear()
    d.page(event_page(10, [ev(3, 1), ev(2, 0), ev(1, 2)]), 750)
    assert o.events == [("button", (2, "single")), ("button", (3, "double"))]   # oldest first
    o.events.clear()
    d.page(event_page(17, [ev(1, 0)] * 5), 1000)    # 7 new: only 5 fit
    assert len(o.events) == 5 and d.events == 8


def test_events_rollover_system_and_invalid():
    d, o = dec()
    d.page(event_page(255, []), 0)
    d.page(event_page(1, [ev(15, 3), ev(4, 0)]), 250)
    assert o.events == [("button", (4, "single")), ("config", None)]
    o.events.clear()
    d.page(event_page(3, [ev(0, 0), ev(9, 0)]), 500)     # id 0 and 9 are not function sets
    assert o.events == []
    d.page(event_page(4, [0x40 | 2]), 750)                # reserved bits set
    assert o.events == []


def test_fsconfig_api_trim_and_multicomponent_info():
    d, o = dec()
    d.page(bytes((0x03, 0xAA, 0xF2, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF)), 0)
    assert d.fs_config == {1: (True, False, True), 2: (True, False, True), 3: (True, False, False)}
    d.page(bytes((0x05, 0x00, 0x01, 0, 0, 0, 0xFF, 0xFF)), 0)
    assert d.api_level == 1 and d.follower is False
    d.page(bytes((0x04, 3, 11, 1, 6, 1, 0xFF, 0xFF)), 0)
    assert d.trim == (6, 1, 11, 1)
    d.page(bytes((0x4E, 0xFF, 0x24, 5, 0x0C, 0x01, 0x34, 0x12)), 0)
    d.page(bytes((0x4F, 0x24, 0xFF, 42, 0x78, 0x56, 0x34, 0x12)), 0)
    assert d.components[2] == {"hw_rev": 5, "manufacturer": 268, "model": 0x1234,
                               "sw_rev": 42, "serial": 0x12345678}
    d.page(bytes((0xF3, 1, 2, 3, 4, 5, 6, 7)), 0)
    assert d.unknown_last == bytes((0xF3, 1, 2, 3, 4, 5, 6, 7))
    assert d.page_counts[0xF3] == 1
    rows = dict(d.status_rows())
    assert rows["Function 1"] == "single, long"


def batt_page(cid, volts, status, n=4):
    coarse = int(volts)
    frac = int(round((volts - coarse) * 256)) & 0xFF
    return bytes((0x52, 0xFF, (cid << 4) | n, 0, 0, 0, frac, coarse | (status << 4)))


def test_batteries_per_component_and_low_warning_once():
    d, o = dec()
    d.page(batt_page(2, 7.9, 2), 0)
    d.page(batt_page(3, 2.95, 3), 0)
    assert o.v["bat_axs_rd"] == 80 and o.v["bat_axs_left"] == 50
    assert o.v["bat_shift"] == 50
    assert abs(o.v["bat_shift_v"] - 2.95) < 0.01
    names = [b[1] for b in o.v["shift_batteries"]]
    assert names == ["Rear derailleur", "Left shifter"]
    assert o.events == []
    d.page(batt_page(4, 2.4, 4), 0)
    d.page(batt_page(4, 2.4, 4), 1000)
    assert o.events == [("battery_low", ("right", "Right shifter", "low"))]
    d.page(batt_page(4, 2.2, 5), 2000)
    assert o.events[-1] == ("battery_low", ("right", "Right shifter", "critical"))
    assert o.v["bat_shift"] == 5


def test_battery_requests_rotate_through_components():
    d, o = dec()
    sent = []
    d.page(batt_page(2, 7.9, 2), 0)
    d.page(batt_page(1, 7.8, 2), 0)
    d.page(status_page(1, 3), 0)
    for t in range(0, 40000, 1000):
        d.page(status_page(1, 3), t)
        d.tick(t, sent.append)
    # first the usual components, one every 3 s, then the ones that answered
    assert sent == [axs.request_page(0x52, c) for c in (2, 1, 3, 4, 1, 2)]
    assert sent[1] == h("46 FF FF 01 FF 04 52 01")
    for t in range(40000, 84000, 1000):
        d.page(status_page(1, 3), t)
        d.tick(t, sent.append)
    assert len(sent) == 8                       # the next round a minute later
    sent[:] = sent[:4]
    d2, _ = dec()
    d2.tick(0, sent.append)                     # nothing heard: no requests
    assert len(sent) == 4


class Rig:
    def __init__(self, root=None):
        self.c = ManualClock(ticks=1000)
        self.tel = Telemetry(self.c)
        self.s = ByteStream()
        self.link = nrf.NrfLink(self.s, self.tel, clock=self.c)
        self.ant = ant.AntManager(self.link, self.tel, root=root, clock=self.c)
        self.link.feed(nrf.build_frame(4, 0x10, h("E2 02 00 00 FF 04 00 FF")))   # reason 4
        self.c.advance(nrf.ANT_HOLDOFF_MS)

    def page(self, dev_type, payload):
        self.link.feed(nrf.build_frame(4, dev_type, payload))

    def sent(self):
        return [(f[1], f[2], f[3]) for f in nrf.FrameParser().feed(self.s.take())]


def test_manager_events_and_send_page(tmp_path):
    r = Rig(root=str(tmp_path))
    got = []
    r.ant.add_event_handler(lambda s, k, d: got.append((s.dev_type, k, d)))
    r.page(34, event_page(1, []))
    r.page(34, event_page(2, [ev(2, 0)]))
    assert got == [(34, "button", (2, "single"))]
    r.page(11, h("01 AC 01 FF FF FF 38 01"))
    # unsolicited (the meter's own auto zero): not a "calibration" answer
    assert got[-1] == (11, "auto_calibration", (True, 312, True))
    r.s.take()
    assert r.ant.send_page(11, prof.BikePower.zero_request())
    assert (2, 11, h("01 AA FF FF FF FF FF FF")) in r.sent()
    r.page(11, h("01 AC 01 FF FF FF 38 01"))
    assert got[-1] == (11, "calibration", (True, 312, True))   # answer to our request
    r.page(11, h("01 AC 01 FF FF FF 39 01"))
    assert got[-1] == (11, "auto_calibration", (True, 313, True))
    assert not r.ant.send_page(120, bytes(8))           # no such sensor
    taps = []
    r.ant.page_tap = lambda t, p, now: taps.append((t, bytes(p)))
    r.page(34, status_page(1, 2))
    assert taps == [(34, status_page(1, 2))]


def test_power_calibration_pages():
    o = Out()
    d = prof.BikePower(o)
    evs = []
    d.on_event = lambda k, x: evs.append((k, x))
    d.page(h("01 AC 00 FF FF FF 06 FD"), 0)          # offset -762 (int16)
    assert d.cal_ok is True and d.cal_offset == -762 and d.auto_zero is False
    d.page(h("01 AF FF FF FF FF 10 00"), 100)
    assert d.cal_ok is False and d.cal_offset == 16 and d.auto_zero_supported is False
    d.page(h("01 12 03 00 00 00 00 FF"), 200)
    assert d.auto_zero_supported and d.auto_zero
    assert [e[0] for e in evs] == ["calibration", "calibration", "auto_zero"]
    assert prof.BikePower.auto_zero_request(False) == h("01 AB 00 FF FF FF FF FF")
    d.page(h("10 01 B2 5A 10 00 C8 00"), 300)         # standard power still decodes
    assert o.v["power"] == 200 and o.v["balance"] == 50


def test_drivetrain_file(tmp_path):
    root = str(tmp_path)
    assert axs.load_drivetrain(root) == {"chainrings": "none", "cassette": "none"}
    assert axs.save_drivetrain(root, chainrings="48-35", cassette="10-33")
    assert axs.teeth(2, 12) == (48, 10)
    axs.set_drivetrain((), ())
    assert axs.load_drivetrain(root)["cassette"] == "10-33"
    assert axs.teeth(1, 1) == (35, 33)
    with open(axs.drivetrain_path(root)) as f:
        assert json.load(f) == {"chainrings": "48-35", "cassette": "10-33"}
    axs.set_drivetrain((), ())


def test_define_channels_never_stale():
    c = ManualClock(ticks=0)
    tel = Telemetry(c)
    axs.define_channels(tel)
    tel.put("bat_axs_rd", 80)
    c.advance(3600 * 1000)
    assert tel.get("bat_axs_rd") == 80


# ---- BLE helpers ---------------------------------------------------------------

def test_axs_advert_battery_and_serial():
    from c706.ble import adv, axs_adv
    data = adv.build(name="SRAM 305419896", manufacturer=(0x0933, h("00 00 01 02 00 04 05 b6 1f 03 80 64")),
                     service_data=((0xFE51, h("0d 03 78 56 34 12 32 04 81")),))
    a = adv.Advert(0, bytes(6))
    a.update(adv.ADV_IND, data, -60)
    r = axs_adv.parse(a)
    assert r["mv"] == 8118 and r["pct"] == 100 and r["serial"] == 0x12345678 and r["pack"] is True
    coin = adv.Advert(0, bytes(6))
    coin.update(adv.ADV_IND, adv.build(manufacturer=(0x0933, h("00 00 01 02 00 04 05 c4 0b 03 80 ff"))), -70)
    r = axs_adv.parse(coin)
    assert r["mv"] == 3012 and r["pct"] is None
    other = adv.Advert(0, bytes(6))
    other.update(adv.ADV_IND, adv.build(name="HRM", services=(0x180D,)), -50)
    assert axs_adv.parse(other) is None


class FakeBleSensor:
    def __init__(self, radio, kind, state):
        self.radio = radio
        self.kind = kind
        self.state = state
        self.id = "ble:%s" % kind
        self.display_name = "Quarq DZERO 1234"


class FakeManager:
    def __init__(self, sensors):
        self.sensors = sensors
        self.calls = []

    def all(self):
        return self.sensors

    async def calibrate(self, sid):
        self.calls.append(sid)
        return True, 312, "Offset 312"


def test_quarq_ble_zero_goes_through_the_sensor_manager():
    from c706.ble import quarq
    assert quarq.is_quarq("Quarq DZERO 1234") and not quarq.is_quarq("HRM-Pro")
    m = FakeManager([FakeBleSensor("ant", "power", "connected"), FakeBleSensor("ble", "hr", "connected")])
    assert quarq.ble_power_sensor(m) is None
    assert asyncio.run(quarq.zero(m))[0] is False
    m.sensors.append(FakeBleSensor("ble", "power", "connected"))
    assert asyncio.run(quarq.zero(m)) == (True, 312, "Offset 312")
    assert m.calls == ["ble:power"]
    assert quarq.ble_power_sensor(None) is None
