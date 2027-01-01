# SPDX-License-Identifier: GPL-3.0-or-later
"""Colour themes.

The C706 panel is probably transflective (the owner's belief, untested;
docs/hardware/c706.md "Open questions"): in sunlight the backlight contributes little
and the reflective layer shows the image, so the day theme is black on white
with saturated colours only where they carry meaning (zones, ride state).
The night theme inverts to white on black with a dimmer chrome.

Zone colours (decision 26, superseding the colours of 261227-231740-13): the
conventional Garmin / TrainingPeaks hues on a lightness ramp, so that
neighbouring zones, and any two zones, stay apart for protan, deutan and
tritan colour vision (CIE76 dE >= 20 in the Machado 2009 simulation, after
RGB565 quantisation; tests/test_ui_zones.py). L* power Z1..Z7: 83 46 74 89 60
38 24; HR Z1..Z5: 83 46 74 60 38. Text on a zone colour (solid cells, badges)
is black or white, whichever reaches at least 4.5:1 (WCAG). A graph is drawn
twice: a fill in the zone colour blended towards the cell background (so digits
stay readable on top of it) and a 2 px line in the full zone colour.

Colours that carry meaning (zones, ok / warn / bad / rec, the GNSS signal
scale, accent, the plain graph colour) come from c706.ui.palette, per
colour-vision palette (decision 261228-130854-30); this module holds the
neutral chrome (backgrounds, text, dividers). get(name, palette) builds one
Theme per (theme, palette) and keeps it.
"""

from array import array

from c706.ui import palette as PAL


def rgb(r, g, b):
    return ((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3)


def split(c):
    return ((c >> 8) & 0xF8) | ((c >> 13) & 7), ((c >> 3) & 0xFC) | ((c >> 9) & 3), \
        ((c << 3) & 0xF8) | ((c >> 2) & 7)


def blend(c, bg, amount):
    """Mix colour c towards bg; amount 0.0 = c, 1.0 = bg."""
    r1, g1, b1 = split(c)
    r2, g2, b2 = split(bg)
    a = amount
    return rgb(int(r1 + (r2 - r1) * a + 0.5), int(g1 + (g2 - g1) * a + 0.5),
               int(b1 + (b2 - b1) * a + 0.5))


def luminance(c):
    r, g, b = split(c)
    return (r * 299 + g * 587 + b * 114) // 1000


def ink_for(c, dark=0, light=0xFFFF):
    """A readable text colour on background c."""
    return dark if luminance(c) >= 140 else light


WHITE = 0xFFFF
BLACK = 0x0000

# zone colours of the standard palette (index = zone; 0 = no data / rest /
# coasting); every palette's are in c706.ui.palette.ZONES
ZONE_RGB = {"hr": PAL.ZONES["standard"]["hr"], "power": PAL.ZONES["standard"]["power"]}
PLAIN_RGB = PAL.ZONES["standard"]["plain"]   # channels without a zone model (speed graph ...)


def _lin(v):
    v = v / 255.0
    return v / 12.92 if v <= 0.04045 else ((v + 0.055) / 1.055) ** 2.4


def rel_luminance(c):
    """WCAG relative luminance of an RGB565 colour."""
    r, g, b = split(c)
    return 0.2126 * _lin(r) + 0.7152 * _lin(g) + 0.0722 * _lin(b)


def contrast(a, b):
    """WCAG contrast ratio of two RGB565 colours."""
    la = rel_luminance(a)
    lb = rel_luminance(b)
    if la < lb:
        la, lb = lb, la
    return (la + 0.05) / (lb + 0.05)


def zone_palette(kind, palette="standard"):
    """array('H') of RGB565 zone colours, index = zone."""
    lst = PAL.zone_rgb(kind, palette)
    return array("H", [rgb(c[0], c[1], c[2]) for c in lst])


def zone_inks(kind, palette="standard"):
    """Black or white per zone colour, whichever contrasts more."""
    return array("H", [BLACK if contrast(c, BLACK) >= contrast(c, WHITE) else WHITE
                       for c in zone_palette(kind, palette)])


class Theme:
    def __init__(self, name, palette, values):
        self.name = name
        self.palette = palette
        for k in values:
            setattr(self, k, values[k])
        self._fill = {}
        self._line = {}
        self._ink = {}
        self._sys = None

    def system_colours(self):
        """GNSS constellation colours (array('H'), index = SYS_*)."""
        p = self._sys
        if p is None:
            lst = PAL.system_rgb(self.name, self.palette)
            p = array("H", [rgb(c[0], c[1], c[2]) for c in lst])
            self._sys = p
        return p

    def zone_line(self, kind):
        """Full zone colours (array('H'), index = zone)."""
        p = self._line.get(kind)
        if p is None:
            p = zone_palette(kind, self.palette)
            self._line[kind] = p
        return p

    def zone_fill(self, kind):
        """Zone colours blended towards the background, for graph fills."""
        p = self._fill.get(kind)
        if p is None:
            src = zone_palette(kind, self.palette)
            p = array("H", [blend(c, self.bg, self.graph_tint) for c in src])
            self._fill[kind] = p
        return p

    def zone_ink(self, kind):
        """Text colour per zone for solid cells and badges."""
        p = self._ink.get(kind)
        if p is None:
            p = zone_inks(kind, self.palette)
            self._ink[kind] = p
        return p


# neutral chrome per theme (r, g, b); the palette adds ok, warn, bad, rec,
# fair, accent, plain_graph (and the high-contrast palette overrides some of
# these)
CHROME = {
    "day": {
        "bg": (255, 255, 255),
        "fg": (0, 0, 0),
        "muted": (72, 72, 72),        # captions, units
        "faint": (150, 150, 150),     # stale values, hints
        "divider": (160, 160, 160),
        "bar_bg": (0, 0, 0),
        "bar_fg": (255, 255, 255),
        "bar_muted": (150, 150, 150),
        "title_bg": (232, 232, 232),
        "accent_fg": (255, 255, 255),
        "popup_bg": (255, 255, 255),
        "popup_fg": (0, 0, 0),
        "popup_edge": (0, 0, 0),
        "button_bg": (225, 225, 225),
        "banner_bg": (0, 0, 0),
        "banner_fg": (255, 255, 255),
        "map_bg": (242, 239, 233),
        "qr_dark": (0, 0, 0),         # QR codes: dark on light in every theme
        "qr_light": (255, 255, 255),
        "graph_tint": 0.62,
    },
    "night": {
        "bg": (0, 0, 0),
        "fg": (255, 255, 255),
        "muted": (165, 165, 165),
        "faint": (100, 100, 100),
        "divider": (70, 70, 70),
        "bar_bg": (24, 24, 24),
        "bar_fg": (255, 255, 255),
        "bar_muted": (130, 130, 130),
        "title_bg": (32, 32, 32),
        "accent_fg": (255, 255, 255),
        "popup_bg": (28, 28, 28),
        "popup_fg": (255, 255, 255),
        "popup_edge": (200, 200, 200),
        "button_bg": (60, 60, 60),
        "banner_bg": (48, 48, 48),    # dark: no white flash at night (review L2)
        "banner_fg": (255, 255, 255),
        "map_bg": (20, 24, 30),
        "qr_dark": (0, 0, 0),
        "qr_light": (255, 255, 255),
        "graph_tint": 0.55,
    },
}


def build(name, palette="standard"):
    """A new Theme for "day" / "night" in a palette."""
    name = "night" if name == "night" else "day"
    vals = {}
    src = CHROME[name]
    for k in src:
        vals[k] = src[k]
    over = PAL.theme_colours(name, palette)
    for k in over:
        vals[k] = over[k]
    for k in vals:
        v = vals[k]
        if isinstance(v, tuple):
            vals[k] = rgb(v[0], v[1], v[2])
    return Theme(name, PAL.valid(palette), vals)


DAY = build("day")
NIGHT = build("night")
THEMES = {"day": DAY, "night": NIGHT}
_BUILT = {"day:standard": DAY, "night:standard": NIGHT}


def get(name, palette=None):
    """The theme "day" / "night" (others: day) in a palette (default: the
    current one, c706.ui.palette.select)."""
    if name != "night":
        name = "day"
    p = PAL.valid(palette) if palette is not None else PAL.current()
    key = name + ":" + p
    th = _BUILT.get(key)
    if th is None:
        th = build(name, p)
        _BUILT[key] = th
    return th
