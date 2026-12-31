# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared helpers for the UI tests: paths, a fake HAL, a synthetic ride and
golden-image comparison. (Collected by pytest as a module without tests.)

Golden images live in tests/golden/ui/. A missing golden is written on the
first run; set C706_UPDATE_GOLDEN=1 to rewrite all of them after an
intended visual change, then look at the diff of the PNGs before committing.
"""

import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (os.path.join(ROOT, "src"), os.path.join(ROOT, "sim", "hostmods")):
    if p not in sys.path:
        sys.path.insert(0, p)

GOLDEN = os.path.join(HERE, "golden", "ui")
T0 = 1767261600  # 2026-01-01 10:00:00 UTC

try:
    import gfx  # noqa: F401
    HAVE_GFX = True
    GFX_ERROR = None
except (ImportError, OSError) as e:  # libc706gfx.so not built
    HAVE_GFX = False
    GFX_ERROR = str(e)

from c706.compat import ManualClock  # noqa: E402
from c706.ui.fieldcell import template  # noqa: E402,F401  (re-exported for the tests)


class FakeDisplay:
    def __init__(self):
        import gfx as _g
        self.surface = _g.Surface(320, 480)
        self.flushes = []
        self.level = None
        self.flushed_px = 0

    def flush(self, x=0, y=0, w=320, h=480):
        if len(self.flushes) >= 64:        # bounded: the memory tests run long
            del self.flushes[:32]
        self.flushes.append((x, y, w, h))
        self.flushed_px += w * h

    def backlight(self, level):
        self.level = level


class FakeTouch:
    def __init__(self):
        self.pt = None

    def read(self):
        return self.pt


class FakeHal:
    board = "test"      # not "sim": the simulator's board defaults turn the bars on

    def __init__(self, root, utc=T0):
        self.display = FakeDisplay()
        self.touch = FakeTouch()
        self.clock = ManualClock(utc=utc, ticks=1000)
        self.storage_root = root
        self.nrf_uart = None
        self.gnss_uart = None
        self.ble = None
        self.net = None
        self.off = False

    def power_off_ready(self):
        self.off = True

    def reset(self):
        pass


def make_app(tmp_path, media=None, theme=None, pages=None, settings=None):
    from c706.app import App
    from c706 import config
    root = str(tmp_path)
    if pages is not None:
        config.save_pages(root, pages)
    if theme is not None or settings:
        s = config.Settings(root)
        if theme is not None:
            s.set("theme", theme)
        if settings:
            for k in settings:
                s.set(k, settings[k])
        s.save()
    hal = FakeHal(root)
    app = App(hal, media=media)
    return app


def sample(t):
    """Deterministic rider data at second t: (power, hr, cadence, speed m/s, alt m)."""
    phase = (t // 240) % 4
    base = (150, 230, 290, 190)[phase]
    power = base + 25 * math.sin(t / 7.0) + 12 * math.sin(t / 2.3)
    hr = 118 + 30 * (1 - math.exp(-t / 400.0)) + 12 * math.sin(t / 90.0) + (8 if phase == 2 else 0)
    cad = 88 + 6 * math.sin(t / 11.0)
    spd = 8.2 + 1.6 * math.sin(t / 60.0)
    alt = 120 + 35 * math.sin(t / 500.0) + 6 * math.sin(t / 47.0)
    return power, hr, cad, spd, alt


def ride(app, seconds, start=True, gnss=True, sensors=True):
    """Feed `seconds` of 1 Hz data through the store and the ride."""
    tel = app.tel
    clock = app.clock
    if start and app.ride.state == "stopped":
        app.ride.start()
    lat0, lon0 = getattr(app, "_test_origin", (51.5, -0.12))
    t0 = getattr(app, "_test_t", 0)
    for k in range(seconds):
        t = t0 + k
        p, h, c, s, a = sample(t)
        if sensors:
            tel.put("power", round(p))
            tel.put("hr", round(h))
            tel.put("cadence", round(c))
        tel.put("speed", s)
        tel.put("alt", a)
        tel.put("battery", 87)
        tel.put("temp", 21.4)
        if gnss:
            tel.put("lat", lat0 + t * 0.00005)
            tel.put("lon", lon0 + t * 0.00003)
            tel.put("heading", 30.0)
            tel.put("sats", 14)
        clock.advance(1000)
        app.ride.tick()
    app._test_t = t0 + seconds


def settle(app, frames=3, hint=False):
    """Run a few frames 250 ms apart so every cell polls and draws.

    The page hint (c706.ui.pagehint: the page position, shown for 2 s after a
    page change) is ended first, so the screen is the page at rest: goldens
    and redraw counts taken after a test's set_page() are not those of the
    2 s after it. hint=True leaves it alone (tests/test_ui_pagehint.py)."""
    ph = getattr(app, "page_hint", None)
    if ph is not None and not hint:
        ph.hide()
    for _ in range(frames):
        app.clock.advance(250)
        app.frame()


def to_image(surface):
    from PIL import Image
    return Image.frombuffer("RGB", (surface.width, surface.height), bytes(surface.buffer()),
                            "raw", "BGR;16", 0, 1)


def check_golden(name, surface):
    """Compare a surface with tests/golden/ui/<name>.png (write it when missing)."""
    from PIL import Image, ImageChops
    os.makedirs(GOLDEN, exist_ok=True)
    path = os.path.join(GOLDEN, name + ".png")
    img = to_image(surface)
    if os.environ.get("C706_UPDATE_GOLDEN") == "1" or not os.path.exists(path):
        img.save(path)
        return
    ref = Image.open(path).convert("RGB")
    diff = ImageChops.difference(ref, img)
    box = diff.getbbox()
    if box is not None:
        outdir = os.environ.get("C706_GOLDEN_OUT", os.path.join(ROOT, "build", "ui-actual"))
        out = os.path.join(outdir, name + ".actual.png")
        try:
            os.makedirs(outdir, exist_ok=True)
            img.save(out)
        except OSError:
            out = "(not saved)"
        raise AssertionError("%s differs from its golden in %s; actual: %s" % (name, box, out))
