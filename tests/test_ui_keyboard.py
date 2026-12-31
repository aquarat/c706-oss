# SPDX-License-Identifier: GPL-3.0-or-later
"""The on-screen keyboard (c706.ui.keyboard.TextEntry): every printable
ASCII character can be typed, the pages, delete and its repeat, a finger
that slides to a key, the limits and the validator, masked input, the
hardware keys, cancelling, and the goldens."""

import pytest

import test_ui_helpers as H
from c706 import input as I
from c706.ui import keyboard as K

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)


def make(tmp_path, theme=None, **kw):
    app = H.make_app(tmp_path, theme=theme)
    res = []
    kb = K.TextEntry(app, kw.pop("title", "Password"), lambda a, t: res.append(t), **kw)
    app.push(kb)
    H.settle(app)
    return app, kb, res


def key(app, k, a=I.CLICK):
    app.handle((I.EV_KEY, k, a))


def centre(kb, kind=None, ch=None):
    for k in kb.keys:
        if (kind is None or k.kind == kind) and (ch is None or k.ch == ch):
            return k.x + k.w // 2, k.y + k.h // 2
    raise AssertionError("no key %r %r on page %s" % (kind, ch, kb.page))


def tap(app, kb, kind=None, ch=None):
    x, y = centre(kb, kind, ch)
    app.handle((I.EV_TAP, x, y))


def type_text(app, kb, text):
    """Type text with taps, changing pages as a person would."""
    for ch in text:
        if ch == " ":
            tap(app, kb, K.K_SPACE)
            continue
        if ch.isdigit():
            if kb.page == "sym":
                tap(app, kb, K.K_PAGE)
        elif ch.islower():
            if kb.page == "sym":
                tap(app, kb, K.K_PAGE)
            if kb.page == "ABC":
                tap(app, kb, K.K_SHIFT)
        elif ch.isupper():
            if kb.page == "sym":
                tap(app, kb, K.K_PAGE)
            if kb.page == "abc":
                tap(app, kb, K.K_SHIFT)
        elif kb.page != "sym":
            tap(app, kb, K.K_PAGE)
        tap(app, kb, K.K_CHAR, ch)


def test_every_printable_ascii_character_can_be_typed(tmp_path):
    app, kb, res = make(tmp_path, max_len=200)
    text = "".join(chr(c) for c in range(32, 127))
    type_text(app, kb, text)
    assert kb.text == text
    tap(app, kb, K.K_DONE)
    assert res == [text] and app.top() is not kb


def test_keys_are_large_and_do_not_overlap(tmp_path):
    for page in ("abc", "ABC", "sym"):
        keys = K.build(page, masked=True)
        for k in keys:
            # at least 30 px wide and 44 px high, inside the screen
            assert k.w >= 30 and k.h >= 44, (page, k.ch)
            assert 0 <= k.x and k.x + k.w <= 320 and k.y + k.h <= 480
        for a in keys:
            for b in keys:
                if a is not b:
                    assert (a.x + a.w <= b.x or b.x + b.w <= a.x or a.y + a.h <= b.y
                            or b.y + b.h <= a.y), (page, a.ch, b.ch)
        chars = [k.ch for k in keys if k.kind == K.K_CHAR]
        assert len(chars) == len(set(chars))


def test_touches_between_keys_go_to_the_nearest_key(tmp_path):
    app, kb, _res = make(tmp_path)
    k = [x for x in kb.keys if x.ch == "g"][0]
    assert kb.keys[kb.key_at(k.x + k.w, k.y + 5)].ch in ("g", "h")      # the gap
    assert kb.keys[kb.key_at(k.x + 3, k.y + k.h + 1)].ch == "g"          # under it, same row
    assert kb.keys[kb.key_at(2, k.y + 10)].ch == "a"                    # the row's side margin
    assert kb.keys[kb.key_at(318, k.y + 10)].ch == "l"
    assert kb.key_at(100, K.FIELD_Y + 10) is None                       # the text field


def test_shift_and_symbol_pages(tmp_path):
    app, kb, _res = make(tmp_path)
    assert kb.page == "abc"
    tap(app, kb, K.K_SHIFT)
    assert kb.page == "ABC"
    tap(app, kb, K.K_CHAR, "Q")
    tap(app, kb, K.K_CHAR, "W")             # shift stays on
    tap(app, kb, K.K_PAGE)
    assert kb.page == "sym"
    tap(app, kb, K.K_CHAR, "#")
    tap(app, kb, K.K_PAGE)
    assert kb.page == "ABC"                 # back to the letters it left
    tap(app, kb, K.K_SHIFT)
    tap(app, kb, K.K_CHAR, "e")
    tap(app, kb, K.K_CHAR, "7")
    assert kb.text == "QW#e7"


def test_caps_start_for_postcodes(tmp_path):
    app, kb, res = make(tmp_path, title="Postcode", caps=True, max_len=8)
    assert kb.page == "ABC"
    type_text(app, kb, "SW1A 1AA")
    tap(app, kb, K.K_CHAR, "X")             # past the limit
    assert kb.text == "SW1A 1AA" and kb.message == "At most 8 characters"
    tap(app, kb, K.K_DONE)
    assert res == ["SW1A 1AA"]


def test_delete_and_held_delete(tmp_path):
    app, kb, _res = make(tmp_path, text="abcdefgh")
    tap(app, kb, K.K_DEL)
    assert kb.text == "abcdefg"
    x, y = centre(kb, K.K_DEL)
    app.hal.touch.pt = (x, y)               # the finger stays down on delete
    app.touch.down = True
    app.touch.x, app.touch.y = x, y
    app.handle((I.EV_LONG_TAP, x, y))
    assert kb.text == "abcdef"
    for _ in range(3):
        app.clock.advance(K.REPEAT_MS)
        kb.tick(app.clock.ticks_ms())
    assert kb.text == "abc"
    app.touch.down = False
    kb.tick(app.clock.ticks_ms())
    app.clock.advance(500)
    kb.tick(app.clock.ticks_ms())
    assert kb.text == "abc"                 # lifted: it stops


def test_sliding_finger_types_the_key_it_lifts_on(tmp_path):
    app, kb, _res = make(tmp_path)
    x0, y0 = centre(kb, K.K_CHAR, "d")
    x1, y1 = centre(kb, K.K_CHAR, "g")
    d = I.Drag(x0, y0, 0, x0 + 20, y0, 30)
    app.handle(d.ev_start)
    assert app._drag_to is kb
    # while the finger is down the key under it is highlighted and shown pending
    app.touch.down = True
    app.touch.x, app.touch.y = x1, y1
    H.settle(app, 1)
    assert kb.keys[kb.hot].ch == "g" and kb.shown_text() == ("", "g")
    d.move(x1, y1, 200)
    app.handle(d.ev_move)
    app.touch.down = False
    d.swipe = I.SWIPE_RIGHT                 # it would have been a swipe: it is not one here
    app.handle(d.ev_end)
    assert kb.text == "g" and app.top() is kb
    H.settle(app, 1)
    assert kb.hot is None


def test_slow_press_types_once(tmp_path):
    app, kb, _res = make(tmp_path)
    x, y = centre(kb, K.K_CHAR, "k")
    app.touch.down = True
    app.touch.x, app.touch.y = x, y
    H.settle(app, 1)
    app.handle((I.EV_LONG_TAP, x, y))       # the tracker sends no tap after it
    H.settle(app, 1)
    assert kb.text == "k" and kb.hot is None
    app.touch.down = False
    H.settle(app, 1)
    assert kb.text == "k"


def test_done_is_refused_with_a_reason(tmp_path):
    app, kb, res = make(tmp_path, min_len=8, max_len=63, hint="8 to 63 characters",
                        validate=lambda t: None if "x" not in t else "No x allowed")
    type_text(app, kb, "abc")
    tap(app, kb, K.K_DONE)
    assert res == [] and app.top() is kb and kb.message == "8 to 63 characters"
    type_text(app, kb, "xdefgh")
    tap(app, kb, K.K_DONE)
    assert res == [] and kb.message == "No x allowed"
    for _ in range(6):
        tap(app, kb, K.K_DEL)
    type_text(app, kb, "defgh")
    tap(app, kb, K.K_DONE)
    assert res == ["abcdefgh"]


def test_masked_input(tmp_path):
    app, kb, _res = make(tmp_path, masked=True)
    type_text(app, kb, "pa5")
    assert kb.shown_text()[0] == K.BULLET * 2 + "5"         # the last one shows
    app.clock.advance(K.REVEAL_MS + 10)
    H.settle(app, 1)
    assert kb.shown_text()[0] == K.BULLET * 3
    tap(app, kb, K.K_SHOW)
    assert kb.shown_text()[0] == "pa5"
    tap(app, kb, K.K_SHOW)
    assert kb.shown_text()[0] == K.BULLET * 3
    # a plain field has no Show key
    assert not [k for k in K.build("abc") if k.kind == K.K_SHOW]


def test_hardware_keys(tmp_path):
    app, kb, res = make(tmp_path)
    key(app, I.KEY_D)                       # the first press only shows the highlight
    H.settle(app, 1)
    assert kb.key_mode and kb.keys[kb.hot].ch == "1" and kb.text == ""
    key(app, I.KEY_C)
    assert kb.text == "1"
    key(app, I.KEY_D)
    key(app, I.KEY_D)
    key(app, I.KEY_C)
    assert kb.text == "13"
    key(app, I.KEY_D, I.HOLD)               # held: a row down, nearest key
    assert kb.keys[kb.cur].ch == "e"
    key(app, I.KEY_D, I.REPEAT)
    assert kb.keys[kb.cur].ch in ("s", "d")
    key(app, I.KEY_C)
    key(app, I.KEY_E, I.HOLD)
    assert kb.keys[kb.cur].ch in ("w", "e")
    # Done is one step back from the first key
    kb.cur = 0
    key(app, I.KEY_E)
    assert kb.keys[kb.cur].kind == K.K_DONE
    key(app, I.KEY_C)
    assert len(res) == 1 and res[0].startswith("13") and app.top() is not kb


def test_hardware_keys_reach_shift_symbols_and_delete(tmp_path):
    app, kb, _res = make(tmp_path)
    key(app, I.KEY_D)
    kb.cur = [i for i in range(len(kb.keys)) if kb.keys[i].kind == K.K_SHIFT][0]
    key(app, I.KEY_C)
    assert kb.page == "ABC" and kb.keys[kb.cur].kind == K.K_SHIFT   # the highlight stays on it
    kb.cur = [i for i in range(len(kb.keys)) if kb.keys[i].kind == K.K_PAGE][0]
    key(app, I.KEY_C)
    assert kb.page == "sym" and kb.keys[kb.cur].kind == K.K_PAGE
    kb.text = "abc"
    kb.cur = [i for i in range(len(kb.keys)) if kb.keys[i].kind == K.K_DEL][0]
    key(app, I.KEY_C)
    key(app, I.KEY_C, I.HOLD)
    assert kb.text == "a"
    # a touch takes the highlight back from the keys
    app.touch.down = True
    app.touch.x, app.touch.y = centre(kb, K.K_CHAR, "@")
    H.settle(app, 1)
    assert not kb.key_mode
    app.touch.down = False


def test_cancel_paths(tmp_path):
    cancelled = []
    app, kb, res = make(tmp_path, on_cancel=lambda a: cancelled.append(1))
    type_text(app, kb, "ab")
    app.handle((I.EV_SWIPE, I.SWIPE_RIGHT, 0))      # typed text is not lost to a swipe
    assert app.top() is kb
    key(app, I.KEY_A)
    assert app.top() is not kb and cancelled == [1] and res == []
    app, kb, res = make(tmp_path)
    app.handle((I.EV_SWIPE, I.SWIPE_RIGHT, 0))      # empty: back
    assert app.top() is not kb
    app, kb, res = make(tmp_path)
    app.handle((I.EV_TAP, 20, 50))                  # the title arrow
    assert app.top() is not kb
    app, kb, res = make(tmp_path)
    key(app, I.KEY_B)
    assert not app.stack


def test_redraws_only_what_changed(tmp_path):
    app, kb, _res = make(tmp_path)
    app.hal.display.flushes.clear()
    H.settle(app, 2)
    assert app.hal.display.flushes == []            # nothing changes: nothing is flushed
    tap(app, kb, K.K_CHAR, "a")
    H.settle(app, 1)
    fl = app.hal.display.flushes
    assert fl and all(r[1] < K.KB_Y for r in fl)    # the field and the hint, not the keys


@pytest.mark.parametrize("theme", ["day", "night"])
def test_keyboard_golden(tmp_path, theme):
    app, kb, _res = make(tmp_path, theme=theme, masked=theme == "night", min_len=8,
                         max_len=63, hint="Password of Home network")
    type_text(app, kb, "correct horse")
    app.clock.advance(K.REVEAL_MS + 10)
    H.settle(app)
    H.check_golden("keyboard_%s" % theme, app.hal.display.surface)


def test_keyboard_pages_golden(tmp_path):
    app, kb, _res = make(tmp_path, title="Postcode", caps=True, max_len=8)
    type_text(app, kb, "LE15")
    H.settle(app)
    H.check_golden("keyboard_caps", app.hal.display.surface)
    tap(app, kb, K.K_PAGE)
    key(app, I.KEY_D)                       # the hardware keys' highlight
    for _ in range(12):
        key(app, I.KEY_D)
    H.settle(app)
    H.check_golden("keyboard_symbols_keys", app.hal.display.surface)


def test_finger_down_golden(tmp_path):
    app, kb, _res = make(tmp_path, min_len=3)
    type_text(app, kb, "ru")
    app.touch.down = True
    app.touch.x, app.touch.y = centre(kb, K.K_CHAR, "t")
    H.settle(app, 1)
    H.check_golden("keyboard_finger_down", app.hal.display.surface)
    app.touch.down = False
