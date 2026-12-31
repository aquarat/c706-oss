# SPDX-License-Identifier: GPL-3.0-or-later
"""Sound settings > Test sounds (c706.ui.sound_test, decision
261229-180354-92): one row per cue in c706.sound.cues.CUES, test plays past
the settings gate (the normal app.sound() path still obeys it), one test
play at a time (a new one cuts the last short), Play all, the volume row,
and golden images in the day and night themes."""

import asyncio

import pytest

import test_ui_helpers as H
from c706 import config
from c706 import input as I
from c706.sound import cues as C
from c706.sound import names as N
from sim.hal_sim import SimAudio
from sim.testing import run_virtual
from test_sound import _App, _Clock, _play


def _menu_app(tmp_path, **settings):
    app = H.make_app(tmp_path, settings=settings or None)
    app.hal.audio = SimAudio()
    return app


def _open(app):
    from c706.ui import settings as S
    m = S.sounds_menu(app)
    app.push(m)
    labels = [it.label for it in m.items]
    i = labels.index("Test sounds")
    m.sel = i
    m.activate(i)
    return app.top()


def _cue_rows(m):
    return [it for it in m.items if getattr(it, "cue", None) is not None]


# ---------------------------------------------------------------- the rows

def test_every_cue_has_a_plain_name_and_when_it_plays():
    names = [n[0] for n in N.NAMES]
    assert len(names) == len(set(names))
    assert set(names) == set(C.CUES)              # a new cue needs its line here
    for n in N.NAMES:
        assert n[1] and n[2], n


def test_rows_match_the_cue_table_grouped_by_category():
    rows = N.list_rows()
    flat = [r[0] for g in rows for r in g[1]]
    assert sorted(flat) == sorted(C.CUES)          # every cue once
    heads = [g[0] for g in rows]
    assert heads == ["Ride", "Navigation", "Radar", "Alerts", "Other"]
    by = dict((g[0], [r[0] for r in g[1]]) for g in rows)
    assert by["Radar"] == ["radar", "radar_fast", "radar_clear"]
    assert by["Ride"][:3] == ["start", "pause", "resume"] and "lap" in by["Ride"]
    assert by["Other"] == ["key", "sounds_on", "test"]
    for name in ("sensor_lost", "battery_low", "battery_critical", "storage"):
        assert name in by["Alerts"]


def test_a_new_cue_gets_a_row_by_itself(tmp_path, monkeypatch):
    cues = dict(C.CUES)
    cues["bell_ring"] = ("ride", C.P_INFO, 0, C.SINE, ((2000, 50, 0, 50, 0),))
    cues["odd_one"] = ("brand_new_category", C.P_INFO, 0, C.SINE, ((900, 50, 0, 50, 0),))
    monkeypatch.setattr(C, "CUES", cues)
    by = dict((g[0], g[1]) for g in N.list_rows())
    assert ("bell_ring", "Bell ring", "") in by["Ride"]
    assert by["Other"][-1][0] == "odd_one"         # an unknown category: under Other
    app = _menu_app(tmp_path)
    m = _open(app)
    assert sorted(it.cue for it in _cue_rows(m)) == sorted(cues)


def test_menu_lists_volume_play_all_headings_and_every_cue(tmp_path):
    app = _menu_app(tmp_path)
    m = _open(app)
    assert m.title == "Test sounds"
    labels = [it.label for it in m.items]
    assert labels[:2] == ["Volume", "Play all"]
    assert [it.label for it in m.items if getattr(it, "heading", False)] == \
        [g[0] for g in N.list_rows()]
    rows = _cue_rows(m)
    assert [it.cue for it in rows] == [r[0] for g in N.list_rows() for r in g[1]]
    assert m.order == [it.cue for it in rows]
    named = dict((n[0], n) for n in N.NAMES)
    for it in rows:
        assert it.label == named[it.cue][1] and it.sub == named[it.cue][2]
    assert not any(it.label == "Sounds are off" for it in m.items)


def test_note_when_sounds_are_off_and_without_a_speaker(tmp_path):
    app = _menu_app(tmp_path, sounds=False)
    m = _open(app)
    assert m.items[0].label == "Sounds are off"
    assert m.items[0].sub == "These play anyway for testing"
    assert not m.items[0].selectable()
    assert m.items[m.sel].label == "Volume"       # the note is skipped
    app2 = H.make_app(tmp_path / "b")             # the test HAL has no speaker
    m2 = _open(app2)
    assert m2.items[0].label == "Speaker not available"
    m2.activate(m2.row_of("lap"))                 # nothing to play on: no error
    assert app2.audio.testing() is None


# ---------------------------------------------------------------- the gate

def test_test_play_passes_the_gate_but_app_sound_still_obeys_it(tmp_path):
    app = _menu_app(tmp_path, sounds=False, sound_climb=False)
    before = dict(app.settings.values)
    snd = app.audio
    assert app.sound("lap") is False and snd.history[-1] == ("lap", "off")
    assert snd.test("lap") is True and snd.history[-1] == ("lap", "test")
    app.settings.set("sounds", True)
    assert app.sound("climb") is False and snd.history[-1] == ("climb", "category")
    assert snd.test("climb") is True
    # a test play leaves the real cue's gap alone
    assert "lap" not in snd.last and "climb" not in snd.last
    assert app.sound("lap") is True
    assert app.sound("lap") is False and snd.history[-1] == ("lap", "rate")
    assert snd.test("lap") is True                # the gap does not hold a test back
    app.settings.set("sounds", False)
    assert dict(app.settings.values) == before     # no setting changed by a test play
    assert config.Settings.load(app.root, "test").get("sounds") is False
    assert config.Settings.load(app.root, "test").get("sound_climb") is False
    # only one test play waits: the newest
    assert [e[2] for e in snd.queue if e[4]] == ["lap"]
    assert snd.test("nope") is False and snd.history[-1] == ("nope", "unknown")


def test_no_speaker_no_test_play():
    app = _App(_Clock(), audio=False)
    assert app.audio.test("lap") is False
    assert app.audio.history[-1] == ("lap", "none")


# ---------------------------------------------------------------- playing

def test_a_second_test_play_cuts_the_first_short():
    app = _App(None, sounds=False)
    dev = app.hal.audio

    async def script(app):
        app.audio.test("stop")                 # 440 ms
        await asyncio.sleep(0.15)
        assert app.audio.testing() == "stop"
        app.audio.test("battery_critical")     # same priority: still cuts in
        await asyncio.sleep(0.7)
        assert dev.names() == ["stop", "battery_critical"]
        assert dev.played[0][3] is False and dev.played[1][3] is True
        # two at once: the first is replaced before it plays
        app.audio.test("lap")
        app.audio.test("pause")
        await asyncio.sleep(0.5)
        assert dev.names()[2:] == ["pause"]
        assert app.audio.testing() is None

    _play(app, script)


def test_test_play_respects_real_cues():
    app = _App(None)
    dev = app.hal.audio

    async def script(app):
        app.audio.cue("stop")                  # a real cue plays
        await asyncio.sleep(0.1)
        app.audio.test("lap")                  # waits for it, does not cut it
        await asyncio.sleep(0.8)
        assert dev.names() == ["stop", "lap"] and dev.played[0][3] is True
        app.audio.test("stop")
        await asyncio.sleep(0.1)
        app.audio.cue("radar")                 # radar cuts a test play short too
        await asyncio.sleep(0.5)
        assert dev.names()[2:] == ["stop", "radar"] and dev.played[2][3] is False
        app.audio.test("start")                # 310 ms
        await asyncio.sleep(0.1)
        assert app.audio.testing() == "start"
        app.audio.stop_test()                  # leaving the list
        await asyncio.sleep(0.5)
        assert dev.played[-1][0] == "start" and dev.played[-1][3] is False
        assert app.audio.testing() is None

    _play(app, script)


def test_selecting_a_row_plays_it_and_volume_replays_it(tmp_path):
    app = _menu_app(tmp_path, sounds=False)
    m = _open(app)
    i = m.row_of("radar_fast")
    m.sel = i
    app.handle((I.EV_KEY, I.KEY_C, I.CLICK))
    assert app.audio.testing() == "radar_fast"
    assert app.settings.get("sounds") is False     # nothing changed
    # tapping another row replaces it
    m.activate(m.row_of("lap"))
    assert app.audio.testing() == "lap" and [e[2] for e in app.audio.queue if e[4]] == ["lap"]
    # the volume choice plays the last cue again at the new volume
    app.audio.queue = []
    m.sel = [it.label for it in m.items].index("Volume")
    m.activate(m.sel)
    ch = app.top()
    ch.activate([o[0] for o in ch.item.options].index("high"))
    assert app.top() is m
    assert app.settings.get("sound_volume") == "high"
    assert config.Settings.load(app.root, "test").get("sound_volume") == "high"
    assert app.audio.testing() == "lap"
    # leaving the list stops what it plays
    app.pop()
    assert app.audio.testing() is None


def test_play_all_plays_every_cue_in_order():
    app = None

    async def body(clock):
        nonlocal app
        import tempfile
        d = tempfile.mkdtemp()
        app = _menu_app(d, sounds=False)
        app.clock = clock
        m = _open(app)
        task = asyncio.ensure_future(app.audio.run())
        m.sel = [it.label for it in m.items].index("Play all")
        m.activate(m.sel)
        assert m.keep_open and m.items[m.sel].cue == m.order[0]
        assert [it.label for it in m.items if getattr(it, "play_all", False)] == ["Stop"]
        seen = []
        for _ in range(2000):
            await asyncio.sleep(0.05)
            m.tick(clock.ticks_ms())
            if m._all < 0:
                break
            it = m.items[m.sel]
            if not seen or seen[-1] != it.cue:
                seen.append(it.cue)                # its row is selected while it plays
        assert seen == m.order
        assert not m.keep_open
        assert m.items[m.sel].label == "Play all"
        dev = app.hal.audio
        assert dev.names() == m.order and all(p[3] for p in dev.played)
        app.powered_off = True
        app.audio.cue("sounds_on")
        await asyncio.sleep(0.5)
        task.cancel()

    run_virtual(body)


def test_any_key_stops_play_all(tmp_path):
    app = _menu_app(tmp_path)
    m = _open(app)
    m.toggle_all()
    assert app.audio.testing() == m.order[0]
    sel = m.sel
    app.handle((I.EV_KEY, I.KEY_D, I.CLICK))
    assert m._all < 0 and app.audio.testing() is None
    assert app.top() is m and m.items[m.sel].label == "Play all" and m.sel != sel
    # a tap stops it too and selects nothing
    m.toggle_all()
    app.handle((I.EV_TAP, 100, 400))
    assert m._all < 0 and app.audio.testing() is None and app.top() is m


# ---------------------------------------------------------------- goldens

pytestmark_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")


def _shot(app, name):
    H.settle(app)
    H.check_golden(name, app.hal.display.surface)


@pytestmark_gfx
def test_golden_day(tmp_path):
    app = _menu_app(tmp_path)
    _open(app)
    _shot(app, "menu_sound_test_day")
    m = app.top()
    m.sel = m.row_of("radar_fast")
    m.activate(m.sel)                          # playing mark, Radar rows in view
    _shot(app, "menu_sound_test_day_playing")


@pytestmark_gfx
def test_golden_night(tmp_path):
    app = _menu_app(tmp_path, theme="night", sounds=False)
    _open(app)
    _shot(app, "menu_sound_test_night")


@pytestmark_gfx
def test_names_and_descriptions_fit_without_shortening(tmp_path):
    from c706.ui.layouts import SCREEN_W
    app = _menu_app(tmp_path)
    f = app.fonts
    # the name shares its line with the play mark and "Playing" (the widest tag)
    name_w = SCREEN_W - 32 - 28 - f.small.measure("Playing") - 8
    for n in N.NAMES:
        assert f.body.measure(n[1]) <= name_w, n
        assert f.small.measure(n[2]) <= SCREEN_W - 32, n
    m = _open(app)
    for it in m.items:
        if getattr(it, "sub", None):
            assert f.small.measure(it.sub) <= SCREEN_W - 32, it.sub
