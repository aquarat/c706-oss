# SPDX-License-Identifier: GPL-3.0-or-later
"""The route search on the C706: search times and memory for the trips of
docs/design/routing.md, getting back onto a route, the memory cap's clean
failure, and a search sharing the core-0 worker with a map job (decision
261230-132500-126).

On the device, from a fresh boot with the app not running:

    python tools/repl_run.py /dev/cu.usbmodem1101 tools/route_bench.py --idle 120
    python tools/repl_run.py PORT tools/route_bench.py --prefix 'CASES = ("trips",)'

Under the unix port or CPython the slices run in the caller (c7route.ASYNC
0), so only the code paths are exercised:

    build/mpunix/micropython -X heapsize=32M tools/route_bench.py london.c7n [london.c7m]
    .venv/bin/python tools/route_bench.py london.c7n

Cases (CASES, all by default), each result printed as one "R {json}" line:

  trips   TRIPS (public landmarks in London), default settings: both ends
          snapped, the search, the route's geometry and junction records
          (c7route.trace), cues, the summary with its profile, the line in
          the matcher's plane. ms per part: `run` the C search slices
          (on the worker), `read` the tile reads from the eMMC, `put` the
          copies into the search's cache, `build` the geometry, and what the
          Python driver itself took (`drv`); labels closed, tiles, memory
          the search filled, PSRAM free before / while / after.
  rejoin  the rider 400-1000 m to the left of a found route: targets every
          150 m from 200 m behind to 3 km ahead (c706.routing.rejoin), the
          search, the detour's geometry
  cap     a trip that needs more than the 1.5 MiB block (default settings,
          across the Thames east of Greenwich): both weights tried, then
          RouteError("too_long"); PSRAM free before, while and after
  mapjob  with a map pack beside the routing pack: a map job alone, a
          search alone, a search started while a map job runs, and a map
          job posted in the middle of a search (it waits for the search:
          c7map.aux_info counts it)
"""

import gc
import sys

try:
    from time import ticks_us, ticks_diff
except ImportError:
    import time as _t

    def ticks_us():
        return int(_t.perf_counter() * 1000000)

    def ticks_diff(a, b):
        return a - b

MPY = sys.implementation.name == "micropython"
if not MPY:
    import os
    _root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    sys.path.insert(0, _root + "/sim/hostmods")
    sys.path.insert(0, _root + "/src")
elif "/" in sys.argv[0] if sys.argv else False:
    sys.path.insert(0, sys.argv[0].rsplit("/", 1)[0] + "/../src")

import json  # noqa: E402

import c7route  # noqa: E402
from c706.maps import proj  # noqa: E402
from c706.routing import cues, line, profile, rejoin, summary  # noqa: E402
from c706.routing.pack import NetPack  # noqa: E402
from c706.routing.router import Router, RouteError  # noqa: E402

try:
    CASES  # noqa: F821 - set by the runner's --prefix
except NameError:
    CASES = ("trips", "rejoin", "cap", "mapjob")

# (from, to): public landmarks (tools/routepack/bench.py PLACES), 1e-7 degrees
TRIPS = (
    ("Trafalgar Square", "St Paul's Cathedral", 515080000, -1281000, 515138000, -984000),
    ("King's Cross", "Elephant and Castle", 515308000, -1238000, 514946000, -1005000),
    ("Paddington", "Camden Lock", 515154000, -1755000, 515413000, -1457000),
    ("Hampstead Heath", "Brixton", 515596000, -1596000, 514627000, -1145000),
    ("King's Cross", "Cutty Sark", 515308000, -1238000, 514828000, -96000),
    ("Stratford", "Battersea Power Station", 515416000, -33000, 514821000, -1446000),
    ("Trafalgar Square", "Kingston", 515080000, -1281000, 514127000, -3012000),
    ("Trafalgar Square", "Enfield Town", 515080000, -1281000, 516521000, -791000),
    ("Wembley Stadium", "Cutty Sark", 515560000, -2796000, 514828000, -96000),
    ("Richmond", "Stratford", 514633000, -3013000, 515416000, -33000),
    ("Bromley South", "High Barnet", 514000000, 174000, 516503000, -1943000),
    ("Kingston", "Romford", 514127000, -3012000, 515748000, 1832000),
    ("Uxbridge", "Romford", 515463000, -4786000, 515748000, 1832000),
)
# (trip index, share of the route ridden, world units to the route's left)
REJOINS = ((5, 0.4, 9000), (5, 0.7, 17000), (6, 0.5, 13000), (10, 0.3, 21000))
CAP = ("Dagenham Dock station", "Abbey Wood station", 515263000, 1466000, 514907000, 1204000)
MAPVIEW = (515080000, -1281000, 15, 30)       # Trafalgar Square, zoom 15, heading 30


def out(d):
    print("R " + json.dumps(d))


def heap():
    try:
        import c7rt
        h = c7rt.heap()
        return None if h is None else h[2]
    except (ImportError, AttributeError):
        return None


class Timed:
    """c7route with its Router's run() and tile_put() timed."""

    def __init__(self, mod):
        self._mod = mod
        self.run_us = 0
        self.put_us = 0
        self.runs = 0
        self.TREC = mod.TREC

    def __getattr__(self, name):
        return getattr(self._mod, name)

    def Router(self, *args):
        outer = self
        inner = self._mod.Router(*args)

        class R:
            def __getattr__(self, name):
                return getattr(inner, name)

            def run(self, n):
                t0 = ticks_us()
                rc = inner.run(n)
                outer.run_us += ticks_diff(ticks_us(), t0)
                outer.runs += 1
                return rc

            def tile_put(self, tx, ty, g):
                t0 = ticks_us()
                rc = inner.tile_put(tx, ty, g)
                outer.put_us += ticks_diff(ticks_us(), t0)
                return rc

        return R()


class Reads:
    """A NetPack whose reads are timed."""

    def __init__(self, pk):
        self.us = 0
        raw = pk._read

        def read(off, n):
            t0 = ticks_us()
            b = raw(off, n)
            self.us += ticks_diff(ticks_us(), t0)
            return b

        pk._read = read


def need(st):
    """Bytes of the block a search with these counters filled."""
    return (st["labelled"] * 16 + st["heap_peak"] * 8 + st["cache_peak"] +
            st["tiles_seen"] * 22 + 1024)


def search(pk, rd, la0, lo0, la1, lo1, prefs=None):
    """One trip. -> (dict of figures, Route or None, Router's prefs)."""
    tm = Timed(c7route)
    d = {}
    gc.collect()
    d["psram_before"] = heap()
    t0 = ticks_us()
    r = Router(pk, tm)
    if prefs is not None:
        r.set_prefs(prefs)
    d["open_ms"] = ticks_diff(ticks_us(), t0) // 1000
    d["psram_while"] = heap()
    route = None
    build = [0]
    raw_build = r._build

    def timed_build(src, targets):
        t = ticks_us()
        v = raw_build(src, targets)
        build[0] += ticks_diff(ticks_us(), t)
        return v

    r._build = timed_build
    try:
        rd.us = 0
        r0 = pk.reads
        b0 = pk.read_bytes
        t0 = ticks_us()
        a = r.snap(*proj.world(la0, lo0))
        b = r.snap(*proj.world(la1, lo1))
        d["snap_ms"] = ticks_diff(ticks_us(), t0) // 1000
        d["snap_read_ms"] = rd.us // 1000
        rd.us = 0
        t0 = ticks_us()
        for _ in r.find(a, [(b, 0)], None, False):
            pass
        route = r.result
        t_find = ticks_diff(ticks_us(), t0)
        st = route.stats
        d.update({"ok": True, "find_ms": t_find // 1000, "run_ms": tm.run_us // 1000,
                  "put_ms": tm.put_us // 1000, "read_ms": rd.us // 1000,
                  "build_ms": build[0] // 1000, "slices": tm.runs,
                  "drv_ms": (t_find - tm.run_us - rd.us - tm.put_us - build[0]) // 1000,
                  "settled": st["settled"], "tiles": st["tiles_put"],
                  "kb_read": (pk.read_bytes - b0) // 1024, "reads": pk.reads - r0,
                  "need_kb": need(st) // 1024, "weight": route.epsilon,
                  "km": route.length_dm / 10000.0, "points": len(route.pts) // 2,
                  "nodes": route.nodes})
    except RouteError as e:
        d.update({"ok": False, "reason": e.reason, "tries": r.tries,
                  "fail_ms": ticks_diff(ticks_us(), t0) // 1000, "run_ms": tm.run_us // 1000,
                  "read_ms": rd.us // 1000, "psram_failed": heap()})
    prefs = r.prefs
    r.close()
    gc.collect()
    d["psram_after"] = heap()
    return d, route, prefs


def after(route, prefs):
    """What follows a found route before it can be shown and followed, ms."""
    d = {}
    t0 = ticks_us()
    cs = cues.make(route)
    d["cues_ms"] = ticks_diff(ticks_us(), t0) // 1000
    t0 = ticks_us()
    s = summary.summarise(route, prefs)
    d["summary_ms"] = ticks_diff(ticks_us(), t0) // 1000
    t0 = ticks_us()
    x, y, dist, _loc = line.geometry(route.pts)
    d["line_ms"] = ticks_diff(ticks_us(), t0) // 1000
    d["cues"] = len(cues.place(cs, dist))
    d["climb_m"] = None if s.ascent_m is None else int(s.ascent_m)
    d["min"] = int(s.seconds / 60 + 0.5)
    return d, dist


def case_trips(pk, rd):
    for i in range(len(TRIPS)):
        t = TRIPS[i]
        d, route, prefs = search(pk, rd, t[2], t[3], t[4], t[5])
        d["case"] = "trip"
        d["trip"] = "%s to %s" % (t[0], t[1])
        if route is not None:
            d.update(after(route, prefs)[0])
        out(d)
        route = None
        gc.collect()


def case_rejoin(pk, rd):
    for ti, share, side in REJOINS:
        t = TRIPS[ti]
        d0, route, prefs = search(pk, rd, t[2], t[3], t[4], t[5])
        if route is None:
            out({"case": "rejoin", "trip": t[0], "ok": False, "reason": d0.get("reason")})
            continue
        _d, dist = after(route, prefs)
        ln = line.Line(route.pts, dist)
        along = ln.total * share
        x, y = ln.point_at(along)
        x2, y2 = ln.point_at(along + 60.0)
        nrm = c7route.norm(x2 - x, y2 - y) or 1
        tm = Timed(c7route)
        gc.collect()
        before = heap()
        r = Router(pk, tm)
        r.epsilons = rejoin.EPSILONS
        d = {"case": "rejoin", "trip": "%s to %s" % (t[0], t[1]), "at_km": along / 1000.0}
        try:
            rd.us = 0
            t0 = ticks_us()
            here = r.snap(x - (y2 - y) * side // nrm, y + (x2 - x) * side // nrm)
            tg, aim, ds = rejoin.targets(r, ln, along)
            d["targets_ms"] = ticks_diff(ticks_us(), t0) // 1000
            d["targets_read_ms"] = rd.us // 1000
            d["targets"] = len(tg)
            d["off_m"] = int(here.dist_m) if here is not None else None
            rd.us = 0
            t0 = ticks_us()
            for _ in r.find(here, tg, aim, False):
                pass
            back = r.result
            st = back.stats
            d.update({"ok": True, "find_ms": ticks_diff(ticks_us(), t0) // 1000,
                      "run_ms": tm.run_us // 1000, "read_ms": rd.us // 1000,
                      "settled": st["settled"], "tiles": st["tiles_put"],
                      "need_kb": need(st) // 1024, "detour_km": back.length_dm / 10000.0,
                      "joins_km_ahead": (ds[back.join] - along) / 1000.0})
            d.update(after(back, r.prefs)[0])
        except RouteError as e:
            d.update({"ok": False, "reason": e.reason})
        r.close()
        gc.collect()
        d["psram_before"] = before
        d["psram_after"] = heap()
        out(d)


def case_cap(pk, rd):
    d, route, _p = search(pk, rd, CAP[2], CAP[3], CAP[4], CAP[5])
    d["case"] = "cap"
    d["trip"] = "%s to %s" % (CAP[0], CAP[1])
    out(d)
    # and the search block is usable again at once
    t = TRIPS[0]
    d, route, _p = search(pk, rd, t[2], t[3], t[4], t[5])
    out({"case": "cap_after", "ok": d.get("ok"), "find_ms": d.get("find_ms"),
         "psram_after": d.get("psram_after")})


def case_mapjob(pk, rd, map_paths):
    import c7map
    import gfx
    from array import array
    from c706.maps.pack import Pack
    from c706.maps.view import MapView
    from c706.maps import style

    class Rec(MapView):
        rec = None

        def _flush(self, surf, tiles, org, st, scale_q16, c14, s14):
            if self.rec is not None:
                self.rec.append((list(tiles), array("i", org[:2 * len(tiles)]), st, scale_q16,
                                 c14, s14))
            return MapView._flush(self, surf, tiles, org, st, scale_q16, c14, s14)

    packs = [Pack(p) for p in map_paths]
    mv = Rec(packs, gfx, c7map, canvas_margin=48, async_raster=False)
    la, lo, z, hd = MAPVIEW
    mv.rec = []
    surf = gfx.Surface(320, 452)
    mv.render(surf, 0, 0, 320, 452, la, lo, z, heading=hd, labels=0)
    bs = mv.rec
    mv.rec = None
    surf.deinit()
    # the largest batch as the job
    job = None
    for b in bs:
        if job is None or len(b[0]) > len(job[0]):
            job = b
    cv = gfx.Surface(416, 548)
    bg = style.colour("day", "background")

    def post():
        c7map.post(cv, job[0], job[1], job[2], job[3], job[4], job[5], bg)

    t = TRIPS[4]
    # 1. the map job alone
    t0 = ticks_us()
    post()
    c7map.wait()
    alone_map = ticks_diff(ticks_us(), t0)
    c7map.result()
    # 2. the search alone
    d1, _r, _p = search(pk, rd, t[2], t[3], t[4], t[5])
    # 3. a search started while a map job runs: its first slice waits for it
    info0 = c7map.aux_info()
    t0 = ticks_us()
    post()
    d2, _r, _p = search(pk, rd, t[2], t[3], t[4], t[5])
    t_search = ticks_diff(ticks_us(), t0)
    c7map.wait()
    c7map.result()
    info1 = c7map.aux_info()
    # 4. a map job posted in the middle of a search: it waits for the search
    r = Router(pk, c7route)
    a = r.snap(*proj.world(t[2], t[3]))
    b = r.snap(*proj.world(t[4], t[5]))
    n = 0
    posted = None
    waited = None
    busy_at_end = None
    t0 = ticks_us()
    for _ in r.find(a, [(b, 0)], None, False):
        n += 1
        if n == 20:
            posted = ticks_us()
            post()
    t_find = ticks_diff(ticks_us(), t0)
    busy_at_end = bool(c7map.busy())
    c7map.wait()
    if posted is not None:
        waited = ticks_diff(ticks_us(), posted)
    rc = c7map.result()
    info2 = c7map.aux_info()
    r.close()
    out({"case": "mapjob", "async": getattr(c7map, "ASYNC", None),
         "map_alone_ms": alone_map // 1000, "search_alone_ms": d1.get("find_ms"),
         "search_behind_map_ms": d2.get("find_ms"), "both_ms": t_search // 1000,
         "slices": d2.get("slices"), "search_with_job_posted_ms": t_find // 1000,
         "job_busy_when_search_ended": busy_at_end,
         "job_done_after_post_ms": None if waited is None else waited // 1000,
         "job_rc": rc, "held_jobs": info2[1] - info0[1], "aux_slices": info2[0] - info0[0],
         "held_in_case_3": info1[1] - info0[1]})
    cv.deinit()
    for p in packs:
        p.close()


def main(net=None, maps=None):
    if net is None:
        try:
            from c706.hal.device import mount_storage
            mount_storage()
        except Exception as e:  # noqa: BLE001 - a bench
            print("mount", e)
        net = "/sd/c706/maps/gb-london.c7n"
        maps = ["/sd/c706/maps/gb.c7m"]
    pk = NetPack(net)
    rd = Reads(pk)
    out({"case": "start", "pack": pk.meta.get("id"), "tiles": pk.count,
         "async": getattr(c7route, "ASYNC", 0), "mem_max": getattr(c7route, "MEM_MAX", None),
         "psram_free": heap(), "gc_free": gc.mem_free() if MPY else 0})
    t0 = ticks_us()
    profile.table()
    out({"case": "table", "ms": ticks_diff(ticks_us(), t0) // 1000})
    if "trips" in CASES:
        case_trips(pk, rd)
    if "rejoin" in CASES:
        case_rejoin(pk, rd)
    if "cap" in CASES:
        case_cap(pk, rd)
    if "mapjob" in CASES and maps:
        try:
            case_mapjob(pk, rd, maps)
        except (OSError, ImportError) as e:
            out({"case": "mapjob", "error": repr(e)})
    out({"case": "end", "psram_free": heap()})
    pk.close()
    print("DONE")


if __name__ == "__main__":
    if len(sys.argv) >= 2:
        main(sys.argv[1], sys.argv[2:3] or None)
    else:
        main()
