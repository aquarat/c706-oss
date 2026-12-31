# SPDX-License-Identifier: GPL-3.0-or-later
"""The menu items added beside drag scrolling (decision 261228-235951-45) are
reached by dragging and a tap, as a rider would: the quick "Sounds" switch
first in the page menu (261229-084205-54), Display > Radar (261229-070000-46),
Sound settings, Phone > Wi-Fi hotspot and Routes > Upload from phone
(261229-083222-47), and the map page's Zoom mode after "Sounds"."""

import os

import pytest

import test_ui_helpers as H
import test_ui_drag as D
from c706 import input as I
from c706.ui import menu as M

need_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")


def labels(m):
    return [it.label for it in m.items]


def tap_row(app, m, label):
    """Drag the list until `label` shows, then tap it. -> what is on top."""
    i = labels(m).index(label)
    for _ in range(10):
        if m.top <= i < m.top + M.VISIBLE:
            break
        # drag up by about three rows, finger rested (no fling)
        D.touch(app, D.drag_path(160, 440, 440 - 3 * M.ROW_H - I.TAP_SLOP, hold=6) + [None])
        D.rest(app, m)
    assert m.top <= i < m.top + M.VISIBLE, (label, m.top)
    assert m.scroll % M.ROW_H == 0
    y = M.ROWS_Y + (i - m.top) * M.ROW_H + M.ROW_H // 2
    D.touch(app, [(100, y), (100, y), None])
    return app.top()


@pytest.fixture
def app(tmp_path):
    a = H.make_app(tmp_path)
    H.settle(a)
    return a


@need_gfx
def test_page_menu_starts_with_sounds_and_scrolls_to_the_end(app):
    app.open_menu()
    m = app.top()
    assert labels(m)[0] == "Sounds" and len(m.items) > M.VISIBLE
    sub = tap_row(app, m, "Power off")
    assert sub is not m or app.popup is not None        # reached the last row
    assert m.scroll == m.max_scroll()


@need_gfx
def test_display_radar_by_drag(app):
    app.open_menu()
    d = tap_row(app, app.top(), "Display")
    assert d.title == "Display" and "Radar" in labels(d)
    r = tap_row(app, d, "Radar")
    assert r.title == "Radar"
    assert labels(r)[0].startswith("Radar")


@need_gfx
def test_sound_settings_by_drag(app):
    app.open_menu()
    s = tap_row(app, app.top(), "Sound settings")
    assert s is not None and s.title in ("Sound settings", "Sounds")
    assert len(s.items) >= 10                            # master, volume, categories


@need_gfx
def test_phone_wifi_hotspot_row_by_drag(app):
    app.open_menu()
    p = tap_row(app, app.top(), "Phone")
    assert p.title == "Phone" and "Wi-Fi hotspot" in labels(p)
    it = p.items[labels(p).index("Wi-Fi hotspot")]
    assert it.kind == M.SUB


@need_gfx
def test_routes_upload_from_phone_row(app):
    from sim.hal_sim import SimNet
    app.hal.net = SimNet()
    app.open_menu()
    r = tap_row(app, app.top(), "Routes")
    assert r.title == "Routes" and "Upload from phone (Wi-Fi)" in labels(r)


PACK = os.path.join(H.HERE, "data", "maps", "oakham.c7m")


@need_gfx
@pytest.mark.skipif(not os.path.exists(PACK), reason="tests/data/maps/oakham.c7m missing")
def test_map_zoom_mode_by_drag_and_tap(tmp_path):
    import shutil
    from c706 import config
    d = tmp_path / "c706" / "maps"
    d.mkdir(parents=True)
    shutil.copy(PACK, str(d / "test-oakham.c7m"))
    app = H.make_app(tmp_path, pages=config.default_pages())
    app._test_origin = D.OAKHAM
    H.ride(app, 5, start=False)
    app.set_page(2)
    H.settle(app)
    mp = app.page
    assert mp.kind == "map"
    D.touch(app, [None])
    from test_ui_app import key
    key(app, I.KEY_B)
    m = app.top()
    assert labels(m)[:2] == ["Sounds", "Zoom mode"]
    assert tap_row(app, m, "Zoom mode") is mp and mp.zoom_mode
