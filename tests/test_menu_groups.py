# SPDX-License-Identifier: GPL-3.0-or-later
"""The group line in Menu (decision 270101-105700-201): the page's own items
sit between a line under Sounds and a line under the last of them; a page
without items gets none. Rows keep their height."""

import pytest

import test_ui_helpers as H
from c706.ui import menu
from c706.ui.layouts import SCREEN_W

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)


def _main(app):
    from c706.ui import settings
    m = settings.main_menu(app)
    m.build()
    return m


def test_lines_around_the_page_items(tmp_path):
    app = H.make_app(tmp_path, pages={"version": 1, "pages": [
        {"type": "data", "layout": "1", "fields": [{"src": "speed"}]}]})
    app.set_page(0)
    m = _main(app)
    seps = [it.label for it in m.items if it.sep]
    assert seps == ["Sounds", "Edit this page"]
    labels = [it.label for it in m.items]
    assert labels[labels.index("Edit this page") + 1] == "Pages"
    # built again for every menu: the page's items are not marked for good
    assert [it.label for it in _main(app).items if it.sep] == seps


def test_no_lines_without_page_items(tmp_path):
    app = H.make_app(tmp_path)
    app.page.menu_items = lambda: []
    assert not any(it.sep for it in _main(app).items)


def test_the_line_is_drawn_under_the_row_selected_or_not(tmp_path):
    app = H.make_app(tmp_path)
    surf = app.hal.display.surface
    th = app.theme
    items = [menu.Item("One", menu.ACTION, sep=True), menu.Item("Two", menu.ACTION)]
    m = menu.ListMenu(app, "Test", items)
    app.push(m)
    for sel in (0, 1):
        m.sel = sel
        m.full = True
        H.settle(app)
        y = menu.ROWS_Y + menu.ROW_H - 1            # last pixel row of row 0
        for x in (2, SCREEN_W // 2, SCREEN_W - 8):
            assert surf.pixel(x, y) == th.muted
        # row 1 has none: its bottom row is the inset divider or background
        y1 = menu.ROWS_Y + 2 * menu.ROW_H - 1
        assert surf.pixel(2, y1) != th.muted
