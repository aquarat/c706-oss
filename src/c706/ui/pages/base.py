# SPDX-License-Identifier: GPL-3.0-or-later
"""Common key and gesture handling of the ride pages.

Keys (docs/design/ui.md, "Key map"):
  A click  lap (while a ride is on)          A hold  power-off popup (app-wide)
  B click  page menu (settings inside)       B hold  backlight off / on
  C click  start / pause / resume            C hold  end ride (save / discard)
  D click  next page                         E click previous page
Touch: swipe left / right = next / previous page, swipe down = page menu,
long press on a field = edit that field (during a ride after a C
confirmation). While the ride runs and the bike moves, the app drops touch
on pages (App.touch_locked; the map's zoom buttons stay with touch_ride
"map").
"""

from c706 import input as I
from c706.ui.screen import Screen


def bars_item(page, out):
    """Append the page menu's "HR and power bars" toggle (only while a bar is
    on in the settings); it sets "bars": false on this page in pages.json."""
    app = page.app
    if not (app.bars.hr.on or app.bars.power.on):
        return
    from c706.ui import menu
    idx = page.index

    def put(v):
        cfg = app.pages_doc["pages"][idx]
        if v:
            if "bars" in cfg:
                del cfg["bars"]
        else:
            cfg["bars"] = False
        app.pages_changed()

    out.append(menu.Item("Bars on this page", menu.TOGGLE,
                         get=lambda: app.pages_doc["pages"][idx].get("bars") is not False,
                         put=put))


class Page(Screen):
    is_page = True
    kind = "data"

    def __init__(self, app, cfg, index):
        Screen.__init__(self, app)
        self.cfg = cfg
        self.index = index

    def page_event(self, ev):
        """Page-specific handling before the common keys; True when consumed."""
        return False

    def long_tap(self, x, y):
        return False

    def menu_items(self):
        """Extra items at the top of this page's menu (list of menu.Item)."""
        return []

    def uncover(self, surf, dirty, x, y, w, h):
        """An overlay over (x, y, w, h) went away (the radar bar): redraw what
        lies under it in this frame's render. Pages that can, redraw only
        that part (uncover_cells); this fallback redraws the whole page."""
        self.invalidate()

    def event(self, ev):
        if self.page_event(ev):
            return True
        app = self.app
        t = ev[0]
        if t == I.EV_KEY:
            k = ev[1]
            a = ev[2]
            if a == I.CLICK:
                if k == I.KEY_A:
                    app.lap()
                elif k == I.KEY_B:
                    app.open_menu()
                elif k == I.KEY_C:
                    app.start_pause()
                elif k == I.KEY_D:
                    app.next_page()
                elif k == I.KEY_E:
                    app.prev_page()
                return True
            if a == I.HOLD:
                if k == I.KEY_B:
                    app.toggle_backlight()
                    return True
                if k == I.KEY_C:
                    app.end_ride_prompt()
                    return True
            return False
        if t == I.EV_SWIPE:
            d = ev[1]
            if d == I.SWIPE_LEFT:
                app.next_page()
            elif d == I.SWIPE_RIGHT:
                app.prev_page()
            elif d == I.SWIPE_DOWN:
                app.open_menu()
            return True
        if t == I.EV_LONG_TAP:
            x = ev[1]
            y = ev[2]
            if app.ride.state != "stopped" and self.cell_at(x, y) >= 0:
                # during a ride the field editor needs a confirmation (C), so a
                # water film or a bump does not open it (review M3)
                from c706.ui.popups import Confirm
                page = self
                app.popup_open(Confirm(app, "Edit this field?",
                                       "The ride goes on while the editor is open.",
                                       "Edit", lambda a: page.long_tap(x, y)))
                return True
            return self.long_tap(x, y)
        return False

    def cell_at(self, x, y):
        """Index of the field cell at (x, y), -1 when none."""
        cells = getattr(self, "cells", ())
        for i in range(len(cells)):
            c = cells[i]
            if c.x <= x < c.x + c.w and c.y <= y < c.y + c.h:
                return i
        return -1
