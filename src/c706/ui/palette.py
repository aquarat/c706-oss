# SPDX-License-Identifier: GPL-3.0-or-later
"""Colour palettes: every colour that carries meaning, per colour-vision type.

Decision 261228-130854-30 (extends 261228-110637-26, zone colours on a
lightness ramp). The setting `palette` (Display > Colour vision) picks one of
NAMES; it applies at once (App.set_setting -> select(), theme.get(), restyle).

  standard     the zone hues riders know (grey, blue, green, yellow, orange,
               red, purple) on a lightness ramp (decision 26)
  redgreen     for deuteranopia and protanopia (red-green, the most common):
               zones on the blue-orange axis that both keep, plus lightness;
               ok = blue, warn = amber, bad = vermilion; the route cyan by day
               and amber at night, the ridden track grey
  blueyellow   for tritanopia (blue-yellow): zones on the teal-red axis that
               tritan vision keeps, plus lightness; the route pink at night
               against a light grey track
  contrast     high contrast for sunlight: black captions and dividers on the
               day theme, white on the night theme, deeper semantic colours,
               stronger graph fills; standard zone colours

What lives here (all (r, g, b) tuples, map colours 0xRRGGBB):
  ZONES[palette][kind]       zone colours, index = zone (0 = rest / no data);
                             kind "hr", "power", or "plain" (one colour for
                             graphs without a zone model: speed, cadence, alt)
  SEMANTIC[palette][theme]   ok (GNSS fix, toggles, "back" / resume banners),
                             warn (pause pill and frame, lap banners, power
                             icon), bad (lost sensor stroke, low battery,
                             alerts, danger buttons), rec (recording dot,
                             heart icon), fair (GNSS signal between warn and
                             ok), accent (selection, buttons), plain_graph
  CHROME[palette][theme]     overrides of the neutral theme colours (only the
                             high-contrast palette has any)
  MAP[palette][theme]        route, track_line, arrow, arrow_edge (the map
                             overlays; the base map keeps c706.maps.style)
  grade_rgb(theme, palette)  climb grade bands (route profile, climb fields):
                             power zones 3..7, then the flat grey
  SYSTEMS[palette][theme]    GNSS constellation colours of the GNSS page
                             (c706.ui.pages.gnss, decision 261231-195),
                             index = c706.devices.gnss SYS_* (0 unused):
                             GPS blue, GLONASS orange, Galileo teal, BeiDou
                             black (day) / white (night), QZSS magenta,
                             NavIC brown / lavender, SBAS grey; system_rgb()

Meaning never rests on hue alone: zones also step in lightness (>= 12 L*
between neighbours) and carry "Z4" badges, the status bar uses shapes (dot,
ring, struck ring, "PAUSED" pill, stroke over a lost sensor, bar under a low
one, a hole in the GNSS pin with a fix), banners say what happened in words,
GNSS signal is also the bar height, the route is wider than the track.
tests/test_ui_palette.py checks every palette under simulated colour-vision
deficiency (Machado 2009 in linear RGB, CIEDE2000; thresholds there).

Nothing here allocates after import except select(); theme.Theme caches the
RGB565 arrays per palette.
"""

NAMES = ("standard", "redgreen", "blueyellow", "contrast")
LABELS = (
    ("standard", "Standard"),
    ("redgreen", "Red-green (deutan, protan)"),
    ("blueyellow", "Blue-yellow (tritan)"),
    ("contrast", "High contrast"),
)
# the colour-vision types each palette is built for (tests simulate these)
TARGETS = {
    "standard": ("normal", "protan", "deutan", "tritan"),
    "redgreen": ("normal", "protan", "deutan"),
    "blueyellow": ("normal", "tritan"),
    "contrast": ("normal",),
}

_REST = (70, 70, 70)
_GREY = (205, 205, 205)

# standard (decision 261228-110637-26): L* power Z1..Z7 83 46 74 89 60 38 24
_S_BLUE = (0, 105, 215)
_S_GREEN = (110, 200, 110)
_S_YELLOW = (255, 220, 50)
_S_ORANGE = (230, 110, 0)
_S_RED = (178, 18, 30)
_S_PURPLE = (85, 28, 125)
# red-green: blue, sky, yellow, orange, rust, aubergine; L* 83 41 73 91 62 35 14
_RG_BLUE = (0, 90, 200)
_RG_SKY = (100, 185, 240)
_RG_YELLOW = (250, 230, 70)
_RG_ORANGE = (225, 120, 0)
_RG_RUST = (150, 50, 10)
_RG_DARK = (60, 20, 70)
# blue-yellow: teal, light teal, pale pink, pink, red, maroon; L* 83 42 65 86 64 40 15
_BY_TEAL = (0, 110, 125)
_BY_LTEAL = (60, 175, 180)
_BY_PALE = (255, 200, 215)
_BY_PINK = (245, 110, 130)
_BY_RED = (185, 0, 40)
_BY_RED_HR = (205, 30, 60)
_BY_DARK = (80, 0, 30)

ZONES = {
    "standard": {
        "hr": (_REST, _GREY, _S_BLUE, _S_GREEN, _S_ORANGE, _S_RED),
        "power": (_REST, _GREY, _S_BLUE, _S_GREEN, _S_YELLOW, _S_ORANGE, _S_RED, _S_PURPLE),
        "plain": (_S_BLUE,),
    },
    "redgreen": {
        # HR: L* 83 41 73 91 35 (threshold yellow as power Z4: an orange Z4
        # would sit within 5 L* of the sky Z3 for deutans)
        "hr": (_REST, _GREY, _RG_BLUE, _RG_SKY, _RG_YELLOW, _RG_RUST),
        "power": (_REST, _GREY, _RG_BLUE, _RG_SKY, _RG_YELLOW, _RG_ORANGE, _RG_RUST, _RG_DARK),
        "plain": (_RG_BLUE,),
    },
    "blueyellow": {
        # HR: L* 83 42 65 46 15 (teal, light teal, red, maroon)
        "hr": (_REST, _GREY, _BY_TEAL, _BY_LTEAL, _BY_RED_HR, _BY_DARK),
        "power": (_REST, _GREY, _BY_TEAL, _BY_LTEAL, _BY_PALE, _BY_PINK, _BY_RED, _BY_DARK),
        "plain": (_BY_TEAL,),
    },
    "contrast": {
        "hr": (_REST, _GREY, _S_BLUE, _S_GREEN, _S_ORANGE, _S_RED),
        "power": (_REST, _GREY, _S_BLUE, _S_GREEN, _S_YELLOW, _S_ORANGE, _S_RED, _S_PURPLE),
        "plain": ((0, 70, 170),),
    },
}

SEMANTIC = {
    "standard": {
        "day": {"ok": (0, 150, 70), "warn": (230, 140, 0), "bad": (210, 30, 30),
                "rec": (220, 20, 20), "fair": (120, 155, 0), "accent": (0, 84, 190),
                "plain_graph": (0, 84, 190)},
        "night": {"ok": (40, 200, 100), "warn": (255, 170, 30), "bad": (255, 70, 60),
                  "rec": (255, 50, 50), "fair": (200, 220, 40), "accent": (0, 100, 215),
                  "plain_graph": (60, 150, 255)},
    },
    "redgreen": {
        "day": {"ok": (0, 114, 178), "warn": (240, 165, 0), "bad": (200, 60, 0),
                "rec": (200, 60, 0), "fair": (86, 180, 233), "accent": (0, 84, 190),
                "plain_graph": (0, 84, 190)},
        "night": {"ok": (90, 170, 255), "warn": (255, 200, 60), "bad": (220, 60, 20),
                  "rec": (220, 60, 20), "fair": (170, 220, 255), "accent": (0, 100, 215),
                  "plain_graph": (90, 170, 255)},
    },
    "blueyellow": {
        "day": {"ok": (0, 140, 140), "warn": (235, 120, 150), "bad": (190, 0, 30),
                "rec": (190, 0, 30), "fair": (120, 200, 200), "accent": (0, 84, 190),
                "plain_graph": (0, 110, 125)},
        "night": {"ok": (40, 210, 210), "warn": (255, 150, 180), "bad": (255, 60, 70),
                  "rec": (255, 60, 70), "fair": (160, 230, 230), "accent": (0, 100, 215),
                  "plain_graph": (40, 210, 210)},
    },
    "contrast": {
        "day": {"ok": (0, 120, 50), "warn": (230, 140, 0), "bad": (190, 0, 0),
                "rec": (200, 0, 0), "fair": (100, 130, 0), "accent": (0, 60, 160),
                "plain_graph": (0, 70, 170)},
        "night": {"ok": (60, 230, 120), "warn": (255, 190, 40), "bad": (255, 90, 80),
                  "rec": (255, 80, 80), "fair": (220, 240, 60), "accent": (0, 110, 230),
                  "plain_graph": (100, 180, 255)},
    },
}

CHROME = {
    "contrast": {
        "day": {"muted": (0, 0, 0), "faint": (110, 110, 110), "divider": (0, 0, 0),
                "bar_muted": (175, 175, 175), "graph_tint": 0.45},
        "night": {"muted": (255, 255, 255), "faint": (140, 140, 140),
                  "divider": (200, 200, 200), "bar_muted": (175, 175, 175),
                  "graph_tint": 0.4},
    },
}

MAP = {
    "standard": {
        "day": {"route": 0xC020A0, "track_line": 0x37474F, "arrow": 0x000000, "arrow_edge": 0xFFFFFF},
        "night": {"route": 0xE050D0, "track_line": 0x42A5F5, "arrow": 0xFFC400, "arrow_edge": 0x000000},
    },
    "redgreen": {
        "day": {"route": 0x00A0C0, "track_line": 0x37474F, "arrow": 0x000000, "arrow_edge": 0xFFFFFF},
        "night": {"route": 0xFFB000, "track_line": 0xD0D0D0, "arrow": 0xFFC400, "arrow_edge": 0x000000},
    },
    "blueyellow": {
        "day": {"route": 0xC020A0, "track_line": 0x37474F, "arrow": 0x000000, "arrow_edge": 0xFFFFFF},
        "night": {"route": 0xFF5080, "track_line": 0xE0E0E0, "arrow": 0xFFC400, "arrow_edge": 0x000000},
    },
    "contrast": {
        "day": {"route": 0xD00060, "track_line": 0x202020, "arrow": 0x000000, "arrow_edge": 0xFFFFFF},
        "night": {"route": 0xFFB000, "track_line": 0xF0F0F0, "arrow": 0xFFC400, "arrow_edge": 0x000000},
    },
}

# GNSS constellations (decision 261231-195), index = SYS_*: unused, GPS,
# GLONASS, Galileo, BeiDou, QZSS, NavIC, SBAS. GPS, GLONASS, Galileo and BeiDou
# (the four seen outside Asia) stay >= 15 dE00 apart under normal, protan,
# deutan and tritan simulation and >= 3:1 on the background, so the standard
# set serves the red-green and blue-yellow palettes too; the page also gives
# every system its own mark shape and letter (tests/test_ui_palette.py).
SYSTEMS = {
    "standard": {
        "day": ((0, 0, 0), (0, 60, 150), (170, 90, 0), (0, 140, 120), (30, 30, 30),
                (150, 40, 120), (110, 60, 30), (120, 120, 120)),
        "night": ((0, 0, 0), (40, 120, 230), (255, 165, 40), (20, 200, 170), (240, 240, 240),
                  (255, 120, 170), (200, 150, 255), (150, 150, 150)),
    },
    "contrast": {
        "day": ((0, 0, 0), (0, 50, 140), (150, 75, 0), (0, 110, 95), (0, 0, 0),
                (130, 20, 100), (90, 45, 20), (90, 90, 90)),
        "night": ((0, 0, 0), (90, 160, 255), (255, 180, 60), (60, 225, 200), (255, 255, 255),
                  (255, 140, 190), (215, 175, 255), (180, 180, 180)),
    },
}

# climb grade bands (< 3, 3-6, 6-9, 9-12, >= 12 %) for the route profile and
# climb fields: power zones 3..7 of the palette, the same lightness ramp; at
# night the darkest band of the standard ramps is lifted so it shows on black.
# "flat" is descents and the parts outside climbs.
GRADE_NIGHT_TOP = (150, 60, 200)
GRADE_FLAT = {"day": (185, 185, 185), "night": (110, 110, 110)}

_current = "standard"


def grade_rgb(theme, name=None):
    """((r, g, b) x 5) of the climb grade bands, then the flat grey, in the
    current palette (or name)."""
    p = valid(name if name is not None else _current)
    z = ZONES[p]["power"]
    out = [z[3], z[4], z[5], z[6], z[7]]
    if theme == "night" and p in ("standard", "contrast"):
        out[4] = GRADE_NIGHT_TOP
    out.append(GRADE_FLAT["night" if theme == "night" else "day"])
    return tuple(out)


def system_rgb(theme, name=None):
    """((r, g, b) x 8) constellation colours, index = SYS_*, in the current
    palette (or name); palettes without their own set use the standard one."""
    p = valid(name if name is not None else _current)
    return SYSTEMS.get(p, SYSTEMS["standard"])["night" if theme == "night" else "day"]


def valid(name):
    """name when it is a known palette, else "standard"."""
    return name if name in ZONES else "standard"


def current():
    return _current


def select(name):
    """Make name the palette of the map overlays and of theme.get() without a
    palette; True when it changed."""
    global _current
    name = valid(name)
    changed = name != _current
    _current = name
    return changed


def zone_rgb(kind, name="standard"):
    """Zone colours of a palette, index = zone; kinds without a zone model
    (None, "speed", ...) get the one "plain" colour."""
    z = ZONES[valid(name)]
    return z.get(kind) or z["plain"]


def theme_colours(theme, name="standard"):
    """{attribute: value} the palette sets on a theme ("day" or "night"):
    the semantic colours and any chrome overrides."""
    p = valid(name)
    t = "night" if theme == "night" else "day"
    out = {}
    src = SEMANTIC[p][t]
    for k in src:
        out[k] = src[k]
    ch = CHROME.get(p)
    if ch is not None:
        src = ch[t]
        for k in src:
            out[k] = src[k]
    return out


def map_colour(theme, key, name=None):
    """0xRRGGBB of a map overlay key (route, track_line, arrow, arrow_edge)
    in the current palette (or name), None for keys the palette leaves to the
    map style."""
    p = valid(name if name is not None else _current)
    return MAP[p]["night" if theme == "night" else "day"].get(key)
