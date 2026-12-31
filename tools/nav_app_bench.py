# SPDX-License-Identifier: GPL-3.0-or-later
"""Navigation in the real app on the C706: what the UI loop does while a
route is found (docs/design/routing.md, "On the C706").

    python tools/repl_run.py /dev/cu.usbmodem1101 tools/nav_app_bench.py --idle 60

Starts the app as c706_boot does (c706.main.device_main), from a fresh boot,
with a driver task that puts a fixed position in the telemetry store (the
GNSS receiver's own fix is kept out; no ride is started, so nothing is
recorded) and then, through the navigation core (app.nav.guide) as the
phone's nav.goto would:

  dest     a destination across London from the map page: the search in its
           thread, then the preview screen with its map
  go       Go: the found route on the map page
  reroute  the rider 300 m off the route and moving: "Off route", the route
           found again and followed
  cap      a trip that needs more than the 1.5 MiB block: "Route too long"
           on the screen, the memory given back
  mapjob   a destination sent in the same moment as the map page jumps to
           cold tiles (a map job and a search wanting the core-0 worker)

For each case, between its start and its end: the longest and the median
gap between two touch polls (App.poll_touch: the UI loop's rhythm), the
longest App.frame(), the asyncio loop's worst lateness (a 10 ms task) and
each stop of 100 ms or more, the app's own garbage collections and the
longest, the longest Nav.step(), the least PSRAM free seen, the search's
own parts (C slices, tile reads, cache copies), its phases, the case's times.
One "R {json}" line per case, then "DONE"; the device resets itself at the end.

Prefix variables: SHOTS = True prints screenshots as "SHOT tag w h" plus
base64 "B ..." lines (RGB565) for the preview, the followed route and the
failure screen. CASES picks the cases.

The recent destinations and the start position on the device are put back as
they were, and guidance is stopped, before the bench ends.
"""

import gc
import json
import time

try:
    SHOTS  # noqa: F821 - set by the runner
except NameError:
    SHOTS = False
try:
    CASES  # noqa: F821
except NameError:
    CASES = ("dest", "go", "reroute", "cap", "mapjob")
try:
    BENCH_TASKS  # noqa: F821 - time every asyncio task's steps (as map_core0_app_bench.py)
except NameError:
    BENCH_TASKS = False

# public landmarks (as tools/route_bench.py)
KINGS_CROSS = (515308000, -1238000)
CUTTY_SARK = (514828000, -96000)
DAGENHAM_DOCK = (515263000, 1466000)
ABBEY_WOOD = (514907000, 1204000)
TRAFALGAR = (515080000, -1281000)
ST_PAULS = (515138000, -984000)

S = {"gaps": [], "frames": [], "lag": [], "run": True, "last_poll": None, "psram_min": None,
     "step": [], "render": [], "draw_map": [], "big": [], "gc0": 0}
# where a search's time goes (us, wall time in the search thread, so with its
# waits for the interpreter): C slices on the worker, tile reads, copies into
# the cache; and its phases: snapping, the search loop with the route's
# geometry, the summary, the cues, the route object
T = {"run": 0, "runs": 0, "put": 0, "read": 0, "reads": 0, "snap": 0, "find": 0,
     "summary": 0, "cues": 0, "route": 0, "targets": 0}
CUR = [None, 0.0, 0.0]          # (lat_e7, lon_e7), speed m/s, heading


def _out(d):
    print("R " + json.dumps(d))


STEPS = {}


class _Timed:
    """A coroutine wrapper that records how long each step runs (the time
    the asyncio loop spends in it before it yields)."""

    def __init__(self, name, coro):
        self.name = name
        self.coro = coro

    def _note(self, us):
        e = STEPS.get(self.name)
        if e is None:
            e = STEPS[self.name] = [0, 0, 0]       # max us, total us, steps
        if us > e[0]:
            e[0] = us
        e[1] += us
        e[2] += 1

    def send(self, v):
        t = time.ticks_us()
        try:
            return self.coro.send(v)
        finally:
            self._note(time.ticks_diff(time.ticks_us(), t))

    def throw(self, *a):
        t = time.ticks_us()
        try:
            return self.coro.throw(*a)
        finally:
            self._note(time.ticks_diff(time.ticks_us(), t))

    def close(self):
        return self.coro.close()


def _wrap_tasks():
    import asyncio
    orig = asyncio.create_task

    def create_task(coro):
        nm = repr(coro)
        try:
            nm = coro.__name__
        except AttributeError:
            pass
        return orig(_Timed(nm, coro))
    asyncio.create_task = create_task


def _tasks(case):
    """The asyncio tasks' longest steps since the last call."""
    if not BENCH_TASKS:
        return
    top = sorted(STEPS.items(), key=lambda kv: -kv[1][0])[:8]
    _out({"case": case + "_tasks", "longest_step_ms": [[str(k)[:40], e[0] // 1000, e[2]]
                                                        for k, e in top]})
    STEPS.clear()


def _psram():
    try:
        import c7rt
        h = c7rt.heap()
        return None if h is None else h[2]
    except (ImportError, AttributeError):
        return None


def _patch():
    import c706.app as A
    orig_poll = A.App.poll_touch

    def poll_touch(self, now):
        t = time.ticks_ms()
        lp = S["last_poll"]
        if lp is not None:
            S["gaps"].append(time.ticks_diff(t, lp))
        S["last_poll"] = t
        return orig_poll(self, now)
    A.App.poll_touch = poll_touch
    orig_frame = A.App.frame

    def frame(self, now=None):
        t = time.ticks_us()
        r = orig_frame(self, now)
        S["frames"].append(time.ticks_diff(time.ticks_us(), t) // 1000)
        return r
    A.App.frame = frame
    orig_ui = A.App.ui_task

    async def ui_task(self):
        if not getattr(self, "_bench", False):
            self._bench = True
            import asyncio
            asyncio.create_task(_driver(self))
        await orig_ui(self)
    A.App.ui_task = ui_task

    def timed(cls, name, key):
        orig = getattr(cls, name)

        def f(*a, **k):
            t = time.ticks_us()
            try:
                return orig(*a, **k)
            finally:
                S[key].append(time.ticks_diff(time.ticks_us(), t) // 1000)
        setattr(cls, name, f)
    from c706.route import nav as N
    from c706.ui import nav_ui
    from c706.ui.pages import map as MP
    timed(N.Nav, "step", "step")
    timed(nav_ui.PreviewScreen, "render", "render")
    timed(MP.MapPage, "draw_map", "draw_map")
    # the search's own parts
    from c706.routing import pack as RP
    raw_read = RP.NetPack._read

    def read(self, off, n):
        t = time.ticks_us()
        try:
            return raw_read(self, off, n)
        finally:
            T["read"] += time.ticks_diff(time.ticks_us(), t)
            T["reads"] += 1
    RP.NetPack._read = read

    def phase(obj, name, key):
        orig = getattr(obj, name)

        def f(*a, **k):
            t = time.ticks_us()
            try:
                return orig(*a, **k)
            finally:
                T[key] += time.ticks_diff(time.ticks_us(), t)
        setattr(obj, name, f)
    from c706.routing import router as RT
    from c706.routing import summary as SM
    from c706.routing import cues as CU
    from c706.routing import rejoin as RJ
    phase(RT.Router, "snap", "snap")
    phase(SM, "summarise", "summary")
    phase(CU, "make", "cues")
    phase(RJ, "targets", "targets")
    raw_find = RT.Router.find

    def find(self, *a, **k):
        t = time.ticks_us()
        try:
            for v in raw_find(self, *a, **k):
                yield v
        finally:
            T["find"] += time.ticks_diff(time.ticks_us(), t)
    RT.Router.find = find
    from c706.route import computed as CR
    raw_init = CR.ComputedRoute.__init__

    def init(self, *a, **k):
        t = time.ticks_us()
        try:
            raw_init(self, *a, **k)
        finally:
            T["route"] += time.ticks_diff(time.ticks_us(), t)
    CR.ComputedRoute.__init__ = init


class _Mod:
    """c7route with its Router's run() and tile_put() timed."""

    def __init__(self, mod):
        self._mod = mod
        self.TREC = mod.TREC

    def __getattr__(self, name):
        return getattr(self._mod, name)

    def Router(self, *args):
        inner = self._mod.Router(*args)

        class R:
            def __getattr__(self, name):
                return getattr(inner, name)

            def run(self, n):
                t0 = time.ticks_us()
                rc = inner.run(n)
                T["run"] += time.ticks_diff(time.ticks_us(), t0)
                T["runs"] += 1
                return rc

            def tile_put(self, tx, ty, g):
                t0 = time.ticks_us()
                rc = inner.tile_put(tx, ty, g)
                T["put"] += time.ticks_diff(time.ticks_us(), t0)
                return rc

        return R()


def _parts():
    d = {"run_ms": T["run"] // 1000, "slices": T["runs"], "put_ms": T["put"] // 1000,
         "read_ms": T["read"] // 1000, "reads": T["reads"],
         "phases_ms": {"snap": T["snap"] // 1000, "find": T["find"] // 1000,
                       "summary": T["summary"] // 1000, "cues": T["cues"] // 1000,
                       "route": T["route"] // 1000, "targets": T["targets"] // 1000}}
    for k in T:
        T[k] = 0
    return d


def _put(app):
    p = CUR[0]
    if p is None:
        return
    app.tel.put("lat", p[0] * 1e-7)
    app.tel.put("lon", p[1] * 1e-7)
    app.tel.put("heading", CUR[2])
    app.tel.put("speed", CUR[1])


def _hold_gnss(app):
    g = getattr(app, "gnss", None)
    if g is not None and hasattr(g, "_put"):
        orig = g._put

        def put(k, v):
            if k in ("lat", "lon", "heading", "gnss_speed", "speed"):
                return
            orig(k, v)
        g._put = put
    app.position_e7 = lambda: CUR[0] if CUR[0] is not None else (None, None)


async def _putter(app):
    import asyncio
    while S["run"]:
        _put(app)
        await asyncio.sleep_ms(100)


async def _lagger():
    import asyncio
    while S["run"]:
        t = time.ticks_ms()
        await asyncio.sleep_ms(10)
        lag = time.ticks_diff(time.ticks_ms(), t) - 10
        S["lag"].append(lag)
        if lag >= 100:
            S["big"].append(lag)          # a long stop of the loop
        p = _psram()
        if p is not None and (S["psram_min"] is None or p < S["psram_min"]):
            S["psram_min"] = p


def _reset():
    S["t0"] = time.ticks_ms()
    S["gaps"] = []
    S["frames"] = []
    S["lag"] = []
    S["step"] = []
    S["render"] = []
    S["draw_map"] = []
    S["big"] = []
    app = S.get("app")
    if app is not None:
        S["gc0"] = getattr(app, "gc_runs", 0)
        app.gc_max_ms = 0
    S["psram_min"] = _psram()


def _summary():
    g = sorted(S["gaps"]) or [0]
    f = sorted(S["frames"]) or [0]
    lg = sorted(S["lag"]) or [0]
    return {"window_ms": time.ticks_diff(time.ticks_ms(), S["t0"]),
            "poll_gap_max": g[-1], "poll_gap_p50": g[len(g) // 2],
            "poll_gaps_over_50": sum(1 for x in g if x > 50),
            "poll_gaps_over_100": sum(1 for x in g if x > 100), "polls": len(g),
            "frame_max": f[-1], "frame_p50": f[len(f) // 2], "frames": len(f),
            "loop_lag_max": lg[-1], "loop_lag_p50": lg[len(lg) // 2],
            "nav_step_max": max(S["step"]) if S["step"] else 0,
            "preview_render_ms": S["render"][-6:], "draw_map_max": max(S["draw_map"])
            if S["draw_map"] else 0, "stops_ms": S["big"][:16],
            "app_gc_runs": getattr(S.get("app"), "gc_runs", 0) - S["gc0"],
            "app_gc_max_ms": getattr(S.get("app"), "gc_max_ms", None),
            "psram_min": S["psram_min"], "psram_now": _psram()}


def _shot(app, tag):
    if not SHOTS:
        return
    import binascii
    sf = app.hal.display.surface
    b = sf.buffer()
    print("SHOT %s %d %d" % (tag, sf.width, sf.height))
    n = len(b)
    i = 0
    while i < n:
        print("B " + binascii.b2a_base64(b[i:i + 3000]).decode().strip())
        i += 3000
    print("SHOTEND")


async def _until(cond, limit_ms):
    """ms until cond() holds, -1 after limit_ms."""
    import asyncio
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < limit_ms:
        if cond():
            return time.ticks_diff(time.ticks_ms(), t0)
        await asyncio.sleep_ms(5)
    return -1


def _stats(g):
    st = g.last_stats
    if st is None:
        return {}
    d = {}
    for k in ("settled", "tiles_put", "bytes_put", "heap_peak", "cache_peak"):
        v = st.get(k)
        if v is not None:
            d[k] = v
    return d


async def _map_fresh(pg, limit_ms=6000):
    v = pg.view
    return await _until(lambda: pg.drawn and not pg.stale and not pg._map_dirty and
                        not getattr(v, "pending", False), limit_ms)


async def _driver(app):
    import asyncio
    from c706.ui import nav_ui
    g = app.nav.guide
    S["app"] = app
    keep = (list(g.recent), g.start)
    import c7route
    proxy = _Mod(c7route)
    g._mod = lambda: proxy
    try:
        await asyncio.sleep_ms(4000)            # boot: display, devices
        idx = None
        for i in range(len(app.pages)):
            if app.pages[i].kind == "map":
                idx = i
                break
        if idx is None:
            _out({"case": "error", "msg": "no map page"})
            return
        if g.guiding is not None or g.pending is not None:
            g.cancel()
            g.stop()
        CUR[0] = KINGS_CROSS
        _hold_gnss(app)
        asyncio.create_task(_putter(app))
        asyncio.create_task(_lagger())
        app.set_page(idx)
        pg = app.page
        pg.zoom = 15
        await asyncio.sleep_ms(1500)
        fresh = await _map_fresh(pg)
        from c706.routing import pack as RP
        _out({"case": "start", "map_page": idx, "map_fresh_ms": fresh, "free": gc.mem_free(),
              "psram": _psram(), "prefs": g.prefs(),
              "packs": [p for p, _h in RP.list_packs(app.root)],
              "routing": app.settings.get("nav_routing"),
              "ride": app.ride.state})
        # the loop at rest on the map page, for comparison
        _reset()
        await asyncio.sleep_ms(3000)
        d = _summary()
        d["case"] = "idle_on_map"
        _out(d)

        if "dest" in CASES:
            gc.collect()
            p0 = _psram()
            _reset()
            t0 = time.ticks_ms()
            st = g.goto(CUTTY_SARK[0], CUTTY_SARK[1], "Cutty Sark", False, "phone")
            t_ret = time.ticks_diff(time.ticks_ms(), t0)
            ms = await _until(lambda: g.pending != "searching", 30000)
            d = _summary()
            d.update(_parts())
            d.update({"case": "dest_search", "goto_returned": st, "goto_ms": t_ret,
                      "to_plan_ms": ms, "search_ms": g.last_ms, "state": g.state,
                      "err": g.err, "psram_before": p0, "stats": _stats(g),
                      "km": round(g.plan.dist_m / 1000.0, 2) if g.plan is not None else None,
                      "screen": type(app.top()).__name__ if app.stack else None})
            _out(d)
            # the preview screen: its map is drawn on the worker and shown when done
            _reset()
            top = app.top() if app.stack else None
            ms = await _until(lambda: top is not None and not top.full and
                              not top._map_wait, 8000)
            await asyncio.sleep_ms(300)
            d = _summary()
            d.update({"case": "dest_preview", "map_shown_ms": ms, "free": gc.mem_free(),
                      "job_ms": getattr(top._mv, "job_ms", None) if top is not None and
                      top._mv is not None else None})
            _out(d)
            _shot(app, "preview")

        if "go" in CASES and g.pending == "preview":
            _reset()
            t0 = time.ticks_ms()
            top = app.top()
            STEPS.clear()
            top._go()
            t_go = time.ticks_diff(time.ticks_ms(), t0)
            fresh = await _map_fresh(pg)
            await asyncio.sleep_ms(3500)
            d = _summary()
            ar = app.nav.active
            d.update({"case": "go", "go_ms": t_go, "state": g.state, "map_fresh_ms": fresh,
                      "page": app.page.kind, "route_pts": getattr(ar, "n", None),
                      "cues": len(ar.cues) if ar is not None and getattr(ar, "cues", None)
                      else 0, "left": app.tel.get("route_left"), "eta": app.tel.get("route_eta"),
                      "turn": app.tel.get("route_turn"), "next": app.tel.get("route_next"),
                      "dest_dist": app.tel.get("dest_dist"), "free": gc.mem_free(),
                      "psram": _psram()})
            _out(d)
            _tasks("go")
            _shot(app, "following")

        if "reroute" in CASES and g.guiding == "following":
            from c706.routing.line import lat_e7, lon_e7
            ar = app.nav.active
            ln = ar.line
            # along the route for a few fixes, then 300 m to its side, moving
            CUR[1] = 6.0
            for dd in (60.0, 90.0, 120.0, 150.0, 180.0, 210.0):
                x, y = ln.point_at(dd)
                CUR[0] = (lat_e7(y), lon_e7(x))
                await asyncio.sleep_ms(1000)
            on = ar.matcher.state
            x0, y0 = ln.point_at(600.0)
            x1, y1 = ln.point_at(640.0)
            # world units are about 0.012 m here: 300 m is about 25,000 units
            dx = x1 - x0
            dy = y1 - y0
            n = (dx * dx + dy * dy) ** 0.5 or 1.0
            px = int(x0 - dy / n * 25000)
            py = int(y0 + dx / n * 25000)
            CUR[0] = (lat_e7(py), lon_e7(px))
            before = g.searches
            _reset()
            t_start = await _until(lambda: g.searches > before, 40000)
            _reset()
            ms = await _until(lambda: g.job is None and g.searches > before, 30000)
            d = _summary()
            d.update(_parts())
            ar2 = app.nav.active
            d.update({"case": "reroute", "matcher_before": on, "off_to_search_ms": t_start,
                      "search_ms": g.last_ms, "done_ms": ms, "state": g.state,
                      "new_route": ar2 is not ar, "fails": g._fails, "stats": _stats(g),
                      "km": round(ar2.total / 1000.0, 2) if ar2 is not None else None,
                      "banner": app.banner.title if app.banner is not None else None})
            _out(d)
            fresh = await _map_fresh(pg)
            await asyncio.sleep_ms(500)
            _shot(app, "rerouted")
            CUR[1] = 0.0
            g.stop()
            await asyncio.sleep_ms(500)

        if "cap" in CASES:
            g.cancel()
            g.stop()
            app.close_menus()
            CUR[0] = DAGENHAM_DOCK
            CUR[1] = 0.0
            await asyncio.sleep_ms(1500)
            await _map_fresh(pg)
            gc.collect()
            p0 = _psram()
            _reset()
            g.goto(ABBEY_WOOD[0], ABBEY_WOOD[1], "Abbey Wood station", False, "phone")
            ms = await _until(lambda: g.pending != "searching", 60000)
            d = _summary()
            await asyncio.sleep_ms(500)
            gc.collect()
            d.update(_parts())
            d.update({"case": "cap", "to_fail_ms": ms, "search_ms": g.last_ms,
                      "state": g.state, "err": g.err, "psram_before": p0,
                      "psram_after": _psram(), "stats": _stats(g),
                      "screen": type(app.top()).__name__ if app.stack else None})
            _out(d)
            _shot(app, "too_long")
            # the straight line the screen offers
            top = app.top() if app.stack else None
            if isinstance(top, nav_ui.PreviewScreen) and g.pending == "failed":
                top._go()
                await asyncio.sleep_ms(600)
                _out({"case": "cap_straight", "state": g.state,
                      "line": g.plan.crow if g.plan is not None else None,
                      "m": int(g.plan.dist_m) if g.plan is not None else None})
                _shot(app, "straight")
            g.cancel()
            await asyncio.sleep_ms(300)

        if "mapjob" in CASES:
            g.cancel()
            g.stop()
            app.close_menus()
            CUR[0] = KINGS_CROSS
            await asyncio.sleep_ms(1500)
            await _map_fresh(pg)
            try:
                import c7map
                a0 = c7map.aux_info()
            except (ImportError, AttributeError):
                a0 = None
            # jump the map to cold tiles and send a destination in the same moment
            CUR[0] = TRAFALGAR
            _put(app)
            pg._map_dirty = True
            _reset()
            g.goto(ST_PAULS[0], ST_PAULS[1], "St Paul's Cathedral", False, "phone")
            ms = await _until(lambda: g.pending != "searching", 30000)
            d = _summary()
            a1 = None
            if a0 is not None:
                a1 = c7map.aux_info()
            d.update(_parts())
            d.update({"case": "mapjob", "to_plan_ms": ms, "search_ms": g.last_ms,
                      "state": g.state, "err": g.err, "aux_before": a0, "aux_after": a1})
            _out(d)
            g.cancel()
            fresh = await _map_fresh(pg)
            _out({"case": "mapjob_after", "map_fresh_ms": fresh})
    except Exception as e:  # noqa: BLE001 - a bench: say what broke
        import sys
        sys.print_exception(e)
        _out({"case": "error", "msg": repr(e)})
    finally:
        # leave the device as it was: no guidance, the owner's recent places
        try:
            g.cancel()
            g.stop()
            g.recent = keep[0]
            g.start = keep[1]
            g._save()
        except Exception as e:  # noqa: BLE001
            _out({"case": "error", "msg": "restore: " + repr(e)})
        S["run"] = False
        _out({"case": "end", "listener_error": g.listener_error, "free": gc.mem_free(),
              "psram": _psram()})
        print("DONE")


if BENCH_TASKS:
    _wrap_tasks()
_patch()
import c706.main as _m  # noqa: E402
_m.device_main()
