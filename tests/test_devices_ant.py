# SPDX-License-Identifier: GPL-3.0-or-later
"""ANT+: channel rules, scanning/pairing, sensors.json, profile decoders."""
import json
import math
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from c706.compat import ManualClock  # noqa: E402
from c706.devices import ant, nrf  # noqa: E402
from c706.devices import ant_profiles as prof  # noqa: E402
from c706.hal.base import ByteStream  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402


def h(s):
    return bytes.fromhex(s.replace(" ", ""))


# power-on reason 4 as stock N74 sends it (spec §4 outbound pages, golden vector 4 style)
REASON = nrf.build_frame(4, 0x10, h("E2 02 00 00 FF 04 00 FF"))


class Rig:
    def __init__(self, root=None, ready=True, profile=None):
        self.c = ManualClock(ticks=1000)
        self.tel = Telemetry(self.c)
        self.s = ByteStream()
        self.link = nrf.NrfLink(self.s, self.tel, clock=self.c)
        self.ant = ant.AntManager(self.link, self.tel, root=root, clock=self.c, profile=profile)
        if ready:
            self.link.feed(REASON)
            self.c.advance(nrf.ANT_HOLDOFF_MS)

    def rx(self, type_, cmd, payload):
        self.link.feed(nrf.build_frame(type_, cmd, payload))

    def page(self, dev_type, payload):
        self.rx(4, dev_type, payload)

    def sent(self):
        return [(f[1], f[2], f[3]) for f in nrf.FrameParser().feed(self.s.take())]

    def drain(self):
        out = self.sent()
        self.ant.pump()
        out += self.sent()
        n = 0
        while self.ant._txq and self.ant.ready() and n < 100:
            n += 1
            self.c.advance(ant.CLOSE_GAP_MS)
            self.ant.pump()
            out += self.sent()
        return out


def open_cmd(t, num, trans):
    return (2, 0x01, bytes((0x17, t, num & 0xFF, num >> 8, trans, 0, 0x19, 0)))


def close_cmd(t):
    return (2, 0x01, bytes((0x17, t, 0, 0, 0, 1, 0, 0)))


# ---- manager: holdoff, status rules, scan, pairing, persistence ------------------


def test_nothing_sent_before_holdoff(tmp_path):
    r = Rig(root=str(tmp_path), ready=False)
    assert r.ant.pair(120, 6898, 1)
    assert r.ant.scan(30) is False
    r.ant.pump()
    assert r.sent() == []
    r.link.feed(REASON)
    r.c.advance(7000)
    r.ant.pump()
    assert r.sent() == []
    r.c.advance(1000)
    r.ant.pump()
    assert r.sent() == [open_cmd(120, 6898, 1)]


def test_status_rules_track_loss_and_reopen_after_backoff(tmp_path):
    r = Rig(root=str(tmp_path))
    r.ant.pair(122, 0x1234, 1)
    r.ant.start()
    assert r.drain() == [open_cmd(122, 0x1234, 1)]
    s = r.ant.find(122)
    r.rx(4, 0x01, h("17 7A 34 12 01 03 FF FF"))      # tracking, full number 0x1234
    assert s.state == ant.ST_CONNECTED
    r.page(122, h("00 FF FF FF 00 04 10 00"))
    r.rx(4, 0x01, h("17 7A 34 12 01 04 FF FF"))      # status 4 with fresh data: a report
    assert s.state == ant.ST_CONNECTED and r.drain() == []
    r.c.advance(3001)
    r.rx(4, 0x01, h("17 7A 34 12 01 04 FF FF"))      # no data for 3 s: lost, the nRF searches
    assert s.state == ant.ST_SEARCHING and r.drain() == []
    r.rx(4, 0x01, h("17 7A 34 12 01 04 FF FF"))      # 1.156: 4 again = closed (search ended)
    assert s.state == ant.ST_TIMEOUT and r.drain() == []
    r.c.advance(999)
    r.ant.tick()
    assert r.drain() == []                            # backoff 1 s
    r.c.advance(2)
    r.ant.tick()
    assert r.drain() == [open_cmd(122, 0x1234, 1)]


def test_channel_reported_tracking_is_adopted_not_reopened(tmp_path):
    r = Rig(root=str(tmp_path))
    r.ant.sensors.append(ant.Sensor(r.ant, 120, 6898, 1))
    r.rx(4, 0x01, h("17 78 F2 1A 01 03 FF FF"))      # tracking for the full identity 6898
    r.rx(4, 0x01, h("17 0B 11 22 05 03 FF FF"))      # and a power meter we never paired
    r.ant.start()
    assert r.drain() == []
    assert r.ant.find(120).state == ant.ST_CONNECTED
    pm = r.ant.find(11)
    assert pm is not None and not pm.paired and pm.num == 0x2211
    assert 120 in r.ant.nrf_types and 11 in r.ant.nrf_types


def test_low_byte_status_never_identifies_a_sensor(tmp_path):
    r = Rig(root=str(tmp_path))
    r.ant.sensors.append(ant.Sensor(r.ant, 120, 6898, 1))
    r.rx(4, 0x01, h("17 78 F2 00 01 03 FF FF"))      # 0x00F2: same low byte, another strap
    assert r.ant.counts["id_mismatch"] == 1
    r.ant.start()
    assert r.drain() == [open_cmd(120, 6898, 1)]      # not tracked: opened for 6898


def test_scan_results_and_pairing_flow(tmp_path):
    r = Rig(root=str(tmp_path))
    assert r.ant.scan(30)
    assert r.sent() == [(2, 0x10, h("E1 02 00 1E 00 FF 00 00"))]
    r.rx(4, 0x10, h("F3 03 78 F2 1A 01 C3 01"))      # HR 6898, -61 dBm
    r.rx(4, 0x10, h("F3 03 7A 34 12 01 DB 01"))      # cadence 0x1234, -37 dBm
    r.rx(4, 0x10, h("F3 03 78 F2 1A 01 D0 01"))      # HR again, stronger
    res = r.ant.scan_results
    assert [(x.dev_type, x.num, x.rssi) for x in res] == [(122, 0x1234, -37), (120, 6898, -48)]
    assert res[1].name == "Heart rate 6898"
    r.rx(4, 0x10, h("F3 03 00 00 00 00 00 00"))      # scan end
    assert not r.ant.scanning and r.ant.scan_done
    assert r.ant.pair_result(res[1])
    assert r.drain() == [open_cmd(120, 6898, 1)]
    doc = json.load(open(ant.sensors_path(str(tmp_path))))
    assert doc["sensors"] == [{"type": 120, "num": 6898, "trans": 1}]
    # pairing another HR replaces it: close first, then open (vendor re-pair order)
    assert r.ant.pair(120, 7000, 1)
    assert r.drain() == [close_cmd(120), open_cmd(120, 7000, 1)]
    # stop during a scan
    r.ant.scan(10)
    assert r.drain() == [(2, 0x10, h("E1 02 00 0A 00 FF 00 00"))]
    r.ant.stop_scan()
    assert r.drain() == [(2, 0x10, h("E1 02 00 00 00 FF 00 00"))]
    # forget closes and removes
    assert r.ant.forget(120)
    assert r.drain() == [close_cmd(120)]
    assert json.load(open(ant.sensors_path(str(tmp_path))))["sensors"] == []
    assert not r.ant.forget(120)


def test_sensors_json_roundtrip_and_vendor_import(tmp_path):
    root = str(tmp_path)
    os.makedirs(os.path.join(root, "CONFIG"))
    vendor = {"Ver": 1, "Cnt": 4, "DevInfo": [
        {"ConnType": 0, "DevType": 1, "DevID": "6898-1", "Switch": 1},
        {"ConnType": 1, "DevType": 0, "DevID": "AA:BB", "Switch": 1},
        {"ConnType": 0, "DevType": 4, "DevID": "4660-5", "Switch": 1},
        {"ConnType": 0, "DevType": 2, "DevID": "77-1", "Switch": 0},
    ]}
    with open(os.path.join(root, "CONFIG", "sensor_list.json"), "w") as f:
        json.dump(vendor, f)
    r = Rig(root=root)
    assert [(s.dev_type, s.num, s.trans) for s in r.ant.sensor_list()] == [(122, 6898, 1), (11, 4660, 5)]
    doc = json.load(open(ant.sensors_path(root)))
    assert doc["imported"] is True and len(doc["sensors"]) == 2
    # second start reads our file, not the vendor's
    os.remove(os.path.join(root, "CONFIG", "sensor_list.json"))
    r2 = Rig(root=root)
    assert [(s.dev_type, s.num) for s in r2.ant.sensor_list()] == [(122, 6898), (11, 4660)]


def test_publisher_and_saver_hooks(tmp_path):
    root = str(tmp_path)
    r = Rig(root=root)
    got = []
    saves = []
    r.ant.set_publisher(lambda sensor, ch, value, prio: got.append((sensor.dev_type, ch, value, prio)))
    r.ant.set_saver(lambda: saves.append(1) or True)
    assert "publish" not in vars(r.ant) and "save" not in vars(r.ant)   # no instance patching
    assert r.ant.pair(123, 3201, 1)
    assert saves == [1]                                 # the saver ran, not save()'s own file
    assert json.load(open(ant.sensors_path(root)))["sensors"] == []      # (written at first load)
    r.page(123, h("00 FF FF FF 00 04 10 00"))
    r.page(123, h("00 FF FF FF 00 08 12 00"))          # 1 s, 2 revolutions
    assert r.tel.get("wheel_speed") is None and r.tel.get("wheel_revs") is None
    chans = [g[1] for g in got]
    assert "wheel_speed" in chans
    assert ("wheel_revs_delta" in chans) and ("wheel_revs" not in chans)   # unaccumulated
    assert [g for g in got if g[1] == "wheel_revs_delta"][-1][2] == 2
    assert all(g[0] == 123 for g in got)
    assert r.ant.forget(123) and saves == [1, 1]
    # None restores the built-in rule and file
    r.ant.set_publisher(None)
    r.ant.set_saver(None)
    assert r.ant.pair(123, 3201, 1)
    assert json.load(open(ant.sensors_path(root)))["sensors"] == [{"type": 123, "num": 3201, "trans": 1}]
    r.page(123, h("00 FF FF FF 00 08 12 00"))          # before the open went out: not ours
    assert r.ant.counts["stale_pages"] == 1
    r.drain()                                          # close, 500 ms, open
    r.page(123, h("00 FF FF FF 00 0C 14 00"))
    r.page(123, h("00 FF FF FF 00 10 16 00"))
    assert r.tel.get("wheel_revs") == 2


def test_parse_vendor_list_rejects_garbage():
    assert ant.parse_vendor_list("not json") == []
    assert ant.parse_vendor_list('{"DevInfo": [{"ConnType":0,"DevType":99,"DevID":"1-1","Switch":1}]}') == []
    assert ant.parse_vendor_list('{"DevInfo": [{"ConnType":0,"DevType":0,"DevID":"x-1","Switch":1}]}') == []


# ---- decoders through the manager ------------------------------------------------


def hr_page(page, toggle, bt, cnt, hr, b1=0, b2=0, b3=0):
    return bytes((page | (0x80 if toggle else 0), b1, b2, b3, bt & 0xFF, bt >> 8, cnt & 0xFF, hr))


def test_hr_pages_toggle_rr_and_battery():
    r = Rig()
    r.page(120, hr_page(4, 0, 1024, 10, 72))
    assert r.tel.get("hr") == 72
    d = r.ant.find(120).decoder
    assert not d.paged
    # page 4: previous beat time in [2..3]; count +1 -> RR from beat times
    r.page(120, hr_page(4, 0, 1024 + 853, 11, 72, 0, 1024 & 0xFF, 1024 >> 8))
    assert r.tel.get("rr") == 833
    r.page(120, hr_page(4, 1, 1024 + 853, 11, 73, 0, 1024 & 0xFF, 1024 >> 8))  # toggle flips
    assert d.paged and r.tel.get("hr") == 73
    # beat time rollover: 0xFF00 -> 0x0300 is 1024 ticks = 1000 ms
    r.page(120, hr_page(4, 1, 0x0300, 12, 60, 0, 0x00, 0xFF))
    assert r.tel.get("rr") == 1000
    r.page(120, hr_page(7, 0, 0x0300, 12, 60, 85, 0x80, 0x23))   # battery 85 %, 3.5 V, status 2
    assert r.tel.get("bat_hr") == 85 and d.batt_v == 3.5 and d.batt_text() == "good"


def test_legacy_hr_without_toggle_uses_count_delta():
    r = Rig()
    for i, bt in enumerate((0, 1024, 2048)):
        r.page(120, bytes((0x04, 0xFF, 0xFF, 0xFF, bt & 0xFF, bt >> 8, i, 60)))
    assert r.tel.get("rr") == 1000 and not r.ant.find(120).decoder.paged


def sc_page(t, revs, page=0):
    return bytes((page, 0xFF, 0xFF, 0xFF, t & 0xFF, (t >> 8) & 0xFF, revs & 0xFF, (revs >> 8) & 0xFF))


def test_cadence_with_rollover_and_stop_detection():
    r = Rig()
    r.page(122, sc_page(0xFF00, 0xFFFF))
    r.c.advance(250)
    r.page(122, sc_page(0xFF00 + 1024, 0xFFFF + 1))   # both counters wrap: 1 rev in 1 s
    assert abs(r.tel.get("cadence") - 60.0) < 1e-9
    for _ in range(12):                               # same event: the value is held
        r.c.advance(250)
        r.page(122, sc_page(0xFF00 + 1024, 0))
        assert r.tel.get("cadence") == 60.0
    r.c.advance(250)                                  # > 3 s without an event -> 0
    r.page(122, sc_page(0xFF00 + 1024, 0))
    assert r.tel.get("cadence") == 0.0


def test_speed_sensor_wheel_and_revs():
    r = Rig()
    r.ant.set_wheel_mm(2000)
    r.page(123, sc_page(0, 100))
    r.page(123, sc_page(512, 103))                   # 3 revs in 0.5 s at 2.0 m = 12 m/s
    assert abs(r.tel.get("wheel_speed") - 12.0) < 1e-9
    assert abs(r.tel.get("speed") - 12.0) < 1e-9     # fused by the store
    assert r.tel.get("wheel_revs") == 3 and r.tel.get("wheel_mm") == 2000
    r.page(123, sc_page(1024, 106))
    assert r.tel.get("wheel_revs") == 6


def test_combined_speed_cadence_121():
    r = Rig()
    r.page(121, struct.pack("<HHHH", 0, 0, 0, 0))
    r.page(121, struct.pack("<HHHH", 1024, 1, 1024, 4))
    assert abs(r.tel.get("cadence") - 60.0) < 1e-9
    assert abs(r.tel.get("wheel_speed") - 4 * 2.105) < 1e-9


def p10(evt, acc, inst, cad=90, bal=0xFF):
    return bytes((0x10, evt & 0xFF, bal, cad)) + struct.pack("<HH", acc & 0xFFFF, inst)


def test_power_standard_page_average_rollover_balance():
    r = Rig()
    r.page(11, p10(250, 65000, 200, bal=0x80 | 52))
    assert r.tel.get("power") == 200 and r.tel.get("balance") == 52
    # two events with dropped pages, both counters wrapping: (65000 -> 64) = 600 W over 2 events
    r.page(11, p10(250 + 2, 65000 + 600, 310))
    assert r.tel.get("power") == 300
    assert r.tel.get("cadence") == 90
    # no new event for > 3 s -> 0 W
    r.c.advance(3100)
    r.page(11, p10(252, 64, 310))
    assert r.tel.get("power") == 0


def test_cadence_sensor_beats_power_meter_cadence():
    r = Rig()
    r.page(122, sc_page(0, 0))
    r.page(122, sc_page(1024, 1))                     # 60 rpm from the sensor
    r.page(11, p10(1, 100, 100, cad=95))
    assert abs(r.tel.get("cadence") - 60.0) < 1e-9
    r.c.advance(3100)                                 # sensor silent: the power meter's counts
    r.page(11, p10(2, 200, 100, cad=95))
    assert r.tel.get("cadence") == 95


def torque_page(pg, evt, ticks, cad, period, torque):
    return bytes((pg, evt & 0xFF, ticks & 0xFF, cad)) + struct.pack("<HH", period & 0xFFFF, torque & 0xFFFF)


def test_crank_torque_page():
    r = Rig()
    r.page(11, torque_page(0x12, 10, 10, 0xFF, 60000, 65000))
    # one revolution in 1 s (2048 ticks, period wraps) with 30 Nm (960/32): 2 pi * 30 = 188.5 W
    r.page(11, torque_page(0x12, 11, 11, 0xFF, 60000 + 2048, 65000 + 960))
    assert r.tel.get("power") == round(2 * math.pi * 30)
    assert abs(r.tel.get("cadence") - 60.0) < 1e-9


def test_power_page_priority_standard_over_torque():
    r = Rig()
    r.page(11, p10(1, 0, 250))
    r.page(11, torque_page(0x12, 1, 1, 0xFF, 0, 0))
    r.page(11, torque_page(0x12, 2, 2, 0xFF, 2048, 960))
    assert r.tel.get("power") == 250                  # 0x10 is fresh: torque page ignored


def test_wheel_torque_page_speed_and_power():
    r = Rig()
    r.ant.set_wheel_mm(2000)
    r.page(11, torque_page(0x11, 5, 5, 0xFF, 0, 0))
    r.page(11, torque_page(0x11, 7, 7, 0xFF, 1024, 320))   # 2 revs in 0.5 s, 10 Nm
    assert abs(r.tel.get("wheel_speed") - 8.0) < 1e-9
    assert r.tel.get("power") == round(128 * math.pi * 320 / 1024)
    assert r.tel.get("wheel_revs") == 2


def test_torque_effectiveness_and_smoothness():
    r = Rig()
    r.page(11, h("13 01 B4 A0 50 46 FF FF"))         # TE 90 / 80 %, PS 40 / 35 %
    assert r.tel.get("torque_eff") == 85.0
    assert r.tel.get("torque_eff_l") == 90.0 and r.tel.get("torque_eff_r") == 80.0
    assert r.tel.get("pedal_smooth") == 37.5
    r.page(11, h("13 02 FF A0 50 FE FF FF"))         # left TE invalid, combined PS
    assert r.tel.get("torque_eff") == 80.0 and r.tel.get("pedal_smooth") == 40.0


def test_common_pages_manufacturer_product_battery():
    r = Rig()
    r.page(11, h("50 FF FF 03 20 00 34 12"))         # hw 3, manufacturer 32, model 0x1234
    r.page(11, h("51 FF FF 05 78 56 34 12"))         # sw 5, serial 0x12345678
    r.page(11, h("52 FF 11 10 00 00 80 B3"))         # 3.5 V, status 3 (ok), 2 s units
    d = r.ant.find(11).decoder
    assert (d.hw_rev, d.manufacturer, d.model) == (3, 32, 0x1234)
    assert (d.sw_rev, d.serial) == (5, 0x12345678)
    assert d.batt_v == 3.5 and d.batt_text() == "ok" and d.op_time_s == 16 * 2
    r.page(11, h("52 FF 11 00 00 00 00 7F"))         # coarse 0xF: no voltage
    assert d.batt_v is None and d.batt_text() == "invalid"


def test_shifting_page1_gears_and_batteries():
    r = Rig()
    changes = []
    r.ant.add_shift_handler(lambda f, rr, fc, rc: changes.append((f, rr, fc, rc)))
    r.page(34, bytes((0x01, 7, 0xFF, (1 << 5) | 4, (2 << 5) | 11, 0, 0, 0)))  # front 2/2, rear 5/11
    assert r.tel.get("gears") == (2, 5, 0, 0) and r.tel.get("gear_counts") == (2, 11)
    r.page(34, bytes((0x01, 8, 0xFF, (1 << 5) | 5, (2 << 5) | 11, 0, 0, 0)))
    assert r.tel.get("gears") == (2, 6, 0, 0)
    assert changes == [(2, 5, True, True), (2, 6, False, True)]
    assert r.ant.find(34).decoder.shifts == 1
    r.page(34, bytes((0x01, 9, 0xFF, 0xFF, 0x00, 0, 0, 0)))   # invalid: no gear change
    assert len(changes) == 2
    r.page(34, h("52 FF 12 00 00 00 80 23"))         # component 1: 3.5 V good
    r.page(34, h("52 FF 22 00 00 00 40 33"))         # component 2: 3.25 V ok
    d = r.ant.find(34).decoder
    assert d.batt_v == 3.25 and d.batt_status == 3
    assert r.tel.get("bat_shift_v") == 3.25


def test_di2_pages_and_request_timer():
    r = Rig()
    r.rx(4, 0x01, h("17 80 01 00 01 03 00 00"))
    r.page(128, h("00 FF 02 07 64 00 FF FF"))        # front 2, rear 7, 100 %
    assert r.tel.get("gears") == (2, 7, 0, 0) and r.tel.get("bat_shift") == 100
    r.ant.tick()
    assert r.drain() == [(2, 0x80, h("80 08 FF 00 FF FF FF FF"))]
    r.c.advance(5000)
    r.page(128, h("00 FF 02 07 64 00 FF FF"))
    r.ant.tick()
    assert r.drain() == []                            # not again within 10 s
    r.c.advance(5000)
    r.page(128, h("00 FF 02 07 64 00 FF FF"))
    r.ant.tick()
    assert r.drain() == [(2, 0x80, h("80 08 FF 00 FF FF FF FF"))]
    r.page(128, h("11 FF 02 0B FF FF FF FF"))        # 2 x 11
    assert r.tel.get("gear_counts") == (2, 11)
    r.c.advance(11000)
    r.page(128, h("00 FF 02 07 64 00 FF FF"))
    r.ant.tick()
    assert r.drain() == []                            # counts known: no more requests


def radar_page(pg, targets):
    thr = side = rng = spd = 0
    for i, (t, s, rr, v) in enumerate(targets):
        thr |= t << (2 * i)
        side |= s << (2 * i)
        rng |= rr << (6 * i)
        spd |= v << (4 * i)
    return bytes((pg, thr, side, rng & 0xFF, (rng >> 8) & 0xFF, rng >> 16, spd & 0xFF, spd >> 8))


def test_radar_targets():
    r = Rig()
    r.page(40, radar_page(0x30, [(1, 0, 32, 2), (2, 1, 8, 5), (0, 0, 0, 0), (0, 0, 0, 0)]))
    r.page(40, radar_page(0x31, [(1, 2, 63, 1), (0, 0, 0, 0), (0, 0, 0, 0), (0, 0, 0, 0)]))
    assert r.tel.get("radar") == 3
    assert r.tel.get("radar_range") == 8 * 3.125
    assert abs(r.tel.get("radar_speed") - 5 * 3.04) < 1e-9
    tg = r.tel.get("radar_targets")
    assert [t[2:] for t in tg] == [(2, 1), (1, 0), (1, 2)]
    r.page(40, radar_page(0x30, [(0, 0, 0, 0)] * 4))
    r.page(40, radar_page(0x31, [(0, 0, 0, 0)] * 4))
    assert r.tel.get("radar") == 0 and r.tel.get("radar_targets") == ()


def test_radar_range_and_speed_clear_with_the_last_vehicle():
    r = Rig()
    r.page(40, radar_page(0x30, [(2, 0, 8, 4)] + [(0, 0, 0, 0)] * 3))
    assert r.tel.get("radar_range") == 25.0 and abs(r.tel.get("radar_speed") - 4 * 3.04) < 1e-9
    r.c.advance(250)
    r.page(40, radar_page(0x30, [(0, 0, 0, 0)] * 4))
    assert r.tel.get("radar") == 0 and r.tel.get("radar_targets") == ()
    assert r.tel.get("radar_range") is None and r.tel.get("radar_speed") is None


def test_radar_page_half_expires_three_seconds_after_its_last_page():
    """External review 261230 finding 05a: each page rewrites four of the
    eight targets; the four of a page that is no longer heard go 3 s after
    its last page (the radar channels' own timeout), not before."""
    r = Rig()
    near = [(2, 0, 8, 4)] + [(0, 0, 0, 0)] * 3           # 25 m, in page 0x31
    far = [(1, 0, 40, 1)] + [(0, 0, 0, 0)] * 3           # 125 m, in page 0x30
    r.page(40, radar_page(0x30, far))
    r.page(40, radar_page(0x31, near))
    assert r.tel.get("radar") == 2
    for _ in range(11):                                  # 2.75 s of page 0x30 only
        r.c.advance(250)
        r.page(40, radar_page(0x30, far))
        assert r.tel.get("radar") == 2 and r.tel.get("radar_range") == 25.0
    r.c.advance(250)                                     # 3.0 s since the last 0x31
    r.page(40, radar_page(0x30, far))
    assert r.tel.get("radar") == 1 and r.tel.get("radar_range") == 125.0
    assert [t[2] for t in r.tel.get("radar_targets")] == [1]
    r.c.advance(250)
    r.page(40, radar_page(0x31, near))                   # heard again: back at once
    assert r.tel.get("radar") == 2 and r.tel.get("radar_range") == 25.0


def test_radar_gap_in_both_pages_starts_from_what_is_heard():
    r = Rig()
    r.page(40, radar_page(0x30, [(2, 0, 8, 4)] + [(0, 0, 0, 0)] * 3))
    r.page(40, radar_page(0x31, [(1, 0, 30, 1)] + [(0, 0, 0, 0)] * 3))
    r.c.advance(2999)
    assert r.tel.get("radar_targets") is not None
    r.c.advance(1)
    assert r.tel.get("radar_targets") is None            # stale in the store after 3 s
    r.c.advance(1000)
    r.page(40, radar_page(0x31, [(0, 0, 0, 0)] * 4))     # the first page after the gap
    assert r.tel.get("radar") == 0 and r.tel.get("radar_targets") == ()
    r.page(40, radar_page(0x30, [(1, 0, 20, 1)] + [(0, 0, 0, 0)] * 3))
    assert r.tel.get("radar") == 1 and r.tel.get("radar_range") == 62.5


def test_light_and_trainer_recognised():
    r = Rig()
    r.page(35, h("52 FF 11 00 00 00 00 13"))
    r.page(17, h("10 19 00 00 00 00 00 00"))
    assert r.ant.find(35).decoder.batt_v == 3.0
    assert r.ant.find(17) is not None and r.link.unknown == 0


def test_decoder_factory_covers_all_types():
    for t in ant.LABELS:
        assert prof.make_decoder(t, lambda *a: None) is not None
