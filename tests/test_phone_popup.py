# SPDX-License-Identifier: GPL-3.0-or-later
"""Track-change popup and media key feedback (c706.ui.nowplaying): when it
shows, that it waits behind alerts and never displaces them, that it is
skipped on the music page and when switched off, the AXS key feedback, the
Phone menu and the pairing screen; goldens tests/golden/ui/media_*.png."""

import pytest

import test_ui_helpers as H
from c706 import controls as C
from c706 import input as I
from c706.phone.media import FakeMedia
from c706.ui import nowplaying as NP

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)

PAGES = {"version": 1, "pages": [
    {"type": "data", "layout": "4", "fields": [{"src": "speed"}, {"src": "distance"},
                                                {"src": "ride_time"}, {"src": "cadence"}]},
    {"type": "music"}]}


def make(tmp_path, connected=True, **kw):
    m = FakeMedia("Holocene", "Bon Iver", "Bon Iver, Bon Iver", 337.0)
    m.state.connected = connected
    app = H.make_app(tmp_path, media=m, pages=PAGES, **kw)
    H.ride(app, 30, start=False)
    np = NP.NowPlaying(app)
    np.poll()
    app.clock.advance(NP.CONNECT_QUIET_MS + 10)
    np.poll()
    return app, m, np


def advance(app, np, ms, step=100):
    t = 0
    while t < ms:
        app.clock.advance(step)
        np.poll()
        app.frame()
        t += step


def test_track_change_shows_popup_after_settling(tmp_path):
    app, m, np = make(tmp_path)
    m.set_track("Midnight City", "M83")
    np.poll()
    assert app.banner is None                      # waits for the other attributes
    advance(app, np, NP.SETTLE_MS + 100)
    b = app.banner
    assert isinstance(b, NP.TrackBanner) and b.low
    assert (b.title, b.line1) == ("Midnight City", "M83")
    assert np.shown == 1
    advance(app, np, NP.SHOW_MS + 200)
    assert app.banner is None                      # about 3.5 s, then gone


def test_first_track_after_connect_is_not_announced(tmp_path):
    m = FakeMedia("Holocene", "Bon Iver")
    m.state.connected = False
    app = H.make_app(tmp_path, media=m, pages=PAGES)
    np = NP.NowPlaying(app)
    np.poll()
    m.state.connected = True
    np.poll()
    m.set_track("Holocene", "Bon Iver")            # AMS fills the state right after connecting
    advance(app, np, 1000)
    assert app.banner is None and np.shown == 0


def test_popup_waits_behind_alert_and_gives_way_to_new_one(tmp_path):
    app, m, np = make(tmp_path)
    app.alert("sensor_lost", "Heart rate lost", "Searching")
    m.set_track("Teardrop", "Massive Attack")
    advance(app, np, 1000)
    assert app.banner.key == "sensor_lost"         # the alert stays
    app.close_popup(app.banner)
    advance(app, np, 200)
    assert isinstance(app.banner, NP.TrackBanner)  # shown once the slot is free
    app.alert("gnss_lost", "GNSS signal lost")     # an alert replaces it at once
    assert app.banner.key == "gnss_lost"
    assert not app._notes                          # and the popup is not queued behind it


def test_stale_track_dropped_and_newer_wins(tmp_path):
    app, m, np = make(tmp_path)
    app.alert("storage", "Storage problem", "Recording off", persistent=True)
    m.set_track("A", "One")
    advance(app, np, 500)
    m.set_track("B", "Two")
    advance(app, np, NP.WAIT_MS + 500)
    assert np.pending is None and np.skipped == 1  # gave up waiting
    app.close_popup(app.banner)
    advance(app, np, 500)
    assert app.banner is None


def test_skipped_on_music_page_and_when_off(tmp_path):
    app, m, np = make(tmp_path)
    app.set_page(1)
    m.set_track("Holocene (live)", "Bon Iver")
    advance(app, np, 1000)
    assert app.banner is None and np.skipped == 1
    app.set_page(0)
    app.set_setting("track_popup", False)
    m.set_track("Teardrop", "Massive Attack")
    advance(app, np, 1000)
    assert app.banner is None and np.skipped == 2
    app.set_setting("track_popup", True)
    m.set_track("Hoppípolla", "Sigur Rós")
    advance(app, np, 1000)
    assert isinstance(app.banner, NP.TrackBanner)


def test_media_keys_give_feedback(tmp_path):
    app, m, np = make(tmp_path)
    rc = app.controls
    rc.perform(app, "music_next")
    assert m.log == ["next"]
    assert app.banner.title == "Next track" and app.banner.low
    rc.perform(app, "music_play_pause")
    assert app.banner.title == "Play"              # FakeMedia starts paused
    rc.perform(app, "music_play_pause")
    assert app.banner.title == "Pause"
    # an alert is never covered by key feedback
    app.alert("sensor_lost", "Heart rate lost")
    rc.perform(app, "music_prev")
    assert m.log[-1] == "prev" and app.banner.key == "sensor_lost"
    # music page: the page itself shows the change
    app.close_popup(app.banner)
    app.set_page(1)
    rc.perform(app, "music_next")
    assert app.banner is None


def test_media_key_without_phone(tmp_path):
    app, m, np = make(tmp_path, connected=False)
    m.command = lambda name: False
    app.controls.perform(app, "music_next")
    assert app.banner.title == "No phone connected"


def test_media_key_command_not_offered(tmp_path):
    from c706.phone import ams
    app = H.make_app(tmp_path, pages=PAGES)
    a = ams.AmsMedia(spawn=lambda c: c.close())
    a.state.connected = True
    a.conn = object()
    a.rc = object()
    a._on_rc(bytes((0, 1, 2, 4)))
    app.media = a
    app.controls.perform(app, "music_next")
    assert app.banner.title == "Next track not available"


def test_remote_button_can_be_assigned_music_actions(tmp_path):
    app, m, np = make(tmp_path)
    rc = app.controls
    # defaults: Function 1 pages back, Function 2 forward, double press page 1
    assert rc.action_for("axs:f2", C.SINGLE) == "next_page"
    assert rc.action_for("axs:f2", C.DOUBLE) == "page_1"
    ids = C.action_ids()
    for a in ("music_play_pause", "music_next", "music_prev"):
        assert a in ids
    assert rc.set_action("axs:f2", C.DOUBLE, "music_next")
    rc.handle(app, (C.EV_REMOTE, "axs:f2", C.DOUBLE))
    assert m.log == ["next"]


def shot(app, name):
    H.settle(app, 2)
    H.check_golden(name, app.hal.display.surface)


def test_golden_track_popup(tmp_path):
    app, m, np = make(tmp_path)
    H.settle(app)
    np.show("Midnight City", "M83")
    shot(app, "media_track_popup")


def test_golden_track_popup_long_text(tmp_path):
    app, m, np = make(tmp_path)
    H.settle(app)
    np.show("Svefn-g-englar (a very long title that the notification cuts off)",
            "Sigur Rós with a long list of guest musicians")
    shot(app, "media_track_popup_long")


def test_golden_track_popup_night_title_only(tmp_path):
    app, m, np = make(tmp_path, theme="night")
    H.settle(app)
    np.show("Radio programme", "")
    shot(app, "media_track_popup_night")


def test_golden_track_popup_title_wraps_without_artist(tmp_path):
    app, m, np = make(tmp_path)
    H.settle(app)
    np.show("Symphony No. 9 in D minor, Op. 125: IV. Presto", "")
    assert app.banner.lines is not None and len(app.banner.lines[1]) == 2
    shot(app, "media_track_popup_wrap")


def test_golden_key_feedback(tmp_path):
    app, m, np = make(tmp_path, connected=False)
    m.command = lambda name: False
    H.settle(app)
    NP.media_key(app, "next")
    shot(app, "media_key_no_phone")


class FakeLink:
    """app.phone stand-in for the menu and pairing screen."""

    def __init__(self, bonded=False):
        self.listeners = []
        self._bonded = bonded
        self.until = None
        self.passkey = None
        self.pair_result = None
        self.forgot = 0

    def bonded(self):
        return self._bonded

    def phone_name(self):
        return "iPhone"

    def rows(self):
        return [("Phone", "Connected" if self._bonded else "Not paired")]

    def pair_start(self):
        self.until = 1

    def pairing(self):
        return self.until is not None

    def pair_cancel(self, result="cancelled"):
        self.until = None
        self.pair_result = result

    def pair_seconds_left(self):
        return 107 if self.until else 0

    def forget(self):
        self.forgot += 1
        self._bonded = False


def test_phone_menu_and_pairing_screen(tmp_path):
    from c706.phone import menu as PM
    from c706.ui import settings
    app, m, np = make(tmp_path)
    app.phone = FakeLink(bonded=True)
    main = settings.main_menu(app)
    main.build()
    assert "Phone" in [it.label for it in main.items]
    app.push(PM.phone_menu(app))
    labels = [it.label for it in app.top().items]
    assert labels == ["Phone", "Paired", "Pair phone", "Forget phone", "Wi-Fi hotspot",
                      "Track change popup", "Music on remote buttons"]
    H.settle(app)
    shot(app, "media_phone_menu")
    PM.forget_prompt(app)
    app.handle((I.EV_KEY, I.KEY_C, I.CLICK))
    assert app.phone.forgot == 1
    assert "Forget phone" not in [it.label for it in app.top().items]
    app.close_popup(app.banner)
    PM.open_pairing(app)
    ps = app.popup
    assert isinstance(ps, PM.PairScreen) and app.phone.pairing()
    shot(app, "media_pair_waiting")
    app.phone.passkey = 42195
    ps.on_pair_event("passkey")
    shot(app, "media_pair_passkey")
    app.phone.pair_result = "ok"
    app.phone.until = None
    ps.on_pair_event("paired")
    H.settle(app, 2)
    assert app.popup is ps
    app.clock.advance(PM.DONE_MS + 10)
    app.frame()
    assert app.popup is None


def test_pairing_screen_cancel_closes_window(tmp_path):
    from c706.phone import menu as PM
    app, m, np = make(tmp_path)
    app.phone = FakeLink()
    PM.open_pairing(app)
    assert app.phone.pairing()
    app.handle((I.EV_KEY, I.KEY_A, I.CLICK))
    assert app.popup is None and not app.phone.pairing()
    assert app.phone.pair_result == "cancelled"
