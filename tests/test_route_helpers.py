# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared helpers for the route, climb and DEM tests: synthetic routes
(segments of a heading and a length around a public place), synthetic
elevation profiles and terrain, GPX writing, a stub app for the views and the
route manager, golden images (tests/golden/route/).
(Collected by pytest as a module without tests.)

No owner data: every position here is generated.

C706_UPDATE_GOLDEN=1 rewrites the goldens; a mismatch writes
build/route-actual/<name>.actual.png.
"""

import math
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (ROOT, os.path.join(ROOT, "src"), os.path.join(ROOT, "sim", "hostmods")):
    if p not in sys.path:
        sys.path.insert(0, p)


def _load_dem_build():
    """tools/dem/build.py under its own module name (tools/mappack/build.py
    is imported as "build" by the map tests)."""
    import importlib.util
    name = "c706_tools_dem_build"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(
        name, os.path.join(ROOT, "tools", "dem", "build.py"))
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


dem_build = _load_dem_build()

GOLDEN = os.path.join(HERE, "golden", "route")
DATA = os.path.join(HERE, "data", "route")
ORIGIN = (526675000, -6966000)      # Oakham market place, 1e-7 degrees
T0 = 1767261600

try:
    import gfx  # noqa: F401
    HAVE_GFX = True
    GFX_ERROR = None
except (ImportError, OSError) as e:
    HAVE_GFX = False
    GFX_ERROR = str(e)

from c706.compat import ManualClock  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402

M_PER_E7 = 0.0111319491


def walk(segs, start=ORIGIN, spacing=10.0):
    """Points (lat_e7, lon_e7) along segments [(heading deg, length m) or
    ('arc', heading0, turn deg, radius m)], one every `spacing` m."""
    la, lo = float(start[0]), float(start[1])
    kx = M_PER_E7 * math.cos(math.radians(start[0] * 1e-7))
    pts = [(int(round(la)), int(round(lo)))]
    for s in segs:
        if s[0] == "arc":
            h0, turn, r = s[1], s[2], s[3]
            n = max(2, int(abs(math.radians(turn)) * r / spacing))
            for i in range(n):
                h = h0 + turn * (i + 0.5) / n
                d = abs(math.radians(turn)) * r / n
                la += d * math.cos(math.radians(h)) / M_PER_E7
                lo += d * math.sin(math.radians(h)) / kx
                pts.append((int(round(la)), int(round(lo))))
            continue
        h, ln = s
        n = max(1, int(ln / spacing))
        for i in range(n):
            d = ln / n
            la += d * math.cos(math.radians(h)) / M_PER_E7
            lo += d * math.sin(math.radians(h)) / kx
            pts.append((int(round(la)), int(round(lo))))
    return pts


def cumdist(pts):
    from c706.route.geo import seg_m
    out = [0.0]
    for i in range(1, len(pts)):
        out.append(out[-1] + seg_m(pts[i - 1][0], pts[i - 1][1], pts[i][0], pts[i][1]))
    return out


def profile_fn(spec, base=100.0):
    """f(distance m) -> elevation for [(length m, grade %), ...]."""
    def f(d):
        e = base
        x = 0.0
        for ln, g in spec:
            if d <= x + ln:
                return e + (d - x) * g / 100.0
            e += ln * g / 100.0
            x += ln
        return e
    return f


def gpx_text(pts, eles=None, name="Test route", kind="trk"):
    out = ['<?xml version="1.0" encoding="UTF-8"?>\n<gpx version="1.1" creator="test">']
    tag = "trkpt" if kind == "trk" else "rtept"
    if kind == "trk":
        out.append("<trk><name>%s</name><trkseg>" % name)
    else:
        out.append("<rte><name>%s</name>" % name)
    for i in range(len(pts)):
        la, lo = pts[i]
        a = '<%s lat="%s" lon="%s"' % (tag, _deg(la), _deg(lo))
        if eles is None:
            out.append(a + "/>")
        else:
            out.append(a + "><ele>%.1f</ele></%s>" % (eles[i], tag))
    out.append("</trkseg></trk></gpx>" if kind == "trk" else "</rte></gpx>")
    return "\n".join(out) + "\n"


def _deg(v):
    s = "-" if v < 0 else ""
    v = abs(v)
    return "%s%d.%07d" % (s, v // 10000000, v % 10000000)


def write_gpx(path, pts, eles=None, name="Test route", kind="trk"):
    with open(path, "w") as f:
        f.write(gpx_text(pts, eles, name, kind))
    return path


def hilly_route(tmp, name="hills.gpx", with_ele=True):
    """A 12 km route east then north with two climbs (see SPEC)."""
    pts = walk([(90, 4000), ("arc", 90, -90, 300), (0, 4000), ("arc", 0, 60, 300), (60, 3000)])
    d = cumdist(pts)
    f = profile_fn(SPEC)
    eles = [f(x) for x in d] if with_ele else None
    return write_gpx(os.path.join(str(tmp), name), pts, eles), pts, d


# 2 km flat, 3 km at 6 %, 1 km down at 4 %, 1.2 km at 8 %, 2 km down, flat
SPEC = [(2000, 0.0), (3000, 6.0), (1000, -4.0), (1200, 8.0), (2000, -5.0), (5000, 0.0)]


_SRC = {}


def synth_source(lat_s, lon_w, fn, src_res=1.0):
    """A read_tif()-like tuple for tools/dem/build.py: samples of fn(lat, lon)
    (degrees) on the Copernicus grid of the cell (pixel is point). Cached."""
    key = (lat_s, lon_w, fn, src_res)
    if key not in _SRC:
        _SRC[key] = _synth(lat_s, lon_w, fn, src_res)
    return _SRC[key]


def _synth(lat_s, lon_w, fn, src_res):
    from array import array
    from c706.dem import fmt
    f = fmt.lon_factor(lat_s)
    ny = int(round(3600 / src_res))
    nx = int(round(3600 / (src_res * f)))
    dlat = src_res / 3600.0
    dlon = src_res * f / 3600.0
    a = array("f", [0.0] * (nx * ny))
    for r in range(ny):
        lat = lat_s + 1 - r * dlat
        o = r * nx
        for c in range(nx):
            a[o + c] = fn(lat, lon_w + c * dlon)
    return (lat_s + 1, lon_w, dlat, dlon, nx, ny, a)


def terrain(lat, lon):
    """Smooth synthetic terrain (m)."""
    return 120.0 + 800.0 * (lat - 52.6) + 300.0 * math.sin((lon + 0.7) * 40.0) + \
        60.0 * math.cos((lat - 52.6) * 90.0)


def gentle(lat, lon):
    """Synthetic terrain with road-like grades (under 5 %)."""
    return 120.0 + 300.0 * (lat - 52.6) + 40.0 * math.sin((lon + 0.7) * 40.0)


class StubRide:
    def __init__(self):
        self.state = "stopped"
        self.vals = {}
        self.listeners = []
        self._alt_s = 5.0

    def altitude_reset(self):
        self._alt_s = None

    def get(self, k):
        return self.vals.get(k)


class StubSettings:
    def __init__(self, **kw):
        self.v = {"climb_auto": False, "climb_size": "all"}
        self.v.update(kw)

    def get(self, k):
        return self.v[k]

    def set(self, k, v):
        self.v[k] = v


class StubApp:
    """What Nav and the route views read from the app."""

    def __init__(self, root=None, theme="day", units="metric"):
        from c706.ui import theme as T
        self.root = None if root is None else str(root)
        self.theme = T.get(theme)
        self._fonts = None
        self.clock = ManualClock(utc=T0, ticks=1000)
        self.tel = Telemetry(self.clock)
        self.ride = StubRide()
        self.settings = StubSettings()
        self.route = None
        self.pages = []
        self.pages_doc = {"pages": []}
        self.page_index = 0
        self.stack = []
        self.popup = None
        self.notes = []
        self.powered_off = False
        self.nav = None

        class P:
            pass
        self.profile = P()
        self.profile.units = units

    @property
    def fonts(self):
        if self._fonts is None:
            from c706.ui.text import Fonts
            self._fonts = Fonts()
        return self._fonts

    def set_page(self, i):
        self.page_index = i

    def notify(self, title, text="", timeout_ms=6000):
        self.notes.append((title, text))

    def set_setting(self, k, v):
        self.settings.set(k, v)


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
        out = os.path.join(ROOT, "build", "route-actual", name + ".actual.png")
        try:
            os.makedirs(os.path.dirname(out), exist_ok=True)
            img.save(out)
        except OSError:
            out = "(not saved)"
        raise AssertionError("%s differs from its golden in %s; actual: %s" % (name, box, out))
