# SPDX-License-Identifier: GPL-3.0-or-later
"""Remote buttons: mapping, press classification, persistence, the app's
input path, the remote / AXS / power menus, and the raw page capture."""

import json
import os

import pytest

import test_ui_helpers as H
from c706 import controls as C
from c706 import input as I
from c706.compat import ManualClock
from c706.phone.media import FakeMedia

needs_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")


class Sink:
    def __init__(self):
        self.q = []

    def __call__(self, ev):
        self.q.append(ev)


def rig(root=None):
    clock = ManualClock(ticks=1000)
    sink = Sink()
    return C.RemoteControls(root, clock, sink), clock, sink


def test_defaults_page_with_axs_functions():
    rc, _, _ = rig()
    assert rc.action_for("axs:f2", C.SINGLE) == "next_page"
    assert rc.action_for("axs:f1", C.SINGLE) == "prev_page"
    assert rc.action_for("axs:f7", C.SINGLE) == "next_page"      # unassigned: default entry
    assert rc.action_for("axs:f7", C.DOUBLE) == "prev_page"
    assert rc.action_for("axs:f1", C.LONG) == "none"
    assert rc.known()[-1] == C.DEFAULT_KEY and "axs:f1" in rc.known()


def test_set_action_persists_and_bad_files(tmp_path):
    root = str(tmp_path)
    rc, _, _ = rig(root)
    assert rc.set_action("axs:f3", C.LONG, "lap")
    assert rc.set_action("axs:f1", C.DOUBLE, "page_4")
    assert not rc.set_action("axs:f1", "triple", "lap")
    assert not rc.set_action("axs:f1", C.SINGLE, "self_destruct")
    rc2, _, _ = rig(root)
    assert rc2.action_for("axs:f3", C.LONG) == "lap"
    assert rc2.action_for("axs:f1", C.DOUBLE) == "page_4"
    assert rc2.action_for("axs:f1", C.SINGLE) == "prev_page"      # default kept
    rc2.reset("axs:f1")
    assert rc2.action_for("axs:f1", C.DOUBLE) == "page_1"
    path = C.controls_path(root)
    with open(path, "w") as f:
        f.write("{not json")
    rc3, _, _ = rig(root)
    assert rc3.action_for("axs:f2", C.SINGLE) == "next_page"
    with open(path, "w") as f:
        json.dump({"buttons": {"x": {"single": "bogus", "long": "lap"}, "*": {"single": "lap"}},
                   "labels": {"x": 5}, "double_ms": 99999}, f)
    rc4, _, _ = rig(root)
    assert rc4.action_for("x", C.SINGLE) == "lap"                  # from "*"
    assert rc4.action_for("x", C.LONG) == "lap"
    assert rc4.double_ms == C.DOUBLE_MS and "x" not in rc4.labels


def test_classified_presses_go_straight_to_the_queue():
    rc, _, sink = rig()
    rc.press("axs:f2", C.SINGLE, "ANT+ Function 2")
    rc.press("axs:f2", "bogus")
    assert sink.q == [(C.EV_REMOTE, "axs:f2", C.SINGLE)]
    assert rc.counts["axs:f2"] == 1 and rc.label("axs:f2") == "ANT+ Function 2"


def test_taps_single_double_and_edges_long():
    rc, clock, sink = rig()
    rc.set_action("b", C.DOUBLE, "none")
    rc.tap("b")                                 # no double mapped: at once
    assert sink.q == [(C.EV_REMOTE, "b", C.SINGLE)]
    sink.q.clear()
    rc.tap("c")                                 # "*" maps double: wait
    assert sink.q == [] and rc.pending
    clock.advance(200)
    rc.tap("c")
    assert sink.q == [(C.EV_REMOTE, "c", C.DOUBLE)]
    sink.q.clear()
    rc.tap("c")
    clock.advance(C.DOUBLE_MS + 1)
    rc.tick()
    assert sink.q == [(C.EV_REMOTE, "c", C.SINGLE)] and not rc.pending
    sink.q.clear()
    rc.edge("d", True)
    clock.advance(C.LONG_MS + 10)
    rc.tick()
    assert sink.q == [(C.EV_REMOTE, "d", C.LONG)]
    rc.edge("d", False)                         # release after the long press: nothing more
    assert len(sink.q) == 1
    sink.q.clear()
    rc.edge("d", True)
    clock.advance(100)
    rc.edge("d", False)                         # short: a tap ("*" has a double: pending)
    clock.advance(C.DOUBLE_MS + 1)
    rc.tick()
    assert sink.q == [(C.EV_REMOTE, "d", C.SINGLE)]


def test_ant_events_become_presses_and_notes():
    rc, _, sink = rig()
    rc.ant_event(None, "button", (2, "long"))
    rc.ant_event(None, "battery_low", ("rd", "Rear derailleur", "low"))
    rc.ant_event(None, "calibration", (True, 312, True))
    rc.ant_event(None, "calibration", (False, None, None))
    assert sink.q == [(C.EV_REMOTE, "axs:f2", C.LONG),
                      (C.EV_NOTE, "Low battery", "Rear derailleur: low", "sensor_battery"),
                      (C.EV_NOTE, "Power meter zeroed", "Offset 312"),
                      (C.EV_NOTE, "Power meter zero failed", "")]


# ---- the app's input path -------------------------------------------------------

def frame(app):
    app.clock.advance(100)
    app.frame()


@pytest.fixture
def app(tmp_path):
    a = H.make_app(tmp_path, media=FakeMedia("Song", "Band"))
    H.settle(a)
    return a


@needs_gfx
def test_remote_pages_like_keys(app):
    n = len(app.pages)
    rc = app.controls
    rc.press("axs:f2", C.SINGLE)
    frame(app)
    assert app.page_index == 1
    rc.press("axs:f1", C.SINGLE)
    rc.press("axs:f1", C.SINGLE)
    frame(app)
    assert app.page_index == n - 1
    rc.set_action("axs:f3", C.SINGLE, "page_3")
    rc.press("axs:f3", C.SINGLE)
    frame(app)
    assert app.page_index == 2
    # in a menu, a remote's "next page" closes the menus and pages (decision 26,
    # superseding the menu part of 261228-003833-18)
    app.on_key(I.KEY_B, I.RAW_CLICK)
    frame(app)
    assert app.stack
    rc.press("axs:f2", C.SINGLE)
    frame(app)
    assert not app.stack and app.page_index == 3
    app.on_key(I.KEY_B, I.RAW_CLICK)
    frame(app)
    rc.press("axs:f3", C.SINGLE)                # page N closes the menus
    frame(app)
    assert not app.stack and app.page_index == 2


@needs_gfx
def test_remote_ride_backlight_media_dismiss(app):
    rc = app.controls
    rc.set_action("s", C.SINGLE, "start_pause")
    rc.set_action("l", C.SINGLE, "lap")
    rc.set_action("b", C.SINGLE, "backlight")
    rc.set_action("m", C.SINGLE, "music_next")
    rc.set_action("x", C.SINGLE, "dismiss")
    rc.press("s", C.SINGLE)
    frame(app)
    assert app.ride.state == "running"
    H.ride(app, 5, start=False)
    rc.press("l", C.SINGLE)
    frame(app)
    assert app.ride.laps_done == 1 and app.banner is not None
    rc.press("x", C.SINGLE)
    frame(app)
    assert app.banner is None
    rc.press("b", C.SINGLE)
    frame(app)
    assert not app.backlight_on
    rc.press("m", C.SINGLE)                     # a remote press wakes the backlight too
    frame(app)
    assert app.backlight_on and app.media.log[-1] == "next"
    rc.note("Low battery", "Rear derailleur: low")
    frame(app)
    assert app.banner is not None and app.banner.title == "Low battery"


@needs_gfx
def test_remote_zoom_on_map_page(tmp_path):
    from c706 import config
    pages = {"version": 1, "pages": [config.new_page("map"), config.new_page("data")]}
    a = H.make_app(tmp_path, pages=pages)
    H.settle(a)
    rc = a.controls
    rc.set_action("z", C.SINGLE, "zoom_in")
    rc.set_action("o", C.SINGLE, "zoom_out")
    z0 = a.page.zoom
    rc.press("z", C.SINGLE)
    frame(a)
    assert a.page.zoom == z0 + 1
    rc.press("o", C.SINGLE)
    rc.press("o", C.SINGLE)
    frame(a)
    assert a.page.zoom == z0 - 1
    a.next_page()
    rc.press("z", C.SINGLE)                     # not a map page: nothing
    frame(a)
    assert not hasattr(a.page, "zoom") or a.page.zoom == z0 - 1


@needs_gfx
def test_learn_screen_and_menus(app):
    from c706.ui import remote_menu as R
    app.push(R.axs_menu(app))
    frame(app)
    learn = R.LearnScreen(app)
    app.push(learn)
    frame(app)
    idx = app.page_index
    app.controls.press("axs:f2", C.SINGLE)
    frame(app)
    assert app.page_index == idx                # learn mode: no action
    assert learn.events == [("axs:f2", C.SINGLE)]
    assert any("Next page" in (v or "") for _, v in learn.rows)
    app.on_key(I.KEY_C, I.RAW_CLICK)            # assign the last button
    frame(app)
    bm = app.top()
    assert bm.title == "Function 2"
    bm.activate(2)                              # long press -> choice list
    frame(app)
    choice = app.top()
    lap_i = [i for i, a in enumerate(C.ACTIONS) if a[0] == "lap"][0]
    choice.activate(lap_i)
    assert app.controls.action_for("axs:f2", C.LONG) == "lap"
    app.pop()
    app.pop()
    frame(app)
    assert app.controls.learn is None           # left the learn screen
    app.push(R.buttons_menu(app))
    frame(app)
    labels = [it.label for it in app.top().items]
    assert "Function 2" in labels and labels[-1] == "Other buttons"
    app.push(R.axs_status(app))
    frame(app)
    app.push(R.power_menu(app))
    frame(app)
    assert app.top().items[0].label == "No power meter connected"


class FakeSensor:
    def __init__(self, dev_type, decoder):
        self.dev_type = dev_type
        self.num = 2002
        self.state = "connected"
        self.decoder = decoder


class FakeAnt:
    def __init__(self, sensors):
        self.sensors = sensors
        self.sent = []
        self.page_tap = None
        self.handlers = []

    def find(self, t):
        for s in self.sensors:
            if s.dev_type == t:
                return s
        return None

    def send_page(self, t, page):
        self.sent.append((t, bytes(page)))
        return True

    def add_event_handler(self, cb):
        self.handlers.append(cb)


@needs_gfx
def test_power_menu_zero_flow(app):
    from c706.devices import ant_profiles as prof
    from c706.ui import remote_menu as R
    d = prof.BikePower(lambda *a: None)
    d.manufacturer = 7
    fa = FakeAnt([FakeSensor(11, d)])
    app.ant = fa
    assert fa.handlers == [app.controls.ant_event]
    pm = R.power_menu(app)
    app.push(pm)
    frame(app)
    assert pm.items[0].label.startswith("ANT+ Quarq")
    zi = [i for i, it in enumerate(pm.items) if it.label == "Zero offset now"][0]
    pm.activate(zi)
    assert fa.sent == [(11, prof.BikePower.zero_request())]
    frame(app)
    assert pm.msg == "Zeroing"
    d.page(bytes.fromhex("01AC01FFFFFF3801"), app.clock.ticks_ms())
    frame(app)
    assert pm.msg == "Done"
    assert any(it.label == "Last offset" and it.value_text() == "312" for it in pm.items)
    assert any(it.label == "Auto zero" for it in pm.items)
    pm.activate(zi)
    app.clock.advance(R.CAL_TIMEOUT_MS + 100)
    app.frame()
    assert pm.msg == "No answer from the meter"


@needs_gfx
def test_power_menu_auto_zero_waits_for_the_meter_and_in_flight_zero(app):
    from c706.devices import ant_profiles as prof
    from c706.ui import remote_menu as R
    d = prof.BikePower(lambda *a: None)
    d.page(bytes.fromhex("0112010000000000"), app.clock.ticks_ms())   # auto zero supported, off
    assert d.auto_zero_supported and d.auto_zero is False
    sensor = FakeSensor(11, d)
    fa = FakeAnt([sensor])
    app.ant = fa
    pm = R.power_menu(app)
    app.push(pm)
    frame(app)
    az = [it for it in pm.items if it.label == "Auto zero"][0]
    az.put(True)
    assert fa.sent[-1] == (11, prof.BikePower.auto_zero_request(True))
    assert d.auto_zero is False and az.get() is False      # not until the meter says so
    assert pm.msg == "Auto zero on requested"
    d.page(bytes.fromhex("0112030000000000"), app.clock.ticks_ms())   # the meter reports on
    assert az.get() is True
    # a zero already in flight: the manager refuses the send
    sensor.cal_ms = app.clock.ticks_ms()
    fa.send_page = lambda t, page: False
    zi = [i for i, it in enumerate(pm.items) if it.label == "Zero offset now"][0]
    pm.activate(zi)
    assert pm.msg == "Zeroing already running"
    sensor.cal_ms = None
    pm.activate(zi)
    assert pm.msg == "Not connected"


class FakeBle:
    radio = "ble"
    kind = "power"
    state = "connected"
    id = "ble:aa"
    display_name = "Quarq 1234"


class FakeSensors:
    def __init__(self):
        self.calls = []

    def all(self):
        return [FakeBle()]

    async def calibrate(self, sid):
        self.calls.append(sid)
        return True, -12, "Offset -12"


@needs_gfx
def test_power_menu_ble_zero_uses_the_sensor_manager(app):
    import asyncio
    from c706.ui import remote_menu as R
    app.sensors = FakeSensors()
    pm = R.power_menu(app)

    async def body():
        app.push(pm)
        frame(app)
        assert pm.items[0].label == "Bluetooth Quarq 1234"
        pm.activate(1)
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        frame(app)
    asyncio.run(body())
    assert app.sensors.calls == ["ble:aa"] and pm.msg == "Done, Offset -12"


@needs_gfx
def test_capture_writes_changed_pages(app, tmp_path):
    fa = FakeAnt([])
    app.ant = fa
    path = app.start_capture()
    assert path and fa.page_tap is not None
    t = app.clock.ticks_ms()
    p1 = bytes.fromhex("0105FF26C2000000")
    fa.page_tap(34, p1, t)
    fa.page_tap(34, p1, t + 250)
    fa.page_tap(34, p1, t + 500)
    fa.page_tap(120, bytes(8), t + 600)         # not a captured type
    fa.page_tap(34, bytes.fromhex("0106FF27C2000000"), t + 750)
    app.capture.mark("button axs:f2 single")
    app.stop_capture()
    assert fa.page_tap is None
    with open(path) as f:
        lines = [ln for ln in f.read().splitlines() if not ln.startswith("# c706")]
    assert lines[0].endswith("34 01 05 ff 26 c2 00 00 00 0")
    assert lines[1].endswith("34 01 06 ff 27 c2 00 00 00 2")
    assert "mark button axs:f2 single" in lines[2]
    assert os.path.basename(path) == "ant-capture-000.txt"
