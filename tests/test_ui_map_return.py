# SPDX-License-Identifier: GPL-3.0-or-later
"""Back on the map page at once (decision 261229-204911-100): the MapView's
retained canvas is shown in the first frame after the page switch, shifted
for the rider's movement and with the position, route, track, north
indicator and buttons drawn for it; the up-to-date map follows in the next
pass (not under a finger). A turn of up to ROT_TOL degrees keeps the
canvas's rotation, so no tile is decoded."""

import math
import os
import shutil

import pytest

import test_ui_helpers as H
from c706 import config
from c706 import input as I
from c706.ui.pages import map as M

PACK = os.path.join(H.HERE, "data", "maps", "oakham.c7m")
OAKHAM = (52.660, -0.735)
pytestmark = [
    pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built"),
    pytest.mark.skipif(not os.path.exists(PACK), reason="tests/data/maps/oakham.c7m missing"),
]


# ---------------------------------------------------------------- MapView

def _view():
    import gfx
    from c706.maps.pack import Pack
    from c706.maps.view import MapView
    mv = MapView([Pack(PACK)], canvas_margin=48)
    tiles = []
    orig = mv._flush

    def flush(*a):
        tiles.append(len(a[1]))
        return orig(*a)
    mv._flush = flush
    return mv, gfx.Surface(320, 351), tiles


def _north(lat, metres):
    return lat + metres / 111320.0


def test_small_turn_keeps_the_canvas_rotation():
    mv, s, tiles = _view()
    mv.render(s, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=30.0, labels=8)
    assert mv.rot == 30 and tiles
    del tiles[:]
    mv.render(s, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=34.0, labels=8, rot_tol=5)
    assert mv.rot == 30 and mv.reused and not mv.stale and tiles == []
    # without the tolerance (the page's own redraws) the map turns as before
    mv.render(s, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=34.0, labels=8)
    assert mv.rot == 33 and not mv.reused and tiles
    # more than the tolerance: rendered at the heading
    del tiles[:]
    mv.render(s, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=45.0, labels=8, rot_tol=5)
    assert mv.rot == 45 and tiles and not mv.stale


def test_stale_canvas_shown_beyond_the_margin_without_decoding():
    mv, s, tiles = _view()
    mv.render(s, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=30.0, labels=8)
    ax0, ay0 = mv.arrow_xy
    del tiles[:]
    lat1 = _north(OAKHAM[0], 300)          # about 100 px at z15: beyond the 48 px margin
    mv.render(s, 0, 0, 320, 351, lat1, OAKHAM[1], 15, heading=80.0, labels=8, stale_ok=True)
    assert mv.stale and mv.reused and tiles == []
    assert mv.rot == 30                     # drawn with the canvas's own rotation
    assert mv.arrow_xy == (ax0, ay0)        # the position stays at the anchor
    # the exposed edge is background
    from c706.maps import style
    bg = style.colour("day", "background")
    sx, sy = mv._sx, mv._sy
    assert abs(sx) >= 48 or abs(sy) >= 48
    if sy < 0:
        assert s.pixel(160, 0) == bg
    # the same call without stale_ok renders as before
    mv.render(s, 0, 0, 320, 351, lat1, OAKHAM[1], 15, heading=80.0, labels=8)
    assert not mv.stale and not mv.reused and mv.rot == 81 and tiles


def test_far_move_or_other_zoom_renders_even_with_stale_ok():
    mv, s, tiles = _view()
    mv.render(s, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=30.0)
    del tiles[:]
    far = _north(OAKHAM[0], 1500)          # more than a view away
    mv.render(s, 0, 0, 320, 351, far, OAKHAM[1], 15, heading=80.0, stale_ok=True)
    assert not mv.stale and tiles and mv.rot == 81
    del tiles[:]
    mv.render(s, 0, 0, 320, 351, far, OAKHAM[1], 14, heading=80.0, stale_ok=True)
    assert not mv.stale and tiles
    del tiles[:]
    mv.render(s, 0, 0, 320, 351, far, OAKHAM[1], 14, heading=80.0, theme="night", stale_ok=True)
    assert not mv.stale and tiles


def test_stale_frame_then_pan_snapshot_is_consistent():
    """begin_pan after a stale render composes the canvas with the overlays
    at the stale geometry (the page does not pan a stale map, but the view
    must stay coherent)."""
    mv, s, tiles = _view()
    mv.render(s, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=30.0)
    mv.render(s, 0, 0, 320, 351, _north(OAKHAM[0], 300), OAKHAM[1], 15, heading=30.0,
              stale_ok=True)
    assert mv.stale
    before = bytes(s.buffer())
    assert mv.begin_pan()
    s.fill(0)
    mv.pan_frame(s, 0, 0)
    assert bytes(s.buffer()) == before


# ---------------------------------------------------------------- the page

@pytest.fixture
def map_app(tmp_path):
    d = tmp_path / "c706" / "maps"
    d.mkdir(parents=True)
    shutil.copy(PACK, str(d / "test-oakham.c7m"))
    app = H.make_app(tmp_path, pages=config.default_pages())
    app._test_origin = OAKHAM
    app.settings.set("touch_ride", "on")
    # a route along the ride's line, so the overlay is checked too
    lat0, lon0 = OAKHAM
    app.route = [(lat0 + t * 0.00005, lon0 + t * 0.00003 + 0.0004) for t in range(0, 400, 10)]
    H.ride(app, 20)
    app.set_page(2)
    H.settle(app)
    assert app.page.kind == "map" and app.page.drawn
    return app


def renders(pg):
    """[tiles_drawn of each MapView.render that decoded tiles]."""
    v = pg.view
    out = []
    orig = v.render

    def render(*a, **kw):
        r = orig(*a, **kw)
        if not v.reused:
            out.append(r)
        return r
    v.render = render
    return out


def swipe_to(app, d):
    app.handle((I.EV_SWIPE, d, 0))
    app.clock.advance(33)
    app.frame()


def same_as_fresh_map(app):
    """The screen equals a full redraw from a re-rendered canvas."""
    buf = bytes(app.hal.display.surface.buffer())
    app.page.view.invalidate()
    app.invalidate_all()
    app.frame(app.clock.ticks_ms())
    return buf == bytes(app.hal.display.surface.buffer())


def hold_position(app):
    tel = app.tel
    pos = [(k, tel.get(k)) for k in ("lat", "lon", "heading", "speed")]

    def put():
        for k, v in pos:
            tel.put(k, v)
    return put


def test_back_after_riding_shows_the_canvas_then_the_current_map(map_app):
    app = map_app
    pg = app.page
    rot0 = pg.view.rot
    swipe_to(app, I.SWIPE_LEFT)
    assert app.page_index == 3
    H.ride(app, 60)                         # about 330 m on: beyond the canvas margin
    app.tel.put("heading", 75.0)            # and a turn
    put = hold_position(app)
    rec = renders(pg)
    put()
    swipe_to(app, I.SWIPE_RIGHT)
    assert app.page_index == 2
    # first frame: the retained canvas, no tile decoded
    assert rec == [] and pg.stale and pg.drawn and pg.animating
    assert pg.view.rot == rot0 and pg._nrot == rot0      # indicator matches the shown map
    assert not pg.drag_ok(160, 200)          # a flick on it is the page swipe
    # next pass: the current map
    put()
    app.clock.advance(33)
    app.frame()
    assert len(rec) == 1 and not pg.stale and not pg.animating
    assert pg.view.rot == 75 and pg._nrot == 75
    assert pg.drag_ok(160, 200)
    put()
    assert same_as_fresh_map(app)


def test_back_without_moving_or_after_a_small_turn_decodes_nothing(map_app):
    app = map_app
    pg = app.page
    rot0 = pg.view.rot
    swipe_to(app, I.SWIPE_LEFT)
    app.tel.put("heading", rot0 + 4.0)
    put = hold_position(app)
    rec = renders(pg)
    put()
    swipe_to(app, I.SWIPE_RIGHT)
    assert rec == [] and not pg.stale and pg.view.rot == rot0
    for _ in range(3):
        put()
        app.clock.advance(250)
        app.frame()
    assert rec == []                        # under 5 degrees: the page's own rule too
    # a turn of 5 degrees or more redraws on the page as before
    app.tel.put("heading", rot0 + 9.0)
    put = hold_position(app)
    put()
    app.clock.advance(1000)
    app.frame()
    assert len(rec) == 1 and pg.view.rot == rot0 + 9


def test_current_map_waits_for_the_finger_to_lift(map_app):
    app = map_app
    pg = app.page
    swipe_to(app, I.SWIPE_LEFT)
    H.ride(app, 60)
    put = hold_position(app)
    rec = renders(pg)
    put()
    swipe_to(app, I.SWIPE_RIGHT)
    assert pg.stale
    app.touch.down = True                   # the rider is already swiping on
    for _ in range(3):
        put()
        app.clock.advance(33)
        app.frame()
    assert rec == [] and pg.stale
    app.touch.down = False
    put()
    app.clock.advance(33)
    app.frame()
    assert len(rec) == 1 and not pg.stale


def test_leaving_while_stale_and_coming_back(map_app):
    app = map_app
    pg = app.page
    swipe_to(app, I.SWIPE_LEFT)
    H.ride(app, 60)
    put = hold_position(app)
    put()
    swipe_to(app, I.SWIPE_RIGHT)
    assert pg.stale
    put()
    swipe_to(app, I.SWIPE_LEFT)             # on again before the map caught up
    assert app.page_index == 3 and not pg.stale and not pg.animating
    put()
    swipe_to(app, I.SWIPE_RIGHT)
    assert pg.stale
    put()
    app.clock.advance(33)
    app.frame()
    assert not pg.stale
    put()
    assert same_as_fresh_map(app)


def test_radar_strip_over_the_stale_map_and_after(map_app):
    import test_ui_radar as RT
    from c706.ui import radar as R
    app = map_app
    pg = app.page
    swipe_to(app, I.SWIPE_LEFT)
    H.ride(app, 60)
    put = hold_position(app)
    put()
    app.tel.put("radar_targets", RT.TWO)
    swipe_to(app, I.SWIPE_RIGHT)
    assert pg.stale and app.radar.drawn
    shown = RT.strip_px(app)
    put()
    app.tel.put("radar_targets", RT.TWO)
    app.clock.advance(33)
    app.frame()
    assert not pg.stale and app.radar.drawn
    assert RT.strip_px(app) == shown, "the strip is drawn over the current map"
    for _ in range(40):
        put()
        RT.step(app, ())
        if app.radar.state == R.HIDDEN:
            break
    assert app.radar.state == R.HIDDEN
    put()
    assert same_as_fresh_map(app)


def test_north_up_and_labels_after_return(map_app):
    app = map_app
    pg = app.page
    pg.set_orient("north")
    H.settle(app)
    assert pg.view.rot == 0
    swipe_to(app, I.SWIPE_LEFT)
    H.ride(app, 60)
    put = hold_position(app)
    put()
    swipe_to(app, I.SWIPE_RIGHT)
    assert pg.stale and pg.view.rot == 0
    put()
    app.clock.advance(33)
    app.frame()
    assert not pg.stale and pg.view.rot == 0 and pg.view.labels_placed > 0
    put()
    assert same_as_fresh_map(app)


def test_menu_closed_over_the_map_uses_the_canvas(map_app):
    """App.pop() calls enter(): closing the page menu shows the canvas too."""
    app = map_app
    pg = app.page
    put = hold_position(app)
    rec = renders(pg)
    app.open_menu()
    put()
    app.clock.advance(250)
    app.frame()
    app.close_menus()
    put()
    app.clock.advance(33)
    app.frame()
    assert rec == [] and not pg.stale
    assert math.isfinite(pg.view.rot)


# ---------------------------------------------------------------- MicroPython

MPY = os.environ.get("C706_MPUNIX", os.path.join(H.ROOT, "build", "mpunix", "micropython"))
BENCH = os.path.join(H.ROOT, "tools", "map_switch_bench.py")


@pytest.mark.skipif(not os.path.exists(MPY), reason="build/mpunix/micropython not built")
def test_switch_bench_under_micropython():
    """tools/map_switch_bench.py on the unix port (real gfx / c7map): back
    after riding on, the swipe frame shows the canvas and is far cheaper
    than the render that follows; back after a small turn nothing follows."""
    import json
    import subprocess
    r = subprocess.run([MPY, "-c", "import gfx, c7map"], capture_output=True, text=True,
                       timeout=30)
    if r.returncode != 0:
        pytest.skip("build/mpunix/micropython was built without gfx / c7map")
    r = subprocess.run([MPY, "-X", "heapsize=16M", BENCH, PACK], capture_output=True,
                       text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    res = None
    for line in r.stdout.splitlines():
        if line.startswith("RESULT "):
            res = json.loads(line[7:])
    assert res is not None and res["impl"] == "micropython", r.stdout + r.stderr
    print(r.stdout)
    for k in ("back_moved", "back_turned"):
        c = res[k]
        assert c["stale"] and c["reused"] and c["next_map_us"] > 0, c
        assert c["frame_us"] * 3 < c["next_us"], c
    for k in ("back_still", "back_jitter"):
        c = res[k]
        assert c["reused"] and not c["stale"] and c["next_map_us"] == 0, c
