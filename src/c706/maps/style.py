# SPDX-License-Identifier: GPL-3.0-or-later
"""Map styles: colour and width per class name, day and night themes.

The pack lists its class names in draw order (pack.classes); table() turns
them into the byte table c7map.render takes (8 bytes per class, see
core/c7map.h), with line widths interpolated for the display zoom.
Unknown class names draw as thin grey lines/areas.
"""

import struct

from c706.compat import const

try:
    from c706.ui import palette as _palette    # overlay colours per colour-vision palette
except ImportError:
    _palette = None


def rgb565(r, g, b):
    return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)


def _hex(h):
    return rgb565((h >> 16) & 0xFF, (h >> 8) & 0xFF, h & 0xFF)


# name: (min display zoom, width anchors [(zoom, px)], casing extra px (total
#        casing width = width + 2 * extra), casing min zoom)
# Overview density (decision 261230-090000-113): at the 1 km scale bar and
# wider (zoom 13 and below) residential streets, tracks and streams are not
# drawn, and cycleways only from zoom 13 (thin there); the renderer skips a
# hidden class's groups by length, so this also makes those views cheaper.
SHAPES = {
    "land_residential": (11, None, 0, 0),
    "land_industrial": (12, None, 0, 0),
    "land_farm": (13, None, 0, 0),
    "green": (11, None, 0, 0),
    "wood": (8, None, 0, 0),
    "water": (8, None, 0, 0),
    "building": (15, None, 0, 0),
    "coastline": (8, ((8, 1.0), (14, 1.5), (18, 2.0)), 0, 0),
    "stream": (14, ((14, 0.6), (15, 1.0), (18, 2.0)), 0, 0),
    "river": (8, ((8, 0.75), (12, 1.5), (15, 3.0), (18, 6.0)), 0, 0),
    "track": (14, ((14, 0.75), (16, 1.5), (18, 2.5)), 0, 0),
    "path": (14, ((14, 0.75), (16, 1.25), (18, 2.0)), 0, 0),
    "railway": (8, ((8, 0.75), (13, 1.5), (18, 3.0)), 0, 0),
    "cycleway": (13, ((13, 0.75), (14, 1.5), (16, 2.25), (18, 3.5)), 0, 0),
    # day legibility in sun (UX review M5, decision 26): casings 1 px a side
    # from z14, minor roads 3 px at z15
    "service": (15, ((15, 1.5), (18, 3.5)), 1.0, 15),
    "minor": (14, ((14, 2.0), (15, 3.0), (18, 6.0)), 1.0, 14),
    "tertiary": (11, ((11, 1.0), (13, 1.75), (15, 3.5), (18, 7.0)), 1.0, 14),
    "secondary": (11, ((11, 1.0), (13, 2.0), (15, 4.0), (18, 8.0)), 1.0, 14),
    "primary": (8, ((8, 1.0), (12, 2.25), (15, 4.5), (18, 9.0)), 1.0, 14),
    "trunk": (8, ((8, 1.25), (12, 2.5), (15, 5.0), (18, 10.0)), 1.0, 14),
    "motorway": (8, ((8, 1.5), (12, 3.0), (15, 5.0), (18, 10.0)), 1.0, 14),
}

# name: (fill, casing)
# Day: dark casings (#6E6A62, 4.5:1 on the background) and a paler residential
# fill so white roads read in sun on the transflective panel; the ridden track
# is dark blue-grey and the position arrow black with a white edge, so neither
# shares a hue with the blue cycleways or the magenta route.
DAY = {
    "background": 0xEEEBE4,
    "land_residential": (0xEAE7E0, 0), "land_industrial": (0xE8DADE, 0),
    "land_farm": (0xF0EAD4, 0), "green": (0xCDEBB0, 0), "wood": (0xADD19E, 0),
    "water": (0xAAD3DF, 0), "building": (0xD9D0C9, 0),
    "coastline": (0x6A9FC0, 0), "stream": (0x7FB2D0, 0), "river": (0x7FB2D0, 0),
    "track": (0x9A6A30, 0), "path": (0xC8604A, 0), "railway": (0x7A7A7A, 0),
    "cycleway": (0x1E5AE0, 0),
    "service": (0xFFFFFF, 0x6E6A62), "minor": (0xFFFFFF, 0x6E6A62),
    "tertiary": (0xFFFCE6, 0x6E6A62), "secondary": (0xF7DC8C, 0x7A5E28),
    "primary": (0xF4B46C, 0x7A4E24), "trunk": (0xE8907C, 0x7A3A30),
    "motorway": (0xDC6E7E, 0x702838),
    "route": 0xC020A0, "track_line": 0x37474F, "arrow": 0x000000, "arrow_edge": 0xFFFFFF,
    "default": (0x909090, 0),
    # labels (c706.maps.labels): text over a halo of the background colour
    "label_halo": 0xEEEBE4, "label_road": 0x2E2C28, "label_place": 0x1A1A1A,
    "label_minor": 0x4A4740, "label_water": 0x1F5A94, "label_peak": 0x6B4A1E,
    "label_mark": 0x8A1070, "label_ref": 0x1A1A1A, "ref_fill": 0xFFFFFF, "ref_edge": 0x6E6A62,
    "poi_water": 0x1F6FC0, "poi_toilets": 0x5A6470, "poi_bike": 0x2E7D32,
    "poi_food": 0x9A5A1C, "poi_symbol": 0xFFFFFF, "poi_edge": 0xFFFFFF, "poi_user": 0x6A2CA0,
}

NIGHT = {
    "background": 0x1C1E22,
    "land_residential": (0x25272C, 0), "land_industrial": (0x2B262A, 0),
    "land_farm": (0x222420, 0), "green": (0x1F2D22, 0), "wood": (0x1A3320, 0),
    "water": (0x1F3A55, 0), "building": (0x34363C, 0),
    "coastline": (0x4A7AB0, 0), "stream": (0x2A5070, 0), "river": (0x2F5F8C, 0),
    "track": (0x806040, 0), "path": (0x905048, 0), "railway": (0x6A6A6A, 0),
    "cycleway": (0x4A80FF, 0),
    "service": (0x4A4C52, 0), "minor": (0x5E6168, 0), "tertiary": (0x7C7E84, 0),
    "secondary": (0xA08A50, 0), "primary": (0xB07A40, 0), "trunk": (0xB06050, 0),
    "motorway": (0xB04A5A, 0),
    "route": 0xE050D0, "track_line": 0x42A5F5, "arrow": 0xFFC400, "arrow_edge": 0x000000,
    "default": (0x707070, 0),
    "label_halo": 0x1C1E22, "label_road": 0xE0E0E0, "label_place": 0xF2F2F2,
    "label_minor": 0xB8B8B8, "label_water": 0x8CBCF0, "label_peak": 0xD8B47C,
    "label_mark": 0xF08CE0, "label_ref": 0xF2F2F2, "ref_fill": 0x3A3C42, "ref_edge": 0x9A9CA2,
    "poi_water": 0x2F7FD0, "poi_toilets": 0x6A7480, "poi_bike": 0x3E8D42,
    "poi_food": 0xA86A2C, "poi_symbol": 0xFFFFFF, "poi_edge": 0x1C1E22, "poi_user": 0x8A4CC0,
}

THEMES = {"day": DAY, "night": NIGHT}

_W_MAX = const(255)


def _width(anchors, z):
    if z <= anchors[0][0]:
        return anchors[0][1]
    i = 1
    while i < len(anchors):
        z1, w1 = anchors[i]
        if z <= z1:
            z0, w0 = anchors[i - 1]
            return w0 + (w1 - w0) * (z - z0) / (z1 - z0)
        i += 1
    return anchors[-1][1]


def _eighths(px):
    v = int(px * 8 + 0.5)
    if v < 1:
        v = 1
    if v > _W_MAX:
        v = _W_MAX
    return v


def colour(theme, key):
    """RGB565 of a theme key such as 'background', 'route', 'arrow'.

    The overlays (route, track_line, arrow, arrow_edge) come from the
    colour-vision palette (c706.ui.palette.MAP; the entries above are its
    standard values), so a palette change shows on the next frame."""
    v = _palette.map_colour(theme, key) if _palette is not None else None
    if v is None:
        v = THEMES.get(theme, DAY)[key]
    return _hex(v)


def is_area(name):
    """True for an area class (land use, water and the sea, buildings)."""
    shape = SHAPES.get(name)
    return shape is not None and shape[1] is None


def table(classes, zoom, theme="day", layer=None):
    """Style table bytes for the class names of a pack at display zoom `zoom`.
    layer: None for every class, "areas" for the area classes only, "lines"
    for every other class (several packs in one view, decision
    261230-230000-191: the areas of all of them first, then the lines)."""
    th = THEMES.get(theme, DAY)
    out = bytearray(8 * len(classes))
    i = 0
    for name in classes:
        if layer is not None and (layer == "areas") != is_area(name):
            i += 1                     # hidden in this layer: width 0
            continue
        shape = SHAPES.get(name)
        cols = th.get(name) or th["default"]
        fill = _hex(cols[0])
        cas = _hex(cols[1]) if cols[1] else 0
        w = 0
        cw = 0
        if shape is None:
            w = 8
        elif zoom >= shape[0]:
            if shape[1] is None:
                w = 8                  # areas: any non-zero width means "draw"
            else:
                wpx = _width(shape[1], zoom)
                w = _eighths(wpx)
                if cols[1] and shape[2] and zoom >= shape[3]:
                    cw = _eighths(wpx + 2 * shape[2])
        struct.pack_into("<HHBBBB", out, 8 * i, fill, cas, w, cw, 0, 0)
        i += 1
    return bytes(out)
