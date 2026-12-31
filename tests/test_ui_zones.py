# SPDX-License-Identifier: GPL-3.0-or-later
"""Zone palettes (c706.ui.theme, decision 26): every pair of zones stays apart
under simulated colour-vision deficiency, lightness ramps, and the ink on each
zone colour reaches 4.5:1."""

import itertools

import test_ui_helpers  # noqa: F401  (sys.path)
from c706.ui import theme as T

# Machado, Oliveira, Fernandes 2009, severity 1.0, applied to linear RGB
CVD = {
    "normal": None,
    "protan": ((0.152286, 1.052583, -0.204868), (0.114503, 0.786281, 0.099216),
               (-0.003882, -0.048116, 1.051998)),
    "deutan": ((0.367322, 0.860646, -0.227968), (0.280085, 0.672501, 0.047413),
               (-0.011820, 0.042940, 0.968881)),
    "tritan": ((1.255528, -0.076749, -0.178779), (-0.078411, 0.930809, 0.147602),
               (0.004733, 0.691367, 0.303900)),
}


def _lab(c565, m):
    rgb = [T._lin(v) for v in T.split(c565)]
    if m is not None:
        rgb = [max(0.0, min(1.0, sum(m[i][j] * rgb[j] for j in range(3)))) for i in range(3)]
    r, g, b = rgb
    x = (0.4124 * r + 0.3576 * g + 0.1805 * b) / 0.95047
    y = 0.2126 * r + 0.7152 * g + 0.0722 * b
    z = (0.0193 * r + 0.1192 * g + 0.9505 * b) / 1.08883

    def f(t):
        return t ** (1 / 3) if t > 0.008856 else 7.787 * t + 16 / 116
    return (116 * f(y) - 16, 500 * (f(x) - f(y)), 200 * (f(y) - f(z)))


def _de(a, b):
    return sum((a[i] - b[i]) ** 2 for i in range(3)) ** 0.5


def test_zones_apart_under_colour_vision_deficiency():
    for kind in ("hr", "power"):
        pal = T.zone_palette(kind)
        for mode, m in CVD.items():
            labs = [_lab(c, m) for c in pal]
            for i, j in itertools.combinations(range(1, len(pal)), 2):
                d = _de(labs[i], labs[j])
                assert d >= 20, (kind, mode, i, j, round(d, 1))


def test_lightness_ramp_separates_neighbours():
    for kind in ("hr", "power"):
        pal = T.zone_palette(kind)
        ls = [_lab(c, None)[0] for c in pal]
        for z in range(1, len(pal) - 1):
            assert abs(ls[z] - ls[z + 1]) >= 12, (kind, z, ls)


def test_ink_contrast_on_zone_colours():
    for kind in ("hr", "power"):
        pal = T.zone_palette(kind)
        ink = T.zone_inks(kind)
        for z in range(len(pal)):
            assert T.contrast(pal[z], ink[z]) >= 4.5, (kind, z)
    assert T.DAY.zone_line("power") == T.zone_palette("power")
    assert T.DAY.zone_ink("hr") == T.zone_inks("hr")
