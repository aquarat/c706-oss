# SPDX-License-Identifier: GPL-3.0-or-later
"""Shifting and sensors in telemetry and the FIT file: data field sources for
gears, AXS batteries and shift failures; FIT gear-change events (42 / 43,
gear numbers and teeth in the event data) and device_info messages for the
connected sensors (ANT+ with common pages, AXS components, BLE), decoded with
fitdecode."""

import pytest

import test_ui_helpers as H
from c706.ble import adv
from c706.compat import ManualClock
from c706.devices import ant, axs, nrf
from c706.hal.base import ByteStream
from c706.record import recorder as R
from c706.sensors import manager as M
from c706.telemetry.sources import SOURCES
from c706.telemetry.store import Telemetry

fitdecode = pytest.importorskip("fitdecode")


def fmt(tel, sid, unit=None):
    return SOURCES[sid].format(tel, None, unit)[0]


def test_gear_battery_and_failure_sources():
    tel = Telemetry(ManualClock(ticks=1000))
    axs.define_channels(tel)
    for sid in ("gear_front", "gear_rear", "bat_axs", "bat_axs_rd", "shift_batteries",
                "shift_failures"):
        assert fmt(tel, sid) == "--", sid
    tel.put("gears", (2, 7, 48, 15))
    assert fmt(tel, "gear_front") == "2" and fmt(tel, "gear_rear") == "7"
    assert fmt(tel, "gears") == "2-7" and fmt(tel, "gear_combo", "teeth") == "48/15"
    assert fmt(tel, "gear_ratio") == "3.20"
    tel.put("gears", (0, 7, 0, 15))               # front unknown (1x, or not reported yet)
    assert fmt(tel, "gear_front") == "--" and fmt(tel, "gear_rear") == "7"
    tel.put("shift_batteries", (("fd", "Front derailleur", 80, 7.9, "good"),
                                ("rd", "Rear derailleur", 80, 7.8, "good"),
                                ("left", "Left shifter", 50, 2.9, "ok"),
                                ("right", "Right shifter", None, None, "--")))
    tel.put("bat_axs_rd", 80)
    tel.put("bat_axs_left", 50)
    assert fmt(tel, "bat_axs") == "50" and fmt(tel, "bat_axs_rd") == "80"
    assert fmt(tel, "bat_axs_left") == "50" and fmt(tel, "bat_axs_fd") == "--"
    assert fmt(tel, "shift_batteries") == "FD 80 RD 80 L 50 R --"
    tel.put("shift_failures", (1, 2))
    assert fmt(tel, "shift_failures") == "3"
    for sid in ("gear_front", "gear_rear", "bat_axs", "bat_axs_rd", "bat_axs_fd", "bat_axs_left",
                "bat_axs_right", "shift_batteries", "shift_failures"):
        assert SOURCES[sid].category == "Gears"
    # the battery channels never go stale
    tel.clock.advance(3600 * 1000)
    assert fmt(tel, "bat_axs") == "50" and fmt(tel, "bat_axs_rd") == "80"


def test_gear_change_data_and_device_values():
    assert R.gear_change_data(2, 7, 48, 15) == 7 | (15 << 8) | (2 << 16) | (48 << 24)
    assert R.gear_change_data(0, 3, 0, 0) == 3
    assert R.fit_manufacturer("Wahoo Fitness") == 32 and R.fit_manufacturer("SRAM LLC") == 268
    assert R.fit_manufacturer("Emulated") is None and R.fit_manufacturer(None) is None
    assert R._version("4.2.1") == 402 and R._version("v12") == 1200 and R._version("x") is None
    v = R.device_info_values({"id": "ble:x", "radio": "ble", "kind": "csc", "name": "Gravel",
                              "product": "Speed 2", "serial": "2B3C", "sw": "1.0.0",
                              "battery_pct": 93}, 3, 1767261600)
    assert v[1:4] == (3, 3, None) and v[4] is None and v[13] == R.SOURCE_BLE
    assert v[14] == "Speed 2" and v[15] == 93


def _rig(tmp_path):
    app = H.make_app(tmp_path)
    s = ByteStream()
    link = nrf.NrfLink(s, app.tel, clock=app.clock)
    am = ant.AntManager(link, app.tel, root=str(tmp_path), clock=app.clock)
    # a valid power-on reason reply (companion spec section 4: type 04, reason 4)
    link.feed(nrf.build_frame(4, 0x10, bytes.fromhex("E2020000FF0400FF")))
    app.clock.advance(nrf.ANT_HOLDOFF_MS)
    app.ant = am
    app.sensors.attach_ant(am)
    for t, n, tr in ((11, 2001, 5), (34, 5001, 1)):
        assert am.pair(t, n, tr)
        link.feed(nrf.build_frame(2, 0x01, bytes((0x17, t, n & 0xFF, n >> 8, tr, 3, 0xFF, 0xFF))))
    return app, link


def page(link, dev_type, p):
    link.feed(nrf.build_frame(4, dev_type, bytes(p)))


def status_page(front, rear, nf=2, nr=12):
    return (0x01, 0, 0xFF, ((rear - 1) & 0x1F) | ((front - 1) << 5), nr | (nf << 5), 0, 0, 0)


def batt_page(cid, volts, status):
    coarse = int(volts)
    frac = int(round((volts - coarse) * 256)) & 0xFF
    return (0x52, 0xFF, (cid << 4) | 4, 0, 0, 0, frac, coarse | (status << 4))


def decode(path):
    out = {}
    with fitdecode.FitReader(path, check_crc=fitdecode.CrcCheck.RAISE) as fr:
        for frame in fr:
            if frame.frame_type == fitdecode.FIT_FRAME_DATA:
                d = {}
                for f in frame.fields:
                    d[f.name] = f.value
                out.setdefault(frame.name, []).append(d)
    return out


def test_fit_gear_events_and_sensor_device_info(tmp_path):
    if not H.HAVE_GFX:
        pytest.skip("host gfx library not built")
    app, link = _rig(tmp_path)            # App() loads drivetrain.json ("none")
    axs.set_drivetrain((35, 48), (33, 28, 24, 21, 19, 17, 15, 14, 13, 12, 11, 10))
    try:
        # common pages of the ANT+ power meter (Quarq, model 2, serial, sw 5.10), battery
        page(link, 11, (0x50, 0xFF, 0xFF, 3, 7, 0, 2, 0))
        page(link, 11, (0x51, 0xFF, 10, 5, 0x39, 0x30, 0, 0))
        page(link, 11, (0x52, 0xFF, 0xFF, 0, 0, 0, 0x80, 0x22))
        # the AXS groupset: gears and two component batteries
        page(link, 34, status_page(2, 7))
        page(link, 34, batt_page(2, 7.8, 2))
        page(link, 34, batt_page(3, 2.9, 4))
        # a BLE power meter, connected
        sm = app.sensors
        b = M.Sensor("ble", "power", "ble:c7:06:b1:e0:00:02")
        b.addr = adv.addr_bytes("c7:06:b1:e0:00:02")
        b.state = "connected"
        b.battery = 64
        b.info = {"manufacturer": "SRAM", "model": "DZero", "serial": "1234", "fw_rev": "29.1"}
        sm.ble_sensors.append(b)
        devs = sm.fit_devices()
        assert [d["id"] for d in devs] == ["ant:11:2001:5", "ant:34:5001:1", "ant:34:5001:1/rd",
                                           "ant:34:5001:1/left", "ble:c7:06:b1:e0:00:02"]
        H.ride(app, 5)
        page(link, 34, status_page(2, 8))              # rear shift: 15 -> 14 teeth
        H.ride(app, 3)
        page(link, 34, status_page(1, 6))              # both
        H.ride(app, 3)
        page(link, 34, status_page(1, 6))              # no change: no event
        H.ride(app, 2)
        page(link, 34, batt_page(3, 2.8, 5))           # left shifter critical before the end
        app.finish_ride(True)
        rec = app.recorder
        assert rec.gear_events == 3 and rec.last_path
        d = decode(rec.last_path)
    finally:
        axs.set_drivetrain((), ())

    gears = [e for e in d["event"] if e["event"] in ("front_gear_change", "rear_gear_change")]
    assert [(e["event"], e["event_type"]) for e in gears] == [
        ("rear_gear_change", "marker"), ("front_gear_change", "marker"), ("rear_gear_change", "marker")]
    g = gears[0]
    assert (g["front_gear_num"], g["front_gear"], g["rear_gear_num"], g["rear_gear"]) == (2, 48, 8, 14)
    g = gears[2]
    assert (g["front_gear_num"], g["front_gear"], g["rear_gear_num"], g["rear_gear"]) == (1, 35, 6, 17)

    infos = d["device_info"]
    assert infos[0]["device_index"] == "creator" or infos[0]["device_index"] == 0
    sensors = infos[1:]
    assert len(sensors) == 10                          # five at the start, five at the end
    start, end = sensors[:5], sensors[5:]
    ap = start[0]
    assert ap["source_type"] == "antplus" and ap["antplus_device_type"] == "bike_power"
    assert ap["manufacturer"] == "quarq" and ap["product"] == 2
    assert ap["ant_device_number"] == 2001 and ap["ant_transmission_type"] == 5
    assert ap["ant_network"] == "antplus" and ap["product_name"] == "Power 2001"
    assert ap["serial_number"] == 0x3039 and abs(ap["software_version"] - 5.10) < 0.001
    assert ap["hardware_version"] == 3 and ap["battery_status"] == "good"
    assert abs(ap["battery_voltage"] - 2.5) < 0.01
    grp, rd, left, pm = start[1:]
    assert grp["antplus_device_type"] == "shifting" and grp["battery_level"] == 20   # lowest
    assert grp["battery_status"] is None and grp["ant_device_number"] == 5001
    assert rd["product_name"] == "Rear derailleur" and rd["battery_status"] == "good"
    assert abs(rd["battery_voltage"] - 7.8) < 0.01 and rd["battery_level"] == 80
    assert left["product_name"] == "Left shifter" and left["battery_status"] == "low"
    assert pm["source_type"] == "bluetooth_low_energy" and pm["ble_device_type"] == "bike_power"
    assert pm["manufacturer"] == "sram" and pm["product_name"] == "DZero"
    assert pm["serial_number"] == 1234 and pm["battery_level"] == 64
    assert abs(pm["software_version"] - 29.01) < 0.001
    # same index for the same sensor at the end, with the battery as it is then
    assert [x["device_index"] for x in end] == [x["device_index"] for x in start]
    assert end[3]["battery_status"] == "critical" and end[3]["battery_level"] == 5


def test_no_devices_and_no_recording(tmp_path):
    """Gear changes outside a recording and a broken device list are ignored."""
    tel = Telemetry(ManualClock(ticks=1000, utc=1767261600))
    from c706.telemetry.profile import Profile
    from c706.telemetry.ride import Ride
    ride = Ride(tel, Profile())
    rec = R.Recorder(tel, ride, str(tmp_path))
    rec.gear_change(1, 2, True, True)
    assert rec.gear_events == 0

    def broken():
        raise KeyError("x")
    rec.devices = broken
    ride.start()
    ride.tick()
    rec.gear_change(1, 2, False, False)
    assert rec.gear_events == 0
    ride.stop()
    d = decode(rec.last_path)
    assert len(d["device_info"]) == 1 and "event" in d
