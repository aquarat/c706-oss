# SPDX-License-Identifier: GPL-3.0-or-later
"""Music page: now playing and media controls (c706.phone.media; on the
C706 the backend is c706.phone.ams.AmsMedia, docs/design/media.md).

Touch: the previous / play-pause / next buttons and volume - / +.
Keys: B opens the page menu, whose first items are the same commands.
Without a phone the page shows the backend's status line. The track popup
(c706.ui.nowplaying) and music key feedback stay off while this page shows.
"""

from c706 import input as I
from c706.ui import draw, layouts
from c706.ui.pages.base import Page, bars_item

# positions without bars; with the HR / power bars on, the controls keep their
# distance from the bottom of the (shorter) content area and the title is one line
Y0 = layouts.CONTENT_Y
CTRL_Y = Y0 + 300          # centre line of prev / play / next
VOL_Y = Y0 + 392           # top of the volume row
PROG_Y = Y0 + 236
PLAY_R = 42                            # play / pause circle radius
_CTRL_UP = layouts.CONTENT_H - 300     # distances from the bottom of the content
_VOL_UP = layouts.CONTENT_H - 392
_PROG_UP = layouts.CONTENT_H - 236


def _mmss(s):
    if s is None:
        return "--:--"
    s = int(s)
    return "%d:%02d" % (s // 60, s % 60)


class MusicPage(Page):
    kind = "music"

    def __init__(self, app, cfg, index):
        Page.__init__(self, app, cfg, index)
        self._ver = -1
        self._conn = None
        self._pos = -1
        self._lines = None
        self.y0, self.ch = app.content_rect(cfg)
        bottom = self.y0 + self.ch
        self.ctrl_y = bottom - _CTRL_UP
        self.vol_y = bottom - _VOL_UP
        self.prog_y = bottom - _PROG_UP
        self.title_lines = 2 if self.ch >= layouts.CONTENT_H else 1

    def restyle(self):
        self.full = True

    def media(self):
        return self.app.media

    def render(self, surf, dirty):
        app = self.app
        m = self.media()
        st = m.state if m is not None else None
        conn = st is not None and st.connected
        if self.full or conn != self._conn or (st is not None and st.version != self._ver):
            self.draw_all(surf, st, conn)
            dirty.add(0, self.y0, layouts.SCREEN_W, self.ch)
            self.full = False
            self._conn = conn
            self._ver = st.version if st is not None else -1
            self._pos = -1
        if conn and app.poll_now:
            p = m.position(app.tel.utc())
            ps = -1 if p is None else int(p)
            if ps != self._pos:
                self._pos = ps
                self.draw_progress(surf, p, st.duration_s)
                dirty.add(0, self.prog_y - 4, layouts.SCREEN_W, 40)

    def draw_all(self, surf, st, conn):
        app = self.app
        th = app.theme
        f = app.fonts
        W = layouts.SCREEN_W
        Y0 = self.y0
        surf.fill_rect(0, Y0, W, self.ch, th.bg)
        cap = "NOW PLAYING"
        cw = f.cap.measure(cap)
        surf.text(f.cap, cap, (W - cw) // 2, Y0 + 16, th.muted)
        if not conn:
            msg = st.status if st is not None and st.status else "No phone connected"
            mf, msg, mw = f.fit("body_bold", msg, W - 12)
            surf.text(mf, msg, (W - mw) // 2, Y0 + 110, th.fg)
            sub = "Media controls work with a connected iPhone."
            sf, lines = f.fit_wrap("small", sub, W - 48, 2)
            for i in range(len(lines)):
                lw = sf.measure(lines[i])
                surf.text(sf, lines[i], (W - lw) // 2, Y0 + 160 + i * (sf.height + 2), th.muted)
            self.draw_controls(surf, False, False)
            return
        y = Y0 + 48 if self.title_lines > 1 else Y0 + 44
        title = st.title or "Unknown title"
        tf, lines = f.fit_wrap("big", title, W - 32, self.title_lines)
        for ln in lines:
            lw = tf.measure(ln)
            surf.text(tf, ln, (W - lw) // 2, y, th.fg)
            y += tf.height + 2
        y += 8
        if st.artist:
            af, a, aw = f.fit("body", st.artist, W - 32)
            surf.text(af, a, (W - aw) // 2, y, th.fg)
            y += af.height + 4
        if st.album:
            af, a, aw = f.fit("small", st.album, W - 32)
            surf.text(af, a, (W - aw) // 2, y, th.muted)
        self.draw_progress(surf, self.app.media.position(self.app.tel.utc()), st.duration_s)
        self.draw_controls(surf, True, st.playing, self.app.media)
        self.draw_volume(surf, st.volume)

    def draw_progress(self, surf, pos, dur):
        th = self.app.theme
        f = self.app.fonts
        W = layouts.SCREEN_W
        py = self.prog_y
        # the bar's rows across the screen; below them only beside the
        # play / pause circle, whose top reaches into this strip (it is drawn
        # once, the progress every second)
        top = self.ctrl_y - PLAY_R - (py - 4)
        surf.fill_rect(0, py - 4, W, top, th.bg)
        side = W // 2 - PLAY_R - 2
        surf.fill_rect(0, py - 4 + top, side, 40 - top, th.bg)
        surf.fill_rect(W - side, py - 4 + top, side, 40 - top, th.bg)
        x0 = 24
        bw = W - 48
        surf.fill_rect(x0, py, bw, 6, th.button_bg)
        if pos is not None and dur:
            fw = int(bw * min(pos, dur) / dur)
            surf.fill_rect(x0, py, fw, 6, th.accent)
        a = _mmss(pos)
        b = _mmss(dur)
        surf.text(f.cap, a, x0, py + 12, th.muted)
        surf.text(f.cap, b, x0 + bw - f.cap.measure(b), py + 12, th.muted)

    def draw_controls(self, surf, enabled, playing, media=None):
        th = self.app.theme
        c = th.fg if enabled else th.faint
        W = layouts.SCREEN_W
        CTRL_Y = self.ctrl_y

        def colour(name):
            # a command the phone does not offer now (AMS) is drawn faint
            if media is not None and enabled and hasattr(media, "available") and \
                    not media.available(name):
                return th.faint
            return c
        # previous / next
        draw.skip(surf, 44, CTRL_Y - 16, 32, colour("prev"), False)
        draw.skip(surf, W - 44 - 46, CTRL_Y - 16, 32, colour("next"), True)
        # play / pause in a filled circle
        bg = th.accent if enabled else th.button_bg
        surf.circle(W // 2, CTRL_Y, PLAY_R, bg, True)
        fg = th.accent_fg if enabled else th.faint
        if playing:
            surf.fill_rect(W // 2 - 11, CTRL_Y - 16, 9, 32, fg)
            surf.fill_rect(W // 2 + 3, CTRL_Y - 16, 9, 32, fg)
        else:
            draw.play(surf, W // 2 - 10, CTRL_Y - 18, 36, fg)

    def draw_volume(self, surf, vol):
        th = self.app.theme
        W = layouts.SCREEN_W
        y = self.vol_y
        draw.round_rect(surf, 16, y, 72, 44, 8, th.button_bg)
        draw.speaker(surf, 26, y + 10, 24, th.fg, False)
        draw.round_rect(surf, W - 88, y, 72, 44, 8, th.button_bg)
        draw.speaker(surf, W - 78, y + 10, 24, th.fg, True)
        bx = 100
        bw = W - 200
        surf.fill_rect(bx, y + 19, bw, 6, th.button_bg)
        if vol is not None:
            surf.fill_rect(bx, y + 19, int(bw * vol), 6, th.muted)

    def command(self, name):
        m = self.media()
        if m is not None:
            m.command(name)

    def page_event(self, ev):
        if ev[0] != I.EV_TAP:
            return False
        x = ev[1]
        y = ev[2]
        W = layouts.SCREEN_W
        CTRL_Y = self.ctrl_y
        VOL_Y = self.vol_y
        if abs(y - CTRL_Y) <= 46:
            if x < 110:
                self.command("prev")
            elif x > W - 110:
                self.command("next")
            else:
                self.command("play_pause")
            return True
        if VOL_Y - 6 <= y <= VOL_Y + 50:
            if x < 100:
                self.command("vol_down")
            elif x > W - 100:
                self.command("vol_up")
            return True
        return True

    def menu_items(self):
        from c706.ui import menu
        page = self

        def cmd(name):
            return lambda app: page.command(name)

        idx = self.index
        out = [
            menu.Item("Play / pause", menu.ACTION, action=cmd("play_pause")),
            menu.Item("Next track", menu.ACTION, action=cmd("next")),
            menu.Item("Previous track", menu.ACTION, action=cmd("prev")),
            menu.Item("Volume up", menu.ACTION, action=cmd("vol_up")),
            menu.Item("Volume down", menu.ACTION, action=cmd("vol_down")),
            menu.Item("Edit this page", menu.SUB, action=lambda app: app.page_editor(idx)),
        ]
        bars_item(self, out)
        return out
