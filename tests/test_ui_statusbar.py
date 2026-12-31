# SPDX-License-Identifier: GPL-3.0-or-later
"""The status bar (c706.ui.statusbar): the battery as a number or as the gauge
(setting battery_show, decision 140), with charging, low and unknown states;
the icons' common box and even spacing (decision 141); no page dots
(decision 139); the golden strip of the battery states."""

import json
from array import array

import pytest

import test_ui_helpers as H
from c706 import config
from c706 import input as I
from c706.ui import draw
from c706.ui import statusbar as SB

need_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)

CY = 16                 # the bar's middle row
BOX_Y = CY - draw.ICON // 2


# ---------------------------------------------------------------- setting

def test_setting_default_and_validation():
    s = config.Settings(None)
    assert s.get("battery_show") == "percent"
    for board in ("sim", "test", "c706", None):
        assert config.settings_defaults(board)["battery_show"] == "percent"
    assert config.SETTINGS_CHOICES["battery_show"] == ("percent", "icon")
    for bad in ("both", "Icon", "", 1, True, None):
        assert config.Settings(None, {"battery_show": bad}).get("battery_show") == "percent"
    assert config.Settings(None, {"battery_show": "icon"}).get("battery_show") == "icon"


def test_setting_persists_only_when_changed(tmp_path):
    root = str(tmp_path)
    s = config.Settings(root)
    s.save()
    assert json.loads(open(config.settings_path(root)).read()) == {}
    s.set("battery_show", "icon")
    s.save()
    assert json.loads(open(config.settings_path(root)).read()) == {"battery_show": "icon"}
    assert config.Settings.load(root).get("battery_show") == "icon"
    s.set("battery_show", "percent")
    s.save()
    assert json.loads(open(config.settings_path(root)).read()) == {}


# ---------------------------------------------------------------- helpers

class Sensors:
    """A sensor list for the bar (SensorManager.summary())."""

    def __init__(self, *kinds, state="connected"):
        self.lst = [{"kind": k, "state": state, "low": False} for k in kinds]

    def summary(self):
        return {"sensors": self.lst}


def make(tmp_path, mode=None, batt=87, charging=False, sensors=("power", "hr"), phone=True,
         riding=True, theme=None):
    st = {"battery_show": mode} if mode else None
    app = H.make_app(tmp_path, theme=theme, settings=st)
    for p in app.pages:
        if p.kind == "map":
            p.view = None
            p._view_tried = True
    if sensors is not None:
        app.sensors = Sensors(*sensors)
    app.media.state.connected = phone
    H.ride(app, 30, start=riding)
    feed(app, batt, charging)
    return app


def feed(app, batt, charging):
    H.ride(app, 3, start=False)          # puts battery 87: overwrite it after
    app.tel.put("battery", batt)
    app.tel.put("charging", True if charging else None)
    app.status._sens_ms = None
    H.settle(app)


class Rec:
    """A surface that logs the calls made on it and passes them on."""

    def __init__(self, surf):
        self._s = surf
        self.calls = []

    def __getattr__(self, name):
        f = getattr(self._s, name)

        def call(*a, **kw):
            self.calls.append((name,) + tuple(tuple(x) if isinstance(x, array) else x for x in a))
            return f(*a, **kw)
        return call

    def of(self, name):
        return [c for c in self.calls if c[0] == name]


def redraw(app):
    """Draw the bar again through a recording surface."""
    rec = Rec(app.hal.display.surface)
    bar = app.status
    bar.draw(rec, bar._ride, bar._icons, bar._batt)
    return rec


def texts(rec):
    return [(c[2], c[3], c[5]) for c in rec.of("text")]      # (string, x, colour)


def ink_box(surf, x0, y0, x1, y1, bg):
    """(x, y, w, h) of the pixels in the window that clearly differ from bg
    (anti-aliased fringes fainter than a fifth do not count)."""
    def far(p):
        return abs(((p >> 11) & 31) - ((bg >> 11) & 31)) > 6 or \
            abs(((p >> 5) & 63) - ((bg >> 5) & 63)) > 12 or abs((p & 31) - (bg & 31)) > 6
    xs = []
    ys = []
    for y in range(y0, y1):
        for x in range(x0, x1):
            if far(surf.pixel(x, y)):
                xs.append(x)
                ys.append(y)
    if not xs:
        return None
    return min(xs), min(ys), max(xs) - min(xs) + 1, max(ys) - min(ys) + 1


# ---------------------------------------------------------------- battery: percentage

@need_gfx
def test_percent_is_the_default_number_with_the_small_mark(tmp_path):
    app = make(tmp_path)
    th = app.theme
    assert not app.status._icons & SB.I_GAUGE
    rec = redraw(app)
    t = texts(rec)
    assert t[0][0] == "10:00" or ":" in t[0][0]
    assert len(t) == 2 and t[1][0] == "87%" and t[1][2] == th.bar_fg
    # the mark: an upright battery 8 x 14 at the right margin, in the text colour
    fills = [c for c in rec.of("fill_rect") if c[5] == th.bar_fg]
    assert ("fill_rect", 304, CY - 5, 8, 12, th.bar_fg) in fills      # body
    assert ("fill_rect", 306, CY - 7, 4, 2, th.bar_fg) in fills       # terminal
    # the number ends 4 px before the mark
    w = app.fonts.cap.measure("87%")
    assert t[1][1] == 304 - 4 - w
    # no gauge: no outlined rectangle is drawn at all
    assert rec.of("rect") == []
    # the mark is a label, not a gauge: the same at any level
    surf = app.hal.display.surface
    mark = [surf.pixel(x, y) for y in range(CY - 7, CY + 7) for x in range(304, 312)]
    feed(app, 31, False)
    assert [surf.pixel(x, y) for y in range(CY - 7, CY + 7) for x in range(304, 312)] == mark
    assert texts(redraw(app))[1][0] == "31%"


@need_gfx
@pytest.mark.parametrize("pct,low", [(100, False), (16, False), (15, True), (12, True), (0, True)])
def test_percent_low_takes_the_warning_colour(tmp_path, pct, low):
    app = make(tmp_path, batt=pct)
    th = app.theme
    assert draw.BATT_LOW == 15
    col = th.bad if low else th.bar_fg
    rec = redraw(app)
    assert texts(rec)[1] == ("%d%%" % pct, 304 - 4 - app.fonts.cap.measure("%d%%" % pct), col)
    assert ("fill_rect", 304, CY - 5, 8, 12, col) in rec.of("fill_rect")
    assert ("fill_rect", 306, CY - 7, 4, 2, col) in rec.of("fill_rect")


@need_gfx
@pytest.mark.parametrize("pct", [100, 12])
def test_percent_charging_puts_a_bolt_before_the_number(tmp_path, pct):
    app = make(tmp_path, batt=pct, charging=True, sensors=None)
    th = app.theme
    assert app.status._icons & SB.I_CHARGING
    rec = redraw(app)
    s = "%d%%" % pct
    tx = 304 - 4 - app.fonts.cap.measure(s)
    assert texts(rec)[1] == (s, tx, th.bad if pct <= 15 else th.bar_fg)
    # the charging bolt: white, 14 px high, left of the number and clear of it
    bolts = [c for c in rec.of("fill_poly") if len(c[1]) == 16 and c[2] == th.bar_fg]
    assert len(bolts) == 1
    xs = bolts[0][1][0::2]
    ys = bolts[0][1][1::2]
    assert max(xs) <= tx - 2 and min(xs) >= tx - 15
    assert min(ys) == CY - 7 and max(ys) == CY + 7
    # without charging there is no white bolt
    feed(app, pct, False)
    rec = redraw(app)
    assert [c for c in rec.of("fill_poly") if len(c[1]) == 16 and c[2] == th.bar_fg] == []
    # the pin moved right by the bolt's room
    assert not app.status._icons & SB.I_CHARGING


@need_gfx
def test_percent_unknown_level(tmp_path):
    app = make(tmp_path, batt=None)
    th = app.theme
    assert app.status._batt == -1
    rec = redraw(app)
    assert texts(rec)[1] == ("--", 304 - 4 - app.fonts.cap.measure("--"), th.bar_muted)
    assert ("fill_rect", 304, CY - 5, 8, 12, th.bar_muted) in rec.of("fill_rect")
    assert rec.of("rect") == []
    # unknown and charging: the bolt still shows
    feed(app, None, True)
    rec = redraw(app)
    assert texts(rec)[1][0] == "--"
    assert len([c for c in rec.of("fill_poly") if len(c[1]) == 16 and c[2] == th.bar_fg]) == 1
    # a reading arrives
    feed(app, 55, False)
    assert texts(redraw(app))[1][0] == "55%"


# ---------------------------------------------------------------- battery: gauge

@need_gfx
def test_icon_mode_is_the_gauge_alone(tmp_path):
    app = make(tmp_path, mode="icon")
    th = app.theme
    assert app.status._icons & SB.I_GAUGE
    rec = redraw(app)
    assert len(texts(rec)) == 1, "no number: only the clock is text"
    # the gauge as before: 23 x 13 outline and terminal at the right margin
    assert rec.of("rect") == [("rect", 286, CY - 6, 23, 13, th.bar_fg, 2)]
    assert ("fill_rect", 309, CY - 2, 3, 5, th.bar_fg) in rec.of("fill_rect")
    # its fill follows the level
    assert ("fill_rect", 289, CY - 3, 17 * 87 // 100, 7, th.bar_fg) in rec.of("fill_rect")
    feed(app, 40, False)
    rec = redraw(app)
    assert ("fill_rect", 289, CY - 3, 17 * 40 // 100, 7, th.bar_fg) in rec.of("fill_rect")
    assert len(texts(rec)) == 1


@need_gfx
def test_icon_mode_low_charging_and_unknown(tmp_path):
    app = make(tmp_path, mode="icon", batt=12, sensors=None)
    th = app.theme
    rec = redraw(app)
    assert ("fill_rect", 289, CY - 3, 17 * 12 // 100, 7, th.bad) in rec.of("fill_rect")
    assert rec.of("rect") == [("rect", 286, CY - 6, 23, 13, th.bar_fg, 2)]   # outline stays white
    assert [c for c in rec.of("fill_poly") if len(c[1]) == 16 and c[2] == th.bar_fg] == []
    # charging: the bolt to the left of the body, 2 px clear of it
    feed(app, 12, True)
    rec = redraw(app)
    bolts = [c for c in rec.of("fill_poly") if len(c[1]) == 16 and c[2] == th.bar_fg]
    assert len(bolts) == 1
    xs = bolts[0][1][0::2]
    assert max(xs) <= 286 - 2 and min(xs) >= 286 - 14
    assert len(texts(rec)) == 1
    # unknown: the empty outline
    feed(app, None, False)
    rec = redraw(app)
    assert rec.of("rect") == [("rect", 286, CY - 6, 23, 13, th.bar_fg, 2)]
    inner = [c for c in rec.of("fill_rect") if c[1] == 289 and c[2] == CY - 3]
    assert inner == [] and len(texts(rec)) == 1


@need_gfx
def test_display_menu_switches_the_bar(tmp_path):
    app = make(tmp_path)
    app.ride.stop()
    app.open_menu()
    m = app.top()
    m.activate([it.label for it in m.items].index("Display"))
    d = app.top()
    labels = [it.label for it in d.items]
    assert "Battery" in labels and labels.index("Battery") == labels.index("Radar") + 1
    it = d.items[labels.index("Battery")]
    assert it.value_text() == "Percentage"
    d.activate(labels.index("Battery"))
    ch = app.top()
    assert [o for o in ch.item.options] == [("percent", "Percentage"), ("icon", "Icon")]
    disp = app.hal.display
    del disp.flushes[:]
    ch.activate(1)
    assert app.top() is d and app.settings.get("battery_show") == "icon"
    assert it.value_text() == "Icon"
    assert json.loads(open(config.settings_path(str(tmp_path))).read())["battery_show"] == "icon"
    # the bar is drawn again on the next poll frame, in the menu too
    H.settle(app)
    assert (0, 0, 320, 32) in disp.flushes
    assert app.status._icons & SB.I_GAUGE and len(texts(redraw(app))) == 1
    # and back
    app.set_setting("battery_show", "percent")
    H.settle(app)
    assert not app.status._icons & SB.I_GAUGE and len(texts(redraw(app))) == 2
    # a new app reads the setting back
    app.set_setting("battery_show", "icon")
    app2 = H.make_app(tmp_path)
    H.settle(app2)
    assert app2.status._icons & SB.I_GAUGE


# ---------------------------------------------------------------- icons: one box

ICONS = {
    "heart": lambda s, x, y, c: draw.heart(s, x, y, c),
    "bolt": lambda s, x, y, c: draw.bolt(s, x, y, draw.ICON, c),
    "bluetooth": lambda s, x, y, c: draw.ble(s, x, y, c),
    "pin": lambda s, x, y, c: draw.gnss(s, x, y, c, True, c, 0),
    "pin_searching": lambda s, x, y, c: draw.gnss(s, x, y, c, False, c, 0),
    "padlock": lambda s, x, y, c: draw.padlock(s, x, y, c),
}
ROUND = {
    "crank": lambda s, x, y, c: draw.cadence(s, x + 8, y + 8, 7, c),
    "cog": lambda s, x, y, c: draw.cog(s, x + 8, y + 8, 7, c, 0),
    "ring": lambda s, x, y, c: s.circle(x + 8, y + 8, 7, c, False),
    "dot": lambda s, x, y, c: draw.rec_dot(s, x + 8, y + 8, 7, c),
}


def icon_ink(fn):
    import gfx
    s = gfx.Surface(48, 48)
    s.fill(0)
    fn(s, 16, 16, 0xFFFF)
    b = ink_box(s, 0, 0, 48, 48, 0)
    return b[0] - 16, b[1] - 16, b[2], b[3]


@need_gfx
def test_connectivity_icons_have_the_same_box():
    assert draw.ICON == 16
    boxes = {k: icon_ink(ICONS[k]) for k in ICONS}
    for k in boxes:
        x, y, w, h = boxes[k]
        # each lies in the 16 x 16 box and is exactly as high as it
        assert y == 0 and h == draw.ICON, (k, boxes[k])
        assert x >= 0 and x + w <= draw.ICON, (k, boxes[k])
        # centred in it to a pixel, and none is a sliver or fills the box
        assert abs((x + x + w) - draw.ICON) <= 2, (k, boxes[k])
        assert 11 <= w <= 15, (k, boxes[k])
    # the four the owner named: one height
    assert {boxes[k][3] for k in ("bluetooth", "bolt", "heart", "pin")} == {16}
    # the pin is the same shape with and without a fix (the hole is inside it)
    assert boxes["pin"] == boxes["pin_searching"]


@need_gfx
def test_round_status_marks_share_a_size():
    boxes = {k: icon_ink(ROUND[k]) for k in ROUND}
    for k in boxes:
        assert boxes[k] == (1, 1, 15, 15), (k, boxes[k])


@need_gfx
def test_icons_sit_in_even_slots_on_one_line(tmp_path, monkeypatch):
    app = make(tmp_path, sensors=("power", "hr", "csc", "shifting"))
    assert app.touch_locked()            # riding and moving: the padlock shows too
    seen = []

    def spy(name, xi=1, yi=2, centre=False):
        real = getattr(draw, name)

        def f(*a, **kw):
            x, y = a[xi], a[yi]
            if centre:
                x -= 8
                y -= 8
            if name != "bolt" or a[3] == draw.ICON:      # not the charging bolt
                seen.append((name, x, y))
            return real(*a, **kw)
        monkeypatch.setattr(draw, name, f)
    for n in ("heart", "bolt", "ble", "gnss", "padlock"):
        spy(n)
    spy("cadence", centre=True)
    spy("cog", centre=True)
    redraw(app)
    # right to left: pin, phone, padlock, power, heart rate, crank, cog
    assert [s[0] for s in seen] == ["gnss", "ble", "padlock", "bolt", "heart", "cadence", "cog"]
    assert {s[2] for s in seen} == {BOX_Y}, "one line: every box at the same height"
    xs = [s[1] for s in seen]
    assert [xs[i] - xs[i + 1] for i in range(len(xs) - 1)] == [SB.PITCH] * 6, "evenly spaced"
    assert SB.PITCH - draw.ICON == 4
    # the boxes do not reach the number, and the columns between boxes are empty
    num_x = texts(redraw(app))[1][1]
    assert xs[0] + draw.ICON <= num_x - 4
    surf = app.hal.display.surface
    bg = app.theme.bar_bg
    for x in xs:
        for gx in range(x + draw.ICON, x + SB.PITCH):
            if gx >= num_x:
                continue
            for y in range(0, 26):       # (the low-battery bar sits below the icons)
                assert surf.pixel(gx, y) == bg, (gx, y)


@need_gfx
def test_icons_in_the_bar_are_the_same_height(tmp_path):
    """Measured on the drawn bar: bolt, heart, rune and pin each 16 px high
    on rows 8..23."""
    app = make(tmp_path, riding=False)   # no padlock: pin, phone, power, heart rate
    surf = app.hal.display.surface
    bg = app.theme.bar_bg
    num_x = texts(redraw(app))[1][1]
    x = num_x - 4 - SB.PITCH + 2
    for name in ("pin", "bluetooth", "bolt", "heart"):
        b = ink_box(surf, x, 0, x + draw.ICON, 32, bg)
        assert b is not None and b[1] == BOX_Y and b[3] == draw.ICON, (name, b)
        x -= SB.PITCH
    # nothing further left until the ride state: the page dots are gone
    assert ink_box(surf, 90, 0, x + draw.ICON, 32, bg) is None


@need_gfx
def test_ride_state_marks_are_15_px(tmp_path):
    app = make(tmp_path, riding=False)
    surf = app.hal.display.surface
    bg = app.theme.bar_bg
    x0 = 8 + app.fonts.bar.measure(app.status._clock) + 10
    assert ink_box(surf, x0 - 2, 0, x0 + 20, 32, bg) == (x0, CY - 7, 15, 15)    # the grey ring
    app.ride.start()
    feed(app, 87, False)
    assert ink_box(surf, x0 - 2, 0, x0 + 20, 32, bg) == (x0, CY - 7, 15, 15)    # the red dot
    assert surf.pixel(x0 + 7, CY) == app.theme.rec


@need_gfx
def test_sensor_icons_that_do_not_fit_are_left_out_leftmost_first(tmp_path, monkeypatch):
    app = make(tmp_path, batt=100, charging=True, sensors=("power", "hr", "csc", "shifting"))
    key = lambda k: app.on_key(k, I.RAW_CLICK)  # noqa: E731
    key(I.KEY_C)                         # paused: the wide pill
    H.settle(app)
    assert app.ride.state == "paused"
    monkeypatch.setattr(app, "recording_ok", lambda: False)      # and the struck ring
    monkeypatch.setattr(app, "touch_locked", lambda: True)       # and the padlock
    feed(app, 100, True)
    seen = []
    for n in ("cadence", "cog", "heart", "padlock", "ble", "gnss"):
        real = getattr(draw, n)
        monkeypatch.setattr(draw, n, lambda *a, _n=n, _r=real, **kw: (seen.append((_n, a[1])), _r(*a, **kw))[1])
    rec = redraw(app)
    names = [s[0] for s in seen]
    assert names[:3] == ["gnss", "ble", "padlock"]
    assert "cog" not in names, "the cog (leftmost) goes first"
    # whatever is drawn stays right of the ride state
    pill_end = max(c[1] + c[3] for c in rec.of("fill_rect") if c[5] == app.theme.warn and c[2] == 4)
    for n, x in seen:
        assert x - (8 if n in ("cadence", "cog") else 0) >= pill_end, (n, x)
    # with room (not paused) all four show again
    monkeypatch.setattr(app, "recording_ok", lambda: True)
    key(I.KEY_C)
    feed(app, 100, True)
    del seen[:]
    redraw(app)
    assert [s[0] for s in seen] == ["gnss", "ble", "padlock", "heart", "cadence", "cog"]


@need_gfx
def test_bar_does_not_follow_the_page(tmp_path):
    """The page position left the bar: a page change alters nothing in it."""
    app = make(tmp_path)
    surf = app.hal.display.surface
    bar = bytes(surf.buffer())[:320 * 32 * 2]
    for i in (1, 2, 3, 0):
        app.set_page(i)
        H.ride(app, 1, start=False)      # the channels stay fresh (the pin keeps its fix)
        H.settle(app, hint=True)
        assert bytes(surf.buffer())[:320 * 32 * 2] == bar
    assert not hasattr(app.status, "_page")


# ---------------------------------------------------------------- golden

@need_gfx
def test_golden_strip(tmp_path):
    """tests/golden/ui/status_battery.png: the bar in ten states, 36 px apart.
    Percentage: 87 % riding; 100 % charging before the start (sensors: cog,
    heart, bolt; phone); 12 %; 12 % charging; no reading; night 64 %.
    Icon: 87 %; 100 % charging; 12 %; no reading."""
    import gfx
    rows = (
        ("percent", 87, False, True, None),
        ("percent", 100, True, False, None),
        ("percent", 12, False, True, None),
        ("percent", 12, True, True, None),
        ("percent", None, False, False, None),
        ("percent", 64, False, True, "night"),
        ("icon", 87, False, True, None),
        ("icon", 100, True, False, None),
        ("icon", 12, False, True, None),
        ("icon", None, False, False, None),
    )
    out = gfx.Surface(320, 36 * len(rows) - 4)
    out.fill(0x7BEF)
    for i, (mode, batt, charging, riding, theme) in enumerate(rows):
        d = tmp_path / ("s%d" % i)
        d.mkdir()
        app = make(d, mode=mode, batt=batt, charging=charging, riding=riding, theme=theme,
                   sensors=("power", "hr", "shifting"))
        out.blit(app.hal.display.surface, 0, i * 36, 0, 0, 320, 32)
    H.check_golden("status_battery", out)
