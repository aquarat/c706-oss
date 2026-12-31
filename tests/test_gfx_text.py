# SPDX-License-Identifier: GPL-3.0-or-later
"""gfx fonts: .c7f parsing and its errors, UTF-8 decoding, glyph blending and
clipping, missing glyphs, and the generated font package (src/c706/fonts)."""

import os
import struct
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "sim", "hostmods"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import gfx  # noqa: E402


def make_font(glyphs, height=10, ascent=8, descent=2, flags=1, magic=b"C7F1"):
    """glyphs: list of (cp, w, h, xoff, yoff, adv, alpha rows (lists of 0..15))."""
    n = len(glyphs)
    hdr = struct.pack("<4sHHHHHH", magic, height, ascent, descent, n, flags, 0)
    table = b""
    bm = b""
    base = 16 + 16 * n
    for cp, w, h, xo, yo, adv, rows in glyphs:
        data = b""
        for r in rows:
            r = list(r) + [0] * (w & 1)
            data += bytes((r[i] << 4) | r[i + 1] for i in range(0, len(r), 2))
        off = base + len(bm) if data else 0
        bm += data
        table += struct.pack("<IIBBbbB3x", cp, off, w, h, xo, yo, adv)
    return hdr + table + bm


def block(cp, adv, w=2, h=2, a=15, xo=0, yo=8):
    return (cp, w, h, xo, yo, adv, [[a] * w for _ in range(h)])


# Distinct advances so measure() shows which glyph each code point became.
FONT = make_font([
    block(ord(" "), 3, 0, 0),
    block(ord("?"), 7),
    block(ord("A"), 5),
    block(0xE9, 11),        # é (2-byte UTF-8)
    block(0x20AC, 13),      # € (3 bytes)
    block(0x1F600, 17),     # emoji (4 bytes)
])


def pixels(s):
    return struct.unpack("<%dH" % (s.width * s.height), bytes(s.buffer()))


def test_font_attributes_and_measure():
    f = gfx.Font(FONT)
    assert (f.height, f.ascent, f.descent) == (10, 8, 2)
    assert f.measure("") == 0
    assert f.measure("A A") == 5 + 3 + 5
    assert f.measure(b"AA") == 10


def test_utf8_decoding():
    f = gfx.Font(FONT)
    assert f.measure("é") == 11
    assert f.measure("€") == 13
    assert f.measure("\U0001F600") == 17
    assert f.measure("Aé€\U0001F600") == 5 + 11 + 13 + 17
    # Missing code points draw as '?'.
    assert f.measure("Z") == 7
    assert f.measure("\u00fc") == 7
    # Malformed bytes: each bad byte becomes U+FFFD -> '?'.
    assert f.measure(b"\xff") == 7                    # invalid lead byte
    assert f.measure(b"\x80A") == 7 + 5               # stray continuation
    assert f.measure(b"\xe2\x82") == 7 + 7            # truncated 3-byte sequence
    assert f.measure(b"\xc3A") == 7 + 5               # bad continuation
    assert f.measure(b"\xc0\xa9") == 7 + 7            # overlong
    assert f.measure(b"\xed\xa0\x80") == 7 * 3        # surrogate
    assert f.measure(b"\xf4\x90\x80\x80") == 7 * 4    # beyond U+10FFFF


def test_missing_glyph_without_question_mark_is_skipped():
    f = gfx.Font(make_font([block(ord("A"), 5)]))
    assert f.measure("AZA") == 10


@pytest.mark.parametrize("data, code", [
    (b"", -1),
    (b"C7F1" + b"\x00" * 8, -1),
    (make_font([], magic=b"C7F2"), -2),
    (make_font([block(65, 5)], flags=0), -3),
    (make_font([block(65, 5)], flags=5), -3),
    (make_font([block(65, 5)], flags=2), -3),
    (make_font([block(66, 5), block(65, 5)]), -4),
    (make_font([block(65, 5), block(65, 5)]), -4),
    (make_font([block(65, 5)])[:-1], -5),
])
def test_font_parse_errors(data, code):
    with pytest.raises(ValueError) as e:
        gfx.Font(data)
    assert "(%d)" % code in str(e.value)


def test_font_parse_errors_truncated_table_and_bad_offset():
    good = make_font([block(65, 5), block(66, 5)])
    with pytest.raises(ValueError):
        gfx.Font(good[:16 + 16])             # second record cut off
    bad = bytearray(good)
    struct.pack_into("<I", bad, 16 + 4, 16)  # bitmap offset inside the glyph table
    with pytest.raises(ValueError):
        gfx.Font(bytes(bad))
    struct.pack_into("<I", bad, 16 + 4, 0xFFFFFFF0)
    with pytest.raises(ValueError):
        gfx.Font(bytes(bad))
    gfx.Font(bytearray(good))                # bytearray and memoryview are accepted
    gfx.Font(memoryview(good))
    with pytest.raises(TypeError):
        gfx.Font("C7F1")


def test_glyph_placement_and_alpha():
    # 3x2 glyph with alphas 15, 8, 0 / 4, 15, 15; xoff 1, yoff 8 (top at baseline - 8 = y).
    rows = [[15, 8, 0], [4, 15, 15]]
    f = gfx.Font(make_font([(ord("x"), 3, 2, 1, 8, 6, rows)]))
    s = gfx.Surface(10, 6)
    adv = s.text(f, "x", 2, 1, 0xFFFF)
    assert adv == 6
    p = pixels(s)
    at = lambda x, y: p[y * 10 + x]  # noqa: E731
    assert at(3, 1) == 0xFFFF and at(5, 1) == 0 and at(4, 2) == 0xFFFF and at(5, 2) == 0xFFFF
    g = (at(4, 1) >> 5) & 63
    assert 30 <= g <= 36          # 8/15 of 63
    g = (at(3, 2) >> 5) & 63
    assert 14 <= g <= 19          # 4/15
    assert sum(1 for v in p if v) == 5


def test_top_relative_yoff_flag():
    # flags bit1: yoff is an unsigned offset down from the line top (y), so
    # glyphs taller than 127 px above the baseline can be placed.
    def font(flags, yoff):
        hdr = struct.pack("<4sHHHHHH", b"C7F1", 200, 190, 10, 1, flags, 0)
        rec = struct.pack("<IIBBbBB3x", ord("x"), 32, 2, 1, 0, yoff, 4)
        return hdr + rec + bytes([0xFF])
    f = gfx.Font(font(3, 150))
    s = gfx.Surface(4, 200)
    s.text(f, "x", 1, 20, 0xFFFF)
    p = pixels(s)
    assert [i // 4 for i, v in enumerate(p) if v] == [170, 170]
    # The same byte without the flag is i8 (-106) up from the baseline: 20 + 190 + 106.
    g = gfx.Font(font(1, 150))
    s = gfx.Surface(4, 400)
    s.text(g, "x", 1, 20, 0xFFFF)
    assert [i // 4 for i, v in enumerate(pixels(s)) if v] == [316, 316]


def test_big_digit_fonts_share_layout_with_small_ones():
    # num200 uses top-relative offsets; its digits must still sit with their
    # tops at y and bottoms at y + ascent, like the baseline-relative fonts.
    from c706 import fonts

    for name in ("num200", "num160", "num120"):
        f = fonts.get(name)
        s = gfx.Surface(f.measure("8") + 4, f.height + 8)
        s.text(f, "8", 2, 4, 0xFFFF)
        p = pixels(s)
        rows = sorted(set(i // s.width for i, v in enumerate(p) if v))
        assert abs(rows[0] - 4) <= 1, name
        assert abs(rows[-1] + 1 - (4 + f.ascent)) <= 2, name


def test_text_clipping_returns_full_advance():
    f = gfx.Font(FONT)
    s = gfx.Surface(8, 12)
    s.set_clip(0, 0, 6, 12)
    adv = s.text(f, "AAAA", 2, 0, 0xFFFF)
    assert adv == 20
    p = pixels(s)
    lit = set((i % 8, i // 8) for i, v in enumerate(p) if v)
    assert lit == {(2, 0), (3, 0), (2, 1), (3, 1)}          # second A at x 7..8 is clipped
    s.clear_clip()
    s.fill(0)
    assert s.text(f, "A", -1, -1, 0xFFFF) == 5              # partly off the top-left
    assert sum(1 for v in pixels(s) if v) == 1
    assert s.text(f, "A", 100, 100, 0xFFFF) == 5            # entirely off the surface
    with pytest.raises(TypeError):
        s.text(object(), "A", 0, 0, 0)


def test_odd_clip_start_inside_a_glyph():
    rows = [[1, 2, 3, 4, 5], [6, 7, 8, 9, 10]]
    f = gfx.Font(make_font([(ord("x"), 5, 2, 0, 8, 6, rows)]))
    full = gfx.Surface(8, 4)
    full.text(f, "x", 0, 0, 0xFFFF)
    for cx in range(5):
        s = gfx.Surface(8, 4)
        s.set_clip(cx, 0, 8, 4)
        s.text(f, "x", 0, 0, 0xFFFF)
        a = pixels(s)
        b = pixels(full)
        assert [a[i] for i in range(32) if i % 8 >= cx] == [b[i] for i in range(32) if i % 8 >= cx]
        assert all(a[i] == 0 for i in range(32) if i % 8 < cx)


# ---- generated fonts --------------------------------------------------------------

def test_generated_fonts_parse_and_cache():
    from c706 import fonts

    total = 0
    for name in fonts.NAMES:
        f = fonts.get(name)
        assert fonts.get(name) is f
        mod = __import__("c706.fonts." + name, None, None, ("DATA",))
        total += len(mod.DATA)
        assert f.height == f.ascent + f.descent
    assert total < 1500 * 1024
    with pytest.raises(ValueError):
        fonts.get("nope")


def test_digit_fonts_are_tabular_and_complete():
    from c706 import fonts

    for name in fonts.NUM:
        f = fonts.get(name)
        widths = set(f.measure(d) for d in "0123456789")
        assert len(widths) == 1, name
        q = f.measure("?")
        for ch in ":.-+%/ ":
            # every character of the set is present (not drawn as '?': the
            # digit fonts have no '?', so a missing one measures 0)
            assert f.measure(ch) > 0, (name, ch)
        assert q == 0


def test_ui_fonts_cover_latin1_and_symbols():
    from c706 import fonts

    f = fonts.get("ui18")
    q = f.measure("?")
    for ch in "Aéüßñ°±µ×÷€←↑→↓▲▼✓…–":
        w = f.measure(ch)
        assert w > 0
        if ch != "?":
            # not the replacement glyph (the '?' advance can coincide; check bitmap)
            s1 = gfx.Surface(40, 30)
            s2 = gfx.Surface(40, 30)
            s1.text(f, ch, 2, 2, 0xFFFF)
            s2.text(f, "?", 2, 2, 0xFFFF)
            assert bytes(s1.buffer()) != bytes(s2.buffer()), ch
    assert q > 0


def test_fit_num_picks_largest_fitting():
    from c706 import fonts

    f = fonts.fit_num("123", 400, 200)
    assert f is fonts.get("num200")
    f = fonts.fit_num("123", 300, 130)
    assert f is fonts.get("num160")
    f = fonts.fit_num("12:34:56", 150, 100)
    assert f.measure("12:34:56") <= 150
    assert fonts.fit_num("888888888888", 5, 5) is fonts.get(fonts.NUM[-1])


def test_map_label_fonts():
    """Halo twins: same metrics and advances as their text fonts, every glyph
    grown by a pixel all round; the icon font draws every symbol (decision
    261229-172445-72, docs/design/map-labels.md)."""
    from c706 import fonts
    from c706.fonts import icons
    for halo, base in (("ui14h", "ui14"), ("ui16bh", "ui16b"), ("ui18bh", "ui18b")):
        h = fonts.get(halo)
        b = fonts.get(base)
        assert (h.height, h.ascent, h.descent) == (b.height, b.ascent, b.descent)
        for s in ("High St", "Caf\u00e9 \u25b2 294 m", "Oakham"):
            assert h.measure(s) == b.measure(s)
        sh = gfx.Surface(40, 30)
        sb = gfx.Surface(40, 30)
        sh.text(h, "l", 10, 2, 0xFFFF)
        sb.text(b, "l", 10, 2, 0xFFFF)
        lit_h = set((x, y) for y in range(30) for x in range(40) if sh.pixel(x, y))
        lit_b = set((x, y) for y in range(30) for x in range(40) if sb.pixel(x, y))
        assert lit_b < lit_h
        assert any((x - 1, y) in lit_h for x, y in lit_b if (x - 1, y) not in lit_b)
    assert "ui14h" not in fonts.NAMES and "icons" in fonts.MAP
    f = fonts.get("icons")
    assert len(icons.CODES) == 10
    for name in icons.CODES:
        s = gfx.Surface(20, 20)
        s.text(f, chr(icons.CODES[name]), 3, 3, 0xFFFF)
        assert any(s.pixel(x, y) for y in range(20) for x in range(20)), name
