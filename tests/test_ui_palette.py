# SPDX-License-Identifier: GPL-3.0-or-later
"""Colour-vision palettes (c706.ui.palette, decision 261228-130854-30).

Each palette is checked under the colour vision it is built for
(palette.TARGETS), simulated with the Machado, Oliveira and Fernandes 2009
matrices (severity 1.0) applied in linear RGB to the RGB565-quantised
colours, and compared in CIELAB with CIEDE2000:

  zones      neighbours (zone 0..n) dE00 >= 15 and any two zones >= 15 in
             the colour-vision palettes; the standard palette >= 11 (its
             weakest pair, HR Z2 green / Z3 orange under deuteranopia, is 12.0:
             the reason the red-green palette exists). Neighbours also differ
             by >= 12 L* under every simulation (lightness, not hue, orders
             the zones), and the ink on every zone reaches 4.5:1.
  semantic   ok / warn / bad pairwise dE00 >= 15; black text on warn (the
             PAUSED pill) >= 4.5:1; status-bar icons (ok, warn, bad, rec) on
             the bar >= 3:1 (WCAG 1.4.11 for graphics); white on accent
             >= 4.5:1; the plain graph colour on the background >= 3:1.
  map        route against the ridden track dE00 >= 20, both against every
             base map colour drawn under them >= 8 (thin paths included).

dE00 2.3 is a just-noticeable difference side by side; zone colours are
recognised one at a time at a glance in changing light, so the thresholds
ask for several times that.
"""

import itertools
import math
import os
import re

import pytest

import test_ui_helpers as H
from c706 import config
from c706.maps import style
from c706.ui import palette as PAL
from c706.ui import theme as T

MACHADO = {
    "normal": None,
    "protan": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216),
               (-0.003882, -0.048116, 1.051998)),
    "deutan": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413),
               (-0.011820, 0.042940, 0.968881)),
    "tritan": ((1.255528, -0.076749, -0.178779), (-0.078411, 0.930809, 0.147602),
               (0.004733, 0.691367, 0.303900)),
}

ZONE_DE = 15.0
ZONE_DE_STANDARD = 11.0
ZONE_DL = 12.0
SEM_DE = 15.0
ROUTE_TRACK_DE = 20.0
ROUTE_BASE_DE = 8.0


@pytest.fixture(autouse=True)
def standard_after():
    yield
    PAL.select("standard")


# ---------------------------------------------------------------- colour science

def q565(c):
    return T.split(T.rgb(c[0], c[1], c[2]))


def lab(c, mode="normal"):
    rgb = [T._lin(v) for v in q565(c)]
    m = MACHADO[mode]
    if m is not None:
        rgb = [max(0.0, min(1.0, sum(m[i][j] * rgb[j] for j in range(3)))) for i in range(3)]
    r, g, b = rgb
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t):
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    return (116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z)))


def de2000(l1, l2):
    """CIEDE2000 (Sharma, Wu, Dalal 2005)."""
    L1, a1, b1 = l1
    L2, a2, b2 = l2
    cb = (math.hypot(a1, b1) + math.hypot(a2, b2)) / 2
    g = 0.5 * (1 - math.sqrt(cb ** 7 / (cb ** 7 + 25 ** 7)))
    a1p = (1 + g) * a1
    a2p = (1 + g) * a2
    c1p = math.hypot(a1p, b1)
    c2p = math.hypot(a2p, b2)
    h1p = math.degrees(math.atan2(b1, a1p)) % 360 if c1p else 0.0
    h2p = math.degrees(math.atan2(b2, a2p)) % 360 if c2p else 0.0
    dlp = L2 - L1
    dcp = c2p - c1p
    if c1p * c2p == 0:
        dhp = 0.0
    else:
        dhp = h2p - h1p
        if dhp > 180:
            dhp -= 360
        elif dhp < -180:
            dhp += 360
    dHp = 2 * math.sqrt(c1p * c2p) * math.sin(math.radians(dhp / 2))
    lbp = (L1 + L2) / 2
    cbp = (c1p + c2p) / 2
    if c1p * c2p == 0:
        hbp = h1p + h2p
    elif abs(h1p - h2p) <= 180:
        hbp = (h1p + h2p) / 2
    elif h1p + h2p < 360:
        hbp = (h1p + h2p + 360) / 2
    else:
        hbp = (h1p + h2p - 360) / 2
    t = (1 - 0.17 * math.cos(math.radians(hbp - 30)) + 0.24 * math.cos(math.radians(2 * hbp))
         + 0.32 * math.cos(math.radians(3 * hbp + 6)) - 0.20 * math.cos(math.radians(4 * hbp - 63)))
    dth = 30 * math.exp(-(((hbp - 275) / 25) ** 2))
    rc = 2 * math.sqrt(cbp ** 7 / (cbp ** 7 + 25 ** 7))
    sl = 1 + 0.015 * (lbp - 50) ** 2 / math.sqrt(20 + (lbp - 50) ** 2)
    sc = 1 + 0.045 * cbp
    sh = 1 + 0.015 * cbp * t
    rt = -math.sin(math.radians(2 * dth)) * rc
    return math.sqrt((dlp / sl) ** 2 + (dcp / sc) ** 2 + (dHp / sh) ** 2
                     + rt * (dcp / sc) * (dHp / sh))


def de(c1, c2, mode="normal"):
    return de2000(lab(c1, mode), lab(c2, mode))


def hx(h):
    return ((h >> 16) & 255, (h >> 8) & 255, h & 255)


def contrast(c1, c2):
    return T.contrast(T.rgb(*c1), T.rgb(*c2))


def test_de2000_reference_pairs():
    # Sharma, Wu, Dalal 2005, table 1: pairs 1, 7, 17
    assert de2000((50, 2.6772, -79.7751), (50, 0, -82.7485)) == pytest.approx(2.0425, abs=1e-4)
    assert de2000((50, 0, 0), (50, -1, 2)) == pytest.approx(2.3669, abs=1e-4)
    assert de2000((50, 2.5, 0), (73, 25, -18)) == pytest.approx(27.1492, abs=1e-4)


def test_simulation_matrices_keep_grey():
    for mode in ("protan", "deutan", "tritan"):
        for v in (0, 128, 255):
            l0 = lab((v, v, v))
            l1 = lab((v, v, v), mode)
            assert abs(l0[0] - l1[0]) < 1.0 and abs(l1[1]) < 2 and abs(l1[2]) < 2, (mode, v, l1)


# ---------------------------------------------------------------- zones

@pytest.mark.parametrize("name", PAL.NAMES)
@pytest.mark.parametrize("kind", ["hr", "power"])
def test_zones_apart_under_target_vision(name, kind):
    cols = PAL.zone_rgb(kind, name)
    assert len(cols) == (6 if kind == "hr" else 8)
    floor = ZONE_DE_STANDARD if name in ("standard", "contrast") else ZONE_DE
    for mode in PAL.TARGETS[name]:
        for i in range(len(cols) - 1):
            d = de(cols[i], cols[i + 1], mode)
            assert d >= floor, (name, kind, mode, i, round(d, 1))
        if name in ("redgreen", "blueyellow"):
            for i, j in itertools.combinations(range(1, len(cols)), 2):
                d = de(cols[i], cols[j], mode)
                assert d >= ZONE_DE, (name, kind, mode, i, j, round(d, 1))


@pytest.mark.parametrize("name", PAL.NAMES)
def test_zone_lightness_steps(name):
    """Under the palette's target vision (the standard and high-contrast
    palettes: normal vision; see the next test)."""
    modes = ("normal",) if name in ("standard", "contrast") else PAL.TARGETS[name]
    for kind in ("hr", "power"):
        cols = PAL.zone_rgb(kind, name)
        for mode in modes:
            ls = [lab(c, mode)[0] for c in cols]
            for z in range(1, len(cols) - 1):
                assert abs(ls[z] - ls[z + 1]) >= ZONE_DL, (name, kind, mode, z, [round(v) for v in ls])


def test_standard_semantic_colours_merge_for_protans():
    for theme in ("day", "night"):
        s = PAL.theme_colours(theme, "standard")
        assert de(s["ok"], s["warn"], "protan") < SEM_DE
        r = PAL.theme_colours(theme, "redgreen")
        assert de(r["ok"], r["warn"], "protan") >= SEM_DE


def test_standard_hr_ramp_flattens_for_deutans():
    """Machado's deutan simulation darkens green and lightens orange: HR Z3 and
    Z4 of the standard palette come within 9 L* (73 / 64). The red-green
    palette keeps its steps (above)."""
    cols = PAL.zone_rgb("hr", "standard")
    assert abs(lab(cols[3], "deutan")[0] - lab(cols[4], "deutan")[0]) < ZONE_DL
    cols = PAL.zone_rgb("hr", "redgreen")
    assert abs(lab(cols[3], "deutan")[0] - lab(cols[4], "deutan")[0]) >= ZONE_DL


def test_cvd_palettes_beat_standard_where_they_aim():
    def worst(name, mode, kind):
        cols = PAL.zone_rgb(kind, name)
        return min(de(cols[i], cols[i + 1], mode) for i in range(len(cols) - 1))
    for kind in ("hr", "power"):
        for mode in ("protan", "deutan"):
            assert worst("redgreen", mode, kind) > worst("standard", mode, kind) or \
                worst("redgreen", mode, kind) >= 20, (kind, mode)
        assert worst("blueyellow", "tritan", kind) >= ZONE_DE


@pytest.mark.parametrize("name", PAL.NAMES)
def test_ink_on_every_zone(name):
    for kind in ("hr", "power", None):
        pal = T.zone_palette(kind, name)
        ink = T.zone_inks(kind, name)
        for z in range(len(pal)):
            assert T.contrast(pal[z], ink[z]) >= 4.5, (name, kind, z)


def test_standard_palette_is_decision_26():
    assert PAL.zone_rgb("power") == ((70, 70, 70), (205, 205, 205), (0, 105, 215), (110, 200, 110),
                                     (255, 220, 50), (230, 110, 0), (178, 18, 30), (85, 28, 125))
    assert T.ZONE_RGB["hr"] == PAL.zone_rgb("hr")
    assert T.DAY.palette == "standard" and T.DAY.ok == T.rgb(0, 150, 70)
    assert T.NIGHT.warn == T.rgb(255, 170, 30)


# ---------------------------------------------------------------- semantic colours

@pytest.mark.parametrize("name", PAL.NAMES)
@pytest.mark.parametrize("theme", ["day", "night"])
def test_semantic_colours(name, theme):
    s = PAL.theme_colours(theme, name)
    chrome = T.CHROME[theme]
    for k in ("ok", "warn", "bad", "rec", "fair", "accent", "plain_graph"):
        assert k in s, k
    # the standard palette keeps the conventional green / amber / red, which
    # protans confuse (ok / warn dE00 8 by day, 7 at night): normal vision only;
    # the shapes in the status bar and the words in banners carry the meaning
    modes = ("normal",) if name == "standard" else PAL.TARGETS[name]
    for mode in modes:
        for a, b in (("ok", "warn"), ("ok", "bad"), ("warn", "bad")):
            d = de(s[a], s[b], mode)
            assert d >= SEM_DE, (name, theme, mode, a, b, round(d, 1))
        # the GNSS signal scale: bad < warn < fair < ok, neighbours apart
        for a, b in (("warn", "fair"), ("fair", "ok")):
            d = de(s[a], s[b], mode)
            assert d >= 8, (name, theme, mode, a, b, round(d, 1))
    assert contrast(s["warn"], (0, 0, 0)) >= 4.5            # "PAUSED" pill
    bar = chrome["bar_bg"]
    for k in ("ok", "warn", "bad", "rec"):
        assert contrast(s[k], bar) >= 3.0, (name, theme, k)
    assert contrast(s["accent"], chrome["accent_fg"]) >= 4.5
    assert contrast(s["plain_graph"], chrome["bg"]) >= 3.0


@pytest.mark.parametrize("theme", ["day", "night"])
def test_high_contrast_chrome(theme):
    th = T.get(theme, "contrast")
    std = T.get(theme, "standard")
    assert T.contrast(th.muted, th.bg) > T.contrast(std.muted, std.bg)
    assert T.contrast(th.divider, th.bg) > T.contrast(std.divider, std.bg)
    assert T.contrast(th.faint, th.bg) >= 3.0
    assert T.contrast(th.bar_muted, th.bar_bg) > T.contrast(std.bar_muted, std.bar_bg)
    assert th.graph_tint < std.graph_tint


# ---------------------------------------------------------------- map overlays

BASE_DAY = ("background", "land_residential", "green", "wood", "water", "cycleway", "minor",
            "secondary", "primary", "trunk", "motorway", "path", "track")
BASE_NIGHT = ("background", "land_residential", "green", "wood", "water", "cycleway", "minor",
              "tertiary", "secondary", "primary", "trunk", "motorway", "path", "track")


def _base(theme, key):
    v = style.THEMES[theme][key]
    return hx(v[0] if isinstance(v, tuple) else v)


@pytest.mark.parametrize("name", PAL.NAMES)
@pytest.mark.parametrize("theme", ["day", "night"])
def test_route_and_track_stand_out(name, theme):
    route = hx(PAL.map_colour(theme, "route", name))
    track = hx(PAL.map_colour(theme, "track_line", name))
    modes = ("normal",) if name == "standard" else PAL.TARGETS[name]
    base = BASE_DAY if theme == "day" else BASE_NIGHT
    for mode in modes:
        d = de(route, track, mode)
        assert d >= ROUTE_TRACK_DE, (name, theme, mode, round(d, 1))
        for k in base:
            c = _base(theme, k)
            assert de(route, c, mode) >= ROUTE_BASE_DE, (name, theme, mode, "route", k)
            assert de(track, c, mode) >= ROUTE_BASE_DE, (name, theme, mode, "track", k)


def test_standard_night_route_is_why_redgreen_exists():
    r = hx(PAL.map_colour("night", "route", "standard"))
    t = hx(PAL.map_colour("night", "track_line", "standard"))
    assert de(r, t, "deutan") < 10          # magenta and light blue merge for deutans
    r = hx(PAL.map_colour("night", "route", "redgreen"))
    t = hx(PAL.map_colour("night", "track_line", "redgreen"))
    assert de(r, t, "deutan") >= ROUTE_TRACK_DE


def test_map_style_standard_values_match_the_palette():
    for theme in ("day", "night"):
        for k in ("route", "track_line", "arrow", "arrow_edge"):
            assert style.THEMES[theme][k] == PAL.MAP["standard"][theme][k], (theme, k)


def test_map_style_follows_the_selected_palette():
    std = style.colour("night", "route")
    PAL.select("redgreen")
    assert style.colour("night", "route") == style.rgb565(*hx(0xFFB000)) != std
    assert style.colour("night", "background") == style.rgb565(*hx(0x1C1E22))
    PAL.select("standard")
    assert style.colour("night", "route") == std


# ---------------------------------------------------------------- one source of colour

SRC = os.path.join(H.ROOT, "src", "c706")
# files allowed to hold colour literals: the palette and the neutral chrome,
# the map's base style, the self-test screens (fixed test patterns), the
# glyph-measuring scratch surface
# (ui/route_view.py: its GRADES table copies palette.grade_rgb(), checked
# below; asked of its owner to read palette.grade_rgb() instead)
ALLOWED = ("ui/palette.py", "ui/theme.py", "maps/style.py", "diag/", "ui/text.py",
           "hal/device.py", "ui/route_view.py")


def test_route_view_grades_match_the_palette():
    try:
        from c706.ui import route_view as RV
    except ImportError:
        pytest.skip("no route view")
    grades = getattr(RV, "GRADES", None)
    if grades is None:
        return                              # it reads the palette itself
    for name in PAL.NAMES:
        assert tuple(grades[name]) == PAL.grade_rgb("day", name)[:5], name
COLOUR_CALL = re.compile(r"\b(rgb|rgb565)\s*\(\s*\d")
HEX565 = re.compile(r"(fill|fill_rect|rect|line|hline|vline|circle|text|fill_poly)\([^)]*0x[0-9A-Fa-f]{4}\b")


def test_no_meaningful_colour_outside_the_palette():
    bad = []
    for dirpath, _dirs, files in os.walk(SRC):
        for fn in files:
            if not fn.endswith(".py"):
                continue
            path = os.path.join(dirpath, fn)
            rel = os.path.relpath(path, SRC).replace(os.sep, "/")
            if any(rel.startswith(a) for a in ALLOWED):
                continue
            with open(path) as f:
                for n, line in enumerate(f, 1):
                    code = line.split("#", 1)[0]
                    if COLOUR_CALL.search(code) or HEX565.search(code):
                        bad.append("%s:%d: %s" % (rel, n, line.strip()))
    assert not bad, "\n".join(bad)


# ---------------------------------------------------------------- the setting

def test_setting_values():
    assert config.SETTINGS_DEFAULTS["palette"] == "standard"
    assert config.SETTINGS_CHOICES["palette"] == PAL.NAMES
    s = config.Settings(None, {"palette": "nonsense"})
    assert s.get("palette") == "standard"
    s = config.Settings(None, {"palette": "blueyellow"})
    assert s.get("palette") == "blueyellow"
    assert PAL.valid("x") == "standard" and PAL.zone_rgb("hr", "x") == PAL.zone_rgb("hr")


def _px(app, x, y):
    buf = app.hal.display.surface.buffer()
    i = 2 * (y * 320 + x)
    return buf[i] | (buf[i + 1] << 8)


@pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")
def test_applies_live_and_persists(tmp_path):
    from c706.ui import settings
    app = H.make_app(tmp_path, settings={"hr_bar": True})
    H.ride(app, 120)
    H.settle(app)
    m = settings.display_menu(app)
    m.build()
    labels = [it.label for it in m.items]
    it = m.items[labels.index("Colour vision")]
    assert [o[0] for o in it.options] == list(PAL.NAMES)
    assert it.get() == "standard"
    std_theme = app.theme
    std_power = app.theme.zone_line("power")
    full0 = app.full_renders
    it.put("redgreen")
    assert app.theme is not std_theme and app.theme.palette == "redgreen"
    assert app.theme.zone_line("power") != std_power
    assert app.theme.zone_line("power")[2] == T.rgb(*PAL.zone_rgb("power", "redgreen")[2])
    assert PAL.current() == "redgreen"
    H.settle(app)
    assert app.full_renders > full0             # everything redrawn, no restart
    assert config.read_json(config.settings_path(str(tmp_path)))["palette"] == "redgreen"
    # a reboot comes up in the same palette
    app2 = H.make_app(tmp_path)
    assert app2.theme.palette == "redgreen" and PAL.current() == "redgreen"
    it.put("standard")
    assert app.theme is T.DAY and PAL.current() == "standard"


# ---------------------------------------------------------------- goldens

def _no_map(app):
    for p in app.pages:
        if p.kind == "map":
            p.view = None
            p._view_tried = True


@pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")
@pytest.mark.parametrize("name", PAL.NAMES)
@pytest.mark.parametrize("theme", ["day", "night"])
def test_golden_zone_page(tmp_path, name, theme):
    """Page 1 (power graph, HR zone colour), both bars, a lost sensor stroke
    is not set up here; the status bar shows recording, GNSS fix, battery."""
    app = H.make_app(tmp_path, theme=theme,
                     settings={"palette": name, "hr_bar": True, "power_bar": True})
    _no_map(app)
    H.ride(app, 1500)
    app.set_page(0)
    H.ride(app, 2, start=False)
    H.settle(app)
    assert app.theme.palette == name
    H.check_golden("palette_%s_%s" % (name, theme), app.hal.display.surface)


@pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")
@pytest.mark.parametrize("name", PAL.NAMES)
def test_golden_paused_graphs(tmp_path, name):
    """Page 4 (power and HR graphs) while paused: the frame, the pill and the
    "Paused" banner in the palette's warn colour."""
    from c706 import input as I
    app = H.make_app(tmp_path, settings={"palette": name})
    _no_map(app)
    H.ride(app, 900)
    app.set_page(4)       # power and HR graphs (3 is the climb page)
    app.on_key(I.KEY_C, I.RAW_CLICK)       # pause
    H.ride(app, 1, start=False)
    H.settle(app)
    assert app.ride.state == "paused"
    H.check_golden("palette_%s_paused" % name, app.hal.display.surface)


PACK = os.path.join(H.HERE, "data", "maps", "oakham.c7m")


@pytest.mark.skipif(not H.HAVE_GFX or not os.path.exists(PACK), reason="gfx or the test pack missing")
@pytest.mark.parametrize("name", PAL.NAMES)
def test_golden_map_route_and_track(tmp_path, name):
    import shutil
    d = tmp_path / "c706" / "maps"
    d.mkdir(parents=True)
    shutil.copy(PACK, str(d / "test-oakham.c7m"))
    pages = config.default_pages()
    pages["pages"][2]["orient"] = "north"
    app = H.make_app(tmp_path, theme="night", pages=pages, settings={"palette": name})
    app._test_origin = (52.660, -0.735)
    H.ride(app, 300)
    # a planned route ahead of the rider (a list of (lat, lon) is accepted)
    lat, lon = app.tel.get("lat"), app.tel.get("lon")
    app.route = [(lat - 0.004 + k * 0.0004, lon + 0.002 - k * 0.0001) for k in range(25)]
    app.set_page(2)
    H.ride(app, 2, start=False)
    H.settle(app)
    H.check_golden("palette_%s_map_night" % name, app.hal.display.surface)


# ---- GNSS constellation colours (GNSS page, decision 261231-195) ----------------------

SYS_DE = 15.0
SYS_MAIN = (1, 2, 3, 4)          # GPS, GLONASS, Galileo, BeiDou


@pytest.mark.parametrize("name", PAL.NAMES)
@pytest.mark.parametrize("theme", ["day", "night"])
def test_constellation_colours(name, theme):
    cols = PAL.system_rgb(theme, name)
    assert len(cols) == 8
    bg = T.CHROME[theme]["bg"]
    for c in cols[1:]:
        assert contrast(c, bg) >= 3.0, (name, theme, c)       # marks and bars: graphics
    # the systems seen outside Asia stay apart under every colour vision the
    # palette serves (shapes and letters carry the system as well)
    for mode in PAL.TARGETS[name] + (("protan", "deutan", "tritan") if name == "standard" else ()):
        for i, j in itertools.combinations(SYS_MAIN, 2):
            d = de(cols[i], cols[j], mode)
            assert d >= SYS_DE, (name, theme, mode, i, j, round(d, 1))
    # every system differs from the next at least a little for normal vision
    for i, j in itertools.combinations(range(1, 8), 2):
        assert de(cols[i], cols[j]) >= 8, (name, theme, i, j)


def test_constellation_colours_on_the_theme():
    th = T.get("night", "standard")
    arr = th.system_colours()
    assert arr is th.system_colours() and len(arr) == 8
    assert arr[1] == T.rgb(*PAL.SYSTEMS["standard"]["night"][1])
    assert PAL.system_rgb("day", "redgreen") == PAL.SYSTEMS["standard"]["day"]
