# SPDX-License-Identifier: GPL-3.0-or-later
"""Named field layouts for the 320x480 portrait screen below the status bar.

A layout is a tuple of rows; each entry is the number of cells in that row (1
or 2). Rows share the content height equally (the last row takes the
remainder); in a two-cell row the right cell takes the odd pixel. Interior
boundaries leave a 1 px divider that the page paints in the theme's divider
colour, so a cell rectangle never includes a divider.

Names follow docs/design/architecture.md ("Page and field configuration").
"""

SCREEN_W = 320
SCREEN_H = 480
STATUS_H = 32                       # status bar height
CONTENT_Y = STATUS_H
CONTENT_H = SCREEN_H - STATUS_H     # 448

LAYOUTS = {
    "1": (1,),
    "2": (1, 1),
    "3": (1, 1, 1),
    "3t": (1, 2),
    "4": (2, 2),
    "5": (1, 2, 2),
    "6": (2, 2, 2),
    "7": (1, 2, 2, 2),
    "8": (2, 2, 2, 2),
    "10": (2, 2, 2, 2, 2),
}

ORDER = ("1", "2", "3", "3t", "4", "5", "6", "7", "8", "10")

LABELS = {
    "1": "1 field",
    "2": "2 fields",
    "3": "3 fields",
    "3t": "3 fields, 1 wide",
    "4": "4 fields, 2x2",
    "5": "5 fields, 1 wide",
    "6": "6 fields, 2x3",
    "7": "7 fields, 1 wide",
    "8": "8 fields, 2x4",
    "10": "10 fields, 2x5",
}

# map pages: fields in a strip under the map
MAP_FIELDS_MAX = 4
MAP_STRIP_ROW_H = 96       # one row of 1..3 fields
MAP_STRIP_ROW2_H = 80      # each of two rows for 4 fields


def count(name):
    """Number of cells of a layout (0 for an unknown name)."""
    rows = LAYOUTS.get(name)
    if rows is None:
        return 0
    n = 0
    for r in rows:
        n += r
    return n


def _split(start, length, parts):
    """Boundaries splitting [start, start+length) into equal parts, remainder last."""
    step = length // parts
    out = []
    for i in range(parts):
        out.append(start + i * step)
    out.append(start + length)
    return out


def cells(name, x=0, y=CONTENT_Y, w=SCREEN_W, h=CONTENT_H):
    """Cell rectangles (x, y, w, h) of a layout, in reading order."""
    rows = LAYOUTS.get(name)
    if rows is None:
        rows = LAYOUTS["6"]
    return grid(rows, x, y, w, h)


def grid(rows, x, y, w, h):
    ys = _split(y, h, len(rows))
    out = []
    for ri in range(len(rows)):
        y0 = ys[ri]
        y1 = ys[ri + 1]
        if ri < len(rows) - 1:
            y1 -= 1                     # divider row
        n = rows[ri]
        # the right cell takes the odd pixel: split from the right
        xs = []
        step = w // n
        for ci in range(n):
            xs.append(x + w - (n - ci) * step)
        xs[0] = x
        xs.append(x + w)
        for ci in range(n):
            x0 = xs[ci]
            x1 = xs[ci + 1]
            if ci < n - 1:
                x1 -= 1                 # divider column
            out.append((x0, y0, x1 - x0, y1 - y0))
    return out


def dividers(name, x=0, y=CONTENT_Y, w=SCREEN_W, h=CONTENT_H):
    """Divider lines of a layout as (x, y, w, h) rectangles 1 px thick."""
    rows = LAYOUTS.get(name)
    if rows is None:
        rows = LAYOUTS["6"]
    return grid_dividers(rows, x, y, w, h)


def grid_dividers(rows, x, y, w, h):
    out = []
    ys = _split(y, h, len(rows))
    for ri in range(len(rows)):
        y0 = ys[ri]
        y1 = ys[ri + 1]
        if ri < len(rows) - 1:
            out.append((x, y1 - 1, w, 1))
            y1 -= 1
        n = rows[ri]
        step = w // n
        for ci in range(1, n):
            bx = x + w - (n - ci) * step
            out.append((bx - 1, y0, 1, y1 - y0))
    return out


def map_rows(nfields):
    """Rows of the field strip of a map page."""
    if nfields <= 0:
        return ()
    if nfields <= 3:
        return (nfields,)
    return (2, 2)


def map_split(nfields, y=CONTENT_Y, h=CONTENT_H):
    """(map_rect, strip_rect or None) for a map page with nfields fields."""
    if nfields <= 0:
        return (0, y, SCREEN_W, h), None
    sh = MAP_STRIP_ROW_H if nfields <= 3 else 2 * MAP_STRIP_ROW2_H
    my = y
    mh = h - sh - 1
    return (0, my, SCREEN_W, mh), (0, y + h - sh, SCREEN_W, sh)


def map_cells(nfields, y=CONTENT_Y, h=CONTENT_H):
    _, strip = map_split(nfields, y, h)
    if strip is None:
        return []
    rows = map_rows(nfields)
    return grid(rows, strip[0], strip[1], strip[2], strip[3])
