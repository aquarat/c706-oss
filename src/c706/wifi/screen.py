# SPDX-License-Identifier: GPL-3.0-or-later
"""The hotspot screen (Menu > Phone > Wi-Fi hotspot, and Menu > Routes >
Upload from phone): starts the hotspot when it opens and stops it when it
closes, so the access point runs only while this screen is up
(docs/design/wifi-admin.md, decision 261229-083222-47).

It shows two QR codes, "join this Wi-Fi" (WIFI:T:WPA;S:..;P:..;; which the
iPhone's Camera offers to join) and the page address, the network name,
password and address as text, the phones joined, what is happening
(receiving, converting, sending) and when an idle hotspot stops. A (or the
back arrow, or a swipe right) stops it; B stops it and closes the menus.

    open_hotspot(app)   the menu action: refuses while the ride is moving,
                        asks first while it is paused
"""

from c706 import compat
from c706 import input as I
from c706.ui import qr
from c706.ui.layouts import CONTENT_H, CONTENT_Y, SCREEN_W
from c706.ui.menu import ROWS_Y, TITLE_H, draw_title
from c706.ui.screen import Screen

QR_Y = CONTENT_Y + TITLE_H + 8
QR_BOX = 150                # each code within a 150 px square
QR_QUIET = 2                # modules of quiet zone (iOS Camera reads 2 well)
CAP_Y = QR_Y + QR_BOX + 4
INFO_Y = CAP_Y + 26
ROW_H = 30
LABEL_X = 12
VALUE_X = 112
STATUS_Y = INFO_Y + 3 * ROW_H + 8
STATUS_H = 480 - STATUS_Y
IDLE_SHOW_S = 120           # the idle stop counts down in seconds below this


def hotspot(app):
    hs = getattr(app, "hotspot", None)
    if hs is None:
        from c706.wifi.hotspot import Hotspot
        hs = Hotspot(app)
        app.hotspot = hs
    return hs


def open_hotspot(app):
    """Menu action. The hotspot needs storage and Wi-Fi; while a ride runs it
    is refused, while a ride is paused it asks first (the hotspot stops when
    the ride moves again)."""
    if getattr(getattr(app, "hal", None), "net", None) is None:
        app.notify("Wi-Fi not available", "This device has no Wi-Fi", timeout_ms=3000)
        return None
    st = app.ride.state
    if st == "running":
        app.notify("Pause the ride first", "The hotspot runs while a ride is paused or ended",
                   timeout_ms=4000)
        return None
    if st in ("paused", "autopaused"):
        from c706.ui.popups import Confirm
        app.popup_open(Confirm(app, "Start Wi-Fi hotspot?",
                               "The ride stays paused. The hotspot stops when it moves again.",
                               "Start", lambda a: a.push(HotspotScreen(a))))
        return None
    return HotspotScreen(app)


def _mmss(s):
    return "%d:%02d" % (s // 60, s % 60)


class HotspotScreen(Screen):
    title = "Wi-Fi hotspot"
    keep_open = True            # no menu timeout (App._menu_timeout)

    def __init__(self, app):
        Screen.__init__(self, app)
        self.hs = hotspot(app)
        self.started = False
        self.closing = False
        self._shown = None      # hotspot state drawn
        self._status = None     # status lines drawn
        self._qr = None         # (wifi code, url code) for this session
        self._t = 0

    # ---- life cycle ----------------------------------------------------------

    def enter(self):
        Screen.enter(self)
        if not self.started:
            self.started = True
            self.hs.listeners.append(self._on_event)
            import asyncio
            coro = self.hs.start()
            try:
                asyncio.create_task(coro)
            except RuntimeError:
                coro.close()    # no running loop (tests start it themselves)

    def leave(self):
        self.close_hotspot("Closed")

    def close_hotspot(self, reason):
        if self._on_event in self.hs.listeners:
            self.hs.listeners.remove(self._on_event)
        self.hs.stop(reason)

    def _on_event(self, hs, ev):
        """Hotspot events, from its own task (never during a frame)."""
        self.full = True
        if ev == "on":
            self._qr = None
        elif ev == "off" and not self.closing:
            # stopped by itself (idle, ride moving, the phone's Stop button)
            self.closing = True
            app = self.app
            if app.top() is self:
                app.pop()
            app.notify("Wi-Fi hotspot off", hs.reason or "", timeout_ms=5000)

    def _back(self, all_menus=False):
        self.closing = True
        if all_menus:
            self.app.close_menus()
        else:
            self.app.pop()

    # ---- frame ---------------------------------------------------------------

    def _status_lines(self):
        hs = self.hs
        n = hs.clients
        if n:
            l1 = "%d phone%s joined" % (n, "" if n == 1 else "s")
        else:
            l1 = "Waiting for a phone"
        l2 = ""
        t = hs.transfer
        nav = getattr(self.app, "nav", None)
        imp = nav.importing if nav is not None else None
        if t is not None:
            pct = (t[2] * 100 // t[3]) if t[3] else 0
            l2 = "%s %s  %d %%" % ("Receiving" if t[0] == "up" else "Sending", t[1], pct)
        elif imp is not None:
            l2 = "Converting %s  %d %%" % (imp[0], int(imp[1] * 100))
        elif hs.activity:
            l2 = hs.activity
        left = hs.idle_left_s()
        if left is None:
            l3 = ""
        elif left < IDLE_SHOW_S:
            l3 = "Idle stop in " + _mmss(left)
        else:
            from c706.wifi.hotspot import IDLE_MIN
            l3 = "Stops after %d min idle" % IDLE_MIN
        return (l1, l2, l3)

    def render(self, surf, dirty):
        hs = self.hs
        now = self.app.clock.ticks_ms()
        if hs.state != self._shown:
            self.full = True
        if self.full:
            self._draw_all(surf)
            dirty.add(0, CONTENT_Y, SCREEN_W, CONTENT_H)
            self.full = False
            self._t = now
            return
        if hs.state == "on" and compat.ticks_diff(now, self._t) >= 500:
            self._t = now
            st = self._status_lines()
            if st != self._status:
                self._draw_status(surf, st)
                dirty.add(0, STATUS_Y, SCREEN_W, STATUS_H)

    def _codes(self):
        if self._qr is None:
            hs = self.hs
            self._qr = (qr.encode(qr.wifi_text(hs.ssid, hs.password), "M"),
                        qr.encode(hs.url, "M"))
        return self._qr

    def _draw_all(self, surf):
        app = self.app
        th = app.theme
        hs = self.hs
        self._shown = hs.state
        self._status = None
        surf.fill_rect(0, CONTENT_Y, SCREEN_W, CONTENT_H, th.bg)
        draw_title(app, surf, self.title)
        if hs.state == "on":
            self._draw_on(surf)
        elif hs.state == "failed":
            self._centered(surf, ("Wi-Fi hotspot not started", hs.error or "",
                                  "A  Back"))
        else:
            self._centered(surf, ("Starting Wi-Fi", "", "A  Cancel"))

    def _centered(self, surf, lines):
        app = self.app
        th = app.theme
        f = app.fonts
        y = CONTENT_Y + TITLE_H + 80
        tf, t, tw = f.fit("body_bold", lines[0], SCREEN_W - 24)
        surf.text(tf, t, (SCREEN_W - tw) // 2, y, th.fg)
        y += tf.height + 16
        if lines[1]:
            bf, wrapped = f.fit_wrap("body", lines[1], SCREEN_W - 32, 4)
            for ln in wrapped:
                lw = bf.measure(ln)
                surf.text(bf, ln, (SCREEN_W - lw) // 2, y, th.muted)
                y += bf.height + 4
        hf, h, hw = f.fit("small", lines[2], SCREEN_W - 24)
        surf.text(hf, h, (SCREEN_W - hw) // 2, 480 - hf.height - 12, th.muted)

    def _draw_on(self, surf):
        app = self.app
        th = app.theme
        f = app.fonts
        hs = self.hs
        wifi, url = self._codes()
        for code, cx, cap in ((wifi, SCREEN_W // 4, "1  Join Wi-Fi"),
                              (url, 3 * SCREEN_W // 4, "2  Open the page")):
            mods = code.size + 2 * QR_QUIET
            sc = QR_BOX // mods
            side = mods * sc
            qr.draw(surf, code, cx - side // 2, QR_Y + (QR_BOX - side) // 2, sc,
                    th.qr_dark, th.qr_light, QR_QUIET)
            cf, c, cw = f.fit("small", cap, SCREEN_W // 2 - 8)
            surf.text(cf, c, cx - cw // 2, CAP_Y, th.fg)
        y = INFO_Y
        for label, value in (("Network", hs.ssid), ("Password", hs.password),
                             ("Address", hs.url)):
            lf = f.small
            surf.text(lf, label, LABEL_X, y + 6, th.muted)
            vf, v, _w = f.fit("body_bold", value, SCREEN_W - VALUE_X - 8)
            surf.text(vf, v, VALUE_X, y + (ROW_H - vf.height) // 2 + 2, th.fg)
            y += ROW_H
        surf.hline(0, STATUS_Y - 5, SCREEN_W, th.divider)
        self._draw_status(surf, self._status_lines())

    def _draw_status(self, surf, st):
        app = self.app
        th = app.theme
        f = app.fonts
        self._status = st
        surf.fill_rect(0, STATUS_Y, SCREEN_W, STATUS_H, th.bg)
        bf, b, _w = f.fit("body", st[0], SCREEN_W - 2 * LABEL_X)
        surf.text(bf, b, LABEL_X, STATUS_Y + 2, th.fg)
        y = STATUS_Y + bf.height + 6
        if st[1]:
            sf, s, _w = f.fit("small", st[1], SCREEN_W - 2 * LABEL_X)
            surf.text(sf, s, LABEL_X, y, th.fg)
        hf = f.small
        hy = 480 - hf.height - 8
        surf.text(hf, "A  Stop", LABEL_X, hy, th.muted)
        if st[2]:
            rf, r, rw = f.fit("small", st[2], SCREEN_W - 100)
            surf.text(rf, r, SCREEN_W - LABEL_X - rw, hy, th.muted)

    # ---- input ---------------------------------------------------------------

    def event(self, ev):
        t = ev[0]
        if t == I.EV_KEY:
            if ev[2] == I.CLICK:
                if ev[1] == I.KEY_A:
                    self._back()
                elif ev[1] == I.KEY_B:
                    self._back(True)
                self.hs.touch()
                return True
            return False
        if t == I.EV_TAP:
            if ev[2] < ROWS_Y and ev[1] < 70:
                self._back()
            self.hs.touch()
            return True
        if t == I.EV_SWIPE and ev[1] == I.SWIPE_RIGHT:
            self._back()
            return True
        return False
