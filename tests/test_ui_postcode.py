# SPDX-License-Identifier: GPL-3.0-or-later
"""Menu > Navigation > Postcode (c706.ui.postcode_ui, docs/design/postcodes.md)
in the real app with the test HAL: the row appears with a postcode file,
the keyboard opens on the upper-case page, a refusal stays on the keyboard,
a postcode found opens the route preview named by the postcode and Go
follows it like any destination; partial codes; the straight line where no
routing pack covers the place; About and the web app's notice; the goldens.
Data: the made-up table of postcode_helpers (its LE15 postcodes lie on the
Oakham test network)."""

import os
import shutil

import pytest

import postcode_helpers as PH
import routing_helpers as RH  # noqa: F401  (sim/hostmods and tools/routepack on the path)
import test_ui_helpers as H

from c706 import input as I
from c706.ui import keyboard as K
from c706.ui import nav_ui
from c706.ui.postcode_ui import PostcodeEntry

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="libc706gfx.so not built")

HOME = (526830000, -7400000)
MAP = os.path.join(H.ROOT, "tests", "data", "maps", "oakham.c7m")


def make(tmp_path, postcodes=True, net=True, theme=None, meta=None):
    d = os.path.join(str(tmp_path), "c706", "maps")
    os.makedirs(d, exist_ok=True)
    if net:
        shutil.copy(RH.OAKHAM, os.path.join(d, "oakham.c7n"))
    shutil.copy(MAP, os.path.join(d, "oakham.c7m"))
    if postcodes:
        PH.install(tmp_path, meta=meta)
    app = H.make_app(tmp_path, theme=theme)
    tel = app.tel
    tel.put("lat", HOME[0] / 1e7)
    tel.put("lon", HOME[1] / 1e7)
    tel.put("speed", 0.0)
    tel.put("heading", 90.0)
    tel.put("sats", 14)
    H.settle(app)
    return app, app.nav.guide


def labels(m):
    return [it.label for it in m.items]


def key(app, k):
    app.handle((I.EV_KEY, k, I.CLICK))


def tap(app, kb, kind=None, ch=None):
    for k in kb.keys:
        if (kind is None or k.kind == kind) and (ch is None or k.ch == ch):
            app.handle((I.EV_TAP, k.x + k.w // 2, k.y + k.h // 2))
            return
    raise AssertionError("no key %r %r on page %s" % (kind, ch, kb.page))


def type_text(app, kb, text):
    for ch in text:
        if ch == " ":
            tap(app, kb, K.K_SPACE)
        else:
            tap(app, kb, K.K_CHAR, ch)


def open_entry(app):
    app.open_menu()
    app.push(nav_ui.navigation_menu(app))
    m = app.top()
    m.activate(labels(m).index("Postcode"))
    kb = app.top()
    assert isinstance(kb, PostcodeEntry)
    return m, kb


def test_the_row_is_there_only_with_a_postcode_file(tmp_path):
    app, g = make(tmp_path, postcodes=False)
    app.push(nav_ui.navigation_menu(app))
    m = app.top()
    assert "Postcode" not in labels(m)
    # installed while the menu is open (the installer writes c706/maps): the
    # row is there the next time the menu is shown, without a restart
    PH.install(tmp_path)
    m.refresh()
    assert labels(m)[:3] == ["Recent destinations", "Postcode", "Back to start"]
    H.settle(app)
    H.check_golden("menu_navigation_postcode", app.hal.display.surface)
    # a file that is not a postcode file does not count
    with open(os.path.join(str(tmp_path), "c706", "maps", "gb.c7p"), "wb") as f:
        f.write(b"C7PC")
    m.refresh()
    assert "Postcode" not in labels(m)


def test_a_postcode_becomes_a_destination_like_any_other(tmp_path):
    app, g = make(tmp_path)
    m, kb = open_entry(app)
    assert kb.page == "ABC" and kb.title == "Postcode" and kb.text == ""
    H.settle(app)
    H.check_golden("postcode_entry", app.hal.display.surface)
    type_text(app, kb, "LE15 6HP")
    assert kb.text == "LE15 6HP" and kb.ok() is None
    H.settle(app)
    H.check_golden("postcode_entry_typed", app.hal.display.surface)
    tap(app, kb, K.K_DONE)
    # the keyboard is gone and the preview is up, as for a recent destination
    scr = app.top()
    assert isinstance(scr, nav_ui.PreviewScreen) and g.state == "preview"
    assert g.req.name == "LE15 6HP" and (g.req.lat, g.req.lon) == (526600000, -7200000)
    assert g.source == "postcode" and g.plan.route is not None
    H.settle(app)
    H.check_golden("postcode_preview", app.hal.display.surface)
    key(app, I.KEY_C)                                     # Go
    assert g.state == "following" and not app.stack and app.page.kind == "map"
    assert g.dest.name == "LE15 6HP"
    # it is a recent destination under its postcode
    assert [e["name"] for e in g.recent] == ["LE15 6HP"]
    app.push(nav_ui.navigation_menu(app))
    assert labels(app.top())[0] == "To LE15 6HP"
    # and the event log says where it came from, without the postcode
    from c706.route import navlog
    assert navlog.SOURCES["postcode"] == "nav: destination set by a postcode"


def test_cancel_in_the_preview_drops_it(tmp_path):
    app, g = make(tmp_path)
    m, kb = open_entry(app)
    type_text(app, kb, "LE156HP")                         # no space
    tap(app, kb, K.K_DONE)
    assert g.state == "preview" and g.req.name == "LE15 6HP"
    key(app, I.KEY_A)
    assert g.state == "idle" and app.top() is m and g.recent == []


def test_a_refusal_stays_on_the_keyboard(tmp_path):
    app, g = make(tmp_path)
    m, kb = open_entry(app)
    # not the shape of a postcode: Done is refused before any file is read
    type_text(app, kb, "LE15 6H")
    assert kb.ok() == "Not a postcode"
    tap(app, kb, K.K_DONE)
    assert app.top() is kb and kb.message == "Not a postcode" and g.state == "idle"
    type_text(app, kb, "X")
    assert kb.text == "LE15 6HX" and kb.message is None and kb.ok() is None
    tap(app, kb, K.K_DONE)
    assert app.top() is kb and kb.message == "No such postcode" and g.state == "idle"
    H.settle(app)
    H.check_golden("postcode_entry_none", app.hal.display.surface)
    # corrected: the message goes with the next key, Done finds it
    tap(app, kb, K.K_DEL)
    assert kb.message is None
    type_text(app, kb, "P")
    tap(app, kb, K.K_DONE)
    assert g.state == "preview" and g.req.name == "LE15 6HP"


def test_northern_ireland_is_said_to_be_left_out(tmp_path):
    from c706.ui.popups import Confirm
    app, g = make(tmp_path)
    m, kb = open_entry(app)
    type_text(app, kb, "BT11AA")
    tap(app, kb, K.K_DONE)
    p = app.popup
    assert isinstance(p, Confirm) and app.top() is kb and g.state == "idle"
    assert p.title == "BT1 1AA" and p.text == "Northern Ireland postcodes are not included"
    assert (p.cancel_label, p.ok_label) == ("A Cancel", "C Change")
    H.settle(app)
    H.check_golden("postcode_not_included", app.hal.display.surface)
    key(app, I.KEY_C)                                     # Change: back on the keyboard
    assert app.popup is None and app.top() is kb and kb.text == "BT11AA"
    tap(app, kb, K.K_DONE)
    key(app, I.KEY_A)                                     # Cancel: back in the menu
    assert app.popup is None and app.top() is m and g.state == "idle"
    # the outward code alone is refused the same way
    m.activate(labels(m).index("Postcode"))
    kb = app.top()
    type_text(app, kb, "BT7")
    tap(app, kb, K.K_DONE)
    assert app.popup.title == "BT7" and app.popup.text.startswith("Northern Ireland")


def test_the_file_gone_while_typing(tmp_path):
    from c706.ui.popups import Confirm
    app, g = make(tmp_path)
    m, kb = open_entry(app)
    type_text(app, kb, "LE15 6HP")
    os.remove(os.path.join(str(tmp_path), "c706", "maps", "gb.c7p"))
    tap(app, kb, K.K_DONE)
    p = app.popup
    assert isinstance(p, Confirm) and g.state == "idle"
    assert p.title == "No postcode data"
    assert p.text == "Install the United Kingdom maps to use postcodes"
    assert (p.cancel_label, p.ok_label) == ("A Cancel", "C Maps")
    H.settle(app)
    H.check_golden("postcode_no_file", app.hal.display.surface)
    key(app, I.KEY_C)                                     # Maps: Menu > Maps
    assert app.popup is None and app.top().title == "Maps" and kb not in app.stack
    key(app, I.KEY_A)                                     # back: the row has gone too
    assert app.top() is m and "Postcode" not in labels(m)


def test_lower_case_and_the_hardware_keys(tmp_path):
    app, g = make(tmp_path)
    m, kb = open_entry(app)
    tap(app, kb, K.K_SHIFT)
    assert kb.page == "abc"
    type_text(app, kb, "le15  6hp")
    assert kb.text == "le15  6hp" and kb.ok() is None
    kb.done()
    assert g.state == "preview" and g.req.name == "LE15 6HP"
    key(app, I.KEY_A)
    # cancelling the keyboard goes back to the menu and asks for nothing
    m.activate(labels(m).index("Postcode"))
    kb = app.top()
    type_text(app, kb, "LE15")
    key(app, I.KEY_A)
    assert app.top() is m and g.state == "idle"


def test_an_outward_code_or_a_sector_routes_to_its_area(tmp_path):
    app, g = make(tmp_path)
    m, kb = open_entry(app)
    type_text(app, kb, "LE15")
    assert kb.ok() is None
    tap(app, kb, K.K_DONE)
    assert g.state == "preview" and g.req.name == "LE15 area"
    assert (g.req.lat, g.req.lon) == (526700000, -7300000)
    H.settle(app)
    H.check_golden("postcode_preview_area", app.hal.display.surface)
    key(app, I.KEY_A)
    m.activate(labels(m).index("Postcode"))
    kb = app.top()
    type_text(app, kb, "LE15 6")
    tap(app, kb, K.K_DONE)
    assert g.state == "preview" and g.req.name == "LE15 6 area"
    assert (g.req.lat, g.req.lon) == (526690000, -7290000)
    key(app, I.KEY_C)
    assert g.state == "following" and [e["name"] for e in g.recent] == ["LE15 6 area"]


def test_no_routing_pack_at_the_place_is_a_straight_line(tmp_path):
    app, g = make(tmp_path)
    m, kb = open_entry(app)
    type_text(app, kb, "EH1 2NG")                         # far outside the Oakham pack
    tap(app, kb, K.K_DONE)
    assert g.state == "preview" and g.plan.route is None and g.req.name == "EH1 2NG"
    H.settle(app)
    H.check_golden("postcode_preview_line", app.hal.display.surface)
    key(app, I.KEY_C)
    assert g.state == "crow"


def test_routing_off_is_a_straight_line(tmp_path):
    app, g = make(tmp_path)
    app.set_setting("nav_routing", False)
    m, kb = open_entry(app)
    type_text(app, kb, "LE15 6HP")
    tap(app, kb, K.K_DONE)
    assert g.state == "preview" and g.plan.route is None
    key(app, I.KEY_C)
    assert g.state == "crow" and g.dest.name == "LE15 6HP"


def test_night_theme(tmp_path):
    app, g = make(tmp_path, theme="night")
    m, kb = open_entry(app)
    type_text(app, kb, "SW1A 1AA")
    H.settle(app)
    H.check_golden("postcode_entry_night", app.hal.display.surface)


def test_about_shows_the_files_acknowledgements(tmp_path):
    from c706.ui.pages.status import SMALL, InfoList, about_rows
    app, g = make(tmp_path, meta={"attribution": PH.OS_LINES})
    rows = about_rows(app)
    i = rows.index(("Postcode data", None))
    j = rows.index(("Software", None))
    assert rows.index(("Elevation data", None)) < i < j
    block = rows[i + 1:j]
    # the three lines word for word, wrapped to the screen two lines to a row
    small = [r[0] for r in block if r[1] == SMALL]
    text = " ".join(small).replace("\n", " ")
    for ln in PH.OS_LINES:
        assert ln in text
    assert all(len(r.split("\n")) <= 2 for r in small)
    assert block[-2] == ("Licence", "OGL v3.0")
    assert block[-1] == ("nationalarchives.gov.uk/doc/\nopen-government-licence/version/3/", SMALL)
    # on the screen
    app.open_menu()
    main = app.top()
    main.activate(labels(main).index("About"))
    scr = app.top()
    assert isinstance(scr, InfoList)
    H.settle(app)
    scr.top = scr.rows.index(("Postcode data", None))
    scr.full = True
    H.settle(app)
    H.check_golden("about_postcode_data", app.hal.display.surface)
    # none installed: no section
    app2, _g = make(tmp_path / "b", postcodes=False)
    assert ("Postcode data", None) not in about_rows(app2)
