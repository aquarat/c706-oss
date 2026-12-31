# SPDX-License-Identifier: GPL-3.0-or-later
"""Wi-Fi network screens (docs/design/map-install.md): the networks in
range with their signal, joining one (the password typed on
c706.ui.keyboard), and the saved networks with "Forget".

    app.push(NetworkMenu(app, on_join))     on_join(app, ssid, password)
    saved_menu(app)                          Menu > Maps > Wi-Fi networks

NetworkMenu searches when it opens ("Search again" repeats it). A row shows
the name, "Saved" / "Open" / "Not supported" and the signal as bars. An open
or saved network is joined at once; one that needs a password opens the
keyboard first (8 to 63 characters, shown as dots with a Show key). A saved
network whose password was refused asks for it again. on_join is called once
this screen and the keyboard have closed; the caller joins (the map
installer's join_task) and shows the progress.
"""

from c706.ui.menu import ACTION, INFO, Item, ListMenu

BAR_W = 5
BAR_GAP = 2
BARS_W = 4 * BAR_W + 3 * BAR_GAP


def draw_bars(surf, x, y, h, n, on_c, off_c):
    """Signal strength: four bars of rising height, n of them lit; the box
    is BARS_W wide and h high."""
    for i in range(4):
        bh = h * (i + 1) // 4
        surf.fill_rect(x + i * (BAR_W + BAR_GAP), y + h - bh, BAR_W, bh,
                       on_c if i < n else off_c)


def _bars_thumb(app, n):
    def thumb(surf, x, y, w, h, fg, bg):
        draw_bars(surf, x + w - BARS_W, y + (h - 20) // 2, 20, n, fg, app.theme.faint)
    return thumb


class NetworkMenu(ListMenu):
    def __init__(self, app, on_join, title="Wi-Fi networks"):
        ListMenu.__init__(self, app, title, self._items)
        from c706.wifi.station import station
        self.st = station(app)
        self.on_join = on_join
        self.searched = False
        self.searching = False
        self._seen = None

    def enter(self):
        if not self.searched:
            self.search()
        ListMenu.enter(self)

    def search(self):
        import asyncio
        self.searched = True
        self.searching = True
        coro = self._scan()
        try:
            asyncio.create_task(coro)
        except RuntimeError:
            coro.close()            # no running loop (tests call _scan themselves)

    async def _scan(self):
        try:
            await self.st.scan()
        finally:
            self.searching = False

    def signature(self):
        return (self.searching, len(self.st.found), self.st.state, self.st.error)

    def tick(self, now):
        sig = self.signature()
        if sig != self._seen:
            self._seen = sig
            self.refresh()

    def _items(self):
        st = self.st
        out = []
        if self.searching:
            out.append(Item("Searching for networks", INFO))
            return out
        for r in st.found:
            ssid, rssi, kind, saved = r
            from c706.wifi.station import bars
            it = Item(ssid, ACTION, action=self._choose(ssid, kind, saved),
                      value=(lambda t=("Saved" if saved else "Open" if kind == "open" else
                                       "Not supported" if kind == "enterprise" else ""): t),
                      thumb=_bars_thumb(self.app, bars(rssi)), enabled=kind != "enterprise")
            out.append(it)
        if not st.found:
            if st.state == "failed" and st.error:
                out.append(Item(st.error, INFO))
            else:
                out.append(Item("No networks found", INFO))
        out.append(Item("Search again", ACTION, action=lambda a: self.search()))
        return out

    def _choose(self, ssid, kind, saved):
        def f(app):
            st = self.st
            refused = st.ssid == ssid and st.reason == "wrong_password"
            if kind == "open":
                self._join(app, ssid, "")
            elif saved and not refused:
                self._join(app, ssid, None)
            else:
                from c706.ui.keyboard import TextEntry
                from c706.wifi.station import PASSWORD_MAX, PASSWORD_MIN, password_ok
                app.push(TextEntry(
                    app, "Password", lambda a, text: self._join(a, ssid, text),
                    masked=True, min_len=PASSWORD_MIN, max_len=PASSWORD_MAX,
                    hint="Password of " + ssid,
                    validate=lambda t: None if password_ok(t) else
                    "%d to %d characters" % (PASSWORD_MIN, PASSWORD_MAX)))
        return f

    def _join(self, app, ssid, password):
        if app.top() is self:
            app.pop()
        self.on_join(app, ssid, password)


def saved_menu(app):
    """Menu > Maps > Wi-Fi networks: the saved networks; select one to forget it."""
    from c706.wifi.station import station
    st = station(app)

    def forget(ssid):
        def f(a):
            from c706.ui.popups import Confirm
            a.popup_open(Confirm(a, "Forget this network?", ssid, "Forget",
                                 lambda b: st.saved.forget(ssid), danger=True))
        return f

    def items():
        out = []
        for name in st.saved.names():
            out.append(Item(name, ACTION, action=forget(name), value=lambda: "Forget"))
        if not out:
            out.append(Item("No saved networks", INFO))
            out.append(Item("Networks are saved when maps are installed", INFO))
        return out

    return ListMenu(app, "Wi-Fi networks", items)

