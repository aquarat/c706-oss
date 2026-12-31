# SPDX-License-Identifier: GPL-3.0-or-later
"""The map page's north indicator and the map data notice off the map
(decisions 261229-150617-64 and 261229-150617-65): pointer maths against the
map's own rotation, placement clear of the other map controls and the radar
strip, the tap that switches Heading up / North up (banner, saved to the
pages file), redraws only with the map, no attribution text on the map, and
the notice in the page menu, Menu > About and the web app's info.
"""

import math
import os
import shutil

import pytest

import test_ui_helpers as H
from c706 import config
from c706.maps import catalog
from c706.ui import layouts
from c706.ui.pages import map as M
from c706.ui.radar import W as RADAR_W

PACK = os.path.join(H.HERE, "data", "maps", "oakham.c7m")
OAKHAM = (52.660, -0.735)
need_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)
need_pack = pytest.mark.skipif(not os.path.exists(PACK), reason="tests/data/maps/oakham.c7m missing")


# ---------------------------------------------------------------- maths

@pytest.mark.parametrize("rot,angle", [(0, 0), (30, 330), (90, 270), (180, 180), (270, 90),
                                       (357, 3)])
def test_north_angle(rot, angle):
    assert M.north_angle(rot) == angle


@pytest.mark.parametrize("rot,tip", [(0, (0, -1)), (90, (-1, 0)), (180, (0, 1)), (270, (1, 0))])
def test_needle_tip_points_north_on_the_turned_map(rot, tip):
    from array import array
    xy = M.needle(rot, 100, 200, array("h", [0] * 6))
    assert (xy[0], xy[1]) == (100 + tip[0] * M.COMPASS_TIP, 200 + tip[1] * M.COMPASS_TIP)
    # the base is COMPASS_BASE from the centre, COMPASS_HW either side
    bx = (xy[2] + xy[4]) / 2.0
    by = (xy[3] + xy[5]) / 2.0
    assert abs(math.hypot(bx - 100, by - 200) - M.COMPASS_BASE) <= 1
    assert abs(math.hypot(xy[2] - xy[4], xy[3] - xy[5]) - 2 * M.COMPASS_HW) <= 1.5


@pytest.mark.parametrize("rot", [0, 33, 135, 222, 300])
def test_needle_matches_the_angle(rot):
    from array import array
    xy = M.needle(rot, 0, 0, array("h", [0] * 6))
    a = math.degrees(math.atan2(xy[0], -xy[1])) % 360
    d = abs(a - M.north_angle(rot)) % 360
    assert min(d, 360 - d) < 3


@need_gfx
@need_pack
@pytest.mark.parametrize("heading", [0.0, 31.0, 95.0, 181.0, 268.0])
def test_needle_follows_the_rendered_map(heading):
    """MapView.rot is the rotation the map was drawn with: world north drawn
    on the screen points where north_angle says."""
    import gfx
    from c706.maps import proj
    from c706.maps.pack import Pack
    from c706.maps.view import MapView
    mv = MapView([Pack(PACK)])
    s = gfx.Surface(320, 351)
    mv.render(s, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=heading, heading_up=True)
    assert mv.rot == int(math.floor(heading / 3 + 0.5)) * 3 % 360
    # a point north of the position, on the screen
    k = proj.scale(15)
    fx, fy = mv._to_screen(0, -1000 * k, mv._last[10], mv._last[11])
    a = math.degrees(math.atan2(fx, -fy)) % 360
    d = abs(a - M.north_angle(mv.rot)) % 360
    assert min(d, 360 - d) < 1
    mv.render(s, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=heading, heading_up=False)
    assert mv.rot == 0
    mv.render(s, 0, 0, 320, 351, OAKHAM[0], OAKHAM[1], 15, heading=None, heading_up=True)
    assert mv.rot == 0


# ---------------------------------------------------------------- placement

def _boxes_overlap(a, b):
    return a[0] < b[0] + b[2] and b[0] < a[0] + a[2] and a[1] < b[1] + b[3] and b[1] < a[1] + a[3]


def _slop(r):
    # MapPage._hit's slop around the zoom and re-centre buttons
    return (r[0] - 6, r[1] - 4, r[2] + 12, r[3] + 8)


@need_gfx
@pytest.mark.parametrize("bars", [None, "thin", "medium_labels"])
@pytest.mark.parametrize("nfields", [0, 1, 2, 3, 4])
def test_indicator_clear_of_the_other_controls(tmp_path, nfields, bars):
    settings = {}
    if bars is not None:
        settings = {"hr_bar": True, "power_bar": True}
        if bars == "medium_labels":
            settings["bar_size"] = "medium"
            settings["bar_labels"] = True
    fields = [{"src": s} for s in ("speed", "distance", "power_3s", "hr")][:nfields]
    pages = {"version": 1, "pages": [{"type": "map", "zoom": 15, "orient": "heading",
                                      "fields": fields}]}
    app = H.make_app(tmp_path, pages=pages, settings=settings)
    pg = app.pages[0]
    mx, my, mw, mh = pg.map_rect
    hit = pg.north_rect()
    # tap box inside the map, 60 px wide and at least 52 px high
    assert mx <= hit[0] and hit[0] + hit[2] <= mx + mw
    assert my <= hit[1] and hit[1] + hit[3] <= my + mh
    assert hit[2] == M.COMPASS_HIT and hit[3] >= 52
    # disc and pointer (any rotation) inside the map, clear of a radar strip on
    # either side by 8 px and of the scale bar's corner
    t = M.COMPASS_TIP
    ext = (pg._ncx - t, pg._ncy - t, 2 * t + 1, 2 * t + 1)
    assert mx <= ext[0] and ext[0] + ext[2] <= mx + mw and ext[1] + ext[3] <= my + mh
    assert ext[0] + ext[2] <= layouts.SCREEN_W - RADAR_W - 7
    assert ext[0] >= RADAR_W + 8
    assert ext[0] > 10 + M.SCALE_MAX_PX + 8 + 4 + 40
    # never under the zoom buttons or the re-centre button (also in zoom mode)
    plus, minus = pg.btn_rects()
    for r in (plus, minus, pg._centre):
        assert not _boxes_overlap(hit, _slop(r)), (hit, r)
        assert not _boxes_overlap(ext, r)
    pg.zoom_mode = True
    assert not _boxes_overlap(hit, _slop(pg.centre_rect()))


# ---------------------------------------------------------------- the page

@pytest.fixture
def map_app(tmp_path):
    d = tmp_path / "c706" / "maps"
    d.mkdir(parents=True)
    shutil.copy(PACK, str(d / "test-oakham.c7m"))
    app = H.make_app(tmp_path, pages=config.default_pages())
    app._test_origin = OAKHAM
    H.ride(app, 20)
    app.set_page(2)
    H.settle(app)
    assert app.page.kind == "map" and app.page.drawn
    return app


def tap(app, x, y):
    for p in ((x, y), (x, y), None):
        app.hal.touch.pt = p
        app.clock.advance(33)
        app.poll_touch(app.clock.ticks_ms())
    app.frame()


def _px(app, x, y):
    s = app.hal.display.surface
    buf = s.buffer()
    i = (y * s.width + x) * 2
    return buf[i] | (buf[i + 1] << 8)


@need_gfx
@need_pack
def test_tap_switches_orientation_and_saves_it(map_app):
    app = map_app
    pg = app.page
    assert pg.orient == "heading"
    cx, cy = pg._ncx, pg._ncy
    assert pg.touch_button(cx, cy)
    tap(app, cx, cy)
    assert pg.orient == "north"
    b = app.banner
    assert b is not None and b.title == "North up"
    assert app.pages_doc["pages"][2]["orient"] == "north"
    assert config.load_pages(app.root)["pages"][2]["orient"] == "north"
    H.settle(app)
    assert pg.view.rot == 0 and pg._nrot == 0
    # a corner of the tap box works too (gloves)
    r = pg.north_rect()
    tap(app, r[0] + 1, r[1] + 1)
    assert pg.orient == "heading" and app.banner.title == "Heading up"
    assert config.load_pages(app.root)["pages"][2]["orient"] == "heading"
    H.settle(app)
    assert pg.view.rot == 30 and pg._nrot == 30
    # the page menu shows the same setting
    from c706.ui.settings import main_menu
    m = main_menu(app)
    m.enter()
    it = [i for i in m.items if i.label == "Map orientation"][0]
    assert it.get() == "heading"
    it.put("north")
    assert pg.orient == "north" and config.load_pages(app.root)["pages"][2]["orient"] == "north"


@need_gfx
@need_pack
def test_tap_works_under_the_touch_lock_with_map_controls(map_app):
    app = map_app
    app.settings.set("touch_ride", "map")
    H.ride(app, 2, start=False)
    assert app.touch_locked()
    pg = app.page
    tap(app, pg._ncx, pg._ncy)
    assert pg.orient == "north"
    app.settings.set("touch_ride", "off")
    tap(app, pg._ncx, pg._ncy)
    assert pg.orient == "north"            # everything locked


@need_gfx
@need_pack
def test_indicator_drawn_in_both_orientations_and_only_over_tiles(map_app):
    app = map_app
    pg = app.page
    th = app.theme
    # a pixel of the disc beside the "N"
    x = pg._ncx - M.COMPASS_D // 2 + 4
    y = pg._ncy
    assert _px(app, x, y) == th.popup_bg
    tap(app, pg._ncx, pg._ncy)             # north up
    app.banner.close()
    H.settle(app)
    assert _px(app, x, y) == th.popup_bg
    # pointer straight up: just under its tip
    assert _px(app, pg._ncx, pg._ncy - M.COMPASS_TIP + 3) == th.bad
    # no fix: no map, no indicator, and its place does not take taps
    app.tel.put("lat", None)
    pg._map_dirty = True
    H.settle(app)
    assert not pg.drawn and not pg.touch_button(pg._ncx, pg._ncy)
    assert _px(app, x, y) == th.map_bg


@need_gfx
@need_pack
def test_indicator_redraws_only_with_the_map(map_app, monkeypatch):
    app = map_app
    pg = app.page
    calls = []
    real = M.needle

    def spy(rot, cx, cy, xy):
        calls.append(rot)
        return real(rot, cx, cy, xy)
    monkeypatch.setattr(M, "needle", spy)
    renders = []
    orig = pg.view.render

    def render(*a, **kw):
        renders.append(kw.get("heading"))
        return orig(*a, **kw)
    pg.view.render = render
    mx, my, mw, mh = pg.map_rect

    def frames(n, head):
        flushed = []
        for _ in range(n):
            app.tel.put("heading", head)
            app.tel.put("speed", 8.0)
            app.tel.put("lat", app.tel.get("lat"))
            app.tel.put("lon", app.tel.get("lon"))
            del app.hal.display.flushes[:]
            app.clock.advance(250)
            app.frame()
            flushed.extend(app.hal.display.flushes)
        return flushed

    # 3 degrees: the map is not drawn again, nor the indicator
    fl = frames(8, 33.0)
    assert renders == [] and calls == []
    assert not [f for f in fl if _boxes_overlap(f, (mx, my, mw, mh))]
    # 4 degrees from the map drawn: still nothing (the map turns at 5)
    frames(8, 34.0)
    assert renders == [] and calls == []
    # 10 degrees: one map render, the pointer worked out once, flushed with
    # the map (no rectangle of its own outside the map)
    fl = frames(8, 40.0)
    assert len(renders) == 1 and calls == [39]
    assert pg.view.rot == 39
    hit = [f for f in fl if _boxes_overlap(f, (mx, my, mw, mh))]
    assert hit and all(f[0] >= mx and f[1] >= my and f[0] + f[2] <= mx + mw and
                       f[1] + f[3] <= my + mh for f in hit)
    # pan frames redraw it from the cached points
    from test_ui_drag import map_drag
    app.settings.set("touch_ride", "on")
    n = pg.pan_frames
    map_drag(app, 40, 30, release=False)
    assert pg.pan_frames > n and calls == [39]
    assert _px(app, pg._ncx - M.COMPASS_D // 2 + 4, pg._ncy) == app.theme.popup_bg


# ---------------------------------------------------------------- attribution off the map

class _Spy:
    """A surface stand-in recording text; everything else goes to the real one."""

    def __init__(self, real):
        self.real = real
        self.texts = []

    def text(self, font, s, *a):
        self.texts.append(s)
        return self.real.text(font, s, *a)

    def __getattr__(self, name):
        return getattr(self.real, name)


@need_gfx
def test_no_attribution_text_on_the_map(tmp_path):
    from test_ui_app import FakeView
    app = H.make_app(tmp_path, pages=config.default_pages())
    app.map_view = FakeView()
    H.ride(app, 5)
    app.set_page(2)
    H.settle(app)
    pg = app.page
    assert pg.drawn
    spy = _Spy(app.hal.display.surface)
    pg.draw_map(spy, OAKHAM[0], OAKHAM[1], 30.0)
    pg.zoom_mode = True
    pg.draw_buttons(spy)
    assert spy.texts and set(spy.texts) <= {"N", "200 m", "Zoom: D in, E out, C done"}, spy.texts
    for t in spy.texts:
        assert "OpenStreetMap" not in t and "\u00a9" not in t
    assert not hasattr(M, "ATTRIBUTION")


@need_gfx
@need_pack
def test_notice_in_the_page_menu(map_app):
    from c706.ui.settings import main_menu
    m = main_menu(map_app)
    m.enter()
    labels = [i.label for i in m.items]
    assert labels[:3] == ["Sounds", "Zoom mode", "Map orientation"]
    assert "\u00a9 OpenStreetMap contributors" in labels
    i = labels.index("\u00a9 OpenStreetMap contributors")
    assert not m.items[i].selectable() and i < labels.index("Pages")


@need_gfx
def test_about_lists_the_data_notices_and_licences(tmp_path):
    from c706 import VERSION
    from c706.ui.pages.status import about_rows
    app = H.make_app(tmp_path)
    rows = about_rows(app)
    assert rows[0] == ("Firmware", "c706-oss " + VERSION)
    i = rows.index(("Map data", None))
    assert rows[i + 1:i + 4] == [("\u00a9 OpenStreetMap contributors", ""), ("Licence", "ODbL 1.0"),
                                 ("openstreetmap.org/copyright", "")]
    j = rows.index(("Elevation data", None))
    assert rows[j + 1] == ("Copernicus DEM \u00a9 DLR, Airbus", "")
    k = rows.index(("Software", None))
    assert ("MicroPython", "MIT") in rows[k:] and ("Noto Sans font", "OFL 1.1") in rows[k:]
    assert ("Licence", "GPL-3.0-or-later") in rows[:i]


@need_gfx
@need_pack
def test_about_uses_the_open_packs_metadata(map_app):
    from c706.ui.pages.status import about_rows
    app = map_app
    app.map_packs[0].meta = dict(app.map_packs[0].meta, attribution="\u00a9 Test data",
                                 licence="CC-BY-4.0", licence_url="https://example.org/l")
    rows = about_rows(app)
    i = rows.index(("Map data", None))
    assert rows[i + 1:i + 4] == [("\u00a9 Test data", ""), ("Licence", "CC-BY-4.0"),
                                 ("example.org/l", "")]


# ---------------------------------------------------------------- catalogue notices

def test_notices_default_dedupe_and_order():
    osm = (catalog.OSM_ATTRIBUTION, "ODbL 1.0", catalog.OSM_LICENCE_URL)
    assert catalog.notices([]) == [osm]
    assert catalog.notices([{}, {"attribution": ""}, {"attribution": 5}]) == [osm]
    m = {"attribution": catalog.OSM_ATTRIBUTION, "licence": "ODbL-1.0",
         "licence_url": catalog.OSM_LICENCE_URL}
    other = {"attribution": "\u00a9 X", "licence": "CC0-1.0"}
    assert catalog.notices([m, m, other, m]) == [osm, ("\u00a9 X", "CC0-1.0", "")]
    assert catalog.licence_name("ODbL-1.0") == "ODbL 1.0"


def test_catalogue_carries_its_notice():
    c = catalog.parse('{"catalog": 1, "attribution": "\\u00a9 OpenStreetMap contributors", '
                      '"licence": "ODbL-1.0", "licence_url": "https://www.openstreetmap.org/copyright", '
                      '"regions": []}')
    assert c.licence == "ODbL-1.0"
    assert c.notices() == [(catalog.OSM_ATTRIBUTION, "ODbL 1.0", catalog.OSM_LICENCE_URL)]


@need_pack
def test_built_pack_metadata_gives_the_osm_notice():
    from c706.maps.pack import read_meta
    _, meta = read_meta(PACK)
    assert catalog.notices([meta]) == [(catalog.OSM_ATTRIBUTION, "ODbL 1.0",
                                        catalog.OSM_LICENCE_URL)]
