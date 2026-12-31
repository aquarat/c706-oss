# SPDX-License-Identifier: GPL-3.0-or-later
"""Small vector icons and widgets drawn with gfx primitives.

All icons take a top-left corner or a centre and a colour; sizes are in
pixels. Polygons use preallocated array('h') scratch buffers.
"""

from array import array

_poly = array("h", [0] * 32)


def _pts(pts, ox, oy, scale=1):
    n = len(pts) // 2
    for i in range(n):
        _poly[2 * i] = ox + pts[2 * i] * scale // 8
        _poly[2 * i + 1] = oy + pts[2 * i + 1] * scale // 8
    return n


def poly(surf, pts, ox, oy, c, scale=8):
    """Fill a polygon given in 1/8 px units scaled by scale/8 (scale 8 = 1:1)."""
    n = _pts(pts, ox, oy, scale)
    surf.fill_poly(_poly[:2 * n] if n < 16 else _poly, c)


def chevron_right(surf, x, y, h, c, t=3):
    """'>' with its left edge at x, centred on y, height h."""
    half = h // 2
    surf.line(x, y - half, x + half, y, c, t)
    surf.line(x + half, y, x, y + half, c, t)


def chevron_left(surf, x, y, h, c, t=3):
    half = h // 2
    surf.line(x + half, y - half, x, y, c, t)
    surf.line(x, y, x + half, y + half, c, t)


BATT_LOW = 15      # percent: at or below this the battery shows in the "bad" colour
ICON = 16          # status-bar icons share one box, ICON x ICON px (decision 141)


def battery(surf, x, y, pct, c, low_c, charging=False, fill_c=None):
    """Battery 26x13 at x, y; pct None draws an empty outline."""
    w = 23
    h = 13
    surf.rect(x, y, w, h, c, 2)
    surf.fill_rect(x + w, y + 4, 3, 5, c)
    if pct is not None:
        p = int(pct)
        if p < 0:
            p = 0
        if p > 100:
            p = 100
        iw = (w - 6) * p // 100
        if iw < 1 and p > 0:
            iw = 1
        col = low_c if p <= BATT_LOW else (fill_c if fill_c is not None else c)
        if iw > 0:
            surf.fill_rect(x + 3, y + 3, iw, h - 6, col)
    if charging:
        # bolt to the left of the body, 2 px clear of it
        bolt(surf, x - 14, y - 1, 15, c)


def battery_mark(surf, x, y, c):
    """Tiny upright battery, 8 x 14 px at x, y: a label that says "this
    number is the battery", not a gauge (it never shows a level)."""
    surf.fill_rect(x + 2, y, 4, 2, c)
    surf.fill_rect(x, y + 2, 8, 12, c)


def heart(surf, x, y, c):
    """Heart in the ICON box at x, y (15 px wide, the full height)."""
    surf.circle(x + 5, y + 4, 4, c, True)
    surf.circle(x + 11, y + 4, 4, c, True)
    _poly[0] = x + 1
    _poly[1] = y + 5
    _poly[2] = x + 16
    _poly[3] = y + 5
    _poly[4] = x + 9
    _poly[5] = y + 16
    _poly[6] = x + 8
    _poly[7] = y + 16
    surf.fill_poly(_poly[:8], c)


def bolt(surf, x, y, h, c):
    """Lightning bolt of height h with top-left x, y (h = ICON fills the box)."""
    s = h * 8 // 16
    poly(surf, (9, 0, 1, 9, 6, 9, 4, 16, 6, 16, 14, 6, 9, 6, 12, 0), x, y, c, s)


def gnss(surf, x, y, c, fix, dim_c, hole_c=0):
    """Location pin in the ICON box at x, y: in colour c with a hole when
    there is a fix, plain dim_c while searching."""
    col = c if fix else dim_c
    cx = x + 8
    surf.circle(cx, y + 6, 6, col, True)
    _poly[0] = cx - 5
    _poly[1] = y + 9
    _poly[2] = cx + 6
    _poly[3] = y + 9
    _poly[4] = cx + 1
    _poly[5] = y + 16
    _poly[6] = cx
    _poly[7] = y + 16
    surf.fill_poly(_poly[:8], col)
    if fix:
        surf.circle(cx, y + 6, 2, hole_c, True)


def ble(surf, x, y, c):
    """Bluetooth rune in the ICON box at x, y."""
    cx = x + 8
    surf.line(cx, y + 1, cx, y + 14, c, 2)
    surf.line(cx, y + 1, cx + 4, y + 4, c, 2)
    surf.line(cx + 4, y + 4, cx - 4, y + 11, c, 2)
    surf.line(cx, y + 14, cx + 4, y + 11, c, 2)
    surf.line(cx + 4, y + 11, cx - 4, y + 4, c, 2)


def padlock(surf, x, y, c):
    """Closed padlock in the ICON box at x, y."""
    surf.ring(x + 8, y + 5, 5, 2, c)
    surf.fill_rect(x + 2, y + 7, 13, 9, c)


def ebike(surf, x, y, c, bolt_c):
    """E-bike in the ICON box at x, y: a wheel (15 px across) with a bolt in
    it. The bare bolt is the power meter's icon."""
    surf.ring(x + 8, y + 8, 7, 2, c)
    poly(surf, (9, 0, 1, 9, 6, 9, 4, 16, 6, 16, 14, 6, 9, 6, 12, 0), x + 4, y + 3, bolt_c, 5)


def cadence(surf, cx, cy, r, c):
    surf.circle(cx, cy, r, c, False)
    surf.circle(cx, cy, r - 1, c, False)
    surf.line(cx, cy, cx + r - 2, cy - r // 2, c, 2)


def cog(surf, cx, cy, r, c, hole_c):
    """Sprocket: a disc of radius r - 2 with eight teeth out to r and a hole."""
    surf.circle(cx, cy, r - 2, c, True)
    d = (r * 7 + 5) // 10           # diagonal teeth at r / sqrt(2)
    surf.fill_rect(cx - 1, cy - r, 3, 3, c)
    surf.fill_rect(cx - 1, cy + r - 2, 3, 3, c)
    surf.fill_rect(cx - r, cy - 1, 3, 3, c)
    surf.fill_rect(cx + r - 2, cy - 1, 3, 3, c)
    surf.fill_rect(cx - d - 1, cy - d - 1, 3, 3, c)
    surf.fill_rect(cx + d - 1, cy - d - 1, 3, 3, c)
    surf.fill_rect(cx - d - 1, cy + d - 1, 3, 3, c)
    surf.fill_rect(cx + d - 1, cy + d - 1, 3, 3, c)
    surf.circle(cx, cy, r // 3, hole_c, True)


def rec_dot(surf, cx, cy, r, c):
    surf.circle(cx, cy, r, c, True)


def pause_bars(surf, x, y, h, c):
    surf.fill_rect(x, y, 4, h, c)
    surf.fill_rect(x + 7, y, 4, h, c)


def play(surf, x, y, h, c):
    _poly[0] = x
    _poly[1] = y
    _poly[2] = x + h * 7 // 8
    _poly[3] = y + h // 2
    _poly[4] = x
    _poly[5] = y + h
    surf.fill_poly(_poly[:6], c)


def skip(surf, x, y, h, c, forward=True):
    """Next / previous track: two triangles and a bar."""
    tw = h * 5 // 8
    if forward:
        for k in range(2):
            ox = x + k * tw
            _poly[0] = ox
            _poly[1] = y
            _poly[2] = ox + tw
            _poly[3] = y + h // 2
            _poly[4] = ox
            _poly[5] = y + h
            surf.fill_poly(_poly[:6], c)
        surf.fill_rect(x + 2 * tw, y, 3, h, c)
    else:
        surf.fill_rect(x, y, 3, h, c)
        for k in range(2):
            ox = x + 3 + k * tw
            _poly[0] = ox + tw
            _poly[1] = y
            _poly[2] = ox
            _poly[3] = y + h // 2
            _poly[4] = ox + tw
            _poly[5] = y + h
            surf.fill_poly(_poly[:6], c)


def speaker(surf, x, y, h, c, plus=None):
    """Speaker cone with an optional '+' or '-' to its right."""
    q = h // 3
    surf.fill_rect(x, y + q, q, h - 2 * q, c)
    _poly[0] = x + q - 1
    _poly[1] = y + q
    _poly[2] = x + 2 * q + 2
    _poly[3] = y
    _poly[4] = x + 2 * q + 2
    _poly[5] = y + h
    _poly[6] = x + q - 1
    _poly[7] = y + h - q
    surf.fill_poly(_poly[:8], c)
    if plus is not None:
        mx = x + 2 * q + 8
        my = y + h // 2
        surf.fill_rect(mx, my - 1, 10, 3, c)
        if plus:
            surf.fill_rect(mx + 4, my - 5, 3, 11, c)


def toggle(surf, x, y, on, on_c, off_c, knob_c):
    """Switch 44x24 at x, y."""
    w = 44
    h = 24
    r = h // 2
    col = on_c if on else off_c
    surf.circle(x + r, y + r, r, col, True)
    surf.circle(x + w - r - 1, y + r, r, col, True)
    surf.fill_rect(x + r, y, w - 2 * r, h + 1, col)
    kx = x + w - r - 1 if on else x + r
    surf.circle(kx, y + r, r - 3, knob_c, True)


def radio(surf, cx, cy, on, c):
    surf.circle(cx, cy, 10, c, False)
    surf.circle(cx, cy, 9, c, False)
    if on:
        surf.circle(cx, cy, 5, c, True)


def round_rect(surf, x, y, w, h, r, c):
    """Filled rectangle with rounded corners of radius r."""
    if r <= 0:
        surf.fill_rect(x, y, w, h, c)
        return
    surf.fill_rect(x + r, y, w - 2 * r, h, c)
    surf.fill_rect(x, y + r, r, h - 2 * r, c)
    surf.fill_rect(x + w - r, y + r, r, h - 2 * r, c)
    surf.circle(x + r, y + r, r, c, True)
    surf.circle(x + w - r - 1, y + r, r, c, True)
    surf.circle(x + r, y + h - r - 1, r, c, True)
    surf.circle(x + w - r - 1, y + h - r - 1, r, c, True)


def cut_rect(surf, x, y, w, h, c):
    """Filled rectangle with its corners cut in steps (about a 5 px radius).
    Opaque and without anti-aliasing: drawing it again over itself changes
    nothing, whatever lies under it (the page hint, c706.ui.pagehint)."""
    surf.fill_rect(x + 4, y, w - 8, h, c)
    surf.fill_rect(x + 2, y + 1, w - 4, h - 2, c)
    surf.fill_rect(x + 1, y + 2, w - 2, h - 4, c)
    surf.fill_rect(x, y + 4, w, h - 8, c)


def button(surf, font, label, x, y, w, h, bg, fg):
    round_rect(surf, x, y, w, h, 8, bg)
    tw = font.measure(label)
    surf.text(font, label, x + (w - tw) // 2, y + (h - font.height) // 2, fg)


def layout_thumb(surf, rows, x, y, w, h, c, bg):
    """Miniature of a layout grid (rows: tuple of cells per row)."""
    surf.fill_rect(x, y, w, h, c)
    n = len(rows)
    for ri in range(n):
        y0 = y + 2 + (h - 2) * ri // n
        y1 = y + 2 + (h - 2) * (ri + 1) // n - 2
        k = rows[ri]
        for ci in range(k):
            x0 = x + 2 + (w - 2) * ci // k
            x1 = x + 2 + (w - 2) * (ci + 1) // k - 2
            surf.fill_rect(x0, y0, x1 - x0, y1 - y0, bg)
