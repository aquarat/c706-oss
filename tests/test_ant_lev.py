# SPDX-License-Identifier: GPL-3.0-or-later
"""ANT+ light electric vehicle (device type 20): the page decoder against
pages built from the profile document's tables (D00001390 Rev 1.1; layouts
untested on hardware), and the sensor as the ANT and sensor managers see it
(docs/design/ebike.md, decision 261230-182500-165)."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from c706.devices import ant_profiles as prof  # noqa: E402
from c706.sensors.manager import SensorManager  # noqa: E402

from test_ant_channels import Rig, open_cmd  # noqa: E402

LEV = 20
NUM = 4242          # a made-up device number
TRANS = 5           # the profile's transmission type for an LEV


# ---- page builders (the profile's tables) -------------------------------------------

def speed_bytes(kmh10, reserved=0xF):
    return bytes((kmh10 & 0xFF, ((kmh10 >> 8) & 0x0F) | (reserved << 4)))


def page1(kmh10=0, assist=0, regen=0, system=0, gear=0, error=0, temp=0):
    return bytes((1, temp, (assist << 3) | regen, system, gear, error)) + speed_bytes(kmh10)


def page2(odo_10m, range_km=0, kmh10=0):
    return bytes((2, odo_10m & 0xFF, (odo_10m >> 8) & 0xFF, (odo_10m >> 16) & 0xFF,
                  range_km & 0xFF, 0xF0 | (range_km >> 8))) + speed_bytes(kmh10)


def page34(odo_10m, wh_km10=0, kmh10=0):
    return bytes((34, odo_10m & 0xFF, (odo_10m >> 8) & 0xFF, (odo_10m >> 16) & 0xFF,
                  wh_km10 & 0xFF, 0xF0 | (wh_km10 >> 8))) + speed_bytes(kmh10)


def page3(soc, assist=0, regen=0, pct=0xFF, kmh10=0, empty=False, system=0, gear=0):
    return bytes((3, soc | (0x80 if empty else 0), (assist << 3) | regen, system, gear, pct)) + \
        speed_bytes(kmh10)


def page4(cycles=0, wh_km10=0, volts4=0, charge_km10=0):
    return bytes((4, 0xFF, cycles & 0xFF, ((cycles >> 8) & 0x0F) | ((wh_km10 >> 4) & 0xF0),
                  wh_km10 & 0xFF, volts4, charge_km10 & 0xFF, charge_km10 >> 8))


def page5(modes, regen_modes=0, wheel_mm=0):
    return bytes((5, 0xFF, (modes << 3) | regen_modes, wheel_mm & 0xFF, 0xF0 | (wheel_mm >> 8),
                  0xFF, 0xFF, 0xFF))


class Out:
    def __init__(self):
        self.v = {}
        self.log = []

    def __call__(self, ch, value, prio):
        self.v[ch] = value
        self.log.append((ch, value, prio))


def dec():
    o = Out()
    return prof.make_decoder(LEV, o), o


# ---- the decoder ------------------------------------------------------------------------

def test_decoder_is_made_for_device_type_20():
    d, _ = dec()
    assert isinstance(d, prof.LightEV) and d.kind == "ebike" and prof.LEV == 20


def test_page_3_battery_assist_and_motor_share():
    d, o = dec()
    d.page(page3(87, assist=4, regen=1, pct=55, kmh10=253), 0)
    assert d.soc == 87 and d.batt_pct == 87 and o.v["ebike_battery"] == 87
    assert d.assist == 4 and d.regen == 1 and o.v["ebike_assist"] == 4
    assert d.assist_pct == 55 and o.v["ebike_assist_pct"] == 55
    assert abs(o.v["ebike_speed"] - 25.3 / 3.6) < 1e-6 and not d.empty
    # the battery-empty warning is bit 7, not part of the percentage
    d.page(page3(3, empty=True), 0)
    assert d.soc == 3 and d.empty
    # an unknown share (0xFF) and a percentage above 100 put nothing
    d2, o2 = dec()
    d2.page(page3(100, pct=0xFF), 0)
    assert "ebike_assist_pct" not in o2.v and o2.v["ebike_battery"] == 100
    d2.page(bytes((3, 0x7F, 0, 0, 0, 0xFF, 0, 0)), 0)       # 127 %: not a state of charge
    assert o2.v["ebike_battery"] == 100


def test_speed_is_12_bits_with_the_reserved_nibble_masked():
    d, o = dec()
    d.page(page1(kmh10=0xABC, assist=7), 0)
    assert abs(d.speed - 0xABC / 36.0) < 1e-6
    # an encoder that leaves the reserved bits 0 (seen in open firmware) reads the same
    d.page(bytes((1, 0, 7 << 3, 0, 0, 0)) + speed_bytes(0xABC, reserved=0), 0)
    assert abs(o.v["ebike_speed"] - 0xABC / 36.0) < 1e-6
    d.page(page1(kmh10=4095), 0)
    assert abs(d.speed * 3.6 - 409.5) < 1e-3


def test_page_1_states_and_error():
    d, o = dec()
    events = []
    d.on_event = lambda kind, data: events.append((kind, data))
    d.page(page1(kmh10=100, assist=2, regen=3, system=0x18, gear=0x80 | (5 << 2) | 1,
                 error=0, temp=(1 << 7) | (5 << 4) | 2), 0)
    assert (d.assist, d.regen) == (2, 3) and d.system == 0x18 and d.gear == 0x95
    assert d.temp == 0xD2 and d.error == 0 and events == []
    d.page(page1(error=2), 0)
    assert d.error == 2 and d.error_text() == "Drive train error" and events == [("ebike_error", 2)]
    d.page(page1(error=2), 0)
    assert len(events) == 1                       # said once per change
    d.page(page1(error=200), 0)
    assert d.error_text() == "Error 200"


def test_page_2_odometer_and_range_page_34_consumption():
    d, o = dec()
    d.page(page2(123456, range_km=37, kmh10=180), 0)
    assert d.odo_m == 1234560 and o.v["ebike_odo"] == 1234560 and isinstance(o.v["ebike_odo"], int)
    assert d.range_km == 37 and o.v["ebike_range"] == 37000
    d2, o2 = dec()
    d2.page(page2(0xFFFFFF, range_km=0), 0)       # range 0: unknown, nothing put
    assert d2.odo_m == 167772150 and "ebike_range" not in o2.v and d2.range_km is None
    d2.page(page2(1, range_km=4095), 0)
    assert o2.v["ebike_range"] == 4095000
    d2.page(page34(500, wh_km10=123, kmh10=90), 0)
    assert d2.odo_m == 5000 and abs(d2.wh_km - 12.3) < 1e-6
    assert o2.v["ebike_range"] == 4095000         # page 34 carries no range


def test_page_4_battery_facts_and_page_5_capabilities():
    d, o = dec()
    d.page(page4(cycles=0x123, wh_km10=0xABC, volts4=193, charge_km10=1234), 0)
    assert d.cycles == 0x123 and abs(d.wh_km - 0xABC / 10.0) < 1e-6
    assert d.volts == 48.25 and abs(d.charge_km - 123.4) < 1e-6
    d.page(page4(), 0)                            # all unknown
    assert d.cycles is None and d.volts is None and d.charge_km is None
    d.page(page1(assist=4), 0)
    assert o.v["ebike_mode"] == (4, 0, 0) and d.mode_text() == "4"
    d.page(page5(3, regen_modes=1, wheel_mm=2290), 0)
    assert d.modes == 3 and d.regen_modes == 1 and d.wheel_mm == 2290
    assert o.v["ebike_mode"] == (4, 2, 3) and d.mode_text() == "2/3"


def test_assist_levels_follow_the_profiles_table_not_1_to_n():
    assert prof.lev_mode(0, 3) == (0, 3)
    assert [prof.lev_mode(lv, 3) for lv in (2, 4, 7)] == [(1, 3), (2, 3), (3, 3)]
    assert prof.lev_mode(1, 3) is None            # a bike that numbers its own way
    assert [prof.lev_mode(lv, 4) for lv in (1, 3, 5, 7)] == [(1, 4), (2, 4), (3, 4), (4, 4)]
    assert prof.lev_mode(7, 1) == (1, 1) and prof.lev_mode(5, 7) == (5, 7)
    assert prof.lev_mode(3, 0) is None
    assert prof.mode_text(0, 0) == "Off" and prof.mode_text(1, 3) == "1" and \
        prof.mode_text(7, 3) == "3/3"


def test_the_bikes_speed_feeds_wheel_speed_only_once_it_has_moved():
    """A bike that never fills its speed must not read as a standing wheel:
    a measured wheel_speed 0 would pause the ride against GNSS."""
    d, o = dec()
    for _ in range(10):
        d.page(page1(kmh10=0), 0)
        d.page(page3(80), 0)
    assert "wheel_speed" not in o.v and o.v["ebike_speed"] == 0
    d.page(page2(10, kmh10=152), 0)
    assert abs(o.v["wheel_speed"] - 15.2 / 3.6) < 1e-6
    assert ("wheel_speed", o.v["wheel_speed"], prof.PRIO_LEV) in o.log
    d.page(page1(kmh10=0), 0)                     # a real stop is a measured zero
    assert o.v["wheel_speed"] == 0
    assert prof.PRIO_LEV < prof.PRIO_SENSOR       # below a dedicated wheel sensor


def test_common_pages_and_capability_request():
    d, o = dec()
    d.page(bytes((0x50, 0xFF, 0xFF, 3, 63, 0, 0x34, 0x12)), 0)
    d.page(bytes((0x51, 0xFF, 0xFF, 7, 0x78, 0x56, 0x34, 0x12)), 0)
    assert d.manufacturer == 63 and d.model == 0x1234 and d.hw_rev == 3
    assert d.sw_rev == 7 and d.serial == 0x12345678
    sent = []
    for t in (0, 1000, 31000, 61000, 91000, 200000):
        d.tick(t, sent.append)
    # page 70 asking for page 5, four times each; three requests at most
    assert sent == [b"\x46\xff\xff\xff\xff\x04\x05\x01"] * 3
    d2, _ = dec()
    d2.page(page5(3), 0)
    d2.tick(0, sent.append)
    assert len(sent) == 3                         # page 5 came: nothing is asked


def test_unknown_pages_change_nothing():
    d, o = dec()
    for pg in (0, 6, 16, 33, 35, 70, 0x47, 0xFF):
        d.page(bytes((pg, 1, 2, 3, 4, 5, 6, 7)), 0)
    assert o.v == {} and d.pages == 8


# ---- through the managers -----------------------------------------------------------------

def test_scan_lists_an_e_bike_and_pairing_opens_device_type_20(tmp_path):
    r = Rig(root=str(tmp_path))
    assert r.ant.scan(10)
    r.drain()
    r.rx(bytes((0xF3, 0x03, LEV, NUM & 0xFF, NUM >> 8, TRANS, 0xC8, 1)), cmd=0x10)
    assert [(x.dev_type, x.num, x.trans, x.label) for x in r.ant.scan_results] == \
        [(LEV, NUM, TRANS, "E-bike")]
    assert r.ant.pair(LEV, NUM, TRANS)
    assert open_cmd(LEV, NUM, TRANS) in r.drain()
    s = r.ant.find(LEV)
    r.status(LEV, NUM, TRANS, 3)
    r.page(LEV, page3(64, assist=4, pct=40, kmh10=200))
    assert s.state == "connected" and s.decoder.soc == 64
    assert r.tel.get("ebike_battery") == 64 and r.tel.get("ebike_assist") == 4
    # the bike's speed is a wheel speed once it has moved, and `speed` follows it
    assert abs(r.tel.get("wheel_speed") - 20.0 / 3.6) < 1e-4
    assert abs(r.tel.get("speed") - 20.0 / 3.6) < 1e-4


def test_an_open_that_is_never_answered_is_said_once(tmp_path):
    """The stock nRF application maps a fixed list of device types to its
    channels; an open for another type is dropped without a status."""
    lines = []
    r = Rig(root=str(tmp_path))
    r.ant.log = lines.append
    r.ant.pair(LEV, NUM, TRANS)
    r.drain()
    r.later(200000)
    s = r.ant.find(LEV)
    assert s.state != "connected" and s.unanswered and s.opens >= 2
    said = [x for x in lines if "has not answered an open for device type 20" in x]
    assert len(said) == 1
    sm = SensorManager(r.tel, str(tmp_path), r.c, None, ant=r.ant)
    rows = dict(sm.detail(ant_id()))
    assert rows["Radio"] == "No answer to the open request" and rows["Type"] == "E-bike"


def ant_id():
    return "ant:%d:%d:%d" % (LEV, NUM, TRANS)


def test_sensor_manager_rows_battery_and_type(tmp_path):
    r = Rig(root=str(tmp_path))
    sm = SensorManager(r.tel, str(tmp_path), r.c, None, ant=r.ant)
    assert sm.pair(ant_id())
    r.drain()
    r.status(LEV, NUM, TRANS, 3)
    for p in (page1(kmh10=215, assist=4), page2(98765, range_km=41, kmh10=215),
              page3(18, assist=4, pct=48, kmh10=215), page5(3, wheel_mm=2290),
              page4(cycles=12, volts4=160)):
        r.page(LEV, p)
    s = sm.sensor(ant_id())
    assert s.kind == "ebike" and s.label == "E-bike" and s.state == "connected"
    assert s.battery == 18 and s.ride_type == "ebike"          # the default ride type is Road
    rows = dict(sm.detail(ant_id()))
    assert rows["Battery"] == "18 %" and rows["Assist"] == "2/3" and rows["Range"] == "41 km"
    assert rows["Motor share"] == "48 %" and rows["Speed"] == "21.5 km/h"
    assert rows["Odometer"] == "987 km" and rows["Bike battery voltage"] == "40.0 V"
    assert rows["Charge cycles"] == "12"
    # the status bar's summary: the e-bike's battery at or under 20 % counts as low
    e = [x for x in sm.summary()["sensors"] if x["kind"] == "ebike"][0]
    assert e["low"] and e["state"] == "connected"
    # FIT device_info: ANT+ device type 20
    dev = [x for x in sm.fit_devices() if x["kind"] == "ebike"][0]
    assert dev["ant_type"] == 20 and dev["battery_pct"] == 18
    # stored with the sensor, and read back by a new manager
    r2 = Rig(root=str(tmp_path))
    sm2 = SensorManager(r2.tel, str(tmp_path), r2.c, None, ant=r2.ant)
    assert sm2.sensor(ant_id()).ride_type == "ebike"
    assert sm2.set_ride_type(ant_id(), "emtb") and not sm2.set_ride_type(ant_id(), "road")
    assert not sm2.set_ride_type(ant_id(), None)                # an e-bike keeps an e-bike type
    r3 = Rig(root=str(tmp_path))
    sm3 = SensorManager(r3.tel, str(tmp_path), r3.c, None, ant=r3.ant)
    assert sm3.sensor(ant_id()).ride_type == "emtb"


def test_an_e_bike_that_was_not_paired_is_decoded_but_never_votes(tmp_path):
    """A neighbour's bike on a channel the nRF happens to report: its pages
    are decoded (as any unpaired channel's), it is not in the sensor list
    and it has no say in the ride's type."""
    r = Rig(root=str(tmp_path))
    sm = SensorManager(r.tel, str(tmp_path), r.c, None, ant=r.ant)
    r.status(LEV, 999, TRANS, 3)
    for _ in range(40):
        r.page(LEV, page1(kmh10=250, assist=7))
        r.c.advance(250)
    assert [s for s in r.ant.sensors if s.dev_type == LEV and not s.paired]
    assert sm.sensor("ant:20:999:5") is None and sm.ride_votes() == ()
    assert [x for x in sm.paired() if x["kind"] == "ebike"] == []


def test_ride_votes_need_a_paired_connected_and_heard_sensor(tmp_path):
    r = Rig(root=str(tmp_path))
    sm = SensorManager(r.tel, str(tmp_path), r.c, None, ant=r.ant)
    sm.pair(ant_id())
    r.drain()
    assert sm.ride_votes() == []                   # paired, searching
    r.status(LEV, NUM, TRANS, 3)
    r.page(LEV, page1(kmh10=0))
    assert sm.ride_votes() == [(ant_id(), "ebike", False)]     # heard, standing
    r.page(LEV, page1(kmh10=180))
    assert sm.ride_votes() == [(ant_id(), "ebike", True)]      # its own speed: ridden
    r.c.advance(3500)                               # silent for more than 3 s
    assert sm.ride_votes() == []
    r.page(LEV, page1(kmh10=0))
    r.c.advance(100)
    assert sm.ride_votes() == [(ant_id(), "ebike", False)]     # back, and standing
    sm.forget(ant_id())
    assert sm.ride_votes() == ()
