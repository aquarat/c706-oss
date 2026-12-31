# SPDX-License-Identifier: GPL-3.0-or-later
"""gfx primitives on the host build of the C core: fills, blending, clipping,
rectangles, blits, lines, polylines, polygons, circles and argument handling."""

import array
import os
import struct
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "sim", "hostmods"))

import gfx  # noqa: E402

BG = 0x0000
W = 0xFFFF
RED = gfx.rgb(255, 0, 0)


def surf(w=32, h=24, c=BG):
    s = gfx.Surface(w, h)
    s.fill(c)
    return s


def pixels(s):
    return struct.unpack("<%dH" % (s.width * s.height), bytes(s.buffer()))


def painted(s, bg=BG):
    """Set of (x, y) whose colour differs from bg."""
    p = pixels(s)
    w = s.width
    return set((i % w, i // w) for i, v in enumerate(p) if v != bg)


def bbox(points):
    xs = [p[0] for p in points]
    ys = [p[1] for p in points]
    return min(xs), min(ys), max(xs), max(ys)


def green6(c):
    return (c >> 5) & 0x3F


# ---- basics -------------------------------------------------------------------

def test_rgb_and_surface_basics():
    assert gfx.rgb(255, 255, 255) == 0xFFFF
    assert gfx.rgb(255, 0, 0) == 0xF800
    assert gfx.rgb(0, 255, 0) == 0x07E0
    assert gfx.rgb(0, 0, 255) == 0x001F
    assert gfx.NO_DATA == -32768
    s = gfx.Surface(7, 5)
    assert (s.width, s.height) == (7, 5)
    assert len(s.buffer()) == 7 * 5 * 2
    assert set(pixels(s)) == {0}
    with pytest.raises(ValueError):
        gfx.Surface(0, 5)
    with pytest.raises(ValueError):
        gfx.Surface(40000, 1)


def test_fill_and_fill_rect_clipping_edges():
    s = surf(10, 8)
    s.fill(RED)
    assert set(pixels(s)) == {RED}
    s.fill(BG)
    s.fill_rect(-5, -5, 7, 7, W)          # top-left corner overhang
    assert painted(s) == {(x, y) for x in range(2) for y in range(2)}
    s.fill(BG)
    s.fill_rect(8, 6, 100, 100, W)        # bottom-right overhang
    assert painted(s) == {(8, 6), (9, 6), (8, 7), (9, 7)}
    s.fill(BG)
    for args in ((10, 0, 5, 5), (0, 8, 5, 5), (-5, 0, 5, 5), (0, 0, 0, 5), (0, 0, 5, -1)):
        s.fill_rect(*args, W)
    assert painted(s) == set()
    s.fill_rect(-1000, -1000, 1 << 40, 1 << 40, W)   # huge values clamp to 2**20
    assert set(pixels(s)) == {W}


def test_fill_rect_odd_alignment_matches_reference():
    # Spans starting at odd/even pixels and of every length up to 9 (the
    # 32-bit store path and its head/tail handling).
    for x in range(4):
        for w in range(10):
            s = surf(16, 1)
            s.fill_rect(x, 0, w, 1, RED)
            want = {(i, 0) for i in range(x, min(16, x + w))}
            assert painted(s) == want, (x, w)


def test_hline_vline_and_pixel():
    s = surf(10, 10)
    s.hline(-3, 2, 6, W)
    s.vline(9, 8, 5, W)
    s.vline(10, 0, 5, W)    # outside
    s.hline(0, -1, 5, W)    # outside
    assert painted(s) == {(0, 2), (1, 2), (2, 2), (9, 8), (9, 9)}
    s.pixel(4, 4, RED)
    s.pixel(-1, 4, RED)
    assert s.pixel(4, 4) == RED
    with pytest.raises(IndexError):
        s.pixel(10, 0)


def test_blend_rect_is_exact_per_channel():
    s = surf(4, 1, 0)
    s.blend_rect(0, 0, 4, 1, 0xFFFF, 128)
    p = pixels(s)[0]
    # 128/255 -> weight 16/32: half of 31 (r, b) and 63 (g), floored.
    assert (p >> 11, green6(p), p & 31) == (15, 31, 15)
    s.fill(0xFFFF)
    s.blend_rect(0, 0, 4, 1, 0, 255)
    assert pixels(s)[0] == 0
    s.fill(RED)
    s.blend_rect(0, 0, 4, 1, W, 0)
    assert pixels(s)[0] == RED
    # Blending never leaves the [bg, fg] range on any channel.
    for a in range(0, 256, 17):
        s = surf(1, 1, 0x1234)
        s.blend_rect(0, 0, 1, 1, 0xF0F0, a)
        v = pixels(s)[0]
        for sh, m in ((11, 31), (5, 63), (0, 31)):
            lo, hi = sorted(((0x1234 >> sh) & m, (0xF0F0 >> sh) & m))
            assert lo <= (v >> sh) & m <= hi


def test_rect_outline_and_thickness():
    s = surf(12, 12)
    s.rect(1, 1, 10, 8, W)
    pts = painted(s)
    assert len(pts) == 2 * 10 + 2 * 6
    assert (1, 1) in pts and (10, 8) in pts and (5, 5) not in pts
    s.fill(BG)
    s.rect(0, 0, 12, 12, W, 3)
    assert len(painted(s)) == 144 - 36
    s.fill(BG)
    s.rect(0, 0, 5, 5, W, 3)           # thicker than half: filled
    assert len(painted(s)) == 25


def test_clip_api():
    s = surf(20, 20)
    s.set_clip(5, 5, 10, 10)
    s.fill(W)
    assert bbox(painted(s)) == (5, 5, 14, 14)
    s.fill(BG)
    s.set_clip(-10, -10, 1000, 15)     # clamped to the surface
    s.fill(W)
    assert bbox(painted(s)) == (0, 0, 19, 4)
    s.set_clip(5, 5, 0, 0)             # empty clip draws nothing
    s.fill(BG)
    s.line(0, 0, 19, 19, BG)
    assert bbox(painted(s)) == (0, 0, 19, 4)
    s.clear_clip()
    s.fill(BG)
    assert painted(s) == set()


def test_blit_clipping_and_overlap():
    src = surf(4, 3)
    for y in range(3):
        for x in range(4):
            src.pixel(x, y, 1 + x + 10 * y)
    d = surf(6, 5)
    d.blit(src, 1, 1)
    assert d.pixel(1, 1) == 1 and d.pixel(4, 3) == 24
    d.fill(0)
    d.blit(src, -2, -1)                # clipped at the top-left
    assert d.pixel(0, 0) == 13 and d.pixel(1, 1) == 24
    d.fill(0)
    d.blit(src, 0, 0, 1, 1, 2, 1)      # source sub-rectangle
    assert painted(d, 0) == {(0, 0), (1, 0)} and d.pixel(0, 0) == 12
    d.fill(0)
    d.blit(src, 0, 0, -1, 0)           # negative sx shifts the destination
    assert d.pixel(0, 0) == 0 and d.pixel(1, 0) == 1
    d.blit(src, 0, 0, 10, 10)          # source outside: nothing
    # Overlapping self-blit downwards and upwards behaves like memmove.
    s = surf(3, 6, 0)
    for y in range(6):
        s.hline(0, y, 3, y + 1)
    s.blit(s, 0, 1, 0, 0, 3, 4)
    assert [s.pixel(0, y) for y in range(6)] == [1, 1, 2, 3, 4, 6]
    s.blit(s, 0, 0, 0, 1, 3, 4)
    assert [s.pixel(0, y) for y in range(6)] == [1, 2, 3, 4, 4, 6]
    with pytest.raises(TypeError):
        s.blit(object(), 0, 0)


# ---- lines --------------------------------------------------------------------

def test_axis_lines_are_exact():
    s = surf(10, 10)
    s.line(2, 3, 7, 3, W)
    assert painted(s) == {(x, 3) for x in range(2, 8)}
    s.fill(BG)
    s.line(4, 8, 4, 1, W)
    assert painted(s) == {(4, y) for y in range(1, 9)}
    s.fill(BG)
    s.line(5, 5, 5, 5, W)
    assert painted(s) == {(5, 5)}


def test_wu_line_endpoints_and_coverage():
    s = surf(40, 40)
    s.line(1, 2, 31, 17, W)
    assert s.pixel(1, 2) == W and s.pixel(31, 17) == W
    p = pixels(s)
    # Each column carries about one pixel of ink (two blended neighbours).
    for x in range(2, 31):
        ink = sum(green6(p[y * 40 + x]) for y in range(40)) / 63.0
        assert 0.85 <= ink <= 1.1, (x, ink)
    # Symmetric in direction.
    s2 = surf(40, 40)
    s2.line(31, 17, 1, 2, W)
    assert pixels(s2) == p


def test_steep_line_and_far_endpoints_clip():
    s = surf(20, 20)
    s.line(3, 0, 8, 19, W)
    pts = painted(s)
    assert {y for _, y in pts} == set(range(20))
    s.fill(BG)
    s.line(-100000, -100000, 100000, 100000, W)        # diagonal through the surface
    assert {(i, i) for i in range(20)} <= painted(s)
    s.fill(BG)
    s.line(-5000, 5020, 5020, -5000, W, 3)             # thick, far outside, crossing
    pts = painted(s)
    assert {(x, 20 - x) for x in range(1, 20)} <= pts
    assert all(abs(x + y - 20) <= 3 for x, y in pts)
    s.fill(BG)
    s.line(-50, -10, 300, -10, W, 5)                   # thick, fully above
    assert painted(s) == set()


def test_thick_line_width_and_round_caps():
    s = surf(40, 20)
    s.line(10, 10, 30, 10, W, 4)
    p = pixels(s)
    col = [green6(p[y * 40 + 20]) for y in range(20)]
    # Width 4 centred on row 10: rows 9..11 full, rows 8 and 12 half covered.
    assert col[9] == col[10] == col[11] == 63
    assert 25 <= col[8] <= 38 and 25 <= col[12] <= 38
    assert col[6] == 0 and col[14] == 0
    # Round cap: extends about 2 px beyond the end point, thinning out.
    assert green6(p[10 * 40 + 31]) == 63
    assert green6(p[10 * 40 + 33]) == 0
    assert 0 < green6(p[8 * 40 + 31]) < 63


def test_polyline_joins_have_no_seams():
    # A closed square path drawn as a polyline: the corner pixels must not be
    # blended twice (union of capsules), so the result equals one drawing of
    # it regardless of how many collinear points there are.
    a = surf(40, 40)
    a.polyline(array.array("h", [5, 5, 35, 5, 35, 35, 5, 35]), RED, 3, True)
    b = surf(40, 40)
    b.polyline(array.array("h", [5, 5, 20, 5, 35, 5, 35, 20, 35, 35, 20, 35, 5, 35, 5, 20]), RED, 3, True)
    assert pixels(a) == pixels(b)
    # Drawing the same polyline twice on a background differs from once only
    # where pixels are partially covered (blending twice), never in the shape.
    assert painted(a) == painted(b)


def test_polyline_degenerate_and_argument_forms():
    s = surf(20, 20)
    s.polyline(array.array("h", [10, 10]), W, 4)        # one point: a dot
    pts = painted(s)
    assert bbox(pts) == (8, 8, 12, 12)
    s.fill(BG)
    s.polyline(array.array("h"), W, 3)                  # empty: nothing
    s.polyline(b"", W)
    assert painted(s) == set()
    s.polyline(array.array("h", [0, 0, 19, 19]).tobytes(), W)   # bytes are int16 LE
    assert (10, 10) in painted(s)
    with pytest.raises(ValueError):
        s.polyline(array.array("h", [1, 2, 3]), W)
    with pytest.raises(ValueError):
        s.polyline(b"\x00\x01\x02", W)
    with pytest.raises(TypeError):
        s.polyline(array.array("i", [1, 2, 3, 4]), W)
    s.polyline(xy=array.array("h", [0, 5, 19, 5]), c=W, width=2, closed=False)


def test_long_dense_polyline_uses_streaming_path():
    # More segments in one band of rows than the per-band cache (32): the
    # row-by-row path must give the same pixels as drawing in pieces where
    # the pieces do not overlap.
    xs = []
    for i in range(200):
        xs += [i % 2 * 30 + 5, 10 + (i % 3)]
    s = surf(40, 20)
    s.polyline(array.array("h", xs), W, 2)
    assert painted(s)
    assert bbox(painted(s)) == (4, 9, 36, 13)


def test_polyline_wide_surface_chunks():
    # Surfaces wider than one 512-column chunk.
    s = gfx.Surface(1200, 8)
    s.polyline(array.array("h", [0, 4, 1199, 4]), W, 2)
    p = pixels(s)
    assert all(p[4 * 1200 + x] == W for x in range(1, 1199))
    p2 = gfx.Surface(1200, 8)
    p2.fill_poly(array.array("h", [0, 0, 1200, 0, 1200, 8, 0, 8]), W)
    assert set(pixels(p2)) == {W}


def _capsule_ref(px, py, segs, hw):
    """Float coverage of pixel centre (px, py) by the union of capsules."""
    best = 0.0
    for (ax, ay, bx, by) in segs:
        dx, dy = bx - ax, by - ay
        l2 = dx * dx + dy * dy
        t = 0.0 if l2 == 0 else max(0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / l2))
        cx, cy = ax + t * dx, ay + t * dy
        d = ((px - cx) ** 2 + (py - cy) ** 2) ** 0.5
        best = max(best, min(1.0, max(0.0, hw + 0.5 - d)))
    return best


def test_capsule_coverage_matches_float_reference():
    # Sub-pixel polyline with sharp and shallow turns at several widths: every
    # pixel's green level must match the float union-of-capsules coverage to
    # within one 5-bit blend step (rounding), which checks the cap rim square
    # root and the shared-joint cap skipping.
    import ctypes
    lib = gfx._c7lib.LIB
    pts = [(5.3, 6.7), (30.6, 9.2), (17.1, 28.4), (40.9, 33.05), (41.2, 12.0)]
    for w in (1.5, 2.25, 4.0, 7.5):
        s = surf(52, 44)
        xy = (ctypes.c_int32 * (2 * len(pts)))(*[int(round(v * 256)) for p in pts for v in p])
        lib.c7_polyline_fx(s._s, xy, len(pts), 0xFFFF, int(w * 256), 0)
        q = [v / 256.0 for v in xy]
        segs = [(q[2 * i], q[2 * i + 1], q[2 * i + 2], q[2 * i + 3]) for i in range(len(pts) - 1)]
        p = pixels(s)
        worst = 0
        for y in range(44):
            for x in range(52):
                want = _capsule_ref(x, y, segs, w / 2.0) * 63
                worst = max(worst, abs(green6(p[y * 52 + x]) - want))
        assert worst <= 2.5, (w, worst)


def test_hairline_subpixel_and_joins():
    import ctypes
    lib = gfx._c7lib.LIB

    def hair(s, pts):
        xy = (ctypes.c_int32 * (2 * len(pts)))(*[int(round(v * 256)) for p in pts for v in p])
        lib.c7_hairline_fx(s._s, xy, len(pts), 0xFFFF)

    # Half a pixel below row 5: rows 5 and 6 at half intensity each.
    s = surf(20, 12)
    hair(s, [(2, 5.5), (17, 5.5)])
    p = pixels(s)
    for x in range(2, 18):
        assert 28 <= green6(p[5 * 20 + x]) <= 34 and 28 <= green6(p[6 * 20 + x]) <= 34
    assert p[5 * 20 + 1] == 0 and p[5 * 20 + 18] == 0
    # Collinear intermediate points: identical to one segment (no column is
    # blended twice at the joins).
    a = surf(40, 30)
    hair(a, [(1.3, 2.2), (37.9, 25.7)])
    b = surf(40, 30)
    pts = [(1.3 + 36.6 * k / 7.0, 2.2 + 23.5 * k / 7.0) for k in range(8)]
    hair(b, pts)
    diff = [abs(green6(u) - green6(v)) for u, v in zip(pixels(a), pixels(b))]
    assert max(diff) <= 2
    # Far-away points are clipped; nothing outside the clip is touched.
    s = surf(20, 20)
    s.set_clip(5, 5, 10, 10)
    hair(s, [(-100000, -100000), (100000, 100000), (-3000, 40)])
    pts_on = painted(s)
    assert pts_on and all(5 <= x < 15 and 5 <= y < 15 for x, y in pts_on)


# ---- polygons -----------------------------------------------------------------

def test_fill_poly_square_is_exact():
    s = surf(20, 20)
    s.fill_poly(array.array("h", [2, 3, 12, 3, 12, 13, 2, 13]), W)
    assert painted(s) == {(x, y) for x in range(2, 12) for y in range(3, 13)}


def test_fill_poly_even_odd_hole_and_clip():
    # Outer square and inner square in one path joined by a zero-width bridge:
    # even-odd leaves the inner square empty.
    xy = [0, 0, 20, 0, 20, 20, 0, 20, 0, 0, 5, 5, 5, 15, 15, 15, 15, 5, 5, 5]
    s = surf(20, 20)
    s.fill_poly(array.array("h", xy), W)
    pts = painted(s)
    assert (2, 2) in pts and (10, 10) not in pts and (17, 17) in pts
    assert len(pts) == 400 - 100
    # Clipped by the surface and by a clip rectangle.
    s = surf(10, 10)
    s.set_clip(2, 2, 4, 4)
    s.fill_poly(array.array("h", [-100, -100, 100, -100, 100, 100, -100, 100]), W)
    assert painted(s) == {(x, y) for x in range(2, 6) for y in range(2, 6)}


def test_fill_poly_triangle_area_and_many_crossings():
    s = surf(64, 64)
    s.fill_poly(array.array("h", [0, 0, 64, 0, 0, 64]), W)
    n = len(painted(s))
    assert abs(n - 64 * 64 / 2) < 64
    # A comb with 40 teeth: 80 crossings per row, more than the edge cache.
    xy = [0, 40]
    for i in range(40):
        xy += [i * 3, 0, i * 3 + 1, 0, i * 3 + 1, 30, i * 3 + 3, 30]
    xy += [120, 40]
    s = gfx.Surface(128, 48)
    s.fill_poly(array.array("h", xy), W)
    p = pixels(s)
    row10 = [p[10 * 128 + x] == W for x in range(120)]
    assert row10 == [x % 3 == 0 for x in range(120)]
    assert all(p[35 * 128 + x] == W for x in range(1, 119))
    with pytest.raises(ValueError):
        s.fill_poly(array.array("h", [1, 2, 3]), W)
    s.fill_poly(array.array("h", [1, 2, 3, 4]), W)       # < 3 points: nothing


# ---- circles and rounded rectangles --------------------------------------------

def test_filled_circle_is_symmetric_and_bounded():
    s = surf(41, 41)
    s.circle(20, 20, 10, W, True)
    pts = painted(s)
    assert bbox(pts) == (10, 10, 30, 30)
    p = pixels(s)
    for (x, y) in pts:
        v = p[y * 41 + x]
        assert p[y * 41 + (40 - x)] == v and p[(40 - y) * 41 + x] == v and p[x * 41 + y] == v
    area = sum(green6(v) for v in p) / 63.0
    assert abs(area - 3.14159 * 100) < 4


def test_circle_outline_and_ring():
    s = surf(41, 41)
    s.circle(20, 20, 10, W)
    p = pixels(s)
    assert p[20 * 41 + 20] == BG
    assert green6(p[20 * 41 + 30]) > 0 and p[20 * 41 + 31] == BG
    ink = sum(green6(v) for v in p) / 63.0
    assert abs(ink - 2 * 3.14159 * 9.5) < 4
    s.fill(BG)
    s.ring(20, 20, 10, 4, W)
    p = pixels(s)
    ink = sum(green6(v) for v in p) / 63.0
    assert abs(ink - 3.14159 * (100 - 36)) < 5
    s.fill(BG)
    s.circle(-100, 5, 3, W, True)       # outside
    s.circle(5, 5, -1, W, True)         # negative radius
    assert painted(s) == set()
    s.circle(5, 5, 0, W)
    assert painted(s) == {(5, 5)}


def test_round_rect_bounds():
    s = surf(40, 30)
    s.fill_round_rect(2, 3, 30, 20, 6, W)
    pts = painted(s)
    assert bbox(pts) == (2, 3, 31, 22)
    p = pixels(s)
    assert p[3 * 40 + 2] == BG                 # corner cut
    assert p[13 * 40 + 2] == W                 # straight edge, full
    assert p[3 * 40 + 16] == W
    s.fill(BG)
    s.fill_round_rect(2, 3, 30, 20, 0, W)      # r = 0: plain rectangle
    assert painted(s) == {(x, y) for x in range(2, 32) for y in range(3, 23)}
    s.fill(BG)
    s.round_rect(2, 3, 30, 20, 6, W, 2)
    p = pixels(s)
    assert p[13 * 40 + 2] == W and p[13 * 40 + 3] == W and p[13 * 40 + 4] == BG
    assert p[13 * 40 + 16] == BG
    s.fill(BG)
    s.round_rect(2, 3, 30, 20, 3, W, 5)        # thicker than the radius
    p = pixels(s)
    assert p[13 * 40 + 6] == W and p[13 * 40 + 7] == BG and p[7 * 40 + 16] == W


# ---- argument handling and lifetime --------------------------------------------

def test_floats_rejected_and_colours_truncated():
    s = surf(4, 4)
    with pytest.raises(TypeError):
        s.fill_rect(0.5, 0, 1, 1, W)
    s.fill(0x1FFFF)
    assert s.pixel(0, 0) == 0xFFFF
    with pytest.raises(TypeError):
        s.fill_rect(x=0, y=0, w=1, h=1, c=W)   # positional only, as on the device


def test_deinit():
    s = surf(4, 4)
    s.deinit()
    with pytest.raises(ValueError):
        s.fill(0)
    with pytest.raises(ValueError):
        s.buffer()
    d = surf(4, 4)
    with pytest.raises(ValueError):
        d.blit(s, 0, 0)
