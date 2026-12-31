# SPDX-License-Identifier: GPL-3.0-or-later
"""Helpers for the routing tests: hand-made networks written as routing
packs, and the two search modules (the host C core and the Python
reference)."""

import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (os.path.join(ROOT, "tools", "routepack"), os.path.join(ROOT, "sim", "hostmods"),
           os.path.join(ROOT, "src")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

import importlib.util  # noqa: E402


def _load(name, path):
    """tools/routepack/build.py under a name of its own: tools/mappack has a
    build.py too, and other tests import that one as `build`."""
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


B = _load("routepack_build", os.path.join(ROOT, "tools", "routepack", "build.py"))

import c7route  # noqa: E402
import pyroute  # noqa: E402
from c706.maps import proj  # noqa: E402
from c706.routing import fmt as F  # noqa: E402
from c706.routing.pack import NetPack  # noqa: E402
from c706.routing.router import Router  # noqa: E402

DATA = os.path.join(ROOT, "tests", "data", "routing")
OAKHAM = os.path.join(DATA, "oakham.c7n")
LAT0 = 52.0
LON0 = 0.0
BOTH = F.A_FWD | F.A_BACK
MODS = (c7route, pyroute)      # the host C core and the Python reference


def attr(cls=F.CLS_RESIDENTIAL, traffic=0, infra=0, surf=F.SURF_PAVED, flags=BOTH):
    return cls | (traffic << F.TRAFFIC_SHIFT) | (infra << F.INFRA_SHIFT) | \
        (surf << F.SURF_SHIFT) | flags


ROAD = attr()
BIG = attr(F.CLS_PRIMARY, traffic=3)
MAIN = attr(F.CLS_SECONDARY, traffic=2)
CYCLEWAY = attr(F.CLS_CYCLEWAY)
TOWPATH_GRAVEL = attr(F.CLS_CYCLEWAY, surf=F.SURF_GRAVEL) | F.A_TOWPATH
ONEWAY = attr(flags=F.A_FWD)


def lonlat(x_m, y_m):
    """A point x_m east and y_m north of the test origin."""
    return (LON0 + x_m / (111319.5 * math.cos(math.radians(LAT0))), LAT0 + y_m / 111319.5)


def world(x_m, y_m):
    lon, lat = lonlat(x_m, y_m)
    return proj.world(lat, lon)


class Net:
    """nodes by id at metre positions, ways as lists of node ids."""

    def __init__(self):
        self.raw = B.Raw()
        self.pos = {}

    def node(self, nid, x_m, y_m, flags=0):
        lon, lat = lonlat(x_m, y_m)
        self.pos[nid] = B.world_xy(lon, lat)
        if flags:
            self.raw.node_flags[nid] = flags
        return nid

    def way(self, ids, a=ROAD, name=""):
        return self.raw.add_way(ids, [self.pos[i] for i in ids], a, name)

    def canal(self, pts_m):
        self.raw.add_canal([B.world_xy(*lonlat(x, y)) for x, y in pts_m])

    def build(self, path, zoom=16, min_nodes=0, dem=None):
        self.stats = B.build(None, str(path), "test", "Test", zoom=zoom, built=1798588800,
                             version="2026-12-30", raw=self.raw, min_nodes=min_nodes,
                             min_m=1e12, dem=dem)
        return NetPack(str(path))


def grid(n, step=100.0, a=ROAD):
    """n x n nodes `step` m apart, joined by two-way streets; node id is
    row * n + column + 1."""
    net = Net()
    for r in range(n):
        for c in range(n):
            net.node(r * n + c + 1, c * step, r * step)
    for r in range(n):
        net.way([r * n + c + 1 for c in range(n)], a, "Row %d" % r)
    for c in range(n):
        net.way([r * n + c + 1 for r in range(n)], a, "Col %d" % c)
    return net


def router(pack, mod=c7route, mem=1 << 20, prefs=None, epsilons=(1.0,), **kw):
    r = Router(pack, mod, mem_bytes=mem, **kw)
    r.epsilons = epsilons
    if prefs is not None:
        r.set_prefs(prefs)
    return r


def go(r, a_m, b_m):
    """Route between two metre positions. -> Route."""
    a = r.snap(*world(*a_m))
    b = r.snap(*world(*b_m))
    return r.route(a, b, keep_cache=False)


def route_len_m(route):
    """Length of the route's polyline in metres."""
    from c706.routing.router import metres_per_unit
    p = route.pts
    d = 0.0
    for i in range(1, len(p) // 2):
        d += math.hypot(p[2 * i] - p[2 * i - 2], p[2 * i + 1] - p[2 * i - 1]) * \
            metres_per_unit(p[2 * i + 1])
    return d


STEPS = attr(F.CLS_STEPS)
FERRY = attr(F.CLS_FERRY)
PUSH = attr(F.CLS_PUSH)


def river(min_nodes=5):
    """Two roads 300 m apart on the banks of a river, 3 km long, joined by a
    bridge at their far end (the way round), a ferry at their near end and a
    footbridge half way: steps, a 260 m deck that is a cycleway, steps."""
    net = Net()
    net.node(1, 0, 0)
    net.node(2, 0, 1500)
    net.node(3, 0, 3000)
    net.node(4, 300, 0)
    net.node(5, 300, 1500)
    net.node(6, 300, 3000)
    net.node(7, 20, 1500)
    net.node(8, 280, 1500)
    net.way([1, 2, 3], ROAD, "West Rd")
    net.way([4, 5, 6], ROAD, "East Rd")
    net.way([3, 6], ROAD, "Bridge St")
    net.way([1, 4], FERRY, "Ferry")
    net.way([2, 7], STEPS)
    net.way([7, 8], CYCLEWAY, "Footbridge")
    net.way([8, 5], STEPS)
    net.min_nodes = min_nodes
    return net
