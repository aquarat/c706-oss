# SPDX-License-Identifier: GPL-3.0-or-later
"""Map labels on the map page (decisions 261229-172445-71 / -72): the
"labels" page key (On / Fewer / Off) through the page menu, the page editor
and pages.json validation, the cap handed to the MapView, labels kept clear
of the page's buttons, scale bar and north indicator, and the route's
waypoints handed over as marks."""

import os
import shutil

import pytest

import test_ui_helpers as H
from c706 import config

PACK = os.path.join(H.HERE, "data", "maps", "oakham.c7m")
OAKHAM = (52.660, -0.735)
need_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)
need_pack = pytest.mark.skipif(not os.path.exists(PACK), reason="tests/data/maps/oakham.c7m missing")


def test_pages_json_labels_key():
    p = {"type": "map", "zoom": 15, "orient": "heading", "fields": []}
    assert "labels" not in config.validate_page(dict(p))
    for v in ("few", "off"):
        q = dict(p)
        q["labels"] = v
        assert config.validate_page(q)["labels"] == v
    for v in ("on", "lots", 3, None):
        q = dict(p)
        q["labels"] = v
        assert "labels" not in config.validate_page(q)      # "on" is the default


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


def _fresh(app):
    """Fresh fixes, then frames (settle alone lets the fix go stale)."""
    H.ride(app, 2, start=False)
    H.settle(app)


@need_gfx
@need_pack
def test_page_menu_switches_labels_and_saves(map_app):
    app = map_app
    pg = app.page
    v = pg.view
    assert pg.labels == "on" and pg.label_cap() == 8
    assert 0 < v.labels_placed <= 8
    from c706.ui.settings import main_menu
    m = main_menu(app)
    m.enter()
    it = [i for i in m.items if i.label == "Map labels"][0]
    assert it.get() == "on"
    it.put("few")
    assert pg.label_cap() == 4
    assert config.load_pages(app.root)["pages"][2]["labels"] == "few"
    app.close_menus()
    _fresh(app)
    assert 0 < v.labels_placed <= 4
    it.put("off")
    _fresh(app)
    assert pg.drawn and v.labels_placed == 0
    it.put("on")
    assert "labels" not in config.load_pages(app.root)["pages"][2]
    _fresh(app)
    assert pg.drawn and v.labels_placed > 0


@need_gfx
@need_pack
def test_labels_clear_of_buttons_scale_and_north(map_app):
    app = map_app
    pg = app.page
    v = pg.view
    mx, my, _mw, _mh = pg.map_rect
    m = v.margin
    assert v.reserve == pg._reserve
    for box, _k, _ops in v._lab.placed:
        # canvas -> screen
        b = (box[0] - m + mx, box[1] - m + my, box[2] - m + mx, box[3] - m + my)
        for r in pg._reserve:
            assert not (b[0] < r[0] + r[2] and r[0] < b[2] and b[1] < r[1] + r[3] and
                        r[1] < b[3]), (b, r)


@need_gfx
@need_pack
def test_page_editor_has_the_labels_choice(map_app):
    from c706.ui import pageedit
    app = map_app
    m = pageedit.page_menu(app, 2)
    m.build()
    it = [i for i in m.items if i.label == "Labels"][0]
    assert it.get() == "on"
    it.put("off")
    assert app.pages_doc["pages"][2]["labels"] == "off"
    it.put("on")
    assert "labels" not in app.pages_doc["pages"][2]


@need_gfx
def test_fake_view_gets_the_cap_and_marks(tmp_path):
    from test_ui_app import FakeView
    from c706.maps.marks import Marks
    app = H.make_app(tmp_path, pages=config.default_pages())
    v = FakeView()
    app.map_view = v
    app.route_marks = Marks()
    H.ride(app, 5)
    app.set_page(2)
    H.settle(app)
    assert v.labels == 8
    pg = app.page
    pg.set_labels("off")
    H.settle(app)
    assert v.labels == 0
