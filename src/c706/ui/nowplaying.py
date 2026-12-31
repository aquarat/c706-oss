# SPDX-License-Identifier: GPL-3.0-or-later
"""Track-change popup and media key feedback (docs/design/media.md).

TrackBanner: a compact non-modal banner with a drawn note icon (the fonts
have no U+266A), the title on the first line and the artist on the second
(one line when there is no artist), fitted by ui/text.py rules: smaller
sizes first, then an ellipsis. It is low priority (`low = True`): the app
replaces it at once with any alert, ride-state or lap banner
(App._queue / show_banner), and it is never queued in front of them.

NowPlaying.poll(now) runs about 10 times a second (c706.phone.link's task):
when media.state.track_seq changes while the phone is connected it waits
SETTLE_MS for the rest of the track's attributes (AMS sends artist, album,
title and duration as separate notifications), then shows the banner for
SHOW_MS if the slot is free: no banner, no modal popup, the music page not
on screen and the setting "track_popup" on. A track that cannot be shown
within WAIT_MS (a long alert) is dropped; a newer track replaces it. The
first track after the phone connects is not announced.

media_key(app, name): what a music key press does (controls.py, the music
page's menu): sends the command and shows a short banner ("Next track",
"Pause", "No phone connected", "Next track not available") unless the
music page is on screen or an alert banner is up.
"""

from c706 import compat
from c706.ui.layouts import CONTENT_Y, SCREEN_W
from c706.ui.popups import Banner

SETTLE_MS = 400
SHOW_MS = 3500
WAIT_MS = 10000
CONNECT_QUIET_MS = 2500          # tracks seen this soon after connecting are the baseline
FEEDBACK_MS = 1500
ICON_W = 30

LABELS = {"play_pause": "Play / pause", "next": "Next track", "prev": "Previous track",
          "vol_up": "Volume up", "vol_down": "Volume down"}


def note_icon(surf, x, y, h, c):
    """An eighth note in an h-px box at (x, y): head, stem and flag."""
    r = h * 5 // 24
    if r < 3:
        r = 3
    cx = x + r + 1
    cy = y + h - r - 1
    surf.circle(cx, cy, r, c, True)
    t = h // 12 + 2
    sx = cx + r - t
    surf.fill_rect(sx, y + 1, t, cy - y - 1, c)
    surf.line(sx + t - 1, y + 2, sx + t - 1 + h // 3, y + h * 5 // 12, c, t)


class TrackBanner(Banner):
    """'Title' / 'Artist' banner with the note icon; low priority."""

    low = True

    def __init__(self, app, title, artist="", timeout_ms=SHOW_MS, kind="note"):
        Banner.__init__(self, app, title or "Unknown title", artist, timeout_ms=timeout_ms,
                        kind="note")
        self.kind = kind
        self.icon = kind == "note"
        self.lines = None
        if not artist and self.icon:
            # no artist: a long title wraps onto two lines before it is shortened
            f = app.fonts
            w = SCREEN_W - (14 + ICON_W + 8) - 16
            if f.ladders["body_bold"][-1].measure(self.title) > w:
                self.lines = f.fit_wrap("body_bold", self.title, w, 2)
                self.h = self.H2
                self.y = app.banner_y(self.h) if hasattr(app, "banner_y") else CONTENT_Y

    def draw(self, surf):
        app = self.app
        th = app.theme
        f = app.fonts
        surf.fill_rect(self.x, self.y, self.w, self.h, th.banner_bg)
        top = self.y <= CONTENT_Y + 24      # at the top: edge at the bottom (as Banner)
        ey = self.y + self.h - 5 if top else self.y
        surf.fill_rect(self.x, ey, self.w, 5, self.edge_colour())
        cy = self.y + (0 if top else 5)
        ch = self.h - 5
        fg = th.banner_fg
        x0 = 16
        if self.icon:
            ih = 28
            note_icon(surf, 14, cy + (ch - ih) // 2, ih, fg)
            x0 = 14 + ICON_W + 8
        w = SCREEN_W - x0 - 16
        if self.lines is not None:
            tf, lines = self.lines
            y = cy + (ch - len(lines) * (tf.height + 2)) // 2
            for ln in lines:
                surf.text(tf, ln, x0, y, fg)
                y += tf.height + 2
        elif not self.line1:
            tf, t, tw = f.fit("body_bold", self.title, w)
            x = x0 if self.icon else (SCREEN_W - tw) // 2
            surf.text(tf, t, x, cy + (ch - tf.height) // 2, fg)
        else:
            tf, t, _ = f.fit("body_bold", self.title, w)
            surf.text(tf, t, x0, cy + 6 + f.body_bold.ascent - tf.ascent, fg)
            sf, t, _ = f.fit("small", self.line1, w)
            surf.text(sf, t, x0, cy + 10 + f.body_bold.height, fg)
        self.full = False


def _music_page_visible(app):
    if app.stack:
        return False
    p = app.page
    return p is not None and getattr(p, "kind", None) == "music"


def _slot_free(app):
    if app.popup is not None:
        return False
    b = app.banner
    return b is None or getattr(b, "low", False)


def _enabled(app):
    s = getattr(app, "settings", None)
    if s is None:
        return True
    try:
        v = s.get("track_popup")
    except (KeyError, AttributeError):
        return True
    return v is not False


class NowPlaying:
    """Watches app.media and shows TrackBanner on a track change."""

    def __init__(self, app):
        self.app = app
        self.seq = None
        self.connected = False
        self.t_conn = 0
        self.t_change = None
        self.pending = None          # (title, artist, ticks first seen)
        self.shown = 0
        self.skipped = 0
        self.last = None             # (title, artist) of the last banner

    def poll(self, now=None):
        app = self.app
        m = getattr(app, "media", None)
        if m is None:
            return False
        if now is None:
            now = app.clock.ticks_ms()
        st = m.state
        conn = bool(st.connected)
        seq = getattr(st, "track_seq", None)
        if conn and not self.connected:
            self.t_conn = now
            self.seq = seq
            self.pending = None
        self.connected = conn
        if not conn:
            self.pending = None
            self.seq = seq
            return False
        if seq != self.seq:
            self.seq = seq
            if compat.ticks_diff(now, self.t_conn) < CONNECT_QUIET_MS:
                return False
            self.t_change = now
            self.pending = (st.title, st.artist, now)
            return False
        if self.pending is None:
            return False
        if compat.ticks_diff(now, self.t_change) < SETTLE_MS:
            return False
        if compat.ticks_diff(now, self.pending[2]) > WAIT_MS:
            self.pending = None
            self.skipped += 1
            return False
        title, artist = st.title, st.artist
        if not title and not artist:
            self.pending = None
            return False
        if not _enabled(app) or _music_page_visible(app):
            self.pending = None
            self.skipped += 1
            return False
        if not _slot_free(app):
            return False             # waits behind alerts and popups
        self.pending = None
        self.show(title, artist)
        return True

    def show(self, title, artist):
        if not _put(self.app, TrackBanner(self.app, title, artist)):
            return False
        self.shown += 1
        self.last = (title, artist)
        return True


def _put(app, banner):
    """Show a low-priority banner in place of another low one; False when
    the slot is taken (closing the old one brought up a queued alert)."""
    b = app.banner
    if b is not None and getattr(b, "low", False):
        app.close_popup(b)
    if app.banner is not None:
        return False
    app.banner = banner
    return True


def media_key(app, name):
    """A music key press: send the command, show brief feedback. True when sent."""
    m = getattr(app, "media", None)
    st = m.state if m is not None else None
    was_playing = st is not None and st.playing
    ok = m.command(name) if m is not None else False
    if _music_page_visible(app) or not _slot_free(app):
        return ok
    if ok:
        if name == "play_pause":
            text = "Pause" if was_playing else "Play"
        else:
            text = LABELS.get(name, name)
    elif st is None or not st.connected:
        text = "No phone connected"
    else:
        text = LABELS.get(name, name) + " not available"
    _put(app, TrackBanner(app, text, "", timeout_ms=FEEDBACK_MS, kind="feedback"))
    return ok
