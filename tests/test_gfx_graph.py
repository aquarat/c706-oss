# SPDX-License-Identifier: GPL-3.0-or-later
"""gfx.Surface.graph: ring order and wraparound, no-data gaps, zone colours,
value clamping, line mode and clipping."""

import array
import os
import struct
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "sim", "hostmods"))

import gfx  # noqa: E402

ND = gfx.NO_DATA
PAL = array.array("H", [gfx.rgb(0, 0, 255), gfx.rgb(0, 255, 0), gfx.rgb(255, 0, 0)])


def pixels(s):
    return struct.unpack("<%dH" % (s.width * s.height), bytes(s.buffer()))


def column_heights(s, x0=0, w=None):
    """Fully coloured pixels per column, counted from the bottom."""
    p = pixels(s)
    W, H = s.width, s.height
    out = []
    for x in range(x0, x0 + (w if w is not None else W)):
        n = 0
        for y in range(H - 1, -1, -1):
            if p[y * W + x] in PAL:
                n += 1
            else:
                break
        out.append(n)
    return out


def column_colours(s, y):
    p = pixels(s)
    return [p[y * s.width + x] for x in range(s.width)]


def test_ring_order_newest_at_right_with_wraparound():
    n = 8
    vals = array.array("h", [0] * n)
    # Samples 1..8 written into a ring whose head wrapped: newest (8) at index 2.
    order = [7, 8, 1, 2, 3, 4, 5, 6]
    for i, v in enumerate(order):
        vals[i] = v
    zones = bytearray(n)
    s = gfx.Surface(8, 8)
    s.graph(0, 0, 8, 8, vals, zones, PAL, 1, 0, 8, 0)
    assert column_heights(s) == [1, 2, 3, 4, 5, 6, 7, 8]
    # head out of range wraps the same way (head % n).
    s2 = gfx.Surface(8, 8)
    s2.graph(0, 0, 8, 8, vals, zones, PAL, 1 + 8 * 3, 0, 8, 0)
    assert pixels(s2) == pixels(s)
    s3 = gfx.Surface(8, 8)
    s3.graph(0, 0, 8, 8, vals, zones, PAL, 1 - 8, 0, 8, 0)
    assert pixels(s3) == pixels(s)


def test_window_shorter_than_ring_and_wider_than_ring():
    vals = array.array("h", range(1, 21))     # 20 samples, newest = 20 at index 19
    s = gfx.Surface(5, 20)
    s.graph(0, 0, 5, 20, vals, bytearray(20), PAL, 19, 0, 20, 0)
    assert column_heights(s) == [16, 17, 18, 19, 20]
    s = gfx.Surface(30, 20)
    s.graph(0, 0, 30, 20, vals, bytearray(20), PAL, 19, 0, 20, 0)
    h = column_heights(s)
    assert h[:10] == [0] * 10 and h[10:] == list(range(1, 21))


def test_no_data_gaps_and_clamping():
    vals = array.array("h", [5, ND, 12, -3, 0, ND])
    s = gfx.Surface(6, 10)
    s.graph(0, 0, 6, 10, vals, bytearray(6), PAL, 5, 0, 10, 0)
    # columns oldest..newest = indices 0..5
    assert column_heights(s) == [5, 0, 10, 0, 0, 0]


def test_zone_colours_and_palette_clamp():
    vals = array.array("h", [4, 4, 4, 4])
    zones = bytes([0, 1, 2, 9])               # 9 is clamped to the last colour
    s = gfx.Surface(4, 4)
    s.graph(0, 0, 4, 4, vals, zones, PAL, 3, 0, 4, 0)
    assert column_colours(s, 3) == [PAL[0], PAL[1], PAL[2], PAL[2]]
    s.fill(0)
    s.graph(0, 0, 4, 4, vals, None, PAL, 3, 0, 4, 0)   # no zones: colour 0
    assert column_colours(s, 3) == [PAL[0]] * 4


def test_fractional_top_pixel_is_blended():
    vals = array.array("h", [5])
    s = gfx.Surface(1, 4)
    s.graph(0, 0, 1, 4, vals, bytearray(1), array.array("H", [0xFFFF]), 0, 0, 10, 0)
    p = pixels(s)
    # Height 2.0 px exactly: two full pixels, nothing above.
    assert p == (0, 0, 0xFFFF, 0xFFFF)
    vals[0] = 3                                   # 1.2 px
    s.fill(0)
    s.graph(0, 0, 1, 4, vals, bytearray(1), array.array("H", [0xFFFF]), 0, 0, 10, 0)
    p = pixels(s)
    assert p[3] == 0xFFFF and 0 < ((p[2] >> 5) & 63) < 30 and p[1] == 0


def test_line_mode_connects_and_breaks_at_gaps():
    vals = array.array("h", [2, 2, 8, 8, ND, 5, 5])
    s = gfx.Surface(7, 12)
    s.graph(0, 0, 7, 12, vals, bytearray(7), array.array("H", [0xFFFF]), 6, 0, 10, 1)
    p = pixels(s)
    lit = lambda x: [y for y in range(12) if p[y * 7 + x]]  # noqa: E731
    # Flat parts are 2 px thick around the sample's height (y = 12 - 1.2*v).
    assert len(lit(0)) in (2, 3)
    # The step between columns 1 and 2 is joined: columns 1 and 2 overlap in y.
    assert set(lit(1)) & set(lit(2))
    assert lit(4) == []                           # gap
    assert lit(5) and lit(6)
    # Never draws outside the graph rectangle.
    s = gfx.Surface(7, 20)
    s.graph(0, 5, 7, 10, array.array("h", [0, 10, 0, 10, 0, 10, 0]), None,
            array.array("H", [0xFFFF]), 6, 0, 10, 1)
    p = pixels(s)
    assert all(v == 0 for v in p[:5 * 7]) and all(v == 0 for v in p[15 * 7:])


def test_graph_clipping_matches_unclipped_inside_clip():
    vals = array.array("h", [(i * 37) % 50 for i in range(60)])
    vals[17] = ND
    zones = bytearray((i // 20) for i in range(60))
    for mode in (0, 1):
        a = gfx.Surface(60, 40)
        a.graph(0, 0, 60, 40, vals, zones, PAL, 33, 0, 50, mode)
        b = gfx.Surface(60, 40)
        b.set_clip(13, 7, 20, 20)
        b.graph(0, 0, 60, 40, vals, zones, PAL, 33, 0, 50, mode)
        pa, pb = pixels(a), pixels(b)
        for y in range(40):
            for x in range(60):
                inside = 13 <= x < 33 and 7 <= y < 27
                assert pb[y * 60 + x] == (pa[y * 60 + x] if inside else 0), (mode, x, y)
    # Graph partly off the surface.
    s = gfx.Surface(20, 20)
    s.graph(-10, -10, 60, 40, vals, zones, PAL, 33, 0, 50, 0)
    s.graph(15, 15, 60, 40, vals, zones, PAL, 33, 0, 50, 1)


def test_graph_argument_errors_and_degenerate_ranges():
    s = gfx.Surface(10, 10)
    vals = array.array("h", [5] * 10)
    with pytest.raises(ValueError):
        s.graph(0, 0, 10, 10, vals, bytearray(5), PAL, 0, 0, 10, 0)
    with pytest.raises(TypeError):
        s.graph(0, 0, 10, 10, array.array("f", [1.0] * 10), None, PAL, 0, 0, 10, 0)
    s.graph(0, 0, 10, 10, vals, None, array.array("H"), 0, 0, 10, 0)   # empty palette: nothing
    s.graph(0, 0, 10, 10, array.array("h"), None, PAL, 0, 0, 10, 0)   # no samples: nothing
    assert set(pixels(s)) == {0}
    s.graph(0, 0, 10, 10, vals, None, PAL, 0, 5, 5, 0)                 # vmax <= vmin
    s.graph(0, 0, 10, 10, vals, None, PAL, 0, -32768, 32767, 0)        # wide range
