# SPDX-License-Identifier: GPL-3.0-or-later
"""Sensors screens: golden images (list, search results, power meter detail,
night list) and key / touch behaviour (open detail, rename, forget, pair from
the search list), on the fake HAL with a sensor manager in a fixed state."""

import os

import pytest

import test_ui_helpers as H
from c706 import input as I
from c706.ble import adv, client
from c706.compat import ManualClock
from c706.devices import ant, nrf
from c706.hal.base import ByteStream
from c706.sensors import manager as M
from c706.ui import sensors_menu as SM
from c706.ui.menu import ChoiceMenu
from c706.ui.popups import Confirm

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")


def key(app, k):
    app.on_key(k, I.RAW_CLICK)
    app.clock.advance(100)
    app.frame()


def tap(app, x, y):
    for p in ((x, y), (x, y), None):
        app.hal.touch.pt = p
        app.clock.advance(33)
        app.poll_touch(app.clock.ticks_ms())
    app.frame()


def _ble(sm, kind, addr, name, state, battery=None, rssi=None, info=None):
    s = M.Sensor("ble", kind, "ble:" + addr)
    s.addr = adv.addr_bytes(addr)
    s.addr_type = 1
    s.default_name = name
    s.state = state
    s.battery = battery
    s.rssi = rssi
    s.info = info or {}
    sm.ble_sensors.append(s)
    return s


def _advert(sm, addr, name, svc, rssi):
    a = adv.Advert(1, adv.addr_bytes(addr))
    a.update(0, adv.build(services=(svc,)), rssi)
    a.update(4, adv.build(name=name, flags=None), rssi)
    sm._found[a.key] = (a, client.classify(a))


def make(tmp_path, theme=None):
    app = H.make_app(tmp_path, theme=theme)
    root = str(tmp_path)
    c = ManualClock(ticks=1000)
    link = nrf.NrfLink(ByteStream(), app.tel, clock=c)
    am = ant.AntManager(link, app.tel, root=root, clock=c)
    link.feed(nrf.build_frame(4, 0x10, bytes.fromhex("E2020000FF0400FF")))   # reason 4
    c.advance(nrf.ANT_HOLDOFF_MS)
    sm = M.SensorManager(app.tel, root, app.clock, app.profile)
    sm.attach_ant(am)
    am.pair(120, 6898, 1)
    _ble(sm, "power", "c7:06:b1:e0:00:02", "QUARQ DZero 1A2B", "connected", 64, -66,
         {"manufacturer": "SRAM", "model": "DZero", "serial": "1A2B", "fw_rev": "29.1"})
    _ble(sm, "hr", "c7:06:b1:e0:00:01", "HRM-Dual 4E21", "connected", 87, -58)
    g = _ble(sm, "csc", "c7:06:b1:e0:00:03", "Speed-Cadence 2B3C", "lost", None, -71)
    g.name = "Gravel bike"
    _advert(sm, "c7:06:b1:e0:00:09", "Stages 4D5E", 0x1818, -61)
    _advert(sm, "c7:06:b1:e0:00:0a", "TICKR 0A11", 0x180D, -77)
    r = ant.ScanResult(121, 1001, 1, -52)
    am.scan_results.append(r)
    sm.scan = lambda on=True: True          # no radios here
    app.sensors = sm
    H.settle(app)
    return app


def shot(app, name):
    H.settle(app)
    H.check_golden(name, app.hal.display.surface)


def test_golden_sensor_screens(tmp_path):
    app = make(tmp_path)
    app.push(SM.sensors_menu(app))
    shot(app, "sensors_list")
    app.push(SM.SearchMenu(app))
    shot(app, "sensors_search")
    app.pop()
    app.push(SM.DetailMenu(app, "ble:c7:06:b1:e0:00:02"))
    shot(app, "sensors_detail_power")


def test_golden_night_list(tmp_path):
    app = make(tmp_path, theme="night")
    app.push(SM.sensors_menu(app))
    shot(app, "sensors_list_night")


def test_status_bar_sensor_code():
    from c706.ui import statusbar as SB
    assert SB.sensor_code({"sensors": []}) == -1 and SB.sensor_code(None) == -1
    code = SB.sensor_code({"sensors": [
        {"kind": "power", "state": "connected", "low": True},
        {"kind": "hr", "state": "searching", "low": False},
        {"kind": "hr", "state": "lost", "low": True},          # lost beats searching
        {"kind": "csc", "state": "lost", "low": False},
        {"kind": "speed", "state": "connected", "low": False},  # connected beats lost
        {"kind": "radar", "state": "connected", "low": False},  # no icon
    ]})
    g = lambda i: (code >> (3 * i)) & 7  # noqa: E731
    assert g(SB.G_POWER) == SB.S_UP | SB.S_LOW
    assert g(SB.G_HR) == SB.S_LOST                            # low only counts when connected
    assert g(SB.G_SPEED) == SB.S_UP
    assert g(SB.G_SHIFT) == 0


def test_golden_status_bar_sensor_icons(tmp_path):
    """Ride page with sensors in every state: power connected with a low battery,
    heart rate searching, speed/cadence lost, AXS shifting connected."""
    app = make(tmp_path)
    sm = app.sensors
    pm = sm.sensor("ble:c7:06:b1:e0:00:02")
    pm.battery = 12
    sm.ble_sensors.remove(sm.sensor("ble:c7:06:b1:e0:00:01"))     # only the ANT+ strap: searching
    sm.ant.pair(34, 5001, 1)
    sm.ant.find(34).state = "connected"
    bar = app.status
    bar._sens_ms = None
    H.settle(app)
    assert bar._sens >= 0
    s = bar._sens
    assert [(s >> (3 * i)) & 7 for i in range(4)] == [6, 1, 3, 2]
    shot(app, "status_sensors")
    # the icons drawn are the sensor states, not the telemetry channels
    app.tel.put("hr", 140)
    bar._sens_ms = None
    H.settle(app)
    assert bar._sens == s


def test_list_contents_and_keys(tmp_path):
    app = make(tmp_path)
    app.open_menu()
    # main menu -> Sensors -> the sensor manager's list
    m = app.top()
    i = [it.label for it in m.items].index("Sensors")
    m.sel = i
    key(app, I.KEY_C)
    lst = app.top()
    assert isinstance(lst, SM.SensorsMenu)
    labels = [it.label for it in lst.items]
    assert labels == ["Heart rate 6898", "QUARQ DZero 1A2B", "HRM-Dual 4E21", "Gravel bike",
                      "Search for sensors", "Sensor debug log"]
    D = "\u00b7"
    assert lst.items[1].sub() == "Power %s BLE %s Connected %s 64%%" % (D, D, D)
    assert lst.items[0].sub() == "Heart rate %s ANT+ %s Searching" % (D, D)
    assert lst.items[3].sub() == "Speed/cadence %s BLE %s Lost" % (D, D)
    key(app, I.KEY_D)                       # QUARQ
    key(app, I.KEY_C)
    d = app.top()
    assert isinstance(d, SM.DetailMenu) and d.title == "QUARQ DZero 1A2B"
    rows = dict((it.label, it.value_text()) for it in d.items if it.kind == 5)
    assert rows["Battery"] == "64 %" and rows["Maker"] == "SRAM" and rows["Signal"] == "-66 dBm"
    assert rows["Wheel"] == "2105 mm (profile)"
    labels = [it.label for it in d.items]
    assert "Zero offset" in labels                  # opens the power meter screen
    # rename through the choice list
    d.sel = labels.index("Name")
    key(app, I.KEY_C)
    ch = app.top()
    assert isinstance(ch, ChoiceMenu)
    ch.sel = [o[1] for o in ch.item.options].index("TT bike")
    key(app, I.KEY_C)
    assert app.top() is d and d.title == "TT bike"
    assert app.sensors.sensor("ble:c7:06:b1:e0:00:02").name == "TT bike"
    # forget, confirmed
    d.sel = [it.label for it in d.items].index("Forget sensor")
    key(app, I.KEY_C)
    assert isinstance(app.popup, Confirm)
    key(app, I.KEY_C)
    assert app.sensors.sensor("ble:c7:06:b1:e0:00:02") is None
    assert isinstance(app.top(), SM.SensorsMenu)
    assert len(app.top().items) == 5            # three sensors, search, the debug log switch


def test_search_pairs_by_tap(tmp_path):
    app = make(tmp_path)
    app.push(SM.sensors_menu(app))
    app.push(SM.SearchMenu(app))
    s = app.top()
    labels = [it.label for it in s.items]
    assert labels == ["Speed/cadence 1001", "Stages 4D5E", "TICKR 0A11"]
    assert s.items[1].sub() == "Power \u00b7 BLE \u00b7 -61 dBm"
    # tap the second row (BLE power meter)
    from c706.ui.menu import ROWS_Y, ROW_H
    tap(app, 100, ROWS_Y + ROW_H + ROW_H // 2)
    assert isinstance(app.top(), SM.SensorsMenu)
    names = [x.display_name for x in app.sensors.ble_sensors]
    assert "Stages 4D5E" in names
    assert app.banner is not None
    assert os.path.exists(os.path.join(str(tmp_path), "c706", "config", "sensors.json"))


def test_a_failing_detail_does_not_close_the_menu(tmp_path):
    # owner report 2026-12-28: tapping a power meter's BLE row closed every menu
    # (an exception in the UI task); now the detail shows Forget anyway
    import test_ui_helpers as UH
    from c706.ui import sensors_menu as SM
    app = UH.make_app(tmp_path)
    sm = app.sensors

    class Bad:
        display_name = "Quarq"

    real_sensor = sm.sensor
    sm.sensor = lambda sid: Bad() if sid == "x" else real_sensor(sid)

    def boom(sid):
        raise TypeError("%d format: a number is required, not NoneType")
    sm.detail = boom
    m = SM.DetailMenu(app, "x")
    app.push(m)
    app.frame()
    assert [it.label for it in m.items] == ["Details unavailable", "Forget sensor"]
    app.pop()
    m.tick(10 ** 6)                                   # signature also raises: no crash
    menu = SM.sensors_menu(app)
    app.push(menu)

    def bad_action(a):
        raise ValueError("bad row")
    from c706.ui.menu import Item, SUB
    menu.items.insert(0, Item("broken", SUB, action=bad_action))
    menu.activate(0)
    assert app.top() is menu
