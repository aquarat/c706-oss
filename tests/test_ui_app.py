# SPDX-License-Identifier: GPL-3.0-or-later
"""App behaviour driven by key and touch events, against the fake HAL."""

import json
import os

import pytest

import test_ui_helpers as H
from c706 import config
from c706 import input as I
from c706.phone.media import FakeMedia
from c706.ui.menu import ListMenu, NumberEditor, ChoiceMenu
from c706.ui.popups import Confirm, EndRide, PowerOff

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")


def key(app, k, raw=I.RAW_CLICK):
    app.on_key(k, raw)
    app.clock.advance(100)
    app.frame()


def hold(app, k, repeats=0):
    app.on_key(k, I.RAW_LONG)
    for _ in range(repeats):
        app.on_key(k, I.RAW_LONG)
    app.on_key(k, I.RAW_LONG_RELEASE)
    app.clock.advance(100)
    app.frame()


def touch(app, pts):
    for p in pts:
        app.hal.touch.pt = p
        app.clock.advance(33)
        app.poll_touch(app.clock.ticks_ms())
    app.frame()


def tap(app, x, y):
    touch(app, [(x, y), (x, y), None])


@pytest.fixture
def app(tmp_path):
    a = H.make_app(tmp_path)
    H.settle(a)
    return a


def test_page_navigation_keys_and_swipes(app):
    n = len(app.pages)
    key(app, I.KEY_D)
    assert app.page_index == 1
    key(app, I.KEY_E)
    key(app, I.KEY_E)
    assert app.page_index == n - 1
    touch(app, [(250, 250), (180, 250), (100, 250), None])     # swipe left
    assert app.page_index == 0
    touch(app, [(60, 250), (140, 250), (220, 250), None])      # swipe right
    assert app.page_index == n - 1


def test_ride_start_pause_lap_and_save(app):
    key(app, I.KEY_A)                     # lap before start: nothing
    assert app.ride.state == "stopped" and app.banner is None
    key(app, I.KEY_C)
    assert app.ride.state == "running"
    H.ride(app, 120, start=False)
    key(app, I.KEY_A)
    assert app.ride.laps_done == 1
    assert app.banner is not None and app.banner.title == "Lap 1"
    app.clock.advance(4100)
    app.frame()
    assert app.banner is None
    key(app, I.KEY_C)
    assert app.ride.state == "paused"
    key(app, I.KEY_C)
    assert app.ride.state == "running"
    hold(app, I.KEY_C)                     # end ride
    assert isinstance(app.popup, EndRide)
    assert app.ride.state == "paused"
    assert app.popup.sel == 2              # "Resume" is preselected
    key(app, I.KEY_D)                      # D wraps to "Save ride"
    key(app, I.KEY_C)                      # within 1 s of opening: ignored
    assert app.ride.state == "paused"
    app.clock.advance(1000)
    key(app, I.KEY_C)
    assert app.ride.state == "stopped"
    assert app.popup is None
    assert app.top().__class__.__name__ == "SummaryScreen"
    rides = sorted(os.listdir(os.path.join(app.root, "c706", "rides")))
    assert len(rides) == 2 and rides[0].endswith(".fit")
    assert rides[1] == "history.bin"       # the ride's summary (c706.record.history)
    key(app, I.KEY_C)                      # Done
    assert app.top() is app.page
    assert app.last_summary is not None and app.last_summary["laps"] == 2


def test_end_ride_discard_with_confirm(app):
    key(app, I.KEY_C)
    H.ride(app, 30, start=False)
    hold(app, I.KEY_C)
    key(app, I.KEY_E)                      # Discard (one up from Resume)
    app.clock.advance(1000)
    key(app, I.KEY_C)
    assert isinstance(app.popup, Confirm)
    key(app, I.KEY_A)                      # cancel goes back to the choice
    assert isinstance(app.popup, EndRide) and app.popup.sel == 1
    app.clock.advance(1000)
    key(app, I.KEY_C)
    key(app, I.KEY_C)                      # too soon after the confirm opened
    assert isinstance(app.popup, Confirm)
    app.clock.advance(1000)
    key(app, I.KEY_C)                      # confirm discard
    assert app.ride.state == "stopped"
    assert app.popup is None
    d = os.path.join(app.root, "c706", "rides")
    assert [f for f in os.listdir(d) if f.endswith(".fit")] == []


def test_end_ride_resume(app):
    key(app, I.KEY_C)
    hold(app, I.KEY_C)
    key(app, I.KEY_A)                      # A = resume
    assert app.ride.state == "running"
    assert app.popup is None


def test_power_off_confirm_cancel_timeout(app):
    app._t_start -= 10000                 # past the power-on hold window (app.BOOT_HOLD_MS)
    hold(app, I.KEY_A, repeats=3)
    assert isinstance(app.popup, PowerOff)
    key(app, I.KEY_D)                      # any other key cancels
    assert app.popup is None
    hold(app, I.KEY_A)
    app.clock.advance(8100)
    app.frame()
    assert app.popup is None and not app.hal.off
    hold(app, I.KEY_A)
    key(app, I.KEY_A)                      # A again confirms
    assert app.hal.off and app.powered_off


def long_hold(app, k, ms):
    """Hold a key for about ms: first hold event after 500 ms, then every 250 ms."""
    app.clock.advance(500)
    app.on_key(k, I.RAW_LONG)
    app.frame()
    t = 500
    while t + 250 <= ms:
        app.clock.advance(250)
        t += 250
        app.on_key(k, I.RAW_LONG)
        app.frame()
    app.on_key(k, I.RAW_LONG_RELEASE)
    app.clock.advance(50)
    app.frame()


def test_power_off_saves_running_ride(app):
    key(app, I.KEY_C)
    H.ride(app, 20, start=False)
    hold(app, I.KEY_A)                     # a short hold does nothing while riding
    assert app.popup is None
    long_hold(app, I.KEY_A, 1500)
    assert app.popup is None
    long_hold(app, I.KEY_A, 2000)
    assert isinstance(app.popup, PowerOff)
    key(app, I.KEY_A)                      # within 1 s: ignored
    assert not app.powered_off
    app.clock.advance(1000)
    key(app, I.KEY_A)
    assert app.powered_off
    assert app.ride.state == "stopped"
    assert any(f.endswith(".fit") for f in os.listdir(os.path.join(app.root, "c706", "rides")))


def test_backlight_toggle(app):
    lvl = app.hal.display.level
    assert lvl == 60 * 1023 // 100
    hold(app, I.KEY_B)
    assert app.hal.display.level == 0
    tap(app, 160, 300)                     # a touch only wakes
    assert app.hal.display.level == lvl
    assert app.page_index == 0


def test_menu_keys_and_theme_change(app):
    key(app, I.KEY_B)
    m = app.top()
    assert isinstance(m, ListMenu) and m.title == "Menu"
    labels = [it.label for it in m.items]
    i = labels.index("Display")
    for _ in range(i):
        key(app, I.KEY_D)
    assert m.sel == i
    key(app, I.KEY_C)
    assert app.top().title == "Display"
    key(app, I.KEY_C)                      # Theme -> choice
    assert isinstance(app.top(), ChoiceMenu)
    key(app, I.KEY_D)
    key(app, I.KEY_C)
    assert app.settings.get("theme") == "night"
    assert app.theme.name == "night"
    with open(config.settings_path(app.root)) as fh:
        assert json.load(fh)["theme"] == "night"
    key(app, I.KEY_A)
    key(app, I.KEY_A)
    assert app.top() is app.page
    # B inside a menu closes everything
    key(app, I.KEY_B)
    key(app, I.KEY_D)                      # (Sounds first) Edit this page
    key(app, I.KEY_C)
    assert len(app.stack) == 2
    key(app, I.KEY_B)
    assert app.top() is app.page


def test_menu_wrap_and_fast_scroll(app):
    key(app, I.KEY_B)
    m = app.top()
    key(app, I.KEY_E)
    assert m.sel == len(m.items) - 1      # wraps
    key(app, I.KEY_D)
    assert m.sel == 0
    hold(app, I.KEY_D, repeats=2)         # HOLD + 2 REPEAT, two items each
    assert m.sel == 6
    assert m.top <= m.sel < m.top + 7


def test_number_editor_profile(app):
    from c706.ui import settings
    app.push(settings.profile_menu(app))
    m = app.top()
    idx = [it.label for it in m.items].index("FTP")
    m.sel = idx
    key(app, I.KEY_C)
    ed = app.top()
    assert isinstance(ed, NumberEditor)
    key(app, I.KEY_E)
    key(app, I.KEY_E)
    hold(app, I.KEY_E, repeats=1)          # +25 twice
    key(app, I.KEY_D)
    assert ed.value == 200 + 5 + 5 + 50 - 5
    key(app, I.KEY_C)
    assert app.profile.ftp == 255
    from c706.telemetry.profile import Profile, profile_path
    assert Profile.load(profile_path(app.root)).ftp == 255
    # cancel leaves it alone
    key(app, I.KEY_C)
    key(app, I.KEY_E)
    key(app, I.KEY_A)
    assert app.profile.ftp == 255


def test_touch_menu_and_back(app):
    touch(app, [(160, 100), (160, 180), (160, 260), None])     # swipe down = menu
    assert isinstance(app.top(), ListMenu)
    from c706.ui.menu import ROWS_Y, ROW_H
    labels = [it.label for it in app.top().items]
    r = labels.index("Pages")
    tap(app, 100, ROWS_Y + r * ROW_H + ROW_H // 2)
    assert app.top().title == "Pages"
    tap(app, 20, 60)                       # back arrow in the title bar
    assert app.top().title == "Menu"
    touch(app, [(60, 250), (140, 250), (220, 250), None])      # swipe right = back
    assert app.top() is app.page


def test_long_press_field_opens_editor_and_change_persists(app):
    cell = app.page.cells[2]               # speed
    touch(app, [(cell.x + 20, cell.y + 20)] * 25 + [None])
    m = app.top()
    assert m.title == "Field 3"
    # Data -> Heart rate category -> Heart rate
    key(app, I.KEY_C)
    cats = app.top()
    ci = [it.label for it in cats.items].index("Heart rate")
    cats.sel = ci
    key(app, I.KEY_C)
    srcs = app.top()
    si = [it.label for it in srcs.items].index("Heart rate")
    srcs.sel = si
    key(app, I.KEY_C)
    assert app.top().title == "Field 3"
    assert app.pages_doc["pages"][0]["fields"][2] == {"src": "hr"}
    # style -> zone colour
    sm = app.top()
    sm.sel = [it.label for it in sm.items].index("Style")
    key(app, I.KEY_C)
    ch = app.top()
    ch.sel = [o[0] for o in ch.item.options].index("solid")
    key(app, I.KEY_C)
    assert app.pages_doc["pages"][0]["fields"][2] == {"src": "hr", "style": "solid"}
    saved = config.load_pages(app.root)
    assert saved["pages"][0]["fields"][2] == {"src": "hr", "style": "solid"}
    app.close_menus()
    assert app.page.cells[2].style == "solid"


def test_page_editor_add_move_remove_layout(app):
    from c706.ui import pageedit
    n = len(app.pages)
    app.push(app.page_editor(None))
    pm = app.top()
    pm.sel = len(pm.items) - 1             # Add page
    key(app, I.KEY_C)
    am = app.top()
    am.sel = 2                             # Music
    key(app, I.KEY_C)
    assert len(app.pages) == n + 1
    assert app.pages_doc["pages"][-1] == {"type": "music"}
    pg = app.top()
    assert pg.title == "Page %d" % (n + 1)
    labels = [it.label for it in pg.items]
    pg.sel = labels.index("Move earlier")
    key(app, I.KEY_C)
    assert app.pages_doc["pages"][n - 1] == {"type": "music"}
    pg = app.top()
    pg.sel = [it.label for it in pg.items].index("Remove page")
    key(app, I.KEY_C)
    key(app, I.KEY_C)                      # confirm
    assert len(app.pages) == n
    assert all(p["type"] != "music" for p in app.pages_doc["pages"])
    # layout of page 1 -> 10 fields
    app.close_menus()
    app.push(pageedit.layout_menu(app, 0))
    lm = app.top()
    from c706.ui import layouts
    lm.sel = list(layouts.ORDER).index("10")
    key(app, I.KEY_C)
    assert app.pages_doc["pages"][0]["layout"] == "10"
    assert len(app.pages_doc["pages"][0]["fields"]) == 10
    assert len(app.pages[0].cells) == 10
    assert len(config.load_pages(app.root)["pages"][0]["fields"]) == 10


def test_map_zoom_mode_and_buttons(app):
    app.map_view = FakeView()
    app.set_page(2)
    mp = app.page
    assert mp.kind == "map"
    z = mp.zoom
    plus, minus = mp.btn_rects()
    assert plus[2] >= 60 and minus[1] - (plus[1] + plus[3]) >= 16   # hit boxes apart
    tap(app, plus[0] + 10, plus[1] + 10)
    assert mp.zoom == z                    # no map drawn yet: no buttons
    H.ride(app, 2, start=False)
    H.settle(app)
    assert mp.drawn
    tap(app, plus[0] + 10, plus[1] + 10)
    assert mp.zoom == z + 1
    tap(app, minus[0] + 10, minus[1] + 10)
    tap(app, plus[0] + 10, plus[1] + 10)
    assert mp.zoom == z + 1
    key(app, I.KEY_B)
    m = app.top()
    assert m.items[0].label == "Sounds"      # the quick sound switch comes first
    assert m.items[1].label == "Zoom mode"
    key(app, I.KEY_D)
    key(app, I.KEY_C)
    assert app.top() is mp and mp.zoom_mode
    key(app, I.KEY_E)
    key(app, I.KEY_E)
    assert mp.zoom == z - 1
    assert app.page_index == 2             # D/E zoom instead of paging
    app.clock.advance(9000)
    app.frame()
    assert not mp.zoom_mode
    key(app, I.KEY_D)
    assert app.page_index == 3
    # the zoom was stored with the page
    assert config.load_pages(app.root)["pages"][2]["zoom"] == z - 1


class FakeView:
    stale = False

    def __init__(self):
        self.calls = []

    def render(self, surface, x, y, w, h, lat, lon, zoom, heading=None, track=None,
               route=None, theme="day", heading_up=True, pan_x=0, pan_y=0, labels=0, marks=None,
               pois=None, rot_tol=0, stale_ok=False):
        self.calls.append((x, y, w, h, round(lat, 5), zoom, heading, theme, track))
        self.labels = labels
        self.heading_up = heading_up
        surface.fill_rect(x, y, w, h, 0x8410)


def test_map_view_contract_and_redraw_policy(app):
    v = FakeView()
    app.map_view = v
    key(app, I.KEY_C)                      # start: the track begins
    H.ride(app, 10, start=False)
    app.set_page(2)
    H.settle(app)
    assert len(v.calls) == 1
    x, y, w, h, lat, zoom, heading, theme, track = v.calls[0]
    assert (x, y, w) == (0, 32, 320) and h > 300
    assert zoom == 15 and heading == 30.0 and theme == "day" and v.heading_up
    assert track is app.track and len(track) >= 4
    H.settle(app, 8)                       # standing still: no redraw
    assert len(v.calls) == 1
    H.ride(app, 3, start=False)            # moved ~20 m: redraw (at most 1 Hz)
    H.settle(app)
    assert len(v.calls) == 2
    app.page.set_zoom(16)
    H.settle(app, 1)
    assert len(v.calls) == 3 and v.calls[-1][5] == 16


def test_music_page_commands(tmp_path):
    m = FakeMedia("Song", "Artist", "Album", duration_s=200)
    pages = {"version": 1, "pages": [{"type": "music"}, {"type": "data", "layout": "1",
                                                          "fields": [{"src": "speed"}]}]}
    app = H.make_app(tmp_path, media=m, pages=pages)
    H.settle(app)
    from c706.ui.pages.music import CTRL_Y, VOL_Y
    tap(app, 160, CTRL_Y)
    tap(app, 30, CTRL_Y)
    tap(app, 300, CTRL_Y)
    tap(app, 40, VOL_Y + 20)
    tap(app, 280, VOL_Y + 20)
    assert m.log == ["play_pause", "prev", "next", "vol_down", "vol_up"]
    key(app, I.KEY_B)
    key(app, I.KEY_D)                      # (Sounds first)
    key(app, I.KEY_C)                      # first page item: play / pause
    assert m.log[-1] == "play_pause"


def test_music_progress_keeps_the_play_button_whole(tmp_path):
    """The progress line redraws every second; its strip reaches into the
    play / pause circle's top, which must survive it (owner photo 2026-12-30:
    the circle's top cut off flat)."""
    m = FakeMedia("Song", "Artist", "Album", duration_s=200)
    m.command("play_pause")
    pages = {"version": 1, "pages": [{"type": "music"}, {"type": "data", "layout": "1",
                                                          "fields": [{"src": "speed"}]}]}
    app = H.make_app(tmp_path, media=m, pages=pages)
    H.settle(app)
    from c706.ui.pages.music import PLAY_R
    pg = app.page
    s = app.hal.display.surface
    top = pg.ctrl_y - PLAY_R + 3
    assert s.pixel(160, top) == app.theme.accent
    pg.draw_progress(s, 61, 200)
    assert s.pixel(160, top) == app.theme.accent
    assert s.pixel(140, pg.ctrl_y - PLAY_R + 8) == app.theme.accent
    # the bar itself and the time text are still redrawn
    assert s.pixel(24, pg.prog_y) == app.theme.accent
    pg.draw_progress(s, 0, 200)
    assert s.pixel(24 + 5, pg.prog_y) != app.theme.accent


def test_notification_banner_tap_dismiss(app):
    app.notify("Call", "Alex")
    H.settle(app, 1)
    b = app.banner
    assert b is not None
    # page 1 has power and HR on top: the banner sits at the bottom
    assert b.y + b.h == 480 and b.h <= 84
    tap(app, 160, b.y + 10)
    assert app.banner is None
    assert app.page_index == 0
    app.notify("Call", "Alex")
    key(app, I.KEY_B)                      # B closes a banner, no menu
    assert app.banner is None and not app.stack


def test_flushes_are_partial_when_values_change(app):
    H.ride(app, 5)
    H.settle(app)
    d = app.hal.display
    d.flushes.clear()
    d.flushed_px = 0
    H.ride(app, 1, start=False)
    app.clock.advance(300)
    app.frame()
    assert d.flushes
    assert d.flushed_px < 320 * 480        # never the whole screen
    cells = set((c.x, c.y, c.w, c.h) for c in app.page.cells)
    for r in d.flushes:
        assert r in cells or r == (0, 0, 320, 32)   # changed cells, status bar
    d.flushes.clear()
    app.clock.advance(100)
    app.frame()                            # nothing new: nothing flushed
    assert d.flushes == []


def test_main_runs_and_powers_off(tmp_path):
    import asyncio
    from c706 import main
    hal = H.FakeHal(str(tmp_path))
    hal.clock = __import__("c706.compat", None, None, ("SystemClock",)).SystemClock()

    async def go():
        from c706.app import App
        app = App(hal)
        app._t_start -= 10000              # past the power-on hold window
        t = asyncio.ensure_future(main.main(hal, app, devices=False))
        await asyncio.sleep(0.25)
        app.on_key(I.KEY_A, I.RAW_LONG)
        await asyncio.sleep(0.15)
        app.on_key(I.KEY_A, I.RAW_CLICK)
        await asyncio.wait_for(t, 2.0)
        return app

    app = asyncio.run(go())
    assert app.powered_off and hal.off
    assert app.frames > 2


def test_map_zoom_kept_after_two_visits(app):
    # pages_changed swaps in validated copies of the page dicts: the second
    # visit's zoom must reach pages.json too
    app.map_view = FakeView()
    for z in (12, 16):
        app.set_page(2)
        mp = app.page
        mp.set_zoom(z)
        app.set_page(3)
        assert config.load_pages(app.root)["pages"][2]["zoom"] == z
        assert app.pages_doc["pages"][2]["zoom"] == z


def test_map_orientation_kept_after_a_zoom(app):
    app.map_view = FakeView()
    app.set_page(2)
    mp = app.page
    mp.set_zoom(12)
    app.set_page(3)                        # saves the zoom (new page dicts)
    app.set_page(2)
    put = [it for it in mp.menu_items() if it.label == "Map orientation"][0].put
    put("north")
    assert config.load_pages(app.root)["pages"][2]["orient"] == "north"
    assert config.load_pages(app.root)["pages"][2]["zoom"] == 12


def test_power_on_hold_does_not_open_power_off(tmp_path):
    # review 261228-hwsw-review-2 HS7: A is still held from powering on when the
    # app starts; that hold is swallowed up to its release
    a = H.make_app(tmp_path)
    hold(a, I.KEY_A, repeats=6)
    assert a.popup is None and not a.hal.off
    a.clock.advance(5000)
    a.frame()
    hold(a, I.KEY_A, repeats=3)                 # a real hold later still works
    assert isinstance(a.popup, PowerOff)
