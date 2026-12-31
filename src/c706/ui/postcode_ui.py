# SPDX-License-Identifier: GPL-3.0-or-later
"""Menu > Navigation > Postcode: type a postcode, get its route preview
(docs/design/postcodes.md; decision 261230-202000-172).

The keyboard screen of c706.ui.keyboard with the upper-case page first. No
file is read while typing: the Done key lights when the text has the shape
of a postcode, of an outward code ("SW1A") or of an outward code and a
sector ("SW1A 1"). Done looks it up. "No such postcode" stays on the
keyboard, in the hint line, so the text can be corrected. The two refusals
that typing cannot mend are a question over the keyboard (they are too long
for its hint line): an area no file holds ("Northern Ireland postcodes are
not included": Cancel, or Change to type another), and no postcode file
("Install the United Kingdom maps to use postcodes": Cancel, or Maps for
Menu > Maps). A place found goes the way of every destination on the device
(nav_ui.goto: the preview with Go / Cancel), named by its postcode.
"""

from c706.places import postcodes as PC
from c706.ui.keyboard import TextEntry


class PostcodeEntry(TextEntry):
    def __init__(self, app, text=""):
        self._ctext = None
        self._cwhy = None
        TextEntry.__init__(self, app, "Postcode", None, text=text, caps=True,
                           max_len=PC.MAX_LEN + 2, hint=PC.HINT, validate=self._shape)

    def _shape(self, text):
        # asked on every frame: worked out once per text
        if text != self._ctext:
            self._ctext = text
            self._cwhy = None if PC.parse(text) is not None else PC.MESSAGES["shape"]
        return self._cwhy

    def done(self):
        why = self.ok()
        if why is not None:
            self.message = why
            return
        app = self.app
        r, key = PC.lookup(app.root, self.text)
        if r is None:
            if key == "none" or key == "shape":
                self.message = PC.message(key)
            else:
                self._refuse(key)
            return
        app.pop()
        from c706.ui import nav_ui
        nav_ui.goto(app, r.lat, r.lon, r.name, "postcode")

    def _refuse(self, key):
        from c706.ui.popups import Confirm
        app = self.app
        if key == "nodata":
            app.popup_open(Confirm(app, "No postcode data", PC.message(key), "Maps",
                                   self._maps, on_cancel=self._leave))
        else:
            m = PC.parse(self.text)[0]
            app.popup_open(Confirm(app, (m[0] + " " + m[1]).strip(), PC.message(key), "Change",
                                   None, on_cancel=self._leave))

    def _leave(self, app):
        if app.top() is self:
            app.pop()

    def _maps(self, app):
        self._leave(app)
        from c706.ui.map_install import maps_menu
        app.push(maps_menu(app))
