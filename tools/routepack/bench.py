# SPDX-License-Identifier: GPL-3.0-or-later
"""Measure the route search on a routing pack with the host build of the C
core, under the device's memory model (one block of memory, tiles read one
at a time). The tables of docs/design/routing.md ("Measured") come from
here.

    .venv/bin/python tools/routepack/bench.py trips    london.c7n [--json out.json]
    .venv/bin/python tools/routepack/bench.py study    london.c7n [--pairs 420] [--seed 1]
    .venv/bin/python tools/routepack/bench.py profiles london.c7n
    .venv/bin/python tools/routepack/bench.py rejoin   london.c7n [--mem 1.5]
    .venv/bin/python tools/routepack/bench.py one      london.c7n LAT,LON LAT,LON [--mem 1.5]

trips: the named London trips (TRIPS), what each needs with memory no limit
and which weight finds it in 1, 1.5 and 2 MiB. study: random pairs by
distance band, how many are found in those blocks. profiles: what each
setting does to the routes of PROFILE_TRIPS. rejoin: getting back onto a
route. one: a single search.

The trips run between public landmarks in London (PLACES). --mem is the
search's whole memory in MiB. Device times are estimates: the search's host
time times DEVICE_FACTOR plus DEVICE_READ_MS per tile read and the bytes at
DEVICE_MB_S (docs/design/routing.md, "Device estimate").
"""

import argparse
import json
import math
import os
import random
import sys
import time

_HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(_HERE))
for p in (os.path.join(REPO, "src"), os.path.join(REPO, "sim", "hostmods")):
    if p not in sys.path:
        sys.path.insert(0, p)

import c7route  # noqa: E402
from c706.maps import proj  # noqa: E402
from c706.routing import profile, summary  # noqa: E402
from c706.routing.pack import NetPack  # noqa: E402
from c706.routing.router import Router, RouteError, metres_per_unit  # noqa: E402

MIB = 1 << 20
STEPS = 0                 # --steps: "Allow steps and ferries" on for every search
DEVICE_FACTOR = 77.0      # ESP32-S3 time / host time for C code: the map renderer's
                          # measured ratio (routing.md, "Device estimate")
DEVICE_PY_FACTOR = 120.0  # MicroPython on the S3 / CPython on the host (routes.md: x4, x30)
DEVICE_READ_MS = 2.0      # per tile read from the eMMC (assumed, untested)
DEVICE_MB_S = 5.0         # read rate (maps.md: 4.5-6.9 MB/s into DMA memory)

# name -> (lat, lon): public landmarks
PLACES = {
    "Trafalgar Square": (51.5080, -0.1281),
    "St Paul's Cathedral": (51.5138, -0.0984),
    "King's Cross station": (51.5308, -0.1238),
    "Elephant and Castle": (51.4946, -0.1005),
    "Paddington station": (51.5154, -0.1755),
    "Camden Lock": (51.5413, -0.1457),
    "Hampstead Heath, Parliament Hill": (51.5596, -0.1596),
    "Brixton station": (51.4627, -0.1145),
    "Cutty Sark, Greenwich": (51.4828, -0.0096),
    "Stratford station": (51.5416, -0.0033),
    "Battersea Power Station": (51.4821, -0.1446),
    "Kingston station": (51.4127, -0.3012),
    "Wembley Stadium": (51.5560, -0.2796),
    "Enfield Town station": (51.6521, -0.0791),
    "Richmond station": (51.4633, -0.3013),
    "Uxbridge station": (51.5463, -0.4786),
    "Romford station": (51.5748, 0.1832),
    "Bromley South station": (51.4000, 0.0174),
    "High Barnet station": (51.6503, -0.1943),
    "East Croydon station": (51.3755, -0.0926),
    "Victoria Park, Hackney": (51.5362, -0.0392),
    "Limehouse Basin": (51.5115, -0.0364),
    "Little Venice": (51.5215, -0.1830),
    "Kensal Green station": (51.5305, -0.2251),
    "Hackney Wick station": (51.5434, -0.0247),
    "Tottenham Hale station": (51.5883, -0.0600),
    "Tower Bridge": (51.5055, -0.0754),
    "Canary Wharf": (51.5054, -0.0235),
    "Hyde Park Corner": (51.5027, -0.1527),
    "Marble Arch": (51.5131, -0.1589),
    "Olympia": (51.4964, -0.2098),
    "Angel station": (51.5322, -0.1058),
    "New Cross Gate station": (51.4757, -0.0402),
    "Hanger Lane station": (51.5302, -0.2933),
    "White City station": (51.5120, -0.2246),
}

# (band, from, to, what it shows)
TRIPS = [
    ("2 km", "Trafalgar Square", "St Paul's Cathedral", "city centre"),
    ("5 km", "King's Cross station", "Elephant and Castle", "across the river"),
    ("5 km", "Paddington station", "Camden Lock", "inner north-west"),
    ("10 km", "Hampstead Heath, Parliament Hill", "Brixton station", "across the river"),
    ("10 km", "King's Cross station", "Cutty Sark, Greenwich", "across the river, east"),
    ("10 km", "Stratford station", "Battersea Power Station", "across the centre"),
    ("20 km", "Trafalgar Square", "Kingston station", "into the suburbs"),
    ("20 km", "Trafalgar Square", "Enfield Town station", "into the suburbs"),
    ("20 km", "Wembley Stadium", "Cutty Sark, Greenwich", "across London"),
    ("20 km", "Richmond station", "Stratford station", "across London"),
    ("40 km", "Bromley South station", "High Barnet station", "south to north"),
    ("40 km", "Kingston station", "Romford station", "south-west to east"),
    ("40 km", "Uxbridge station", "Romford station", "west to east"),
]


def crow_m(a, b):
    la1, lo1 = a
    la2, lo2 = b
    k = math.cos(math.radians((la1 + la2) / 2.0))
    return math.hypot((la2 - la1) * 111319.5, (lo2 - lo1) * 111319.5 * k)


class Timed:
    """The c7route module with its Router's run() and tile_put() timed."""

    def __init__(self, mod):
        self._mod = mod
        self.run_s = 0.0
        self.put_s = 0.0

    def __getattr__(self, name):
        return getattr(self._mod, name)

    def Router(self, *args):
        outer = self
        inner = self._mod.Router(*args)

        class R:
            def __getattr__(self, name):
                return getattr(inner, name)

            def run(self, n):
                t0 = time.perf_counter()
                rc = inner.run(n)
                outer.run_s += time.perf_counter() - t0
                return rc

            def tile_put(self, tx, ty, g):
                t0 = time.perf_counter()
                rc = inner.tile_put(tx, ty, g)
                outer.put_s += time.perf_counter() - t0
                return rc

        return R()


def memory_needed(st):
    """Bytes of the search block a search with these counters filled."""
    return (st["labelled"] * c7route.LABEL_BYTES * 4 // 3 + st["heap_peak"] * c7route.HEAP_BYTES +
            st["cache_peak"] + st["tiles_seen"] * c7route.TILE_BYTES + 1024)


def device_s(run_s, tiles, nbytes, py_s=0.0):
    """Estimated seconds on the ESP32-S3: the C search, the tile reads and
    the Python driver (tile lookups, snapping, the route's geometry)."""
    return (run_s * DEVICE_FACTOR + tiles * DEVICE_READ_MS / 1000.0 +
            nbytes / (DEVICE_MB_S * 1e6) + py_s * DEVICE_PY_FACTOR)


def search(pack, a, b, mem, prefs=None, epsilons=None, cache=None, repeat=1):
    """One search in `mem` bytes. -> dict (ok, reason, route, summary, counters, times)."""
    tm = Timed(c7route)
    out = {"ok": False, "reason": "", "mem": mem}
    r = None
    try:
        r = Router(pack, tm, mem_bytes=mem, cache_bytes=cache)
        if epsilons is not None:
            r.epsilons = epsilons
        p = dict(prefs if prefs is not None else profile.DEFAULT)
        if STEPS:
            p["steps"] = 1
        r.set_prefs(p)
        sa = r.snap(*proj.world(a[0], a[1]))
        sb = r.snap(*proj.world(b[0], b[1]))
        out["snap_m"] = (sa.dist_m if sa else None, sb.dist_m if sb else None)
        best = None
        for _ in range(repeat):
            tm.run_s = tm.put_s = 0.0
            rd0, rb0 = pack.reads, pack.read_bytes
            t0 = time.perf_counter()
            r.snap(*proj.world(a[0], a[1]))
            r.snap(*proj.world(b[0], b[1]))
            route = r.route(sa, sb, keep_cache=False)
            wall = time.perf_counter() - t0
            if best is None or wall < best[2]:
                best = (tm.run_s, tm.put_s, wall)
        out["ok"] = True
        out["route"] = route
        out["summary"] = summary.summarise(route, r.prefs)
        out["st"] = route.stats
        out["epsilon"] = route.epsilon
        out["tries"] = route.tries
        out["run_s"], out["put_s"], out["wall_s"] = best
        out["py_s"] = best[2] - best[0] - best[1]
        out["reads"] = pack.reads - rd0
        out["read_bytes"] = pack.read_bytes - rb0
    except RouteError as e:
        out["reason"] = e.reason
        if r is not None and r.r is not None:
            out["st"] = r.r.stats()
    finally:
        if r is not None:
            r.close()
    return out


def fmt_kinds(s):
    out = []
    for k in summary.KINDS:
        v = s.share(k)
        if v >= 0.5:
            out.append("%s %d %%" % (k, int(v + 0.5)))
    return ", ".join(out)


# --- trips ---------------------------------------------------------------------

def cmd_trips(a):
    pack = NetPack(a.pack)
    rows = []
    print("| trip | crow km | route km | weight | labels closed | labels | memory needed KB | "
          "tiles read | KB read | host ms: search / Python | device est. s | "
          "fits 1 / 1.5 / 2 MiB |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    for band, src, dst, what in TRIPS:
        pa, pb = PLACES[src], PLACES[dst]
        # what the search needs when memory is no limit, at the first weight
        big = search(pack, pa, pb, 64 * MIB, epsilons=(Router_eps()[0],), repeat=3)
        fits = []
        for m in (1.0, 1.5, 2.0):
            r = search(pack, pa, pb, int(m * MIB))
            fits.append("%.1f" % r["epsilon"] if r["ok"] else "no")
        st = big["st"]
        s = big["summary"]
        need = memory_needed(st)
        dev = device_s(big["run_s"], st["tiles_put"], st["bytes_put"], big["py_s"])
        row = {"band": band, "from": src, "to": dst, "what": what,
               "crow_km": crow_m(pa, pb) / 1000.0, "route_km": s.length_m / 1000.0,
               "settled": st["settled"], "labelled": st["labelled"], "need": need,
               "tiles": st["tiles_put"], "bytes": st["bytes_put"],
               "run_ms": big["run_s"] * 1000.0, "py_ms": big["py_s"] * 1000.0,
               "device_s": dev, "device_search_s": big["run_s"] * DEVICE_FACTOR,
               "device_py_s": big["py_s"] * DEVICE_PY_FACTOR, "fits": fits,
               "minutes": s.seconds / 60.0, "ascent": s.ascent_m, "kinds": fmt_kinds(s),
               "notes": s.notes(), "heap_peak": st["heap_peak"], "epsilon": big["epsilon"]}
        rows.append(row)
        print("| %s: %s to %s (%s) | %.1f | %.1f | %.1f | %d | %d | %d | %d | %d | %.1f / %.1f "
              "| %.1f | %s |" % (band, src, dst, what, row["crow_km"], row["route_km"],
                                 row["epsilon"], row["settled"], row["labelled"], need // 1024,
                                 row["tiles"], row["bytes"] // 1024, row["run_ms"],
                                 row["py_ms"], dev, " / ".join(fits)))
    print()
    print("| trip | route km | est. min | climb m | road types | notes |")
    print("|---|---|---|---|---|---|")
    for r in rows:
        print("| %s to %s | %.1f | %d | %s | %s | %s |" % (
            r["from"], r["to"], r["route_km"], int(r["minutes"] + 0.5),
            "%d" % r["ascent"] if r["ascent"] is not None else "-", r["kinds"],
            "; ".join(r["notes"]) or "-"))
    if a.json:
        with open(a.json, "w") as f:
            json.dump(rows, f, indent=1)
    pack.close()


def Router_eps():
    from c706.routing import router
    return router.EPSILONS


# --- random pairs ----------------------------------------------------------------

BANDS = ((0, 2), (2, 5), (5, 10), (10, 15), (15, 20), (20, 30), (30, 50))


def cmd_study(a):
    pack = NetPack(a.pack)
    rnd = random.Random(a.seed)
    box = [float(v) for v in a.box.split(",")]
    pairs = []
    per_band = max(1, a.pairs // len(BANDS))
    counts = [0] * len(BANDS)
    probe = Router(pack, c7route, mem_bytes=MIB)

    def point():
        while True:
            la = rnd.uniform(box[1], box[3])
            lo = rnd.uniform(box[0], box[2])
            s = probe.snap(*proj.world(la, lo))
            if s is not None and s.dist_m < 60:
                return (la, lo)

    tries = 0
    while min(counts) < per_band and tries < 200000:
        tries += 1
        p = point()
        band = rnd.randrange(len(BANDS))
        if counts[band] >= per_band:
            continue
        lo_km, hi_km = BANDS[band]
        d = rnd.uniform(lo_km, hi_km) * 1000.0
        ang = rnd.uniform(0, 2 * math.pi)
        q = (p[0] + d * math.cos(ang) / 111319.5,
             p[1] + d * math.sin(ang) / (111319.5 * math.cos(math.radians(p[0]))))
        if not (box[0] <= q[1] <= box[2] and box[1] <= q[0] <= box[3]):
            continue
        s = probe.snap(*proj.world(q[0], q[1]))
        if s is None or s.dist_m > 60:
            continue
        pairs.append((band, p, q))
        counts[band] += 1
    probe.close()
    caps = (1.0, 1.5, 2.0)
    eps = Router_eps()
    res = {}
    for band, p, q in pairs:
        r = res.setdefault(band, {"n": 0, "ok1": [0] * len(caps), "ok2": [0] * len(caps),
                                  "ratio": [], "settled": [], "need": [], "noroute": 0,
                                  "run": [], "tiles": []})
        big = search(pack, p, q, 96 * MIB, epsilons=(eps[0],))
        if not big["ok"]:
            r["noroute"] += 1
            continue
        r["n"] += 1
        if big["st"]["settled"] > r.get("worst", (0,))[0]:
            r["worst"] = (big["st"]["settled"], p, q)
        r["settled"].append(big["st"]["settled"])
        r["need"].append(memory_needed(big["st"]))
        r["run"].append(big["run_s"])
        r["tiles"].append(big["st"]["tiles_put"])
        if BANDS[band][1] <= a.exact_km:
            opt = search(pack, p, q, 256 * MIB, epsilons=(1.0,))
            if opt["ok"] and opt["route"].cost > 0:
                r["ratio"].append(big["route"].cost / opt["route"].cost)
        for i, m in enumerate(caps):
            one = search(pack, p, q, int(m * MIB), epsilons=(eps[0],))
            if one["ok"]:
                r["ok1"][i] += 1
                r["ok2"][i] += 1
            else:
                two = search(pack, p, q, int(m * MIB), epsilons=(eps[1],))
                if two["ok"]:
                    r["ok2"][i] += 1

    def pct(v, q):
        v = sorted(v)
        return v[min(len(v) - 1, int(q * len(v)))] if v else 0

    print("| crow km | trips | labels closed, median / 90 %% / max | memory needed KB, median "
          "/ 90 %% / max | found in 1 / 1.5 / 2 MiB at weight %.1f | with the retry at %.1f | "
          "cost against the cheapest route, median / max |" % (eps[0], eps[1]))
    print("|---|---|---|---|---|---|---|")
    out = []
    for band in sorted(res):
        r = res[band]
        n = max(1, r["n"])
        row = {"band": BANDS[band], "n": r["n"], "noroute": r["noroute"],
               "settled": (pct(r["settled"], 0.5), pct(r["settled"], 0.9), pct(r["settled"], 1)),
               "need": (pct(r["need"], 0.5), pct(r["need"], 0.9), pct(r["need"], 1)),
               "ok1": [100.0 * v / n for v in r["ok1"]],
               "ok2": [100.0 * v / n for v in r["ok2"]],
               "ratio": (pct(r["ratio"], 0.5), pct(r["ratio"], 1)) if r["ratio"] else None,
               "run_ms": pct(r["run"], 0.5) * 1000.0, "tiles": pct(r["tiles"], 0.5),
               "worst": r.get("worst")}
        out.append(row)
        print("| %d-%d | %d | %d / %d / %d | %d / %d / %d | %d %% / %d %% / %d %% | "
              "%d %% / %d %% / %d %% | %s |" % (
                  BANDS[band][0], BANDS[band][1], r["n"], row["settled"][0], row["settled"][1],
                  row["settled"][2], row["need"][0] // 1024, row["need"][1] // 1024,
                  row["need"][2] // 1024, row["ok1"][0], row["ok1"][1], row["ok1"][2],
                  row["ok2"][0], row["ok2"][1], row["ok2"][2],
                  "%.3f / %.3f" % row["ratio"] if row["ratio"] else "-"))
    if a.json:
        with open(a.json, "w") as f:
            json.dump(out, f, indent=1)
    pack.close()


# --- profiles --------------------------------------------------------------------

def prefs_with(**kw):
    p = dict(profile.DEFAULT)
    p.update(kw)
    return p


PROFILE_TRIPS = [
    ("Elephant and Castle", "New Cross Gate station"),
    ("Hanger Lane station", "White City station"),
    ("Marble Arch", "Elephant and Castle"),
    ("Paddington station", "Stratford station"),
    ("Trafalgar Square", "Kingston station"),
    ("Limehouse Basin", "Victoria Park, Hackney"),
    ("Hackney Wick station", "Tottenham Hale station"),
    ("Little Venice", "Kensal Green station"),
]
PROFILES = [
    ("default", {}),
    ("bigger roads None", {"big": profile.NONE}),
    ("bigger roads More", {"big": profile.MORE}),
    ("small roads Less", {"small": profile.LESS}),
    ("cycle lanes Less", {"cycle": profile.LESS}),
    ("cycle lanes None", {"cycle": profile.NONE}),
    ("paths and tow paths More", {"paths": profile.MORE}),
    ("paths and tow paths More, gravel More", {"paths": profile.MORE, "gravel": profile.MORE}),
    ("paths and tow paths None", {"paths": profile.NONE}),
    ("steps and ferries allowed", {"steps": 1}),
    ("gravel More, off-road Less", {"gravel": profile.MORE, "offroad": profile.LESS}),
]


def cmd_profiles(a):
    pack = NetPack(a.pack)
    rows = []
    for src, dst in PROFILE_TRIPS:
        print("\n**%s to %s** (%.1f km as the crow flies)\n" % (
            src, dst, crow_m(PLACES[src], PLACES[dst]) / 1000.0))
        print("| settings | km | min | bigger roads | small roads | cycle lanes | tow paths | "
              "paths | on foot | ferry | gravel | off-road | notes |")
        print("|---|---|---|---|---|---|---|---|---|---|---|---|---|")
        for name, change in PROFILES:
            r = search(pack, PLACES[src], PLACES[dst], 64 * MIB, prefs=prefs_with(**change))
            if not r["ok"]:
                print("| %s | no route (%s) |" % (name, r["reason"]))
                continue
            s = r["summary"]
            rows.append({"from": src, "to": dst, "settings": name, "km": s.length_m / 1000.0,
                         "kinds": s.kinds, "surfaces": s.surfaces, "notes": s.notes(),
                         "settled": r["st"]["settled"]})
            print("| %s | %.1f | %d | %s | %s |" % (
                name, s.length_m / 1000.0, int(s.seconds / 60.0 + 0.5),
                " | ".join("%d %%" % int(s.share(k) + 0.5) for k in
                           summary.KINDS + ("gravel", "off-road")),
                "; ".join(s.notes()) or "-"))
    if a.json:
        with open(a.json, "w") as f:
            json.dump(rows, f, indent=1)
    pack.close()


# --- re-join ---------------------------------------------------------------------

def route_points(route):
    """[(x, y, metres from the start)] of a Route."""
    p = route.pts
    out = []
    d = 0.0
    for i in range(len(p) // 2):
        if i:
            d += math.hypot(p[2 * i] - p[2 * i - 2], p[2 * i + 1] - p[2 * i - 1]) * \
                metres_per_unit(p[2 * i + 1])
        out.append((p[2 * i], p[2 * i + 1], d))
    return out


def point_at(pts, d):
    for i in range(1, len(pts)):
        if pts[i][2] >= d:
            a, b = pts[i - 1], pts[i]
            t = (d - a[2]) / (b[2] - a[2]) if b[2] > a[2] else 0.0
            return (int(a[0] + (b[0] - a[0]) * t), int(a[1] + (b[1] - a[1]) * t), i)
    return (pts[-1][0], pts[-1][1], len(pts) - 1)


def rejoin(pack, route, left_at_m, off_m, window_m, mem, spacing_m=150.0, max_targets=30):
    """The rider left `route` at left_at_m and is off_m to its side. Search
    back onto the route within window_m ahead. -> dict."""
    pts = route_points(route)
    total = pts[-1][2]
    x, y, i = point_at(pts, left_at_m)
    a, b = pts[max(0, i - 1)], pts[i]
    dx, dy = b[0] - a[0], b[1] - a[1]
    n = math.hypot(dx, dy) or 1.0
    k = off_m / metres_per_unit(y) / n
    pos = (int(x - dy * k), int(y + dx * k))
    tm = Timed(c7route)
    r = Router(pack, tm, mem_bytes=mem)
    out = {"window_m": window_m, "off_m": off_m}
    try:
        wall0 = time.perf_counter()
        src = r.snap(pos[0], pos[1])
        end = min(total, left_at_m + window_m)
        step = max(spacing_m, (end - left_at_m) / max_targets)
        targets = []
        t0 = time.perf_counter()
        d = left_at_m
        while d <= end + 1.0:
            px, py, _i = point_at(pts, d)
            s = r.snap(px, py)
            if s is not None and s.dist_m < 30.0:
                targets.append((s, int((end - d) * 10.0)))
            d += step
        out["snap_ms"] = (time.perf_counter() - t0) * 1000.0
        out["targets"] = len(targets)
        ex, ey, _i = point_at(pts, end)
        tm.run_s = 0.0
        for _ in r.find(src, targets, (ex, ey), keep_cache=False):
            pass
        res = r.result
        py_s = time.perf_counter() - wall0 - tm.run_s - tm.put_s
        st = res.stats
        joined = left_at_m + (end - left_at_m) - targets[res.join][1] / 10.0
        out.update({"ok": True, "detour_m": res.length_dm / 10.0, "joined_m": joined,
                    "skipped_m": joined - left_at_m, "settled": st["settled"],
                    "labelled": st["labelled"], "need": memory_needed(st),
                    "tiles": st["tiles_put"], "bytes": st["bytes_put"],
                    "run_ms": tm.run_s * 1000.0, "epsilon": res.epsilon,
                    "py_ms": py_s * 1000.0,
                    "device_s": device_s(tm.run_s, st["tiles_put"], st["bytes_put"], py_s),
                    "route": res})
    except RouteError as e:
        out.update({"ok": False, "reason": e.reason})
    finally:
        r.close()
    return out


REJOIN_CASES = [
    ("Stratford station", "Battersea Power Station", 0.4, 400.0),
    ("Stratford station", "Battersea Power Station", 0.7, 800.0),
    ("Trafalgar Square", "Kingston station", 0.5, 600.0),
    ("Bromley South station", "High Barnet station", 0.3, 1000.0),
]


def cmd_rejoin(a):
    pack = NetPack(a.pack)
    mem = int(a.mem * MIB)
    print("| route | left at km | off route by m | window km | targets | detour km | rejoined "
          "km ahead | labels closed | memory needed KB | tiles read | host ms: search / "
          "Python | device est. s |")
    print("|---|---|---|---|---|---|---|---|---|---|---|---|")
    rows = []
    for src, dst, share, off in REJOIN_CASES:
        base = search(pack, PLACES[src], PLACES[dst], 64 * MIB)
        if not base["ok"]:
            continue
        total = base["route"].length_dm / 10.0
        for window in (2000.0, 5000.0):
            r = rejoin(pack, base["route"], total * share, off, window, mem)
            if not r["ok"]:
                print("| %s to %s | %.1f | %d | %d | failed: %s |" % (
                    src, dst, total * share / 1000.0, off, window / 1000, r["reason"]))
                continue
            rows.append(dict((k, v) for k, v in r.items() if k != "route"))
            print("| %s to %s | %.1f | %d | %d | %d | %.2f | %.2f | %d | %d | %d | %.2f / %.1f "
                  "| %.1f |" % (src, dst, total * share / 1000.0, off, window / 1000,
                                r["targets"], r["detour_m"] / 1000.0, r["skipped_m"] / 1000.0,
                                r["settled"], r["need"] // 1024, r["tiles"], r["run_ms"],
                                r["py_ms"], r["device_s"]))
    if a.json:
        with open(a.json, "w") as f:
            json.dump(rows, f, indent=1)
    pack.close()


def cmd_one(a):
    pack = NetPack(a.pack)
    pa = tuple(float(v) for v in a.src.split(","))
    pb = tuple(float(v) for v in a.dst.split(","))
    r = search(pack, pa, pb, int(a.mem * MIB), repeat=a.repeat)
    if not r["ok"]:
        print("failed: %s %r" % (r["reason"], r.get("st")))
        return 1
    s = r["summary"]
    st = r["st"]
    print("%.2f km, %d min, climb %s m, weight %.1f; %s; %s" % (
        s.length_m / 1000.0, int(s.seconds / 60 + 0.5),
        "%d" % s.ascent_m if s.ascent_m is not None else "-", r["epsilon"], fmt_kinds(s),
        "; ".join(s.notes()) or "no notes"))
    print("labels closed %d, labels %d, heap peak %d, tiles %d (%d bytes), memory needed %d KB; "
          "host: search %.2f ms, Python %.2f ms; about %.1f s on the device" % (
              st["settled"], st["labelled"], st["heap_peak"], st["tiles_put"], st["bytes_put"],
              memory_needed(st) // 1024, r["run_s"] * 1000.0, r["py_s"] * 1000.0,
              device_s(r["run_s"], st["tiles_put"], st["bytes_put"], r["py_s"])))
    pack.close()
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    for name in ("trips", "study", "profiles", "rejoin", "one"):
        p = sub.add_parser(name)
        p.add_argument("pack")
        p.add_argument("--mem", type=float, default=1.5)
        p.add_argument("--json")
        p.add_argument("--steps", action="store_true",
                       help='"Allow steps and ferries" on (default: off, as on the device)')
        if name == "study":
            p.add_argument("--pairs", type=int, default=280)
            p.add_argument("--seed", type=int, default=1)
            p.add_argument("--box", default="-0.42,51.36,0.16,51.64")
            p.add_argument("--exact-km", type=float, default=15.0)
        if name == "one":
            p.add_argument("src")
            p.add_argument("dst")
            p.add_argument("--repeat", type=int, default=1)
    a = ap.parse_args(argv)
    global STEPS
    STEPS = 1 if a.steps else 0
    return {"trips": cmd_trips, "study": cmd_study, "profiles": cmd_profiles,
            "rejoin": cmd_rejoin, "one": cmd_one}[a.cmd](a) or 0


if __name__ == "__main__":
    sys.exit(main())
