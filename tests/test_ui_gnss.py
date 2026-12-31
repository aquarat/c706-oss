# SPDX-License-Identifier: GPL-3.0-or-later
"""Goldens of the GNSS diagnostic field on real app pages: one field (layout
1, the full view) and two fields (layout 2: the half view above speed), with
the emulated receiver of tests/test_gnss_helpers.py (open sky, dual band)."""

import pytest

import test_ui_helpers as H

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)

import test_gnss_helpers as GH  # noqa: E402


def gnss_app(tmp_path, theme=None):
    pages = {"version": 1, "pages": [
        {"type": "data", "layout": "1", "fields": [{"src": "gnss_sky"}]},
        {"type": "data", "layout": "2", "fields": [{"src": "gnss_sky", "orient": "heading"},
                                                   {"src": "speed"}]},
    ]}
    app = H.make_app(tmp_path, theme=theme, pages=pages)
    H.ride(app, 600)
    rig = GH.scenario("good")
    app.gnss = rig.dev
    return app, rig


def shot(app, rig, name, page):
    app.set_page(page)
    H.ride(app, 2, start=False)
    # the receiver runs on its own clock: mark its last sentence as just now
    rig.dev.last_rx_ms = app.clock.ticks_ms()
    H.settle(app)
    H.check_golden(name, app.hal.display.surface)


def test_gnss_pages_day(tmp_path):
    from c706.ui.gnss_view import GnssView
    app, rig = gnss_app(tmp_path)
    shot(app, rig, "gnss_one_field", 0)
    c = app.page.cells[0]
    assert isinstance(c, GnssView) and c.mode == "full" and c.text == "3D"
    shot(app, rig, "gnss_two_fields", 1)
    c = app.page.cells
    assert c[0].mode == "half" and c[0].heading_up and c[1].sid == "speed"


def test_gnss_page_night(tmp_path):
    app, rig = gnss_app(tmp_path, theme="night")
    shot(app, rig, "gnss_two_fields_night", 1)
