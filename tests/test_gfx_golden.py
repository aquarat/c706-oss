# SPDX-License-Identifier: GPL-3.0-or-later
"""Golden images of reference scenes drawn with gfx (tests/golden/gfx/*.png).

The C core uses integer arithmetic only, so the pixels are identical on every
host and on the device. After an intended rendering change, regenerate with

    .venv/bin/python tests/test_gfx_golden.py --update

and look at the new PNGs before committing them.
"""

import array
import math
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "sim", "hostmods"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import gfx  # noqa: E402
from c706 import fonts  # noqa: E402

GOLDEN = os.path.join(ROOT, "tests", "golden", "gfx")

BLACK = 0
WHITE = 0xFFFF
GREY = gfx.rgb(90, 90, 100)
DARK = gfx.rgb(24, 26, 32)
HR_PAL = array.array("H", [gfx.rgb(120, 120, 120), gfx.rgb(70, 130, 220), gfx.rgb(60, 180, 90),
                           gfx.rgb(240, 200, 40), gfx.rgb(240, 120, 30), gfx.rgb(220, 40, 40)])


def _wave(n, head, seed, lo, hi, gaps=()):
    vals = array.array("h", [0] * n)
    zones = bytearray(n)
    for age in range(n):
        i = (head - age) % n
        t = (n - age) * 0.07 + seed
        v = (math.sin(t) * 0.5 + 0.5) * 0.7 + (math.sin(t * 3.1) * 0.5 + 0.5) * 0.3
        v = int(lo + (hi - lo) * v)
        vals[i] = gfx.NO_DATA if age in gaps else v
        zones[i] = min(5, max(0, (v - lo) * 6 // (hi - lo + 1)))
    return vals, zones


def scene_page():
    """A six-field data page with a status bar, graphs and big numbers."""
    s = gfx.Surface(320, 480)
    s.fill(BLACK)
    ui14, ui18b, ui28b = fonts.get("ui14"), fonts.get("ui18b"), fonts.get("ui28b")
    # Status bar
    s.fill_rect(0, 0, 320, 28, DARK)
    s.text(ui18b, "12:34", 6, 1, WHITE)
    s.text(ui14, "↑ GPS ● 87%", 180, 4, GREY)
    s.round_rect(282, 7, 30, 14, 3, WHITE, 1)
    s.fill_rect(285, 10, 20, 8, gfx.rgb(60, 180, 90))
    # Grid lines
    s.hline(0, 177, 320, GREY)
    s.hline(0, 328, 320, GREY)
    s.vline(160, 28, 452, GREY)
    cells = [(0, 28, 160, 149), (161, 28, 159, 149), (0, 178, 160, 150),
             (161, 178, 159, 150), (0, 329, 160, 151), (161, 329, 159, 151)]
    labels = ["PWR 3s", "HR", "SPEED", "DIST", "TIME", "CAD"]
    values = ["287", "152", "34.6", "48.21", "1:52:07", "92"]
    for k, (x, y, w, h) in enumerate(cells):
        s.set_clip(x, y, w, h)
        if k == 0:
            vals, zones = _wave(150, 40, 0.3, 120, 420, gaps=(60, 61, 62))
            s.graph(x, y + 40, w, h - 40, vals, zones, HR_PAL, 40, 100, 450, 0)
        elif k == 1:
            s.fill_rect(x, y, w, h, HR_PAL[3])
        elif k == 5:
            vals, zones = _wave(200, 199, 1.7, 60, 110)
            s.graph(x, y + 40, w, h - 40, vals, zones, HR_PAL, 199, 50, 120, 1)
        s.text(ui14, labels[k], x + 6, y + 4, WHITE)
        f = fonts.fit_num(values[k], w - 12, h - 40)
        tw = f.measure(values[k])
        s.text(f, values[k], x + (w - tw) // 2, y + 30 + (h - 30 - f.height) // 2, WHITE)
        s.clear_clip()
    # Overlay toast
    s.blend_rect(20, 420, 280, 44, BLACK, 160)
    s.round_rect(20, 420, 280, 44, 10, WHITE, 2)
    s.text(fonts.get("ui18"), "Lap 3 · 12.4 km · 21:07 ✓", 34, 430, WHITE)
    return s


def scene_map():
    """Map-like drawing: water and park polygons, roads of 1..6 px with casings,
    a route, a position marker and labels."""
    s = gfx.Surface(320, 480)
    s.fill(gfx.rgb(236, 232, 222))
    water = gfx.rgb(160, 200, 235)
    park = gfx.rgb(190, 225, 170)
    lake = [30, 40, 140, 20, 200, 70, 170, 150, 90, 170, 40, 120,
            70, 90, 110, 110, 120, 70, 80, 60, 70, 90, 40, 120]   # self-intersecting: island
    s.fill_poly(array.array("h", lake), water)
    pts = []
    for i in range(40):
        a = i * 2 * math.pi / 40
        r = 60 + 15 * math.sin(a * 5)
        pts += [int(230 + r * math.cos(a)), int(330 + r * math.sin(a))]
    s.fill_poly(array.array("h", pts), park)
    roads = [
        ([0, 250, 80, 240, 160, 260, 240, 230, 320, 240], 6),
        ([100, 480, 110, 380, 130, 300, 160, 260, 170, 180, 200, 100, 220, 0], 5),
        ([0, 400, 60, 380, 110, 380], 3),
        ([160, 260, 210, 300, 260, 400, 300, 480], 3),
        ([20, 200, 60, 210, 90, 190, 130, 200], 2),
        ([240, 230, 250, 180, 300, 150], 1),
    ]
    casing = gfx.rgb(150, 140, 130)
    for xy, w in roads:
        s.polyline(array.array("h", xy), casing, w + 2)
    for xy, w in roads:
        s.polyline(array.array("h", xy), WHITE if w < 5 else gfx.rgb(250, 210, 120), w)
    route = []
    for i in range(80):
        t = i / 79.0
        route += [int(20 + 280 * t), int(440 - 300 * t + 40 * math.sin(t * 9))]
    s.polyline(array.array("h", route), gfx.rgb(220, 40, 120), 4)
    s.line(10, 10, 310, 60, gfx.rgb(40, 40, 40))
    s.line(10, 60, 310, 10, gfx.rgb(40, 40, 40), 2)
    s.circle(160, 300, 12, WHITE, True)
    s.circle(160, 300, 9, gfx.rgb(30, 110, 230), True)
    s.ring(160, 300, 22, 3, gfx.rgb(30, 110, 230))
    s.fill_poly(array.array("h", [160, 284, 168, 304, 160, 299, 152, 304]), WHITE)
    s.text(fonts.get("ui14"), "Lac Léman", 60, 85, gfx.rgb(40, 80, 140))
    s.text(fonts.get("ui18b"), "Park", 205, 320, gfx.rgb(40, 100, 40))
    s.fill_round_rect(8, 440, 120, 32, 8, gfx.rgb(30, 30, 36))
    s.text(fonts.get("ui18b"), "200 m", 18, 443, WHITE)
    return s


def scene_big():
    """One- and two-field pages: the 200 px and 160 px digits and the 38 px title font."""
    s = gfx.Surface(320, 480)
    s.fill(BLACK)
    t = fonts.get("ui38b")
    s.text(t, "Bohemian Rhapsody", 8, 6, WHITE)
    s.text(fonts.get("ui18b"), "SPEED km/h", 8, 70, GREY)
    f = fonts.get("num200")
    v = "34.6"
    s.text(f, v, (320 - f.measure(v)) // 2, 100, WHITE)
    s.hline(0, 100 + f.height + 10, 320, GREY)
    f = fonts.get("num160")
    v = "152"
    y = 300
    s.fill_rect(0, y - 10, 320, f.height + 20, HR_PAL[4])
    s.text(f, v, (320 - f.measure(v)) // 2, y, WHITE)
    return s


SCENES = {"page": scene_page, "map": scene_map, "big": scene_big}


def _rgb_bytes(img):
    return img.convert("RGB").tobytes()


@pytest.mark.parametrize("name", sorted(SCENES))
def test_golden(name, tmp_path):
    from PIL import Image

    path = os.path.join(GOLDEN, name + ".png")
    got = SCENES[name]().to_png(str(tmp_path / (name + ".png")))
    if not os.path.exists(path):
        pytest.fail("missing %s; run tests/test_gfx_golden.py --update" % path)
    want = Image.open(path)
    assert want.size == got.size
    if _rgb_bytes(want) != _rgb_bytes(got):
        diff = sum(1 for a, b in zip(_rgb_bytes(want), _rgb_bytes(got)) if a != b)
        pytest.fail("%s differs from the golden image in %d channel values; new image at %s"
                    % (name, diff, tmp_path / (name + ".png")))


if __name__ == "__main__":
    if "--update" not in sys.argv:
        sys.stderr.write("usage: tests/test_gfx_golden.py --update\n")
        sys.exit(2)
    os.makedirs(GOLDEN, exist_ok=True)
    for name, fn in sorted(SCENES.items()):
        out = os.path.join(GOLDEN, name + ".png")
        fn().to_png(out)
        sys.stdout.write("wrote %s\n" % out)
