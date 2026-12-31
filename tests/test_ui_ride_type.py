# SPDX-License-Identifier: GPL-3.0-or-later
"""Ride types in the UI: Menu > Ride (the default, and the ride that is on),
the "Ride type" row of a ride's detail with the file rewritten under it, the
row in a sensor's detail, the question when an e-bike is paired, the e-bike
status icon, the banners, the page editor's E-bike fields. Goldens for the
new rows. Nothing here is asked at power-on or at the start of a ride."""


import pytest

import test_ui_helpers as H

if not H.HAVE_GFX:
    pytest.skip(H.GFX_ERROR, allow_module_level=True)

from c706 import input as I  # noqa: E402
from c706.record import fit, history, retype  # noqa: E402
from c706.telemetry import profile as P  # noqa: E402
from c706.ui import rides as R  # noqa: E402
from c706.ui import sensors_menu as SM  # noqa: E402
from c706.ui import settings as ST  # noqa: E402
from c706.ui.menu import ChoiceMenu  # noqa: E402
from c706.ui.pages import summary as S  # noqa: E402

import test_ride_merge as RM  # noqa: E402
import test_sensors_ui as SU  # noqa: E402
from test_ant_lev import LEV, page1, page3, page5  # noqa: E402
from test_ui_rides import key, open_list, shot, to_row  # noqa: E402

EB = "ant:20:4242:5"


def labels(m):
    return [it.label for it in m.items]


def choose(app, text):
    """In the choice list on top: D to the row `text`, then C."""
    m = app.top()
    assert isinstance(m, ChoiceMenu), m
    for _ in range(len(m.items) + 1):
        if m.items[m.sel].label == text:
            key(app, I.KEY_C)
            return
        key(app, I.KEY_D)
    raise AssertionError("no choice " + text)


# ---- nothing at power-on or at the start ------------------------------------------------------

def test_start_asks_nothing_and_the_first_press_starts_the_ride(tmp_path):
    app = H.make_app(tmp_path)
    H.settle(app)
    assert app.top() is app.page and app.popup is None and not app.stack
    key(app, I.KEY_C)                                    # start: one press, no list, no question
    assert app.ride.state == "running" and app.popup is None and not app.stack
    assert app.ride.types.type == "road" and app.ride.types.source == "default"


# ---- Menu > Ride ----------------------------------------------------------------------------------

def test_default_ride_type_in_the_ride_menu(tmp_path):
    app = H.make_app(tmp_path)
    app.push(ST.ride_menu(app))
    H.settle(app)
    m = app.top()
    assert labels(m)[:2] == ["Default ride type", "Auto pause"] and "This ride" not in labels(m)
    assert m.items[0].value_text() == "Road"
    shot(app, "menu_ride_default_type")
    key(app, I.KEY_C)
    c = app.top()
    assert isinstance(c, ChoiceMenu) and c.title == "Default ride type"
    assert labels(c) == ["Road", "Gravel", "Mountain bike", "E-bike", "E-mountain bike", "Indoor"]
    shot(app, "menu_ride_type_choice")
    choose(app, "Gravel")
    assert app.top() is m and app.profile.ride_type == "gravel"
    assert m.items[0].value_text() == "Gravel"
    # saved with the profile, and the next ride starts as that
    assert P.Profile.load(P.profile_path(app.root)).ride_type == "gravel"
    app.close_menus()
    app.ride.start()
    assert app.ride.types.type == "gravel"


def test_this_ride_row_while_a_ride_is_on(tmp_path):
    app = H.make_app(tmp_path)
    H.ride(app, 120)
    app.push(ST.ride_menu(app))
    H.settle(app)
    m = app.top()
    assert labels(m)[:3] == ["This ride", "Default ride type", "Auto pause"]
    assert m.items[0].value_text() == "Road"
    shot(app, "menu_ride_this_ride")
    key(app, I.KEY_C)
    choose(app, "Mountain bike")
    assert app.ride.types.type == "mtb" and app.ride.types.source == "rider"
    assert app.profile.ride_type == "road"               # the default is not touched
    assert app.banner is not None and app.banner.title == "Ride type"
    assert m.items[0].value_text() == "Mountain bike"
    app.close_menus()
    H.ride(app, 30)
    app.finish_ride(True)
    s = app.top()
    assert isinstance(s, S.SummaryScreen) and s.summary["type"] == "mtb"
    assert fit.file_type(app.recorder.last_path) == (2, 8)
    # the heading names the type
    assert "MTB" in S.head_texts(app, s.summary)[1]
    shot(app, "ride_summary_type")


# ---- a sensor sets the type ------------------------------------------------------------------------

def test_a_paired_sensor_sets_the_type_with_one_quiet_banner(tmp_path):
    app = H.make_app(tmp_path)
    app.ride.votes = lambda: [(EB, "emtb", True)]
    H.ride(app, 25)
    app.frame()
    assert app.ride.types.type == "road" and app.popup is None
    if app.banner is not None:
        app.close_popup(app.banner)                      # "Ride started"
    H.ride(app, 10)
    app.frame()
    assert app.ride.types.type == "emtb" and app.ride.types.source == "sensor"
    b = app.banner
    assert b is not None and (b.title, b.line1) == ("Ride type", "E-mountain bike")
    assert app.popup is None and not app.stack           # a banner, never a question
    app.close_popup(b)
    H.ride(app, 120)
    app.frame()
    assert app.banner is None                            # said once
    app.finish_ride(True)
    assert fit.file_type(app.recorder.last_path) == (2, 47)


def test_e_bike_battery_low_banner(tmp_path):
    app = H.make_app(tmp_path)
    H.ride(app, 5)
    if app.banner is not None:
        app.close_popup(app.banner)

    def poll(v):
        app.tel.put("ebike_battery", v)
        app.clock.advance(1100)
        app.frame()
        b = app.banner
        if b is not None and b.key == "ebike_bat":
            app.close_popup(b)
            return b.title
        return None

    assert poll(60) is None and poll(21) is None
    assert poll(20) == "E-bike battery 20 %"
    assert poll(19) is None and poll(15) is None         # once per step
    assert poll(10) == "E-bike battery 10 %"
    assert poll(4) is None
    assert poll(27) is None                              # charged past 20 % + 5
    assert poll(18) == "E-bike battery 18 %"
    app.settings.set("alert_sensors", False)
    assert poll(9) is None


# ---- Menu > Rides > a ride ---------------------------------------------------------------------------

def rides_app(tmp_path, n=2):
    from c706.app import App
    root = str(tmp_path)
    ids = [RM.whole(root, RM.T0 - 86400 * (n - 1 - i), 900, lap_at=300) for i in range(n)]
    h = history.History(root)
    h.hold()
    h.catch_up(5000)
    h.unhold()
    app = App(H.FakeHal(root, utc=RM.T0 + 7200))
    return app, ids


def run_job(app, d, limit=400):
    n = 0
    while d.job is not None:
        app.clock.advance(40)
        app.frame()
        n += 1
        assert n < limit
    return n


def test_ride_type_row_in_the_ride_detail(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "TYPE_STEP_MS", 0)            # one step of the rewrite per frame
    app, ids = rides_app(tmp_path)
    rid = ids[-1]
    m = open_list(app)
    assert m.items[m.sel].rid == rid
    key(app, I.KEY_C)
    d = app.top()
    assert isinstance(d, R.RideDetail)
    lab = labels(d)
    assert lab.index("Ride type") == lab.index("Delete ride") - 1
    assert d.items[d.sel].label != "Ride type"           # C still opens the first graph row
    to_row(app, d, "Ride type")
    assert d.items[d.sel].value_text() == "Road"
    shot(app, "rides_detail_type")
    key(app, I.KEY_C)
    c = app.top()
    assert isinstance(c, ChoiceMenu) and c.title == "Ride type" and c.items[c.sel].label == "Road"
    shot(app, "rides_type_choice")
    choose(app, "E-mountain bike")
    assert app.top() is d and d.job is not None
    lab = labels(d)
    assert "Delete ride" not in lab                      # nothing else acts on the file meanwhile
    it = d.items[lab.index("Ride type")]
    assert not it.selectable() and it.value_text().startswith("Changing ")
    frames = run_job(app, d)
    assert frames >= 10 and d.job is None                # in pieces, between frames
    assert d.s["type"] == "emtb" and "Delete ride" in labels(d)
    assert app.banner is not None and (app.banner.title, app.banner.line1) == \
        ("Ride type changed", "E-mountain bike")
    p = RM.path(app.root, rid)
    assert fit.file_type(p) == (2, 47) and fit.check(p) == (900, 1)
    assert app.history.find(rid)["type"] == "emtb"
    to_row(app, d, "Ride type")
    assert d.items[d.sel].value_text() == "E-mountain bike"
    assert "E-MTB" in S.head_texts(app, d.s)[1]
    app.close_popup(app.banner)
    shot(app, "rides_detail_type_changed")
    # back in the list the row is marked as an e-bike ride
    key(app, I.KEY_A)
    H.settle(app)
    assert app.top() is m and m.items[m.sel].ride["type"] == "emtb"
    key(app, I.KEY_D)                                    # the mark on an unselected row
    shot(app, "rides_list_types")


def test_the_same_type_again_does_nothing(tmp_path):
    app, ids = rides_app(tmp_path, 1)
    open_list(app)
    key(app, I.KEY_C)
    d = app.top()
    to_row(app, d, "Ride type")
    before = open(RM.path(app.root, ids[0]), "rb").read()
    key(app, I.KEY_C)
    choose(app, "Road")
    assert d.job is None and app.banner is None
    assert open(RM.path(app.root, ids[0]), "rb").read() == before


def test_progress_is_shown_and_leaving_cancels_before_the_swap(tmp_path, monkeypatch):
    monkeypatch.setattr(R, "TYPE_STEP_MS", 0)
    app, ids = rides_app(tmp_path, 1)
    rid = ids[0]
    open_list(app)
    key(app, I.KEY_C)
    d = app.top()
    to_row(app, d, "Ride type")
    key(app, I.KEY_C)
    choose(app, "Gravel")
    j = d.job
    assert j is not None
    for _ in range(5):                                   # half way through the copy
        app.clock.advance(40)
        app.frame()
    assert d.job is j and j.state in (retype.COPY, retype.CHECK) and 0 < d.pct < 100
    assert d.keep_open                                   # no menu timeout while it runs
    shot(app, "rides_detail_type_progress")
    assert rid + ".fit.new" in RM.names(app.root)
    key(app, I.KEY_A)                                    # back to the list
    assert d.job is None and j.error == "Cancelled"
    assert rid + ".fit.new" not in RM.names(app.root)
    assert fit.file_type(RM.path(app.root, rid)) == (2, 7) and app.banner is None


def test_a_refused_change_says_why(tmp_path):
    app, ids = rides_app(tmp_path, 1)
    open_list(app)
    key(app, I.KEY_C)
    d = app.top()
    to_row(app, d, "Ride type")
    p = RM.path(app.root, ids[0])
    b = bytearray(open(p, "rb").read())
    b[len(b) // 2] ^= 1
    open(p, "wb").write(b)
    key(app, I.KEY_C)
    choose(app, "Gravel")
    run_job(app, d)
    assert app.banner.title == "Ride type not changed"
    assert app.banner.line1.startswith("The ride file is damaged")
    assert d.s["type"] == "road"


def test_a_connected_phone_hears_of_the_change(tmp_path):
    app, ids = rides_app(tmp_path, 1)

    class Eng:
        def __init__(self, root):
            from c706.link.store import RideStore
            self._st = RideStore(root)
            self.changed = []
            self.sessions = []

        def store(self):
            return self._st

        def ride_changed(self, rid):
            self.changed.append(rid)

    app.link_engine = Eng(app.root)
    open_list(app)
    key(app, I.KEY_C)
    d = app.top()
    to_row(app, d, "Ride type")
    key(app, I.KEY_C)
    choose(app, "Indoor")
    run_job(app, d)
    assert app.link_engine.changed == [ids[0]]
    assert app.link_engine.store().rows()[0][0]["type"] == "indoor"


def test_untyped_ride_shows_not_set_and_the_saved_summary_has_no_type_row(tmp_path):
    import test_ui_rides as UR
    app = UR.make(tmp_path)
    open_list(app)
    key(app, I.KEY_C)
    d = app.top()
    to_row(app, d, "Ride type")
    assert d.items[d.sel].value_text() == "Not set"
    s = S.summary_items(app, UR.RIDES[0])
    assert "Ride type" not in [it.label for it in s]


# ---- sensors -----------------------------------------------------------------------------------------

def test_sensor_detail_ride_type_row(tmp_path):
    app = SU.make(tmp_path)
    sm = app.sensors
    pid = "ble:c7:06:b1:e0:00:02"
    app.push(SM.DetailMenu(app, pid))
    H.settle(app)
    d = app.top()
    lab = labels(d)
    assert "Ride type" in lab and lab.index("Ride type") < lab.index("Name")
    it = d.items[lab.index("Ride type")]
    assert it.value_text() == "Not set"
    d.sel = lab.index("Ride type")
    key(app, I.KEY_C)
    c = app.top()
    assert labels(c) == ["Not set", "Road", "Gravel", "Mountain bike", "E-bike",
                         "E-mountain bike", "Indoor"]
    shot(app, "sensors_ride_type_choice")
    choose(app, "E-mountain bike")
    assert sm.sensor(pid).ride_type == "emtb"
    assert d.items[labels(d).index("Ride type")].value_text() == "E-mountain bike"
    shot(app, "sensors_detail_ride_type")
    # a heart-rate strap moves between bikes: no such row
    app.pop()
    app.push(SM.DetailMenu(app, "ble:c7:06:b1:e0:00:01"))
    H.settle(app)
    assert "Ride type" not in labels(app.top())
    # the power meter now votes while it is connected, and says so once ridden
    assert sm.ride_votes() == [(pid, "emtb", False)]
    sm.arb.put(sm.sensor(pid).src, "power", 180, 3)
    assert sm.ride_votes() == [(pid, "emtb", True)]
    # back to "Not set"
    assert sm.set_ride_type(pid, "") and sm.sensor(pid).ride_type is None
    assert sm.ride_votes() == ()


def test_pairing_an_e_bike_asks_once_which_kind(tmp_path):
    app = SU.make(tmp_path)
    sm = app.sensors
    am = sm.ant
    from c706.devices import ant
    am.scan_results.append(ant.ScanResult(LEV, 4242, 5, -48))
    app.push(SM.SearchMenu(app))
    H.settle(app)
    m = app.top()
    i = [k for k in range(len(m.items)) if m.items[k].label == "E-bike 4242"][0]
    assert m.items[i].sub().startswith("E-bike \u00b7 ANT+")
    m.sel = i
    key(app, I.KEY_C)
    c = app.top()
    assert isinstance(c, ChoiceMenu) and c.title == "This e-bike is"
    assert labels(c) == ["E-bike", "E-mountain bike"]
    assert c.items[c.sel].label == "E-bike"              # the default ride type is Road
    shot(app, "sensors_ebike_which")
    choose(app, "E-mountain bike")
    assert sm.sensor(EB).ride_type == "emtb" and not isinstance(app.top(), ChoiceMenu)
    # its detail: the two e-bike types only
    app.push(SM.DetailMenu(app, EB))
    H.settle(app)
    d = app.top()
    d.sel = labels(d).index("Ride type")
    key(app, I.KEY_C)
    assert labels(app.top()) == ["E-bike", "E-mountain bike"]
    key(app, I.KEY_A)
    # backing out of the question at pairing keeps the suggestion
    app.close_menus()
    app.profile.ride_type = "mtb"
    am.scan_results.append(ant.ScanResult(LEV, 777, 5, -60))
    sm.forget(EB)
    app.push(SM.SearchMenu(app))
    H.settle(app)
    m = app.top()
    m.sel = [k for k in range(len(m.items)) if m.items[k].label == "E-bike 777"][0]
    key(app, I.KEY_C)
    assert app.top().items[app.top().sel].label == "E-mountain bike"
    key(app, I.KEY_A)
    assert sm.sensor("ant:20:777:5").ride_type == "emtb"


def test_a_full_sensor_list_says_so(tmp_path):
    app = SU.make(tmp_path)
    sm = app.sensors
    sm.pair = lambda sid: False
    app.push(SM.SearchMenu(app))
    H.settle(app)
    key(app, I.KEY_C)
    assert app.banner is not None and app.banner.title == "Sensor not paired"


def ebike_app(tmp_path, soc=64):
    app = SU.make(tmp_path)
    sm = app.sensors
    am = sm.ant
    am.pair(LEV, 4242, 5)
    am.pump()
    link = am.link
    from c706.devices import nrf

    def rx(payload, cmd=0x01):
        link.feed(nrf.build_frame(4, cmd, payload))
    rx(bytes((0x17, LEV, 4242 & 0xFF, 4242 >> 8, 5, 3, 0xFF, 0xFF)))
    for p in (page1(kmh10=231, assist=4), page3(soc, assist=4, pct=52, kmh10=231), page5(3)):
        rx(p, cmd=LEV)
    return app


def test_status_bar_e_bike_icon_goldens(tmp_path):
    from c706.ui import statusbar as SB
    app = ebike_app(tmp_path / "a")
    code = SB.sensor_code(app.sensors.summary())
    assert (code >> (3 * SB.G_EBIKE)) & 7 == SB.S_UP
    assert SB.ORDER.index(SB.G_EBIKE) < SB.ORDER.index(SB.G_SPEED)
    H.ride(app, 3, start=False)
    shot(app, "status_ebike")
    low = ebike_app(tmp_path / "b", soc=12)
    code = SB.sensor_code(low.sensors.summary())
    assert (code >> (3 * SB.G_EBIKE)) & 7 == SB.S_UP | SB.S_LOW
    H.ride(low, 3, start=False)
    shot(low, "status_ebike_low")


def test_e_bike_icon_is_in_the_16_px_box(tmp_path):
    """Decision 141: every status icon is drawn in its 16 x 16 box."""
    from c706.ui import draw
    app = H.make_app(tmp_path)
    surf = app.hal.display.surface
    surf.fill_rect(0, 0, 64, 64, 0)
    draw.ebike(surf, 20, 20, 0xFFFF, 0xFFFF)
    img = H.to_image(surf).crop((0, 0, 64, 64))
    box = img.getbbox()
    assert box is not None
    assert box[0] >= 20 and box[1] >= 20 and box[2] <= 36 and box[3] <= 36
    assert box[3] - box[1] >= 15 and box[2] - box[0] >= 15


def test_e_bike_detail_golden(tmp_path):
    app = ebike_app(tmp_path)
    app.push(SM.DetailMenu(app, EB))
    shot(app, "sensors_detail_ebike")
    d = app.top()
    rows = dict((it.label, it.value_text()) for it in d.items if it.value is not None)
    assert rows["Battery"] == "64 %" and rows["Assist"] == "2/3" and rows["Motor share"] == "52 %"


# ---- page editor ----------------------------------------------------------------------------------------

def test_e_bike_fields_are_a_category_of_their_own(tmp_path):
    from c706.telemetry.sources import CATEGORIES, SOURCES
    assert "E-bike" in CATEGORIES
    ids = [s.id for s in SOURCES.category("E-bike")]
    assert ids == ["ebike_battery", "ebike_mode", "ebike_range", "ebike_assist_pct",
                   "ebike_motor_power", "ebike_speed", "ebike_odo"]
    app = H.make_app(tmp_path)
    tel = app.tel
    assert SOURCES["ebike_battery"].format(tel, app.ride)[0] == "--"
    tel.put("ebike_battery", 76)
    tel.put("ebike_mode", (4, 2, 3))
    tel.put("ebike_range", 41000)
    tel.put("ebike_assist_pct", 50)
    tel.put("power", 150)
    tel.put("ebike_speed", 6.0)
    tel.put("ebike_odo", 1234560)
    got = dict((i, SOURCES[i].format(tel, app.ride, None, app.profile)) for i in ids)
    assert got["ebike_battery"] == ("76", "%") and got["ebike_mode"][0] == "2/3"
    assert got["ebike_range"] == ("41.00", "km") and got["ebike_assist_pct"] == ("50", "%")
    assert got["ebike_motor_power"] == ("150", "W")       # half of the total is the motor's
    assert got["ebike_speed"] == ("21.6", "km/h") and got["ebike_odo"][0].startswith("1234")
    tel.put("ebike_mode", (0, 0, 3))
    assert SOURCES["ebike_mode"].format(tel, app.ride)[0] == "Off"
    tel.put("ebike_mode", (5, 0, 0))
    assert SOURCES["ebike_mode"].format(tel, app.ride)[0] == "5"
    tel.put("ebike_assist_pct", 100)
    assert SOURCES["ebike_motor_power"].read(tel, app.ride) is None
    # a page with them, as the page editor would save it
    pages = {"version": 1, "pages": [{"type": "data", "layout": "4", "fields": [
        {"src": "ebike_battery"}, {"src": "ebike_mode"}, {"src": "ebike_range"},
        {"src": "ebike_motor_power"}]}]}
    app2 = H.make_app(tmp_path / "p", pages=pages)
    for k, v in (("ebike_battery", 76), ("ebike_mode", (4, 2, 3)), ("ebike_range", 41000),
                 ("ebike_assist_pct", 50), ("power", 150)):
        app2.tel.put(k, v)
    H.settle(app2)
    for k, v in (("ebike_battery", 76), ("ebike_mode", (4, 2, 3)), ("ebike_range", 41000),
                 ("ebike_assist_pct", 50), ("power", 150)):
        app2.tel.put(k, v)
    H.settle(app2)
    H.check_golden("page_ebike_fields", app2.hal.display.surface)


def test_pairing_a_second_ant_sensor_of_a_kind_says_what_it_replaces(tmp_path):
    """The radio has one channel per device type and one ANT+ sensor of a
    kind is paired at a time (c706.devices.ant.pair): the rider is told."""
    from c706.devices import ant
    app = SU.make(tmp_path)
    sm = app.sensors
    assert [x["name"] for x in sm.paired() if x["radio"] == "ANT+"] == ["Heart rate 6898"]
    sm.ant.scan_results.append(ant.ScanResult(120, 7000, 1, -40))
    app.push(SM.SearchMenu(app))
    H.settle(app)
    m = app.top()
    m.sel = [k for k in range(len(m.items)) if m.items[k].label == "Heart rate 7000"][0]
    key(app, I.KEY_C)
    assert (app.banner.title, app.banner.line1) == ("Sensor paired",
                                                    "Heart rate 7000 replaces Heart rate 6898")
    assert [x["name"] for x in sm.paired() if x["radio"] == "ANT+"] == ["Heart rate 7000"]
