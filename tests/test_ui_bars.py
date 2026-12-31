# SPDX-License-Identifier: GPL-3.0-or-later
"""HR and power bars (c706.ui.bars): settings, layout, values, partial
redraws, allocation, and golden images (day / night, both, HR only, power
only, missing sensors, a map page)."""

import os
import shutil
import tracemalloc

import pytest

import test_ui_helpers as H
from c706 import config
from c706.ui import bars as B
from c706.ui import layouts

needs_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)

BOTH = {"hr_bar": True, "power_bar": True}
PACK = os.path.join(H.HERE, "data", "maps", "oakham.c7m")


def fresh(app, seconds=2, sensors=True):
    H.ride(app, seconds, start=False, sensors=sensors)


def shot(app, name, page=None, sensors=True):
    if page is not None:
        app.set_page(page)
    fresh(app, sensors=sensors)
    H.settle(app)
    H.check_golden(name, app.hal.display.surface)


def no_map(app):
    for p in app.pages:
        if p.kind == "map":
            p.view = None
            p._view_tried = True


def riding(tmp_path, settings, theme=None, pages=None, seconds=1500):
    app = H.make_app(tmp_path, theme=theme, pages=pages, settings=settings)
    no_map(app)
    H.ride(app, seconds)
    return app


# ---------------------------------------------------------------- settings and layout

def test_settings_defaults_and_board_defaults(tmp_path):
    s = config.Settings(str(tmp_path))
    assert s.get("hr_bar") is False and s.get("power_bar") is False
    assert s.get("power_bar_max") == 150 and s.get("power_bar_avg") == "3s"
    assert s.get("bar_labels") is True and s.get("bar_size") == "thin"
    sim = config.Settings(str(tmp_path), board="sim")
    assert sim.get("hr_bar") is True and sim.get("power_bar") is True
    assert sim.delta() == {}                       # board defaults are not saved
    sim.set("hr_bar", False)
    assert sim.delta() == {"hr_bar": False}


def test_settings_validation(tmp_path):
    s = config.Settings(str(tmp_path), {"hr_bar": 1, "power_bar": True, "bar_size": "huge",
                                        "power_bar_avg": "30s", "power_bar_max": 900,
                                        "hr_bar_scale": "zones", "bar_labels": "no"})
    assert s.get("hr_bar") is False               # not a bool
    assert s.get("power_bar") is True
    assert s.get("bar_size") == "thin"
    assert s.get("power_bar_avg") == "3s"
    assert s.get("power_bar_max") == 300          # clamped
    assert s.get("hr_bar_scale") == "zones"
    assert s.get("bar_labels") is True


def test_page_bars_flag_validated():
    v = config.validate({"version": 1, "pages": [
        {"type": "data", "layout": "1", "fields": [{"src": "speed"}], "bars": False},
        {"type": "map", "fields": [], "bars": True},
        {"type": "music", "bars": "no"}]})
    assert v["pages"][0]["bars"] is False
    assert "bars" not in v["pages"][1] and "bars" not in v["pages"][2]


@needs_gfx
def test_default_off_leaves_layout_unchanged(tmp_path):
    app = H.make_app(tmp_path)
    assert app.content_rect() == (layouts.CONTENT_Y, layouts.CONTENT_H)
    assert not app.bars.shown(app.page.cfg)
    assert app.page.cells[0].y == layouts.CONTENT_Y


@needs_gfx
def test_strips_reserved_and_cells_between(tmp_path):
    for size, labels in (("thin", True), ("medium", True), ("thin", False), ("medium", False)):
        st = dict(BOTH)
        st["bar_size"] = size
        st["bar_labels"] = labels
        app = H.make_app(tmp_path, settings=st)
        hr = app.bars.hr
        pw = app.bars.power
        assert hr.y == layouts.STATUS_H and pw.y + pw.h == layouts.SCREEN_H
        assert pw.cy == layouts.SCREEN_H - 24          # 5 % of the screen height up
        y, h = app.content_rect(app.page.cfg)
        assert y == hr.y + hr.h and y + h == pw.y
        for p in app.pages:
            for c in getattr(p, "cells", []):
                assert c.y >= y and c.y + c.h <= y + h, (size, labels, p.kind, c.y, c.h)
            if p.kind == "map":
                mx, my, mw, mh = p.map_rect
                assert my >= y and my + mh <= y + h


@needs_gfx
def test_default_page_keeps_its_digit_sizes_with_bars(tmp_path):
    a = H.make_app(tmp_path / "a")
    b = H.make_app(tmp_path / "b", settings=BOTH)
    assert [c.font for c in a.pages[0].cells] == [c.font for c in b.pages[0].cells]


@needs_gfx
def test_hr_only_and_power_only_rects(tmp_path):
    app = H.make_app(tmp_path / "a", settings={"hr_bar": True})
    y, h = app.content_rect()
    assert y > layouts.CONTENT_Y and y + h == layouts.SCREEN_H
    app = H.make_app(tmp_path / "b", settings={"power_bar": True})
    y, h = app.content_rect()
    assert y == layouts.CONTENT_Y and y + h < layouts.SCREEN_H


@needs_gfx
def test_page_can_hide_bars_from_its_menu(tmp_path):
    from c706.ui import menu
    app = H.make_app(tmp_path, settings=BOTH)
    app.open_menu()
    items = app.top().items
    it = [i for i in items if i.label == "Bars on this page"][0]
    assert it.kind == menu.TOGGLE and it.get() is True
    it.put(False)
    assert app.pages_doc["pages"][0]["bars"] is False
    assert app.page.cells[0].y == layouts.CONTENT_Y      # rebuilt over the full height
    assert config.load_pages(app.root)["pages"][0]["bars"] is False
    it.put(True)
    assert "bars" not in app.pages_doc["pages"][0]
    assert app.page.cells[0].y > layouts.CONTENT_Y
    # without any bar switched on the item is not offered
    app2 = H.make_app(tmp_path / "off")
    app2.open_menu()
    assert not [i for i in app2.top().items if i.label == "Bars on this page"]


@needs_gfx
def test_settings_menu_switches_bars(tmp_path):
    from c706.ui import settings
    app = H.make_app(tmp_path)
    app.push(settings.bars_menu(app))
    app.frame()
    items = app.top().items
    labels = [i.label for i in items]
    assert labels == ["Heart rate bar", "Heart rate scale", "Power bar", "Power bar end",
                      "Power smoothing", "Value labels", "Thickness"]
    items[0].put(True)
    assert app.bars.hr.on and app.content_rect()[0] > layouts.CONTENT_Y
    items[3].put(200)
    assert app.bars.power.hi == app.profile.ftp * 2
    items[4].put("0s")
    assert app.bars.power.src is app.sources["power"]
    s = config.Settings.load(app.root)
    assert s.get("hr_bar") is True and s.get("power_bar_max") == 200
    assert s.get("power_bar_avg") == "0s"


# ---------------------------------------------------------------- values

@needs_gfx
def test_scales_and_fill(tmp_path):
    app = H.make_app(tmp_path, settings=BOTH)
    pr = app.profile
    hr = app.bars.hr
    assert (hr.lo, hr.hi) == (pr.resting_hr, pr.max_hr)
    app.set_setting("hr_bar_scale", "zones")
    hr = app.bars.hr
    assert hr.lo == int(pr.hr_zones[0] * pr.max_hr + 0.5) and hr.hi == pr.max_hr
    pw = app.bars.power
    assert (pw.lo, pw.hi) == (0, pr.ftp * 150 // 100)
    assert pw.src is app.sources["power_3s"]
    app.tel.put("hr", pr.max_hr + 20)
    app.tel.put("power", 0)
    assert hr.poll()
    assert hr.fill == hr.track_w and hr.label == "%d" % (pr.max_hr + 20)
    assert hr.zone == 5
    # FTP change rescales
    pr.ftp = 300
    app.profile_changed()
    assert app.bars.power.hi == 450


@needs_gfx
def test_missing_sensor_shows_empty_bar_and_dashes(tmp_path):
    app = H.make_app(tmp_path, settings=BOTH)
    H.ride(app, 30, sensors=False)
    H.settle(app)
    for b in (app.bars.hr, app.bars.power):
        assert b.val == -1 and b.fill == 0 and b.label == "--"
    # data arrives, then goes stale
    H.ride(app, 5, start=False)
    H.settle(app)
    assert app.bars.hr.val > 0 and app.bars.hr.label != "--"
    H.ride(app, 30, start=False, sensors=False)
    H.settle(app)
    assert app.bars.hr.label == "--" and app.bars.hr.fill == 0


def test_label_stays_on_screen():
    W = layouts.SCREEN_W
    for lw in (10, 22, 40):
        for end in range(B.MARGIN, W - B.MARGIN + 1, 7):
            lx = B.label_x(end, lw)
            assert 2 <= lx and lx + lw <= W - 2
            assert lx >= end or lx + lw <= end      # beside the end, not across it
    assert B.label_x(100, 30) == 104                  # after the end when there is room
    assert B.label_x(W - B.MARGIN, 30) == W - B.MARGIN - 4 - 30


@needs_gfx
def test_only_the_strips_redraw_when_a_bar_changes(tmp_path):
    # one field that does not change, so only the bars can dirty the screen
    pages = {"version": 1, "pages": [{"type": "data", "layout": "1",
                                      "fields": [{"src": "temp"}]}]}
    app = H.make_app(tmp_path, pages=pages, settings=BOTH)
    H.ride(app, 60)
    H.settle(app)
    disp = app.hal.display
    disp.flushes.clear()
    app.tel.put("hr", 171)
    app.tel.put("power", 640)
    app.clock.advance(1000)
    app.ride.tick()                      # the 3 s power mean is over the 1 Hz history
    app.clock.advance(250)
    app.frame()
    hr = app.bars.hr
    pw = app.bars.power
    rects = [f for f in disp.flushes if f[1] != 0]       # not the status bar
    assert (0, hr.y, layouts.SCREEN_W, hr.h) in rects
    assert (0, pw.y, layouts.SCREEN_W, pw.h) in rects
    for r in rects:
        assert r in ((0, hr.y, layouts.SCREEN_W, hr.h), (0, pw.y, layouts.SCREEN_W, pw.h)), r
    # nothing changed: nothing flushed
    disp.flushes.clear()
    app.clock.advance(250)
    app.frame()
    assert [f for f in disp.flushes if f[1] != 0] == []


@needs_gfx
def test_bars_only_on_pages_not_menus(tmp_path):
    app = H.make_app(tmp_path, settings=BOTH)
    H.ride(app, 30)
    H.settle(app)
    app.open_menu()
    H.settle(app)
    disp = app.hal.display
    disp.flushes.clear()
    app.tel.put("hr", 175)
    app.clock.advance(250)
    app.frame()
    hr = app.bars.hr
    assert (0, hr.y, layouts.SCREEN_W, hr.h) not in disp.flushes
    disp.flushes.clear()
    app.close_menus()
    app.clock.advance(250)
    app.frame()
    # back on the page: a full redraw including the bar strips
    assert disp.flushes and disp.flushes[0] == (0, 0, layouts.SCREEN_W, layouts.SCREEN_H) or \
        (0, hr.y, layouts.SCREEN_W, hr.h) in disp.flushes or \
        any(f[1] <= hr.y and f[1] + f[3] >= hr.y + hr.h for f in disp.flushes)
    assert hr.val == 175


@needs_gfx
def test_banner_over_the_hr_strip_is_cleaned_up(tmp_path):
    app = H.make_app(tmp_path, settings=BOTH)
    H.ride(app, 30)
    H.settle(app)
    app.notify("Note", "text")
    H.settle(app)
    app.close_popup(app.banner)
    assert app.bars.hr.full
    H.settle(app)
    assert not app.bars.hr.full


@needs_gfx
def test_no_allocation_between_polls_with_bars(tmp_path):
    app = H.make_app(tmp_path, settings=BOTH)
    H.ride(app, 300)
    H.settle(app)
    tracemalloc.start()
    try:
        peaks = []
        for _ in range(40):
            H.ride(app, 1, start=False)
            app.clock.advance(250)
            app.frame()                    # poll frame
            app.clock.advance(80)
            tracemalloc.reset_peak()
            # what reading the counter costs: CPython 3.11 counts the int it
            # returns (32 bytes), 3.14 does not; only the frame is checked
            m0 = tracemalloc.get_traced_memory()[0]
            m1 = tracemalloc.get_traced_memory()[0]
            cur0 = tracemalloc.get_traced_memory()[0]
            app.frame()                    # frame between polls
            cur1, peak = tracemalloc.get_traced_memory()
            peaks.append(peak - cur0)
            assert cur1 - cur0 <= max(0, m1 - m0)
        assert max(peaks) < 512, peaks
    finally:
        tracemalloc.stop()


# ---------------------------------------------------------------- goldens

@needs_gfx
def test_golden_both_day_and_night(tmp_path):
    app = riding(tmp_path / "d", BOTH)
    shot(app, "bars_day_page1", 0)
    shot(app, "bars_day_page2_eight", 1)
    app = riding(tmp_path / "n", BOTH, theme="night")
    shot(app, "bars_night_page1", 0)


@needs_gfx
def test_golden_single_bars(tmp_path):
    shot(riding(tmp_path / "h", {"hr_bar": True}), "bars_hr_only", 0)
    st = {"power_bar": True, "bar_size": "medium", "power_bar_avg": "0s"}
    shot(riding(tmp_path / "p", st), "bars_power_only_medium", 0)


@needs_gfx
def test_golden_missing_sensors(tmp_path):
    app = H.make_app(tmp_path, settings=BOTH)
    no_map(app)
    H.ride(app, 600, sensors=False)
    shot(app, "bars_missing_sensors", 0, sensors=False)


@needs_gfx
def test_golden_label_at_the_right_edge(tmp_path):
    app = riding(tmp_path, BOTH, seconds=60)
    app.set_page(0)
    for _ in range(4):
        app.tel.put("hr", 199)            # above max HR: full bar, label before the end
        app.tel.put("power", 900)
        app.tel.put("cadence", 95)
        app.tel.put("speed", 9.0)
        app.clock.advance(1000)
        app.ride.tick()
    H.settle(app)
    H.check_golden("bars_full_scale", app.hal.display.surface)


@needs_gfx
@pytest.mark.skipif(not os.path.exists(PACK), reason="tests/data/maps/oakham.c7m missing")
def test_golden_map_page_with_bars(tmp_path):
    d = tmp_path / "c706" / "maps"
    d.mkdir(parents=True)
    shutil.copy(PACK, str(d / "test-oakham.c7m"))
    app = H.make_app(tmp_path, settings=BOTH)
    app._test_origin = (52.660, -0.735)
    H.ride(app, 300)
    shot(app, "bars_map_day", 2)
    assert app.page.view is not None and app.page.view.tiles_drawn > 0


@needs_gfx
def test_golden_music_page_with_bars(tmp_path):
    from c706.phone.media import FakeMedia
    pages = {"version": 1, "pages": [{"type": "music"}]}
    m = FakeMedia("Bohemian Rhapsody (Remastered 2011)", "Queen", "A Night at the Opera",
                  duration_s=354)
    m.state.position_s = 74.0
    m.command("play_pause")
    app = H.make_app(tmp_path, pages=pages, settings=BOTH, media=m)
    H.ride(app, 60)
    shot(app, "bars_music")
    p = app.page
    assert p.vol_y + 44 <= p.y0 + p.ch
