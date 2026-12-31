# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared helpers for the GNSS view tests: deterministic receiver scenarios
driven by sim.gnss_emu without the asyncio loop, a stub app for the view and
golden-image comparison (tests/golden/gnss/, cropped to the cell).
(Collected by pytest as a module without tests.)

C706_UPDATE_GOLDEN=1 rewrites the goldens; a mismatch writes
build/gnss-actual/<name>.actual.png.
"""

import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (ROOT, os.path.join(ROOT, "src"), os.path.join(ROOT, "sim", "hostmods")):
    if p not in sys.path:
        sys.path.insert(0, p)

GOLDEN = os.path.join(HERE, "golden", "gnss")
T0 = 1767261600  # 2026-01-01 10:00:00 UTC
OAKHAM = (52.6675, -0.6966)

try:
    import gfx  # noqa: F401
    HAVE_GFX = True
    GFX_ERROR = None
except (ImportError, OSError) as e:
    HAVE_GFX = False
    GFX_ERROR = str(e)

from c706.compat import ManualClock  # noqa: E402
from c706.devices import gnss as G  # noqa: E402
from c706.devices import gnss_aid  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402


def nmea(body):
    return gnss_aid.pair_frame(body)


class MonoClock:
    """monotonic() for the emulator, moved by hand."""

    def __init__(self):
        self.t = 0.0

    def monotonic(self):
        return self.t


class NullWire:
    def put(self, data, baud):
        pass


class Player:
    def __init__(self, lat=OAKHAM[0], lon=OAKHAM[1], heading=30.0):
        self.s = {"lat": lat, "lon": lon, "alt": 110.0, "speed": 8.0, "heading": heading,
                  "pos": 0.0}

    def sample(self):
        return self.s


class Rig:
    """An emulator feeding a device Gnss one epoch per call of step()."""

    def __init__(self, fix_delay_s=20.0, seed=3, lat=OAKHAM[0], lon=OAKHAM[1], **kw):
        self.mono = MonoClock()
        self.player = Player(lat, lon)
        from sim import gnss_emu
        self.emu = gnss_emu.GnssEmu(self.mono, self.player, NullWire(), parked=False,
                                    fix_delay_s=fix_delay_s, seed=seed, **kw)
        self.clock = ManualClock(utc=T0, ticks=1000)
        self.tel = Telemetry(self.clock)
        self.dev = G.Gnss(None, self.tel, clock=self.clock)
        self.k = 0
        self.lines = []

    def step(self, n=1):
        for _ in range(n):
            self.k += 1
            self.mono.t += 1.0
            self.clock.advance(1000)
            self.player.s["pos"] = float(self.k)
            self.lines = self.emu.epoch_sentences(T0 + self.k, self.player.sample())
            for ln in self.lines:
                self.dev.feed(ln.encode())
        return self


def scenario(name):
    """'good' (open sky, dual band), 'poor' (urban canyon, single band) or
    'nofix' (warm start, half way through acquisition)."""
    if name == "good":
        r = Rig(fix_delay_s=24.0)
        r.step(40)
    elif name == "poor":
        r = Rig(fix_delay_s=24.0, dual_band=False, conditions=[(0.0, 10000.0, "urban")])
        r.step(40)
    elif name == "nofix":
        r = Rig(fix_delay_s=40.0)
        r.emu.restart("warm")
        r.step(9)
    else:
        raise ValueError(name)
    return r


class StubApp:
    """What GnssView reads from the app: theme, fonts, clock, tel, profile, gnss."""

    def __init__(self, rig=None, theme="day", units="metric"):
        from c706.ui import theme as T
        from c706.ui.text import Fonts
        self.theme = T.get(theme)
        self.fonts = Fonts()
        self.clock = rig.clock if rig is not None else ManualClock(utc=T0, ticks=1000)
        self.tel = rig.tel if rig is not None else Telemetry(self.clock)
        self.gnss = rig.dev if rig is not None else None

        class P:
            pass
        self.profile = P()
        self.profile.units = units


def render(app, rect, fcfg=None):
    import gfx as _g
    from c706.ui.gnss_view import GnssView
    surf = _g.Surface(320, 480)
    surf.fill(0x0841)
    v = GnssView(app, fcfg or {"src": "gnss_sky"}, rect)
    v.poll()
    v.draw(surf)
    return surf, v


def to_image(surface, rect=None):
    from PIL import Image
    img = Image.frombuffer("RGB", (surface.width, surface.height), bytes(surface.buffer()),
                           "raw", "BGR;16", 0, 1)
    if rect is not None:
        x, y, w, h = rect
        img = img.crop((x, y, x + w, y + h))
    return img


def check_golden(name, surface, rect):
    from PIL import Image, ImageChops
    os.makedirs(GOLDEN, exist_ok=True)
    path = os.path.join(GOLDEN, name + ".png")
    img = to_image(surface, rect)
    if os.environ.get("C706_UPDATE_GOLDEN") == "1" or not os.path.exists(path):
        img.save(path)
        return
    ref = Image.open(path).convert("RGB")
    box = ImageChops.difference(ref, img).getbbox() if ref.size == img.size else (0, 0) + img.size
    if box is not None:
        out = os.path.join(ROOT, "build", "gnss-actual", name + ".actual.png")
        try:
            os.makedirs(os.path.dirname(out), exist_ok=True)
            img.save(out)
        except OSError:
            out = "(not saved)"
        raise AssertionError("%s differs from its golden in %s; actual: %s" % (name, box, out))
