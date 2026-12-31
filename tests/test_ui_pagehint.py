# SPDX-License-Identifier: GPL-3.0-or-later
"""The page hint (c706.ui.pagehint, decision 139): the page position in a
small box under the status bar for 2 s after a page change.

When it shows (key, swipe, remote, programmatic change), the 2 s and their
restart, the pixels given back, start-up, menus, banner and popup priority,
input passing through, the page updating under it, what is flushed, and the
golden strip."""

import os

import pytest

import test_ui_helpers as H
from c706 import config
from c706 import input as I
from c706.ui import pagehint as PH

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)

PACK = os.path.join(H.HERE, "data", "maps", "oakham.c7m")


def make(tmp_path, seconds=120, **kw):
    app = H.make_app(tmp_path, **kw)
    for p in app.pages:
        if p.kind == "map":             # no map view: the page says "No map data"
            p.view = None
            p._view_tried = True
    H.ride(app, seconds)
    H.settle(app)
    return app


def step(app, n=1, ms=250, moving=True):
    """n frames ms apart (poll frames at 250) with the sensor channels kept fresh."""
    tel = app.tel
    for _ in range(n):
        for k in ("power", "hr", "cadence", "speed", "alt", "lat", "lon", "heading"):
            v = tel.get(k)
            if v is not None:
                tel.put(k, v if moving or k != "speed" else 0.0)
        app.clock.advance(ms)
        app.frame()


def key(app, k):
    app.on_key(k, I.RAW_CLICK)


def change(app, k=I.KEY_D):
    """A page key handled now: the frame of the page change, at t = 0."""
    key(app, k)
    app.frame()


def same_as_full_redraw(app):
    buf = bytes(app.hal.display.surface.buffer())
    app.invalidate_all()
    app.frame(app.clock.ticks_ms())
    return buf == bytes(app.hal.display.surface.buffer())


def box(app):
    ph = app.page_hint
    return ph.x, ph.y, ph.w, ph.h


def box_pixels(app):
    x, y, w, h = box(app)
    s = app.hal.display.surface
    return [s.pixel(px, py) for py in range(y, y + h) for px in range(x, x + w)]


def shows(app):
    """The box is on the screen: its middle row has the bar's background at
    both ends and the current page's dot in the bar's text colour."""
    ph = app.page_hint
    if not ph.drawn:
        return False
    s = app.hal.display.surface
    th = app.theme
    cy = ph.y + ph.h // 2
    assert s.pixel(ph.x + 3, cy) == th.bar_bg and s.pixel(ph.x + ph.w - 4, cy) == th.bar_bg
    if not ph.text:
        assert s.pixel(ph.x + PH.PAD + 4 + ph.index * PH.DOT_PITCH, cy) == th.bar_fg
    return True


def wait_gone(app):
    """Frames until the box has gone; the ms that took."""
    t = 0
    while app.page_hint.on or app.page_hint.drawn:
        step(app)
        t += 250
        assert t <= 5000
    return t


# ---------------------------------------------------------------- when it shows

def test_not_at_start_up(tmp_path):
    app = H.make_app(tmp_path)
    ph = app.page_hint
    assert not ph.on and not ph.drawn
    for _ in range(12):
        app.clock.advance(250)
        app.frame()
        assert not ph.on and not ph.drawn
    # nor when the pages are rebuilt or the same page is asked for
    app.pages_changed()
    app.set_page(0)
    app.frame()
    assert not ph.on and not ph.drawn


def test_key_shows_it_centred_under_the_status_bar(tmp_path):
    app = make(tmp_path)
    full0 = app.full_renders
    key(app, I.KEY_D)
    step(app)
    ph = app.page_hint
    assert app.page_index == 1 and ph.on and shows(app)
    assert ph.index == 1 and ph.count == 6 and ph.text == ""
    x, y, w, h = box(app)
    assert abs(x - (320 - (x + w))) <= 1                    # centred
    assert y == 32 + PH.GAP and h == PH.H                   # just below the bar
    assert w == 2 * PH.PAD + 5 * PH.DOT_PITCH + 9
    assert app.full_renders == full0 + 1                    # the page change's own redraw
    # the other pages' dots are the smaller grey ones
    s = app.hal.display.surface
    cy = y + h // 2
    for i in range(6):
        px = s.pixel(x + PH.PAD + 4 + i * PH.DOT_PITCH, cy)
        assert px == (app.theme.bar_fg if i == 1 else app.theme.bar_muted)
    # the status bar has no page dots any more: between the ride state and
    # the first icon it is plain background
    for px in range(84, 170):
        assert s.pixel(px, 16) == app.theme.bar_bg


@pytest.mark.parametrize("how", ["key_e", "swipe_left", "swipe_right", "set_page", "remote"])
def test_every_kind_of_page_change_shows_it(tmp_path, how):
    app = make(tmp_path, settings={"touch_ride": "on"})    # swipes while riding
    if how == "key_e":
        key(app, I.KEY_E)
        want = 5
    elif how == "swipe_left":
        app.events.put((I.EV_SWIPE, I.SWIPE_LEFT, 0))
        want = 1
    elif how == "swipe_right":
        app.events.put((I.EV_SWIPE, I.SWIPE_RIGHT, 0))
        want = 5
    elif how == "set_page":
        app.set_page(3)                 # as the climb page appearing (c706.route.nav)
        want = 3
    else:
        from c706.controls import handle_event
        app._remote = True
        try:
            app.handle((I.EV_KEY, I.KEY_D, I.CLICK))
        finally:
            app._remote = False
        want = 1
    step(app)
    assert app.page_index == want and shows(app) and app.page_hint.index == want


def test_gone_after_two_seconds_and_pixels_restored(tmp_path):
    app = make(tmp_path)
    change(app)
    for ms in range(250, 2000, 250):
        step(app)
        assert shows(app), ms
        assert same_as_full_redraw(app), ms     # the page under it stays right
    full0 = app.full_renders
    step(app)                            # 2000 ms
    ph = app.page_hint
    assert not ph.on and not ph.drawn
    assert app.full_renders == full0, "the box goes without a full redraw"
    th = app.theme
    assert th.bar_bg not in box_pixels(app) or th.bg == th.bar_bg
    assert same_as_full_redraw(app)
    # and it stays gone
    step(app, 8)
    assert not ph.on and not ph.drawn


def test_a_further_change_updates_it_and_restarts_the_time(tmp_path):
    app = make(tmp_path)
    change(app)
    step(app, 6)                         # 1500 ms
    assert shows(app) and app.page_hint.index == 1
    change(app)
    assert shows(app) and app.page_hint.index == 2
    step(app, 7)                         # 1750 ms after it: 3250 after the first
    assert shows(app)
    step(app)                            # 2000 ms after the second
    assert not app.page_hint.drawn
    assert same_as_full_redraw(app)


def test_goes_on_a_poll_frame_between_2000_and_2250_ms(tmp_path):
    app = make(tmp_path)
    change(app)
    t = 0
    seen = None
    while t < 3000:
        app.clock.advance(33)            # the touch poll rate
        t += 33
        app.frame()
        if not app.page_hint.drawn:
            seen = t
            break
        assert app.poll_now or app.page_hint.on
    assert seen is not None and 2000 <= seen <= 2250 + 33 and app.poll_now


def test_more_than_seven_pages_shows_numbers(tmp_path):
    pages = config.default_pages()
    pages["pages"] = pages["pages"] + pages["pages"][:3]
    app = make(tmp_path, pages=pages)
    assert len(app.pages) == 9
    key(app, I.KEY_E)
    step(app)
    ph = app.page_hint
    assert shows(app) and ph.text == "9/9"
    assert ph.w == 2 * PH.PAD + app.fonts.cap.measure("9/9")
    assert abs(ph.x - (320 - (ph.x + ph.w))) <= 1
    assert app.theme.bar_fg in box_pixels(app)
    key(app, I.KEY_D)
    step(app)
    assert ph.text == "1/9"
    wait_gone(app)
    assert same_as_full_redraw(app)


def test_seven_pages_still_show_dots(tmp_path):
    pages = config.default_pages()
    pages["pages"] = pages["pages"] + pages["pages"][:1]
    app = make(tmp_path, pages=pages)
    key(app, I.KEY_E)
    step(app)
    assert shows(app) and app.page_hint.text == "" and app.page_hint.index == 6


def test_single_page_never_shows(tmp_path):
    pages = config.default_pages()
    pages["pages"] = pages["pages"][:1]
    app = make(tmp_path, pages=pages)
    key(app, I.KEY_D)
    app.set_page(0)
    step(app)
    assert not app.page_hint.on and not app.page_hint.drawn


# ---------------------------------------------------------------- menus

def test_not_over_a_menu(tmp_path):
    app = make(tmp_path)
    app.open_menu()
    step(app)
    app.set_page(3)                      # a programmatic change under the menu
    step(app)
    assert app.page_index == 3 and not app.page_hint.on and not app.page_hint.drawn
    app.close_menus()
    step(app)                            # back on the page within the 2 s: still nothing
    assert not app.page_hint.on and not app.page_hint.drawn
    assert same_as_full_redraw(app)


def test_opening_a_menu_ends_it(tmp_path):
    app = make(tmp_path)
    key(app, I.KEY_D)
    step(app)
    assert shows(app)
    key(app, I.KEY_B)                    # the page menu
    step(app)
    assert app.stack and not app.page_hint.on and not app.page_hint.drawn
    assert same_as_full_redraw(app)
    app.close_menus()
    step(app)                            # 750 ms after the change: it does not come back
    assert not app.page_hint.on and not app.page_hint.drawn
    assert same_as_full_redraw(app)


def test_remote_page_key_out_of_a_menu_shows_it(tmp_path):
    app = make(tmp_path)
    app.open_menu()
    step(app)
    app._remote = True
    try:
        app.handle((I.EV_KEY, I.KEY_D, I.CLICK))
    finally:
        app._remote = False
    step(app)
    assert not app.stack and app.page_index == 1 and shows(app)


# ---------------------------------------------------------------- banners, popups

def top_banner_pages():
    """Two pages whose live power / HR fields are at the bottom, so banners
    go to the top of the page (App.banner_y)."""
    f = lambda *s: [{"src": k} for k in s]  # noqa: E731
    return {"version": 1, "pages": [
        {"type": "data", "layout": "3", "fields": f("speed", "distance", "power")},
        {"type": "data", "layout": "3", "fields": f("ride_time", "cadence", "hr")},
    ]}


def test_banner_over_its_place_wins(tmp_path):
    app = make(tmp_path, pages=top_banner_pages())
    app.notify("Message", "A banner at the top", timeout_ms=60000)
    step(app)
    b = app.banner
    assert b is not None and b.y == 32
    change(app)
    ph = app.page_hint
    assert ph.on and not ph.drawn, "the banner covers its place: not drawn"
    assert app.banner is b
    assert same_as_full_redraw(app)      # the banner is whole
    step(app, 3)                         # 750 ms
    key(app, I.KEY_B)                    # B closes the banner
    step(app)                            # 1000 ms
    assert app.banner is None and shows(app), "it shows for the rest of its time"
    step(app, 3)                         # 1750 ms
    assert shows(app)
    step(app)                            # 2000 ms
    assert not ph.drawn and same_as_full_redraw(app)


def test_banner_arriving_over_it_covers_it(tmp_path):
    app = make(tmp_path, pages=top_banner_pages())
    key(app, I.KEY_D)
    step(app)
    assert shows(app)
    full0 = app.full_renders
    app.notify("Message", "A banner at the top", timeout_ms=60000)
    step(app)
    ph = app.page_hint
    assert app.banner is not None and app.banner.y == 32
    assert ph.on and not ph.drawn
    assert app.full_renders == full0
    assert same_as_full_redraw(app)
    step(app, 8)                         # its time ends under the banner
    assert not ph.on and not ph.drawn and app.banner is not None
    assert same_as_full_redraw(app)
    key(app, I.KEY_B)
    step(app)
    assert app.banner is None and not ph.drawn and same_as_full_redraw(app)


def test_banner_at_the_bottom_does_not_affect_it(tmp_path):
    app = make(tmp_path)                 # page 2 of the defaults: banners at the bottom
    key(app, I.KEY_D)
    step(app)
    app.notify("Message", "A banner at the bottom", timeout_ms=60000)
    step(app)
    assert app.banner is not None and app.banner.y > 300
    assert shows(app) and same_as_full_redraw(app)
    wait_gone(app)
    assert app.banner is not None and same_as_full_redraw(app)


def test_lap_banner_with_the_page_change(tmp_path):
    """A lap and a page change in the same frame, on a page whose banners go
    to the top: the lap banner shows, the hint waits under it."""
    app = make(tmp_path, pages=top_banner_pages())
    key(app, I.KEY_D)
    key(app, I.KEY_A)                    # lap
    step(app)
    assert app.banner is not None and app.banner.kind == "lap" and app.banner.y == 32
    assert app.page_hint.on and not app.page_hint.drawn
    assert same_as_full_redraw(app)


def test_popup_over_its_place_wins(tmp_path):
    from c706.ui.popups import Popup
    app = make(tmp_path)
    key(app, I.KEY_D)
    step(app)
    assert shows(app)
    ph = app.page_hint
    # a popup that covers part of the box (its 3 px frame reaches into it)
    p = Popup(app, 40, ph.y + 10, 240, 120)
    app.popup_open(p)
    step(app)
    assert ph.on and not ph.drawn
    assert same_as_full_redraw(app)      # no part of the box is left beside the popup
    app.close_popup(p)
    step(app)
    assert shows(app)
    wait_gone(app)
    assert same_as_full_redraw(app)
    # the power-off popup (centred, below the box) leaves it alone
    key(app, I.KEY_D)
    step(app)
    app.power_off_prompt()
    step(app)
    assert app.popup is not None and shows(app)


# ---------------------------------------------------------------- input, updates

def test_takes_no_touch_and_no_keys(tmp_path):
    app = make(tmp_path)
    app.ride.stop()
    app.set_page(1)
    step(app, moving=False)
    assert shows(app)
    x, y, w, h = box(app)
    # a long press on the box reaches the cell under it: the field editor opens
    app.events.put((I.EV_LONG_TAP, x + w // 2, y + h // 2))
    step(app, moving=False)
    assert app.stack, "the long press went to the page"
    app.close_menus()
    # a tap on it does nothing (no banner to close, no button there), and keys
    # act on the page: C starts the ride while the box shows
    app.set_page(2)
    step(app, moving=False)
    assert shows(app)
    app.events.put((I.EV_TAP, 160, app.page_hint.y + 4))
    key(app, I.KEY_C)
    step(app, moving=False)
    assert app.ride.state == "running" and app.page_index == 2


def test_page_updates_under_it_without_extra_flushes(tmp_path):
    app = make(tmp_path)
    app.set_page(1)                      # eight fields: speed and average speed on top
    step(app)
    assert shows(app)
    disp = app.hal.display
    x, y, w, h = box(app)
    cells = app.page.cells
    under = [c for c in cells if c.x < x + w and x < c.x + c.w and c.y < y + h and y < c.y + c.h]
    assert len(under) == 2
    before = box_pixels(app)
    del disp.flushes[:]
    app.tel.put("speed", 3.3)            # the top-left cell's value changes
    app.clock.advance(250)
    app.frame()
    c = under[0]
    assert (c.x, c.y, c.w, c.h) in disp.flushes
    assert (x, y, w, h) not in disp.flushes, "the box adds no rectangle of its own"
    for f in disp.flushes:
        assert f[2] * f[3] < 320 * 448
    assert shows(app) and box_pixels(app) == before
    assert same_as_full_redraw(app)
    # a frame in which nothing under it changed does not draw or flush it
    del disp.flushes[:]
    app.clock.advance(33)
    app.frame()
    assert disp.flushes == []


def test_showing_and_going_flush_no_more_than_the_page(tmp_path):
    app = make(tmp_path)
    disp = app.hal.display
    del disp.flushes[:]
    change(app)
    # the page change's full redraw: the content and the status bar, nothing else
    assert sorted(disp.flushes) == [(0, 0, 320, 32), (0, 32, 320, 448)]
    step(app, 7)
    x, y, w, h = box(app)
    under = [c for c in app.page.cells
             if c.x < x + w and x < c.x + c.w and c.y < y + h and y < c.y + c.h]
    del disp.flushes[:]
    step(app)                            # 2000 ms: it goes
    assert not app.page_hint.drawn
    # only the cells that lay under it are flushed (as one rectangle: the box
    # joins them), and cells whose value changed; never the page
    row_y = min(c.y for c in under)
    row_h = max(c.y + c.h for c in under) - row_y
    assert (0, row_y, 320, row_h) in disp.flushes
    rects = [(c.x, c.y, c.w, c.h) for c in app.page.cells]
    for f in disp.flushes:
        assert f == (0, row_y, 320, row_h) or f in rects or f[1] < 32, f
    assert sum(f[2] * f[3] for f in disp.flushes) < 320 * 448 // 2


def test_below_the_hr_bar_and_clear_of_the_radar_and_pause_frame(tmp_path):
    app = make(tmp_path, settings={"hr_bar": True, "power_bar": True})
    key(app, I.KEY_D)
    step(app)
    ph = app.page_hint
    cy, ch = app.content_rect(app.page.cfg)
    assert cy > 32 and ph.y == cy + PH.GAP and shows(app)
    from c706.ui import radar as R
    assert ph.x >= R.W and ph.x + ph.w <= 320 - R.W
    # the radar strip comes and goes beside it, the bars update above it
    app.tel.put("radar_targets", ((40.0, 12.2, 2, 0),))
    step(app)
    assert app.radar.drawn and shows(app) and same_as_full_redraw(app)
    # paused: the amber frame is drawn around it, not over it
    key(app, I.KEY_C)
    step(app)
    assert app.ride.state == "paused"
    from c706.app import PAUSE_FRAME
    assert ph.y >= 32 + PAUSE_FRAME
    assert same_as_full_redraw(app)
    wait_gone(app)
    assert same_as_full_redraw(app)


@pytest.mark.parametrize("theme", ["day", "night"])
@pytest.mark.parametrize("page", [1, 2, 3, 4, 5, 0])
def test_every_default_page_is_restored(tmp_path, theme, page):
    """Each default page (two data layouts, the map without a pack, the climb
    page, graphs, altitude): right under the box while it shows, and exactly
    the page again after it, with no full redraw."""
    app = make(tmp_path, theme=theme)
    if page == 0:
        app.set_page(1)
        H.settle(app)
    app.set_page(page)
    app.frame()
    assert shows(app)
    step(app, 4)
    assert shows(app) and same_as_full_redraw(app)
    full0 = app.full_renders
    step(app, 4)                         # 2000 ms
    assert not app.page_hint.drawn and app.full_renders == full0
    assert same_as_full_redraw(app)


def test_night_theme_and_music_page(tmp_path):
    pages = config.default_pages()
    pages["pages"].append({"type": "music"})
    app = make(tmp_path, theme="night", pages=pages)
    app.set_page(6)
    step(app)
    assert app.page.kind == "music" and shows(app)
    # at night the box has the popups' light edge around the bar's dark fill
    s = app.hal.display.surface
    ph = app.page_hint
    assert s.pixel(ph.x + ph.w // 2, ph.y) == app.theme.popup_edge
    assert s.pixel(ph.x + ph.w // 2, ph.y + 1) == app.theme.bar_bg
    assert same_as_full_redraw(app)
    wait_gone(app)
    assert same_as_full_redraw(app)


# ---------------------------------------------------------------- map page

@pytest.fixture
def map_app(tmp_path):
    if not os.path.exists(PACK):
        pytest.skip("tests/data/maps/oakham.c7m missing")
    import shutil
    d = tmp_path / "c706" / "maps"
    d.mkdir(parents=True)
    shutil.copy(PACK, str(d / "test-oakham.c7m"))
    app = H.make_app(tmp_path)
    app._test_origin = (52.660, -0.735)
    app.settings.set("touch_ride", "on")
    H.ride(app, 120)
    H.settle(app)
    return app


def test_map_page_restored_from_the_tile_canvas(map_app):
    app = map_app
    app.set_page(2)
    step(app, moving=False)
    page = app.page
    assert page.kind == "map" and page.view is not None and page.view.tiles_drawn > 0
    assert shows(app)
    x, y, w, h = box(app)
    mx, my, mw, mh = page.map_rect
    assert mx <= x and x + w <= mx + mw and my <= y and y + h <= my + mh
    # clear of the map's buttons
    for r in page.btn_rects() + (page.centre_rect(),):
        assert not (r[0] < x + w and x < r[0] + r[2] and r[1] < y + h and y < r[1] + r[3])
    step(app, 3, moving=False)
    assert shows(app) and same_as_full_redraw(app)
    step(app, 3, moving=False)           # 1750 ms: still there
    assert shows(app)
    page.view.reused = None
    full0 = app.full_renders
    disp = app.hal.display
    del disp.flushes[:]
    step(app, moving=False)              # 2000 ms: it goes
    assert not app.page_hint.drawn and app.full_renders == full0
    assert page.view.reused is True, "the map under it came from the tile canvas"
    assert (mx, my, mw, mh) in disp.flushes
    assert same_as_full_redraw(app)


def test_map_redrawn_under_it_keeps_it(map_app):
    app = map_app
    app.set_page(2)
    step(app, moving=False)
    assert shows(app)
    page = app.page
    disp = app.hal.display
    del disp.flushes[:]
    page.set_zoom(page.zoom - 1)         # the map is drawn again under the box
    step(app, moving=False)
    mx, my, mw, mh = page.map_rect
    assert (mx, my, mw, mh) in disp.flushes
    assert box(app) not in disp.flushes
    assert shows(app) and same_as_full_redraw(app)


def test_panning_the_map_ends_it(map_app):
    app = map_app
    app.set_page(2)
    step(app, 2, moving=False)
    page = app.page
    assert shows(app) and page.drag_ok(160, 200)
    disp = app.hal.display
    mx, my, mw, mh = page.map_rect
    t = app.clock.ticks_ms()
    d = I.Drag(160, my + mh // 2, t, 175, my + mh // 2, t)
    app.events.put(d.ev_start)
    del disp.flushes[:]
    app.clock.advance(33)
    app.frame()
    assert page._drag is d
    assert not app.page_hint.on and not app.page_hint.drawn
    # that frame is a pan frame: the map rectangle (and at most the cells), no more
    assert (mx, my, mw, mh) in disp.flushes
    n0 = page.pan_frames
    for i in range(1, 20):
        d.move(175 + 3 * i, my + mh // 2 + 2 * i, app.clock.ticks_ms())
        app.events.put(d.ev_move)
        del disp.flushes[:]
        app.clock.advance(33)
        app.frame()
        assert not app.page_hint.drawn
        for f in disp.flushes:
            assert f == (mx, my, mw, mh) or f[1] >= my + mh or f[1] < 32, f
    assert page.pan_frames - n0 == 19
    app.events.put(d.ev_end)
    step(app, 2, moving=False)
    assert same_as_full_redraw(app)


def test_swipe_on_the_map_still_changes_the_page_and_shows_it(map_app):
    app = map_app
    app.set_page(2)
    step(app, 9, moving=False)
    assert not app.page_hint.drawn
    page = app.page
    mx, my, mw, mh = page.map_rect
    t = app.clock.ticks_ms()
    d = I.Drag(250, my + 100, t, 235, my + 100, t)
    app.events.put(d.ev_start)
    app.clock.advance(33)
    app.frame()
    d.move(120, my + 100, app.clock.ticks_ms())
    d.swipe = I.SWIPE_LEFT
    d.ms = 100
    app.events.put(d.ev_end)
    step(app, moving=False)
    assert app.page_index == 3 and shows(app) and app.page_hint.index == 3


# ---------------------------------------------------------------- golden

def test_golden_strip(tmp_path):
    """tests/golden/ui/page_hint.png: the top 96 px of four screens, each
    250 ms after a page change: page 2 by day, page 3 (the map without a pack)
    at night, page 2 with the HR bar, and page 9 of 9."""
    import gfx
    out = gfx.Surface(320, 4 * 96)
    scenes = (
        ("a", {}, None, 1),
        ("b", {"theme": "night"}, None, 2),
        ("c", {"settings": {"hr_bar": True, "power_bar": True}}, None, 1),
        ("d", {}, 9, 8),
    )
    for i, (name, kw, npages, page) in enumerate(scenes):
        if npages:
            pages = config.default_pages()
            pages["pages"] = pages["pages"] + pages["pages"][:3]
            kw = dict(kw, pages=pages)
        d = tmp_path / name
        d.mkdir()
        app = make(d, seconds=600, **kw)
        app.set_page(page)
        step(app)
        assert shows(app)
        out.blit(app.hal.display.surface, 0, i * 96, 0, 0, 320, 96)
    H.check_golden("page_hint", out)
