# SPDX-License-Identifier: GPL-3.0-or-later
"""Golden images of every page type, the menus and the popups.

Each scene renders through the real app (host gfx build, fake HAL) after a
deterministic synthetic ride and is compared pixel for pixel with
tests/golden/ui/<name>.png. See test_ui_helpers.py for updating goldens.
"""

import pytest

import test_ui_helpers as H
from c706 import input as I

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)


def fresh(app, seconds=2):
    """Keep sensor channels fresh (they go stale after 3-5 s without data)."""
    H.ride(app, seconds, start=False)


def shot(app, name, page=None):
    if page is not None:
        app.set_page(page)
    fresh(app)
    H.settle(app)
    H.check_golden(name, app.hal.display.surface)


def no_map(app):
    # the map view is the maps agent's; keep these goldens independent of it
    for p in app.pages:
        if p.kind == "map":
            p.view = None
            p._view_tried = True


@pytest.fixture
def riding(tmp_path):
    app = H.make_app(tmp_path)
    no_map(app)
    H.ride(app, 1500)
    return app


@pytest.fixture
def riding_night(tmp_path):
    app = H.make_app(tmp_path, theme="night")
    no_map(app)
    H.ride(app, 1500)
    return app


def test_default_pages_day(riding):
    for i, name in enumerate(("page1_power_hr", "page2_eight", "page3_map", "page4_climb",
                              "page5_graphs", "page6_altitude")):
        shot(riding, "day_" + name, i)


def test_default_pages_night(riding_night):
    for i, name in enumerate(("page1_power_hr", "page3_map", "page4_climb", "page5_graphs")):
        shot(riding_night, "night_" + name, (0, 2, 3, 4)[i])


def test_before_ride(tmp_path):
    # sensors connected, timer not started yet
    app = H.make_app(tmp_path)
    H.ride(app, 30, start=False)
    shot(app, "day_page1_before_start", 0)


def test_layouts(tmp_path):
    from c706.ui import layouts
    fields = [{"src": s} for s in ("speed", "distance", "ride_time", "hr", "power_3s",
                                   "cadence", "ascent", "clock", "calories", "temp")]
    pages = []
    for name in ("1", "2", "3t", "4", "7", "10"):
        n = layouts.count(name)
        pages.append({"type": "data", "layout": name, "fields": fields[:n]})
    app = H.make_app(tmp_path, pages={"version": 1, "pages": pages})
    H.ride(app, 600)
    for i, name in enumerate(("1", "2", "3t", "4", "7", "10")):
        shot(app, "layout_" + name, i)


PACK = H.os.path.join(H.HERE, "data", "maps", "oakham.c7m")


@pytest.mark.skipif(not H.os.path.exists(PACK), reason="tests/data/maps/oakham.c7m missing")
@pytest.mark.parametrize("theme,orient", [("day", "heading"), ("night", "north")])
def test_map_with_real_pack(tmp_path, theme, orient):
    import shutil
    from c706 import config
    d = tmp_path / "c706" / "maps"
    d.mkdir(parents=True)
    shutil.copy(PACK, str(d / "test-oakham.c7m"))
    pages = config.default_pages()
    pages["pages"][2]["orient"] = orient
    app = H.make_app(tmp_path, theme=theme, pages=pages)
    app._test_origin = (52.660, -0.735)    # Oakham, inside the pack
    H.ride(app, 300)
    shot(app, "map_oakham_%s_%s" % (theme, orient), 2)
    page = app.page
    assert page.view is not None and page.view.tiles_drawn > 0
    assert app.track is not None and len(app.track) > 100


def assert_no_clip(app):
    for c in app.page.cells:
        font = c.font
        tw = font.measure(c.text)
        if tw > c.vw:   # the cell steps down at draw time; check what it drew with
            font = c.pick(H.template(c.text), not app.fonts.is_digits(font), font)
            tw = font.measure(c.text)
        top, bot = app.fonts.ink_box(font)
        assert tw <= c.vw and bot - top <= c.vh, (c.sid, c.text, tw, c.vw)


def test_big_digits(tmp_path):
    from c706 import fonts
    pages = {"version": 1, "pages": [
        {"type": "data", "layout": "1", "fields": [{"src": "power_zone", "style": "solid"}]},
        {"type": "data", "layout": "2", "fields": [{"src": "hr"}, {"src": "cadence"}]},
    ]}
    app = H.make_app(tmp_path, pages=pages)
    H.ride(app, 600)
    shot(app, "big_one_field_zone", 0)
    assert app.page.cells[0].font is fonts.get("num200")
    assert_no_clip(app)
    shot(app, "big_two_fields", 1)
    assert app.page.cells[0].font is fonts.get("num200")   # condensed digits: "888" fits 308 px
    assert app.page.cells[1].font is fonts.get("num200")
    assert_no_clip(app)


def test_nothing_clips_on_any_layout(tmp_path):
    from c706.ui import layouts
    srcs = ("speed", "hr", "power_3s", "cadence", "ride_time", "distance", "clock",
            "temp", "grade", "alt")
    pages = []
    for name in layouts.ORDER:
        n = layouts.count(name)
        pages.append({"type": "data", "layout": name,
                      "fields": [{"src": srcs[k % len(srcs)]} for k in range(n)]})
    app = H.make_app(tmp_path, pages={"version": 1, "pages": pages})
    H.ride(app, 3700)                      # timer past an hour: h:mm:ss
    for i in range(len(app.pages)):
        app.set_page(i)
        fresh(app)
        H.settle(app)
        assert_no_clip(app)


def test_music(tmp_path):
    from c706.phone.media import FakeMedia
    pages = {"version": 1, "pages": [{"type": "music"}]}
    app = H.make_app(tmp_path, pages=pages)
    H.ride(app, 60)
    shot(app, "music_no_phone")
    m = FakeMedia("Bicycle Race", "Queen", "Jazz", duration_s=181)
    m.state.position_s = 74.0
    m.command("play_pause")
    app.media = m
    app.status.invalidate()
    shot(app, "music_playing")


def test_summary(riding):
    riding.end_ride_prompt()
    shot(riding, "popup_end_ride")
    riding.finish_ride(True)
    shot(riding, "ride_summary")


def test_popups(riding):
    riding.ride.lap()
    shot(riding, "banner_lap", 0)
    riding.close_popup(riding.banner)
    riding.notify("Message from Sam", "Running ten minutes late, start without me.")
    shot(riding, "banner_notification")
    riding.close_popup(riding.banner)
    riding.power_off_prompt()               # (while riding A must be held 2 s)
    shot(riding, "popup_power_off")


def test_menus(riding):
    app = riding
    app.open_menu()
    shot(app, "menu_main")
    app.close_menus()
    app.push(app.page_editor(None))
    shot(app, "menu_pages")
    app.push(app.page_editor(0))
    shot(app, "menu_page1")
    from c706.ui import pageedit
    app.push(pageedit.layout_menu(app, 0))
    shot(app, "menu_layout")
    app.pop()
    app.push(pageedit.field_menu(app, 0, 0))
    shot(app, "menu_field")
    app.push(pageedit.categories_menu(app, 0, 0))
    shot(app, "menu_categories")
    app.close_menus()
    from c706.ui import settings
    app.push(settings.profile_menu(app))
    shot(app, "menu_profile")
    app.top().sel = 4
    app.top().activate(4)     # FTP number editor
    shot(app, "menu_number_ftp")
    app.close_menus()
    app.push(settings.display_menu(app))
    app.top().activate(0)     # theme choice
    shot(app, "menu_choice_theme")
    app.close_menus()
    from c706.ui.pages.status import InfoList, status_rows
    app.push(InfoList(app, "Status", lambda: status_rows(app)))
    shot(app, "screen_status")
