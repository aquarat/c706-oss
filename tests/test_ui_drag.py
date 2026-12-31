# SPDX-License-Identifier: GPL-3.0-or-later
"""Drag scrolling and map panning (decision 261228-235951-45).

Drag recognition in c706.input (taps, long taps and swipes keep their
behaviour), list menus that follow the finger, glide and come to rest on a
row, and the map page's pan: snapshot frames during the drag, the pan offset
in map units for both orientations, the re-centre button and timeout, the
touch lock.
"""

import os

import pytest

import test_ui_helpers as H
from c706 import input as I
from c706.ui import menu as M

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)

PACK = os.path.join(H.HERE, "data", "maps", "oakham.c7m")
OAKHAM = (52.660, -0.735)


def run(tt, pts, t0=0, dt=33):
    out = []
    t = t0
    for p in pts:
        ev = tt.poll(p, t)
        if ev is not None:
            out.append(ev)
        t += dt
    return out


def phases(evs):
    return [e[1] if e[0] == I.EV_DRAG else ("ev", e[0]) for e in evs]


# ---------------------------------------------------------------- recognition

SWIPES = [
    [(250, 200), (200, 202), (150, 205), (100, 205), None],
    [(50, 200), (120, 200), (200, 210), None],
    [(160, 400), (160, 330), (165, 250), None],
    [(160, 100), (160, 180), None],
    [(250, 200)] + [(250 - 4 * i, 200) for i in range(1, 40)] + [None],   # slow: no swipe
    [(100, 100), (120, 100), None],                                      # short: no swipe
]


@pytest.mark.parametrize("pts", SWIPES)
def test_drag_end_carries_the_old_swipe(pts):
    old = run(I.TouchTracker(), pts)
    new = run(I.TouchTracker(drags=True), pts)
    assert new[0][0] == I.EV_DRAG and new[0][1] == I.DRAG_START
    assert new[-1][1] == I.DRAG_END
    assert all(e[1] == I.DRAG_MOVE for e in new[1:-1])
    d = new[-1][2]
    assert all(e[2] is d for e in new)
    assert d.swipe == (old[0][1] if old else 0)


def test_taps_and_long_taps_unchanged_with_drags():
    tt = I.TouchTracker(drags=True)
    assert run(tt, [(100, 200), (102, 201), None]) == [(I.EV_TAP, 100, 200)]
    assert run(tt, [(50, 60)] * 30 + [None]) == [(I.EV_LONG_TAP, 50, 60)]
    # a long tap that then moves is not a drag
    pts = [(50, 60)] * 25 + [(50, 120), (50, 200), None]
    assert run(tt, pts) == [(I.EV_LONG_TAP, 50, 60)]
    # inside the slop: still a tap
    assert run(tt, [(100, 100), (110, 108), (114, 100), None]) == [(I.EV_TAP, 100, 100)]


def test_drag_positions_and_moves():
    tt = I.TouchTracker(drags=True)
    evs = run(tt, [(100, 300), (100, 280), (100, 280), (100, 250), (100, 250), None])
    assert phases(evs) == [I.DRAG_START, I.DRAG_MOVE, I.DRAG_END]   # still samples: no move
    d = evs[0][2]
    assert (d.x0, d.y0, d.xs, d.ys) == (100, 300, 100, 280)
    assert (d.dx, d.dy) == (0, -30)                  # from where the drag was recognised
    # the same tuple object every time: no allocation per sample
    assert evs[1] is d.ev_move


def test_velocity_and_rest_before_release():
    tt = I.TouchTracker(drags=True)
    evs = run(tt, [(100, 400), (100, 360), (100, 300), (100, 230), None])
    d = evs[-1][2]
    assert d.vy < -1200 and d.vx == 0                # ~2000 px/s upwards
    evs = run(tt, [(100, 400), (100, 360), (100, 300)] + [(100, 300)] * 5 + [None])
    assert evs[-1][2].vy == 0                        # rested before lifting


def test_queue_coalesces_moves():
    q = I.EventQueue()
    d = I.Drag(0, 0, 0, 20, 0, 0)
    q.put(d.ev_start)
    q.put(d.ev_move)
    q.put(d.ev_move)
    q.put(d.ev_move)
    assert len(q) == 2
    q.put(d.ev_end)
    assert [q.get()[1] for _ in range(3)] == [I.DRAG_START, I.DRAG_MOVE, I.DRAG_END]


# ---------------------------------------------------------------- app plumbing

def touch(app, pts, dt=33):
    for p in pts:
        app.hal.touch.pt = p
        app.clock.advance(dt)
        app.poll_touch(app.clock.ticks_ms())
        app.frame()


def drag_path(x, y0, y1, steps=8, hold=0):
    """Vertical stroke: the second sample is just past the slop (15 px), so
    the drag follows the finger from y0 -/+ 15."""
    sgn = 1 if y1 > y0 else -1
    ys = y0 + sgn * (I.TAP_SLOP + 1)
    pts = [(x, y0), (x, ys)]
    for i in range(1, steps + 1):
        pts.append((x, ys + (y1 - ys) * i // steps))
    pts += [pts[-1]] * hold
    return pts


@pytest.fixture
def app(tmp_path):
    a = H.make_app(tmp_path)
    H.settle(a)
    return a


def test_swipe_still_changes_pages(app):
    touch(app, [(250, 250), (180, 250), (100, 250), None])
    assert app.page_index == 1
    touch(app, [(80, 250), (160, 250), (240, 250), None])
    assert app.page_index == 0
    touch(app, [(160, 100), (160, 180), None])        # swipe down: page menu
    assert app.stack


def test_stroke_that_wakes_the_backlight_does_nothing_else(app):
    app.backlight_on = False
    touch(app, [(250, 250), (180, 250), (100, 250), None])
    assert app.backlight_on and app.page_index == 0


# ---------------------------------------------------------------- menus

def long_menu(app, n=20, log=None):
    def act(i):
        def f(a):
            if log is not None:
                log.append(i)
        return f
    items = [M.Item("Row %d" % i, M.ACTION, action=act(i)) for i in range(n)]
    m = M.ListMenu(app, "Long", items)
    app.push(m)
    app.frame()
    return m


def rest(app, m, limit=60):
    for _ in range(limit):
        if not m.animating:
            return
        app.clock.advance(33)
        app.frame()
    raise AssertionError("still gliding")


def test_menu_follows_the_finger_and_clamps(app):
    m = long_menu(app)
    touch(app, drag_path(160, 400, 200))         # finger still down
    assert m._dragging
    assert m.scroll == 385 - 200                 # from where the drag was recognised
    # pull past the top: clamped at 0
    touch(app, [(160, 380), (160, 470), None])
    assert m.scroll == 0
    rest(app, m)
    assert m.scroll == 0 and m.top == 0
    # far past the end (two strokes): clamped at the last row
    for _ in range(2):
        touch(app, drag_path(160, 465, 40, hold=6) + [None])
        rest(app, m)
    assert m.scroll == m.max_scroll() == (20 - M.VISIBLE) * M.ROW_H


def test_menu_comes_to_rest_on_a_row(app):
    m = long_menu(app)
    touch(app, drag_path(160, 400, 330, hold=6) + [None])      # slow, rested: no fling
    assert m.animating or m.scroll % M.ROW_H == 0
    rest(app, m)
    assert m.scroll % M.ROW_H == 0 and m.top == m.scroll // M.ROW_H
    assert m.top <= m.sel < m.top + M.VISIBLE        # selection moved into view
    assert not app.events._q


def test_menu_fling_goes_further(app):
    m = long_menu(app)
    touch(app, [(160, 420), (160, 380), (160, 320), (160, 250)])
    released = m.scroll                              # 130 px, at about 2000 px/s
    touch(app, [None])
    rest(app, m)
    assert m.scroll >= released + 4 * M.ROW_H


def test_drag_does_not_activate_and_tap_after_drag_does(app):
    log = []
    m = long_menu(app, log=log)
    touch(app, drag_path(160, 400, 290, hold=6) + [None])
    rest(app, m)
    assert log == []
    assert m.scroll == 2 * M.ROW_H                   # 85 px from the slop point -> 2 rows
    y = M.ROWS_Y + M.ROW_H + 20                      # second row on screen
    touch(app, [(100, y), (100, y), None])
    assert log == [3]


def test_tap_while_gliding_only_stops(app):
    log = []
    m = long_menu(app, log=log)
    touch(app, [(160, 420), (160, 380), (160, 320), (160, 250), None])
    assert m.animating
    y = M.ROWS_Y + 20
    touch(app, [(100, y), (100, y), None])
    assert not m.animating and log == [] and m.scroll % M.ROW_H == 0


def test_sideways_drag_in_a_menu_is_back(app):
    long_menu(app)
    touch(app, [(60, 250), (140, 252), (240, 255), None])
    assert not app.stack


def test_keys_unchanged_after_a_drag(app):
    m = long_menu(app)
    for _ in range(3):
        app.on_key(I.KEY_D, I.RAW_CLICK)
    app.frame()
    assert m.sel == 3 and m.scroll == 0
    for _ in range(5):
        app.on_key(I.KEY_D, I.RAW_CLICK)
    app.frame()
    assert m.sel == 8 and m.top == 2 and m.scroll == 2 * M.ROW_H
    touch(app, drag_path(160, 300, 410, hold=6) + [None])   # back to the top
    rest(app, m)
    assert m.top == 0 and m.sel == 6                 # last row shown
    app.on_key(I.KEY_D, I.RAW_CLICK)
    app.frame()
    assert m.sel == 7 and m.top == 1 and m.scroll == M.ROW_H
    app.on_key(I.KEY_E, I.RAW_CLICK)
    app.on_key(I.KEY_E, I.RAW_CLICK)
    app.frame()
    assert m.sel == 5 and m.top == 1


def test_key_during_glide_stops_on_a_row_first(app):
    m = long_menu(app)
    touch(app, [(160, 420), (160, 380), (160, 320), (160, 250), None])
    assert m.animating
    app.on_key(I.KEY_D, I.RAW_CLICK)
    app.frame()
    assert not m.animating and m.scroll % M.ROW_H == 0
    assert m.top <= m.sel < m.top + M.VISIBLE


def test_drag_pixels_match_the_rest_render(app):
    """A drag frame at a row boundary shows exactly what the menu shows at
    rest there (the ring rows are the same pixels as rows drawn in place)."""
    m = long_menu(app)
    m.sel = 5
    m.top = 3
    m.scroll = 3 * M.ROW_H
    m.full = True
    app.frame()
    ref = bytes(app.hal.display.surface.buffer())
    # same position reached by dragging from the top, finger still down
    m.top = 0
    m.scroll = 0
    m.full = True
    app.frame()
    touch(app, drag_path(160, 420, 420 - 15 - 3 * M.ROW_H, steps=12))
    assert m._dragging and m.scroll == 3 * M.ROW_H
    assert bytes(app.hal.display.surface.buffer()) == ref
    touch(app, [None])


def test_ring_rows_are_rendered_once(app):
    m = long_menu(app, n=M.RING_ROWS)
    calls = []
    orig = m.draw_row

    def counting(surf, i, y):
        calls.append(i)
        orig(surf, i, y)
    m.draw_row = counting
    m.full = True
    app.frame()
    first = len(calls)
    assert first == M.VISIBLE
    touch(app, drag_path(160, 440, 100, steps=10) + drag_path(160, 100, 460, steps=10)[1:])
    assert sorted(set(calls)) == list(range(M.RING_ROWS))
    assert len(calls) == len(set(calls))             # none rendered twice
    touch(app, [None])


def test_short_menu_is_not_dragged(app):
    m = M.ListMenu(app, "Short", [M.Item("A"), M.Item("B")])
    app.push(m)
    app.frame()
    touch(app, drag_path(160, 400, 250) + [None])
    assert m.scroll == 0 and not m.animating


# ---------------------------------------------------------------- MapView pan

need_pack = pytest.mark.skipif(not os.path.exists(PACK), reason="tests/data/maps/oakham.c7m missing")


def _mv():
    import c7map
    import gfx
    from c706.maps.pack import Pack
    from c706.maps.view import MapView
    return MapView([Pack(PACK)], gfx, c7map, canvas_margin=48), gfx


def _crop(surf, x, y, w, h):
    buf = bytes(surf.buffer())
    out = []
    for r in range(y, y + h):
        out.append(buf[(r * surf.width + x) * 2:(r * surf.width + x + w) * 2])
    return b"".join(out)


@need_pack
@pytest.mark.parametrize("heading,up", [(None, False), (30.0, True), (250.0, True)])
def test_pan_frame_then_render_agree(heading, up):
    """The pan frame of a drag shows the same map as a fresh render with the
    pan offset of that drag, in both orientations; the position arrow moves
    with the finger in screen space."""
    mv, gfx = _mv()
    s1 = gfx.Surface(320, 480)
    lat, lon = OAKHAM
    kw = dict(heading=heading, heading_up=up, theme="day")
    mv.render(s1, 0, 32, 320, 400, lat, lon, 15, **kw)
    ax, ay = mv.arrow_xy
    assert mv.begin_pan()
    ddx, ddy = 23, -31
    mv.pan_frame(s1, ddx, ddy)
    px, py = mv.screen_to_world(ddx, ddy)
    s2 = gfx.Surface(320, 480)
    mv.render(s2, 0, 32, 320, 400, lat, lon, 15, pan_x=px, pan_y=py, **kw)
    assert mv.reused                                  # inside the margin: no raster
    bx, by = mv.arrow_xy
    assert abs(bx - (ax + ddx)) <= 1 and abs(by - (ay + ddy)) <= 1
    a = _crop(s1, 0, 32, 320, 400)
    b = _crop(s2, 0, 32, 320, 400)
    same = sum(1 for i in range(0, len(a), 2) if a[i:i + 2] == b[i:i + 2])
    assert same >= 0.995 * (len(a) // 2), same / (len(a) // 2)


@need_pack
def test_pan_frame_beyond_the_snapshot_is_background():
    from c706.maps import style
    mv, gfx = _mv()
    s = gfx.Surface(320, 480)
    mv.render(s, 0, 32, 320, 400, OAKHAM[0], OAKHAM[1], 15, theme="day")
    assert mv.begin_pan()
    assert not mv.pan_exposed(40, -40)
    assert mv.pan_exposed(120, 0)
    mv.pan_frame(s, 120, 0)
    bg = style.colour("day", "background")
    for y in (40, 200, 420):
        assert s.pixel(10, y) == bg and s.pixel(60, y) == bg
    assert s.pixel(10, 20) == 0                       # outside the view: untouched


@need_pack
def test_pan_frame_allocates_little_and_rasters_nothing():
    mv, gfx = _mv()
    s = gfx.Surface(320, 480)
    mv.render(s, 0, 32, 320, 400, OAKHAM[0], OAKHAM[1], 15, theme="day")
    mv.begin_pan()
    calls = []
    mv._flush = lambda *a: calls.append(1) or 0
    for i in range(30):
        mv.pan_frame(s, i * 5, -i * 3)
    assert calls == []


# ---------------------------------------------------------------- map page

@pytest.fixture
def map_app(tmp_path):
    import shutil
    from c706 import config
    d = tmp_path / "c706" / "maps"
    d.mkdir(parents=True)
    shutil.copy(PACK, str(d / "test-oakham.c7m"))
    pages = config.default_pages()
    app = H.make_app(tmp_path, pages=pages)
    app._test_origin = OAKHAM
    app.settings.set("touch_ride", "on")      # the lock has its own test
    H.ride(app, 20)
    app.set_page(2)
    H.settle(app)
    assert app.page.kind == "map" and app.page.drawn
    return app


def counting_view(page):
    v = page.view
    n = []
    orig = v.render

    def render(*a, **kw):
        n.append(kw.get("pan_x", 0))
        return orig(*a, **kw)
    v.render = render
    return n


def map_drag(app, dx, dy, steps=8, hold=4, release=True):
    pg = app.page
    x, y, w, h = pg.map_rect
    x0 = x + w // 2 - dx // 2
    y0 = y + h // 2 - dy // 2
    pts = [(x0 + dx * i // steps, y0 + dy * i // steps) for i in range(steps + 1)]
    pts += [pts[-1]] * hold
    if release:
        pts.append(None)
    touch(app, pts)


@need_pack
def test_map_pans_with_blits_and_renders_on_release(map_app):
    app = map_app
    pg = app.page
    calls = counting_view(pg)
    ax, ay = pg.view.arrow_xy
    map_drag(app, 60, 40, release=False)
    assert pg.pan_frames >= 5 and calls == []         # no render while the finger moves
    touch(app, [None])
    assert pg.panned and len(calls) == 1
    bx, by = pg.view.arrow_xy
    # 60 / 40 px less what the slop swallowed before the drag was recognised
    assert 40 <= bx - ax <= 60 and 25 <= by - ay <= 40
    assert app.page_index == 2


@need_pack
def test_map_flick_is_still_a_page_swipe(map_app):
    app = map_app
    pg = app.page
    touch(app, [(250, 200), (180, 200), (100, 200), None])
    assert app.page_index == 3 and not pg.panned


@need_pack
def test_recentre_button_and_timeout(map_app):
    app = map_app
    pg = app.page
    map_drag(app, -50, 30)
    assert pg.panned
    r = pg.centre_rect()
    assert pg.touch_button(r[0] + 20, r[1] + 20)
    touch(app, [(r[0] + 20, r[1] + 20), (r[0] + 20, r[1] + 20), None])
    assert not pg.panned
    map_drag(app, -50, 30)
    assert pg.panned
    app.clock.advance(19000)
    app.frame()
    assert pg.panned
    app.clock.advance(1500)
    app.frame()
    assert not pg.panned                              # 20 s with a ride on
    map_drag(app, 40, 0)
    app.set_page(3)
    app.set_page(2)
    assert not pg.panned and not app.page.panned      # leaving the page re-centres


@need_pack
@pytest.mark.parametrize("orient", ["heading", "north"])
def test_pan_survives_zoom_and_orientation(map_app, orient):
    app = map_app
    pg = app.page
    pg.orient = orient
    pg._map_dirty = True
    H.settle(app, 2)
    map_drag(app, 0, 80)
    px, py = pg.pan_x, pg.pan_y
    assert pg.panned
    pg.set_zoom(pg.zoom + 1)
    H.settle(app, 2)
    assert (pg.pan_x, pg.pan_y) == (px, py)          # map units: the same place
    ax, ay = pg.view.arrow_xy
    x, y, w, h = pg.map_rect
    # one zoom step up doubles the arrow's distance from the anchor
    assert ay - (y + h * (0.65 if orient == "heading" else 0.5)) > 100


@need_pack
def test_resting_finger_renders_the_exposed_map(map_app):
    app = map_app
    pg = app.page
    calls = counting_view(pg)
    map_drag(app, 150, 0, hold=0, release=False)
    assert calls == []
    for _ in range(10):                               # finger rests ~330 ms
        touch(app, [app.hal.touch.pt])
    assert len(calls) == 1 and pg._drag is not None   # rendered mid-drag, still dragging
    assert not pg.view.pan_exposed(0, 0)
    touch(app, [None])
    assert pg.panned


@need_pack
def test_panning_under_the_touch_lock(map_app):
    app = map_app
    pg = app.page
    app.settings.set("touch_ride", "map")
    app.ride.state = "running"
    app.tel.put("speed", 8.0)
    assert app.touch_locked()
    map_drag(app, 60, 0)
    assert pg.panned                                  # touch_ride "map": live like +/-
    pg.recentre()
    touch(app, [(250, 200), (180, 200), (100, 200), None])   # flick: no page change
    assert app.page_index == 2
    pg.recentre()
    H.settle(app, 1)
    app.settings.set("touch_ride", "off")
    map_drag(app, 60, 0)
    assert not pg.panned


@need_pack
def test_no_pan_without_memory_for_the_snapshot(map_app):
    app = map_app
    pg = app.page

    def fail():
        raise MemoryError
    pg.view.begin_pan = fail
    map_drag(app, 60, 0)
    assert not pg.panned and pg._drag is None


def test_info_list_follows_a_drag_by_rows(app):
    from c706.ui.pages.status import InfoList
    rows = [("Row %d" % i, str(i)) for i in range(20)]
    il = InfoList(app, "Info", lambda: rows)
    app.push(il)
    app.frame()
    touch(app, drag_path(160, 420, 420 - 15 - 3 * M.ROW_H - 20))
    assert il.top == 3                               # 188 px: three rows
    touch(app, [(160, 420 - 15 - 3 * M.ROW_H + 90), None])
    assert il.top == 1 and app.top() is il
    touch(app, [(60, 250), (140, 252), (240, 255), None])     # sideways: back
    assert app.top() is not il
