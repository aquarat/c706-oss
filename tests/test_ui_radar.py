# SPDX-License-Identifier: GPL-3.0-or-later
"""The ANT+ radar bar (c706.ui.radar, decision 261229-070000-46): settings,
visibility (fresh, stale, lost, the green clear), marker positions, the sound
rate limit, partial redraws and golden images."""

import json
import os

import pytest

import test_ui_helpers as H
from c706 import config
from c706.compat import ManualClock
from c706.telemetry.store import Telemetry
from c706.ui import radar as R

APPROACH = (100.0, 4.0, 1, 0)      # (range m, closing speed m/s, threat, side)
FAST = (40.0, 12.2, 2, 0)
TWO = (FAST, APPROACH)             # nearest first, as the decoder publishes

need_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")


# ---------------------------------------------------------------- settings

def test_settings_defaults_and_validation(tmp_path):
    s = config.Settings(None)
    assert s.get("radar_bar") is True and s.get("radar_side") == "right"
    for board in ("sim", "test", "c706", None):
        d = config.settings_defaults(board)
        assert d["radar_bar"] is True and d["radar_side"] == "right"
    bad = config.Settings(None, {"radar_bar": "yes", "radar_side": "top"})
    assert bad.get("radar_bar") is True and bad.get("radar_side") == "right"
    bad = config.Settings(None, {"radar_bar": 0, "radar_side": 1})
    assert bad.get("radar_bar") is True and bad.get("radar_side") == "right"
    ok = config.Settings(None, {"radar_bar": False, "radar_side": "left"})
    assert ok.get("radar_bar") is False and ok.get("radar_side") == "left"
    assert config.RADAR_KEYS == ("radar_bar", "radar_side")


def test_settings_persist_only_changes(tmp_path):
    root = str(tmp_path)
    s = config.Settings(root)
    s.save()
    assert json.loads(open(config.settings_path(root)).read()) == {}
    s.set("radar_side", "left")
    s.set("radar_bar", False)
    s.save()
    assert json.loads(open(config.settings_path(root)).read()) == \
        {"radar_side": "left", "radar_bar": False}
    t = config.Settings.load(root)
    assert t.get("radar_side") == "left" and t.get("radar_bar") is False


def _radar_menu(app):
    from c706.ui import settings as S
    app.open_menu()
    m = app.top()
    labels = [it.label for it in m.items]
    m.activate(labels.index("Display"))
    d = app.top()
    labels = [it.label for it in d.items]
    assert "Radar" in labels
    d.activate(labels.index("Radar"))
    r = app.top()
    assert r.title == "Radar" and isinstance(r, S.ListMenu)
    return r


@need_gfx
def test_menu_toggles_and_side(tmp_path):
    app = H.make_app(tmp_path)
    r = _radar_menu(app)
    assert [it.label for it in r.items] == ["Radar bar", "Bar side"]
    assert r.items[0].get() is True and r.items[1].value_text() == "Right"
    assert r.items[1].enabled
    r.activate(1)                       # side: a choice list
    ch = app.top()
    ch.activate([o[0] for o in ch.item.options].index("left"))
    assert app.top() is r
    assert app.settings.get("radar_side") == "left" and app.radar.side == "left"
    r.activate(0)                       # off
    assert app.settings.get("radar_bar") is False and app.radar.on is False
    assert not r.items[1].enabled       # the side is greyed out while off
    saved = json.loads(open(config.settings_path(str(tmp_path))).read())
    assert saved["radar_bar"] is False and saved["radar_side"] == "left"
    r.activate(0)
    assert app.radar.on is True
    # a new app reads them back
    app2 = H.make_app(tmp_path)
    assert app2.radar.on is True and app2.radar.side == "left"


# ---------------------------------------------------------------- state

class StubApp:
    """What RadarBar needs from the app, without drawing."""

    def __init__(self, on=True, side="right"):
        self.clock = ManualClock(utc=H.T0, ticks=1000)
        self.tel = Telemetry(self.clock)
        self.settings = config.Settings(None, {"radar_bar": on, "radar_side": side})
        self.sounds = []
        self.stack = []

    def sound(self, kind):
        self.sounds.append((kind, self.clock.ticks_ms()))


def poll(rb, app, targets="keep", ms=250):
    if targets != "keep":
        app.tel.put("radar_targets", targets)
    app.clock.advance(ms)
    rb.poll(app.clock.ticks_ms())
    return rb.state


def test_store_keeps_targets_three_seconds():
    clock = ManualClock(utc=H.T0, ticks=1000)
    tel = Telemetry(clock)
    tel.put("radar_targets", TWO)
    clock.advance(2999)
    assert tel.get("radar_targets") == TWO
    clock.advance(1)
    assert tel.get("radar_targets") is None      # same timeout as radar, radar_range


def test_hidden_without_radar_and_shown_with_a_vehicle():
    app = StubApp()
    rb = R.RadarBar(app)
    assert poll(rb, app) == R.HIDDEN
    assert poll(rb, app, ()) == R.HIDDEN          # radar on, nothing behind
    assert poll(rb, app, (APPROACH,)) == R.THREAT
    assert rb.n == 1 and rb.top == R.APPROACHING
    assert poll(rb, app, TWO) == R.THREAT
    assert rb.n == 2 and rb.top == R.FAST
    assert list(rb.kind[:2]) == [R.FAST, R.APPROACHING]
    assert list(rb.r8[:2]) == [320, 800]


def test_clear_shows_green_then_hides():
    app = StubApp()
    rb = R.RadarBar(app)
    poll(rb, app, (APPROACH,))
    assert poll(rb, app, ()) == R.CLEAR
    t = 250
    while t < R.CLEAR_MS:
        assert poll(rb, app, ()) == R.CLEAR, t
        t += 250
    assert poll(rb, app, ()) == R.HIDDEN
    assert poll(rb, app, ()) == R.HIDDEN


def test_new_vehicle_during_clear_and_lost_radar():
    app = StubApp()
    rb = R.RadarBar(app)
    poll(rb, app, (APPROACH,))
    poll(rb, app, ())
    assert rb.state == R.CLEAR
    assert poll(rb, app, (FAST,)) == R.THREAT     # back at once
    # the radar goes silent with a vehicle shown: hidden once the data is
    # stale, with no green "clear" (nothing says the road is clear)
    for _ in range(10):
        assert poll(rb, app) == R.THREAT
    assert poll(rb, app) == R.HIDDEN              # 3 s after the last page
    assert rb.n == 0
    # lost during the clear state: hidden at once as well
    poll(rb, app, (APPROACH,))
    poll(rb, app, ())
    assert rb.state == R.CLEAR
    app.tel.put("radar_targets", None)            # what a lost channel reads as
    assert poll(rb, app) == R.HIDDEN


def test_off_never_shows_or_sounds():
    app = StubApp(on=False)
    rb = R.RadarBar(app)
    assert poll(rb, app, TWO) == R.HIDDEN
    assert app.sounds == []
    app.settings.set("radar_bar", True)
    rb.configure()
    assert poll(rb, app, TWO) == R.THREAT
    app.settings.set("radar_bar", False)
    rb.configure()
    assert rb.state == R.HIDDEN
    assert poll(rb, app, TWO) == R.HIDDEN


def test_threat_zero_entries_and_more_than_eight_are_ignored():
    app = StubApp()
    rb = R.RadarBar(app)
    lst = tuple((10.0 * i, 3.0, 1, 0) for i in range(1, 11)) + ((5.0, 1.0, 0, 0),)
    poll(rb, app, lst)
    assert rb.n == R.MAX_TARGETS
    poll(rb, app, ((5.0, 1.0, 0, 0),))
    assert rb.state == R.CLEAR


def test_changed_only_when_the_picture_changes():
    app = StubApp()
    rb = R.RadarBar(app)
    poll(rb, app, TWO)
    rb.changed = False
    poll(rb, app, TWO)
    assert not rb.changed
    poll(rb, app, ((40.0, 9.0, 2, 1), APPROACH))  # speed and side are not drawn
    assert not rb.changed
    poll(rb, app, ((37.5, 12.2, 2, 0), APPROACH))
    assert rb.changed


# ---------------------------------------------------------------- positions

def test_marker_positions():
    top, bottom = 100, 400
    assert R.marker_y(0, top, bottom) == bottom
    assert R.marker_y(R.R8_FULL, top, bottom) == top
    assert R.marker_y(R.R8_FULL + 500, top, bottom) == top       # beyond full scale: at the top
    assert R.marker_y(-8, top, bottom) == bottom
    assert R.marker_y(75 * 8, top, bottom) == 250                 # half way
    ys = [R.marker_y(r * 25, top, bottom) for r in range(64)]     # every 3.125 m step
    assert all(a >= b for a, b in zip(ys, ys[1:]))
    assert len(set(ys[:49])) == 49          # each step up to 150 m is its own position
    assert R.strip_x("right") == 320 - R.W and R.strip_x("left") == 0
    assert R.W % 4 == 0                     # the panel flushes 4 px aligned columns


def test_track_fits_the_strip():
    app = StubApp()
    rb = R.RadarBar(app)
    rb.y, rb.h = 32, 448
    top, bottom = rb.track()
    assert top - R.FAST_H // 2 >= rb.y
    # a vehicle at 0 m stays above the rider triangle
    assert bottom + R.FAST_H // 2 < rb.y + rb.h - R.RIDER_GAP - R.RIDER_H + R.FAST_H // 2
    assert bottom - top > 300               # about 2.6 px per metre over 150 m


# ---------------------------------------------------------------- sound

def test_sound_on_more_vehicles_rate_limited():
    app = StubApp()
    rb = R.RadarBar(app)
    poll(rb, app, (APPROACH,))
    assert [s[0] for s in app.sounds] == ["radar"]
    poll(rb, app, (APPROACH,))
    poll(rb, app, TWO)                       # +1 within 2 s: no second tone
    assert [s[0] for s in app.sounds] == ["radar"]
    poll(rb, app, (APPROACH,))               # fewer: no tone
    for _ in range(8):
        poll(rb, app, (APPROACH,))
    poll(rb, app, TWO)                       # 2.75 s after the first: a tone, fast
    assert [s[0] for s in app.sounds] == ["radar", "radar_fast"]
    assert app.sounds[1][1] - app.sounds[0][1] >= R.SOUND_GAP_MS


def test_clear_sound_once_per_clear_and_rate_limited():
    app = StubApp()
    rb = R.RadarBar(app)
    poll(rb, app, (APPROACH,))
    poll(rb, app, ())
    assert [s[0] for s in app.sounds] == ["radar", "radar_clear"]
    for _ in range(3):
        poll(rb, app, ())
    assert [s[0] for s in app.sounds] == ["radar", "radar_clear"]
    # flapping 1-0-1-0 every poll: at most one tone of each kind per 2 s
    for _ in range(8):
        poll(rb, app, (APPROACH,))
        poll(rb, app, ())
    kinds = [s[0] for s in app.sounds]
    assert kinds.count("radar") <= 3 and kinds.count("radar_clear") <= 3


def test_fast_vehicle_tone_when_a_shown_vehicle_speeds_up():
    app = StubApp()
    rb = R.RadarBar(app)
    poll(rb, app, (APPROACH,))
    for _ in range(9):
        poll(rb, app, (APPROACH,))
    poll(rb, app, (FAST,))                   # same count, now fast
    assert [s[0] for s in app.sounds] == ["radar", "radar_fast"]
    for _ in range(9):
        poll(rb, app, (FAST,))
    assert [s[0] for s in app.sounds] == ["radar", "radar_fast"]


def test_fast_tone_inside_the_gap_sounds_when_the_gap_ends():
    """External review 261230 finding 05d: the fast tone is owed, not dropped."""
    app = StubApp()
    rb = R.RadarBar(app)
    poll(rb, app, (APPROACH,))               # "radar" at 250 ms
    poll(rb, app, (FAST,), ms=1000)          # fast 1 s later: inside the 2 s gap
    assert [s[0] for s in app.sounds] == ["radar"]
    for _ in range(3):                       # 1.25 .. 1.75 s after the first tone
        poll(rb, app, (FAST,))
    assert [s[0] for s in app.sounds] == ["radar"]
    poll(rb, app, (FAST,))                   # 2.0 s: the gap is over
    assert [s[0] for s in app.sounds] == ["radar", "radar_fast"]
    assert app.sounds[1][1] - app.sounds[0][1] == R.SOUND_GAP_MS
    for _ in range(40):                      # ten more seconds: told once
        poll(rb, app, (FAST,))
    assert [s[0] for s in app.sounds] == ["radar", "radar_fast"]


def test_owed_fast_tone_is_dropped_when_the_vehicle_slows_or_goes():
    app = StubApp()
    rb = R.RadarBar(app)
    poll(rb, app, (APPROACH,))
    poll(rb, app, (FAST,), ms=1000)          # owed
    poll(rb, app, (APPROACH,))               # no longer fast before the gap ends
    for _ in range(12):
        poll(rb, app, (APPROACH,))
    assert [s[0] for s in app.sounds] == ["radar"]
    poll(rb, app, (FAST,))                   # fast again, the gap long over
    assert [s[0] for s in app.sounds] == ["radar", "radar_fast"]
    app = StubApp()
    rb = R.RadarBar(app)
    poll(rb, app, (APPROACH,))
    poll(rb, app, (FAST,), ms=1000)          # owed
    poll(rb, app, ())                        # gone
    for _ in range(12):
        poll(rb, app, ())
    assert [s[0] for s in app.sounds] == ["radar", "radar_clear"]


def test_second_fast_vehicle_inside_the_gap_is_told_once_the_gap_ends():
    app = StubApp()
    rb = R.RadarBar(app)
    poll(rb, app, (FAST,))                   # "radar_fast"
    poll(rb, app, ())                        # it passes
    poll(rb, app, (FAST,), ms=500)           # the next one, 0.75 s after the tone
    assert [s[0] for s in app.sounds] == ["radar_fast", "radar_clear"]
    for _ in range(5):
        poll(rb, app, (FAST,))
    assert [s[0] for s in app.sounds] == ["radar_fast", "radar_clear", "radar_fast"]
    assert app.sounds[2][1] - app.sounds[0][1] == R.SOUND_GAP_MS


def test_sound_reaches_the_sound_queue(tmp_path):
    if not H.HAVE_GFX:
        pytest.skip("host gfx library not built")
    from sim.hal_sim import SimAudio
    app = H.make_app(tmp_path)
    app.hal.audio = SimAudio()
    H.ride(app, 10)
    step(app, TWO)
    assert ("radar_fast", "queued") in app.audio.history


def test_radar_bar_off_means_no_radar_sound(tmp_path):
    if not H.HAVE_GFX:
        pytest.skip("host gfx library not built")
    from sim.hal_sim import SimAudio
    app = H.make_app(tmp_path, settings={"radar_bar": False})
    app.hal.audio = SimAudio()
    H.ride(app, 10)
    step(app, TWO)
    assert [h for h in app.audio.history if h[0].startswith("radar")] == []


# ---------------------------------------------------------------- drawing

def step(app, targets="keep", frames=1):
    for _ in range(frames):
        if targets != "keep":
            app.tel.put("radar_targets", targets)
        app.clock.advance(250)
        app.frame()


def hide(app):
    """Let the clear state run out with the radar still sending."""
    for _ in range(40):
        step(app, ())
        if app.radar.state == R.HIDDEN:
            return
    raise AssertionError("radar bar did not hide")


def no_map(app):
    for p in app.pages:
        if p.kind == "map":
            p.view = None
            p._view_tried = True


def strip_px(app):
    s = app.hal.display.surface
    rb = app.radar
    return [s.pixel(x, y) for y in range(rb.y, rb.y + rb.h, 7) for x in range(rb.x, rb.x + R.W)]


def same_as_full_redraw(app):
    buf = bytes(app.hal.display.surface.buffer())
    app.invalidate_all()
    app.frame(app.clock.ticks_ms())
    return buf == bytes(app.hal.display.surface.buffer())


@need_gfx
@pytest.mark.parametrize("side", ["right", "left"])
def test_shows_flushes_only_the_strip_and_hides_without_full_redraw(tmp_path, side):
    app = H.make_app(tmp_path, settings={"radar_side": side})
    H.ride(app, 120)
    H.settle(app)
    disp = app.hal.display
    full0 = app.full_renders
    step(app, TWO)
    assert app.radar.state == R.THREAT and app.radar.drawn
    x = R.strip_x(side)
    assert (x, 32, R.W, 448) in disp.flushes
    # a vehicle moves: only the strip is flushed (the cells did not change)
    px0 = disp.flushed_px
    step(app, ((37.5, 12.2, 2, 0), APPROACH))
    assert disp.flushed_px - px0 == R.W * 448
    # same picture: nothing
    px0 = disp.flushed_px
    step(app, ((37.5, 12.2, 2, 0), APPROACH))
    assert disp.flushed_px == px0
    hide(app)
    assert app.full_renders == full0, "the radar bar never forces a full redraw"
    assert not app.radar.drawn
    assert same_as_full_redraw(app), "the page under the strip came back"


@need_gfx
def test_page_updates_under_the_strip_keep_it_on_top(tmp_path):
    app = H.make_app(tmp_path)
    H.ride(app, 120)
    step(app, TWO, 2)
    before = strip_px(app)
    disp = app.hal.display
    px0 = disp.flushed_px
    H.ride(app, 3, start=False)          # new values in the cells under the strip
    step(app, TWO)
    assert strip_px(app) == before
    # the strip did not add a flush of its own: only the cells' rectangles
    for f in disp.flushes[-4:]:
        assert f != (300, 32, R.W, 448)
    assert disp.flushed_px - px0 < 320 * 448
    assert same_as_full_redraw(app)


@need_gfx
def test_lost_radar_hides_the_bar(tmp_path):
    app = H.make_app(tmp_path)
    H.ride(app, 30)
    step(app, TWO, 2)
    assert app.radar.drawn
    for _ in range(14):                  # no radar pages for 3.5 s
        step(app)
    assert app.radar.state == R.HIDDEN and not app.radar.drawn
    assert same_as_full_redraw(app)


@need_gfx
def test_map_and_music_pages_restore(tmp_path):
    pages = config.default_pages()
    pages["pages"].append({"type": "music"})
    app = H.make_app(tmp_path, pages=pages)
    no_map(app)
    H.ride(app, 60)
    for i in (2, 3, len(app.pages) - 1):        # map, climb, music
        app.set_page(i)
        step(app, (), 2)
        full0 = app.full_renders
        step(app, TWO, 2)
        assert app.radar.drawn, i
        hide(app)
        assert app.full_renders == full0
        assert same_as_full_redraw(app), app.page.kind


PACK = os.path.join(H.HERE, "data", "maps", "oakham.c7m")


@need_gfx
@pytest.mark.skipif(not os.path.exists(PACK), reason="tests/data/maps/oakham.c7m missing")
def test_map_with_tiles_restores_from_the_canvas(tmp_path):
    import shutil
    d = tmp_path / "c706" / "maps"
    d.mkdir(parents=True)
    shutil.copy(PACK, str(d / "test-oakham.c7m"))
    app = H.make_app(tmp_path)
    app._test_origin = (52.660, -0.735)
    H.ride(app, 120)
    app.set_page(2)
    H.settle(app)
    page = app.page
    assert page.view is not None and page.view.tiles_drawn > 0
    tel = app.tel
    pos = (tel.get("lat"), tel.get("lon"), tel.get("heading"), tel.get("speed"))

    def frame(targets):
        # the rider stands still with a fix: the map has no reason to redraw
        tel.put("lat", pos[0])
        tel.put("lon", pos[1])
        tel.put("heading", pos[2])
        tel.put("speed", pos[3])
        step(app, targets)

    full0 = app.full_renders
    frame(TWO)
    frame(TWO)
    assert app.radar.drawn
    page.view.reused = None
    frame(())
    while app.radar.state != R.HIDDEN:
        assert page.view.reused is None, "no map redraw while the strip shows"
        frame(())
    assert app.full_renders == full0
    assert page.view.reused is True, "the uncovered map came from the tile canvas"
    assert same_as_full_redraw(app)


def _map_app(tmp_path):
    import shutil
    d = tmp_path / "c706" / "maps"
    d.mkdir(parents=True)
    shutil.copy(PACK, str(d / "test-oakham.c7m"))
    app = H.make_app(tmp_path)
    app._test_origin = (52.660, -0.735)
    app.settings.set("touch_ride", "on")
    H.ride(app, 20)
    app.set_page(2)
    H.settle(app)
    assert app.page.kind == "map" and app.page.drawn
    tel = app.tel
    pos = [(k, tel.get(k)) for k in ("lat", "lon", "heading", "speed")]
    orig = app.frame

    def frame(*a):
        # the rider stands still with a fix (the map has no reason to redraw)
        for k, v in pos:
            tel.put(k, v)
        return orig(*a)
    app.frame = frame
    return app


def _map_px(app):
    s = app.hal.display.surface
    x, y, w, h = app.page.map_rect
    return [s.pixel(px, py) for py in range(y, y + h, 5) for px in range(x, x + w, 3)]


@need_gfx
@pytest.mark.skipif(not os.path.exists(PACK), reason="tests/data/maps/oakham.c7m missing")
def test_strip_stays_on_top_of_a_panning_map_and_uncovers_it(tmp_path):
    # drag scrolling (261228-235951-45) with the radar bar (261229-070000-46):
    # pan frames blit the snapshot over the whole map, the strip is drawn again
    # on top; when it hides mid-drag the pan frame covers its place at once
    import test_ui_drag as D
    app = _map_app(tmp_path)
    pg = app.page
    step(app, TWO, 2)
    assert app.radar.drawn
    shown = strip_px(app)
    full0 = app.full_renders
    D.map_drag(app, -20, 16, hold=2, release=False)
    assert pg._drag is not None and pg.pan_frames >= 2
    assert strip_px(app) == shown, "the strip is drawn over every pan frame"
    # the radar clears and the strip hides while the finger rests on the map
    # (a small pan: nothing exposed, so no settle render)
    for _ in range(40):
        app.tel.put("radar_targets", ())
        D.touch(app, [app.hal.touch.pt], dt=250)
        if app.radar.state == R.HIDDEN:
            break
    assert app.radar.state == R.HIDDEN and pg._drag is not None
    D.touch(app, [app.hal.touch.pt])
    hidden = _map_px(app)
    pg._pdx = None                     # what a fresh pan frame at the same offset draws
    app.frame(app.clock.ticks_ms())
    assert _map_px(app) == hidden, "the map under the hidden strip was restored mid-drag"
    D.touch(app, [None])
    assert pg.panned and pg.drawn and app.full_renders == full0
    assert same_as_full_redraw(app)


@need_gfx
@pytest.mark.skipif(not os.path.exists(PACK), reason="tests/data/maps/oakham.c7m missing")
def test_panned_map_is_restored_under_the_strip_and_recentres_under_it(tmp_path):
    import test_ui_drag as D
    app = _map_app(tmp_path)
    pg = app.page
    D.map_drag(app, -60, 40)
    H.settle(app, 2)
    assert pg.panned
    step(app, TWO, 2)
    assert app.radar.drawn
    shown = strip_px(app)
    full0 = app.full_renders
    hide(app)
    step(app, (), 2)
    assert pg.panned and pg.drawn and app.full_renders == full0
    assert same_as_full_redraw(app), "Page.uncover restored the panned map"
    # back with a vehicle, then the re-centre button: the strip stays on top
    step(app, TWO, 2)
    assert strip_px(app) == shown
    r = pg.centre_rect()
    D.touch(app, [(r[0] + 20, r[1] + 20), (r[0] + 20, r[1] + 20), None])
    step(app, "keep", 2)
    assert not pg.panned and pg.drawn and app.radar.drawn
    assert strip_px(app) == shown
    assert same_as_full_redraw(app)


@need_gfx
def test_not_over_menus_and_back_after(tmp_path):
    app = H.make_app(tmp_path)
    H.ride(app, 30)
    step(app, TWO)
    app.open_menu()
    step(app, TWO)
    assert not app.radar.drawn
    assert app.hal.display.surface.pixel(310, 300) != app.radar.tint
    app.close_menus()
    step(app, TWO)
    assert app.radar.drawn


@need_gfx
def test_banner_stays_on_top_of_the_strip(tmp_path):
    app = H.make_app(tmp_path)
    H.ride(app, 30)
    step(app, TWO)
    app.notify("Test banner", "over the radar bar")
    step(app, TWO)
    b = app.banner
    assert b is not None
    inside = b.y + b.h // 2
    px = app.hal.display.surface.pixel(310, inside)
    step(app, ((30.0, 12.2, 2, 0), APPROACH))        # the strip redraws
    assert app.hal.display.surface.pixel(310, inside) == px
    app.close_popup(b)
    step(app, ((30.0, 12.2, 2, 0), APPROACH))
    assert app.radar.drawn


@need_gfx
def test_side_change_moves_the_strip(tmp_path):
    app = H.make_app(tmp_path)
    H.ride(app, 30)
    step(app, TWO)
    assert app.radar.x == 300
    app.set_setting("radar_side", "left")            # (e.g. from the phone later)
    step(app, TWO)
    assert app.radar.x == 0 and app.radar.drawn
    assert same_as_full_redraw(app)


@need_gfx
def test_theme_change_recolours(tmp_path):
    app = H.make_app(tmp_path)
    H.ride(app, 30)
    step(app, TWO)
    day = app.radar.tint
    app.set_theme("night")
    step(app, TWO)
    assert app.radar.tint != day and app.radar._th is app.theme


@need_gfx
def test_decoder_pages_drive_the_bar(tmp_path):
    from c706.devices import ant_profiles
    from test_devices_ant import radar_page
    app = H.make_app(tmp_path)
    H.ride(app, 30)
    dec = ant_profiles.Radar(lambda ch, v, prio=0: app.tel.put(ch, v))
    # 40.6 m fast (13 steps), 100 m approaching (32 steps)
    dec.data(radar_page(0x30, [(2, 0, 13, 4), (1, 0, 32, 1), (0, 0, 0, 0), (0, 0, 0, 0)]), 0)
    dec.data(radar_page(0x31, [(0, 0, 0, 0)] * 4), 0)
    step(app)
    rb = app.radar
    assert rb.state == R.THREAT and rb.n == 2 and rb.top == R.FAST
    assert list(rb.r8[:2]) == [325, 800]


# ---------------------------------------------------------------- goldens

def golden(tmp_path, name, settings=None, theme=None, targets=TWO, page=0, pages=None):
    """The default pages after a 15 min ride, two frames of radar data, then
    the golden image (name None: no image)."""
    s = {}
    if settings:
        s.update(settings)
    app = H.make_app(tmp_path, theme=theme, settings=s, pages=pages)
    no_map(app)
    H.ride(app, 900)
    app.set_page(page)
    H.settle(app)
    H.ride(app, 2, start=False)
    step(app, targets, 2)
    if name is not None:
        H.check_golden(name, app.hal.display.surface)
    return app


@need_gfx
def test_golden_right_two_vehicles_day(tmp_path):
    app = golden(tmp_path, "radar_right_two_day")
    assert app.radar.state == R.THREAT and app.radar.x == 300


@need_gfx
def test_golden_left_two_vehicles_day(tmp_path):
    app = golden(tmp_path, "radar_left_two_day", settings={"radar_side": "left"})
    assert app.radar.x == 0


@need_gfx
def test_golden_right_two_vehicles_night(tmp_path):
    golden(tmp_path, "radar_right_two_night", theme="night")


@need_gfx
def test_golden_high_contrast_with_bars(tmp_path):
    # the sunlight palette, with the HR and power bars (the strip sits between them)
    golden(tmp_path, "radar_contrast_bars_day",
           settings={"palette": "contrast", "hr_bar": True, "power_bar": True})


@need_gfx
def test_golden_approaching_only_map_page(tmp_path):
    golden(tmp_path, "radar_map_approaching_day", targets=(APPROACH,), page=2)


@need_gfx
def test_golden_clear(tmp_path):
    app = golden(tmp_path, None, targets=())
    assert app.radar.state == R.HIDDEN   # never had a vehicle: nothing shown
    step(app, TWO)
    step(app, ())
    assert app.radar.state == R.CLEAR
    H.check_golden("radar_clear_day", app.hal.display.surface)


@need_gfx
def test_golden_off(tmp_path):
    app = golden(tmp_path, "radar_off_day", settings={"radar_bar": False})
    assert app.radar.state == R.HIDDEN
    assert same_as_full_redraw(app)

