# SPDX-License-Identifier: GPL-3.0-or-later
"""The real app on the C706 with map renders on the core-0 worker or, for
comparison, on the UI core (decision 261230-003452-106).

    python tools/repl_run.py /dev/cu.usbmodem1101 tools/map_core0_app_bench.py \
        --idle 60 --prefix 'BENCH_MODE = "async"'

Starts the app as c706_boot does (c706.main.device_main), from a fresh boot,
with a driver task that:

- puts a fixed position and heading in the telemetry store and keeps the GNSS
  receiver's own fix out of it (no speed, so no ride or "moving" prompt starts),
- goes to the first map page; for each view jumps the position there (cold
  tiles), then redraws it three times with warm tiles (MapView.invalidate);
  swipes off the map and back after a move; swipes away during a render;
- measures in each window: gaps between touch polls (App.poll_touch) and the
  polls' own time, App.frame() times, MapPage.draw_map and MapView.poll
  times, the asyncio loop's lateness (a 10 ms task), optionally a 10 ms
  Python thread's lateness (BENCH_GIL_PROBE; it needs the GIL, as the NimBLE
  host does for BLE events), and the time until the up-to-date map is on the
  screen.

The GIL probe is off by default: on this port time.sleep_ms(n) ends with a
busy wait of up to one FreeRTOS tick (10 ms, CONFIG_FREERTOS_HZ=100) that
holds the GIL (mp_hal_delay_us), so a thread sleeping 10 ms at a time holds
the GIL most of the time and the app's own task runs 50-60 times slower
(measured 2026-12-30: Gnss.feed 0.59 s per 256 bytes against 10 ms; the
"GNSS stall" of performance review L2 was this). Numbers taken with it on
are not the app's.

Prefix variables: BENCH_MODE "async" (default) or "sync" (the shared MapView
renders on the UI core as before the worker: MapView(async_raster=False)) or
"diag" (9 s idle on the map page only); SHOTS = True prints screenshots as
"SHOT tag w h" plus base64 "B ..." lines (RGB565); BENCH_TASKS = True times
every asyncio task's steps and the GNSS / nRF parsers; BENCH_QUIET = True
leaves out the phone services and the sensor manager; BENCH_GIL_PROBE = True
starts the 10 ms Python thread (see above). One "R {json}" line per
case, then "DONE"; the device resets itself at the end.
"""

import gc
import json
import time

try:
    BENCH_MODE  # noqa: F821 - set by the runner
except NameError:
    BENCH_MODE = "async"

VIEWS = (
    ("Trafalgar z15", 515080000, -1281000, 15, 30.0),
    ("Brighton z14", 508225000, -1372000, 14, 0.0),
    ("Edinburgh z15", 559533000, -31883000, 15, 300.0),
    ("Las Palmas z15", 281235000, -154363000, 15, 0.0),
)

S = {"gaps": [], "frames": [], "late": 0, "late_n": 0, "run": True, "last_poll": None,
     "touch": [], "lag": [], "draw_map": [], "mv_poll": []}


def _out(d):
    print("R " + json.dumps(d))


def _patch():
    import c706.app as A
    orig_poll = A.App.poll_touch

    def poll_touch(self, now):
        t = time.ticks_ms()
        lp = S["last_poll"]
        if lp is not None:
            S["gaps"].append(time.ticks_diff(t, lp))
        S["last_poll"] = t
        t0 = time.ticks_us()
        r = orig_poll(self, now)
        S["touch"].append(time.ticks_diff(time.ticks_us(), t0) // 1000)
        return r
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
    from c706.ui.pages import map as MP
    orig_dm = MP.MapPage.draw_map

    def draw_map(self, surf, lat, lon, head):
        t = time.ticks_us()
        r = orig_dm(self, surf, lat, lon, head)
        S["draw_map"].append(time.ticks_diff(time.ticks_us(), t) // 1000)
        return r
    MP.MapPage.draw_map = draw_map
    from c706.maps import view as MV
    orig_pl = getattr(MV.MapView, "poll", None)     # None: a firmware without the worker

    def poll(self):
        t = time.ticks_us()
        r = orig_pl(self)
        S["mv_poll"].append(time.ticks_diff(time.ticks_us(), t) // 1000)
        return r
    if orig_pl is not None:
        MV.MapView.poll = poll
    # where poll()'s time goes: tile reads, label collection, the label pass
    from c706.maps import labels as LB
    from c706.maps import pack as PK

    def timed(cls, name, key):
        orig = getattr(cls, name)

        def f(*a, **k):
            t = time.ticks_us()
            try:
                return orig(*a, **k)
            finally:
                d = time.ticks_diff(time.ticks_us(), t) // 1000
                S.setdefault(key, []).append(d)
        setattr(cls, name, f)
    timed(PK.Pack, "fetch", "p_fetch")
    timed(LB.Labeller, "collect", "p_collect")
    timed(MV.MapView, "_label_end", "p_label_pass")
    if hasattr(MV.MapView, "_job_begin"):
        timed(MV.MapView, "_job_begin", "p_job_begin")


def _probe():
    """A Python thread that wants to run every 10 ms (needs the GIL)."""
    import _thread

    def run():
        nxt = time.ticks_ms() + 10
        while S["run"]:
            time.sleep_ms(10)
            n = time.ticks_ms()
            d = time.ticks_diff(n, nxt)
            if d > S["late"]:
                S["late"] = d
            if d > 20:
                S["late_n"] += 1
            nxt = n + 10
    _thread.start_new_thread(run, ())


def _put(app, v):
    CUR[0] = v
    app.tel.put("lat", v[1] * 1e-7)
    app.tel.put("lon", v[2] * 1e-7)
    app.tel.put("heading", v[4])


def _hold_gnss(app):
    """The GNSS receiver may have a fix indoors: its position, course and
    speed must not reach the store or the map while the bench runs."""
    g = getattr(app, "gnss", None)
    if g is not None and hasattr(g, "_put"):
        orig = g._put

        def put(k, v):
            if k in ("lat", "lon", "heading", "gnss_speed", "speed"):
                return
            orig(k, v)
        g._put = put
    app.position_e7 = lambda: (CUR[0][1], CUR[0][2]) if CUR[0] is not None else (None, None)


CUR = [None]


async def _putter(app):
    """Keeps the bench position in the store (a GNSS fix would overwrite it)."""
    import asyncio
    while S["run"]:
        if CUR[0] is not None:
            _put(app, CUR[0])
        await asyncio.sleep_ms(50)


async def _lagger():
    """Event-loop lag: a task that wants to run every 10 ms."""
    import asyncio
    while S["run"]:
        t = time.ticks_ms()
        await asyncio.sleep_ms(10)
        S["lag"].append(time.ticks_diff(time.ticks_ms(), t) - 10)


def _shot(app, tag):
    """The display surface, base64 in lines (the runner writes a PNG)."""
    import binascii
    b = app.hal.display.surface.buffer()
    print("SHOT %s %d %d" % (tag, app.hal.display.surface.width, app.hal.display.surface.height))
    n = len(b)
    i = 0
    while i < n:
        print("B " + binascii.b2a_base64(b[i:i + 3000]).decode().strip())
        i += 3000
    print("SHOTEND")


def _reset():
    S["t0"] = time.ticks_ms()
    S["p_fetch"] = []
    S["p_collect"] = []
    S["p_label_pass"] = []
    S["p_job_begin"] = []
    S["draw_map"] = []
    S["mv_poll"] = []
    S["touch"] = []
    S["lag"] = []
    S["gaps"] = []
    S["frames"] = []
    S["late"] = 0
    S["late_n"] = 0


def _summary():
    g = sorted(S["gaps"]) or [0]
    f = sorted(S["frames"]) or [0]
    tp = sorted(S["touch"]) or [0]
    lg = sorted(S["lag"]) or [0]
    dm = sorted(S["draw_map"]) or [0]
    mp = sorted(S["mv_poll"]) or [0]
    win = time.ticks_diff(time.ticks_ms(), S.get("t0", time.ticks_ms())) or 1
    return {"window_ms": win,
            "fetch_ms": S.get("p_fetch", []), "collect_ms": S.get("p_collect", []),
            "label_pass_ms": S.get("p_label_pass", []),
            "job_begin_ms": S.get("p_job_begin", []), "draw_map_max": dm[-1], "draw_maps": len(S["draw_map"]),
            "mv_poll_max": mp[-1], "mv_polls": len(S["mv_poll"]),
            "touch_read_max": tp[-1], "touch_read_p50": tp[len(tp) // 2],
            "loop_lag_max": lg[-1], "loop_lag_p50": lg[len(lg) // 2],
            "poll_gap_max": g[-1], "poll_gap_p50": g[len(g) // 2],
            "poll_gaps_over_50": sum(1 for x in g if x > 50), "polls": len(g),
            "frame_max": f[-1], "frame_p50": f[len(f) // 2], "frames": len(f),
            "frame_sum": sum(f),
            "gil_thread_late_max": S["late"], "gil_thread_late_over_20": S["late_n"]}


def _state(app):
    """What else the app is doing (background work that shares core 1)."""
    d = {"case": "state", "gc_ms": getattr(app, "gc_ms", None),
         "gc_max_ms": getattr(app, "gc_max_ms", None), "gc_runs": getattr(app, "gc_runs", None),
         "frames": app.frames}
    try:
        from c706 import main as m
        d["parts_pending"] = len(m.pending_parts(app.root))
    except Exception as e:  # noqa: BLE001 - a bench
        d["parts_pending"] = repr(e)
    h = getattr(app, "history", None)
    try:
        d["history_pending"] = h.pending() if h is not None else None
    except Exception as e:  # noqa: BLE001
        d["history_pending"] = repr(e)
    _out(d)


async def _wait_fresh(app, pg, v, put, limit_ms=4000):
    """Until the page shows the current map (not stale, no job)."""
    import asyncio
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < limit_ms:
        put()
        await asyncio.sleep_ms(5)
        if pg.drawn and not pg.stale and not getattr(v, "pending", False) and \
                not pg._map_dirty:
            return time.ticks_diff(time.ticks_ms(), t0)
    return -1


async def _driver(app):
    import asyncio
    from c706 import input as I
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
        if BENCH_MODE == "sync":
            from c706.ui.pages.map import _make_view
            v = _make_view(app)
            v.async_raster = False
        pos = VIEWS[0]
        _put(app, pos)
        _hold_gnss(app)
        asyncio.create_task(_putter(app))
        app.set_page(idx)
        pg = app.page
        await asyncio.sleep_ms(3000)
        if BENCH_GIL_PROBE:
            _probe()
        asyncio.create_task(_lagger())
        if BENCH_MODE.startswith("diag"):
            for i in range(3):
                _reset()
                await asyncio.sleep_ms(3000)
                d = _summary()
                d.update({"case": "idle_on_map", "i": i})
                _out(d)
            top = sorted(STEPS.items(), key=lambda kv: -kv[1][0])[:12]
            for k, e in top:
                _out({"case": "task", "name": str(k)[:60], "max_ms": e[0] // 1000,
                      "total_ms": e[1] // 1000, "steps": e[2], "over_50ms": e[3]})
            return
        _out({"case": "start", "mode": BENCH_MODE, "map_page": idx, "orient": pg.orient,
              "map_rect": list(pg.map_rect), "free": gc.mem_free()})
        _state(app)
        v = pg.view
        for vw in VIEWS:
            put = (lambda vw=vw: _put(app, vw))
            pg.zoom = vw[3]
            put()
            await asyncio.sleep_ms(1500)           # the page's 1 s redraw limit
            # cold: the jump there (tile reads from the eMMC in the UI task)
            _reset()
            pg._map_dirty = True
            t = await _wait_fresh(app, pg, v, put)
            d = _summary()
            d.update({"case": "render_cold", "view": vw[0], "to_fresh_ms": t,
                      "job_ms": getattr(v, "job_ms", 0), "labels": v.labels_placed})
            _out(d)
            for rep in range(3):
                # warm: the same view drawn again (all tiles cached)
                await asyncio.sleep_ms(1200)
                _reset()
                v.invalidate()
                pg._map_dirty = True
                if SHOTS and rep == 0 and vw is VIEWS[0]:
                    # mid-job (what shows while the worker draws), then done
                    await asyncio.sleep_ms(60)
                    _shot(app, "pending")
                t = await _wait_fresh(app, pg, v, put)
                if SHOTS and rep == 0 and vw is VIEWS[0]:
                    await asyncio.sleep_ms(100)
                    _shot(app, "fresh")
                d = _summary()
                d.update({"case": "render", "view": vw[0], "rep": rep, "to_fresh_ms": t,
                          "job_ms": getattr(v, "job_ms", 0), "labels": v.labels_placed})
                _out(d)
        # swipe off the map and back after a move (the stale canvas, then the map)
        vw = VIEWS[0]
        for rep in range(3):
            put = (lambda vw=vw: _put(app, vw))
            put()
            await asyncio.sleep_ms(1500)
            await _wait_fresh(app, pg, v, put)
            app.handle((I.EV_SWIPE, I.SWIPE_LEFT, 0))
            await asyncio.sleep_ms(600)
            off = app.page_index
            # about 280 m on and a 20 degree turn (beyond the canvas margin; tiles
            # near the old view, mostly cached)
            moved = (vw[0], vw[1] + 25000 * (rep + 1), vw[2], vw[3], vw[4] + 20)
            put = (lambda m=moved: _put(app, m))
            put()
            await asyncio.sleep_ms(1500)
            _reset()
            t0 = time.ticks_ms()
            app.handle((I.EV_SWIPE, I.SWIPE_RIGHT, 0))
            # the first frame after the swipe
            while app.page is not pg and time.ticks_diff(time.ticks_ms(), t0) < 2000:
                await asyncio.sleep_ms(2)
            nf = len(S["frames"])
            while len(S["frames"]) == nf and time.ticks_diff(time.ticks_ms(), t0) < 3000:
                await asyncio.sleep_ms(1)
            back = time.ticks_diff(time.ticks_ms(), t0)
            first = S["frames"][-1] if S["frames"] else -1
            if SHOTS and rep == 0:
                _shot(app, "swipe_back_first")
            t = await _wait_fresh(app, pg, v, put)
            d = _summary()
            d.update({"case": "swipe_back", "rep": rep, "off_page": off,
                      "page_back_ms": back, "first_frame_ms": first,
                      "to_fresh_ms": t + back if t >= 0 else -1})
            _out(d)
        # page swipe away from the map while it renders
        vw = VIEWS[2]
        put = (lambda vw=vw: _put(app, vw))
        pg.zoom = vw[3]
        put()
        await asyncio.sleep_ms(1500)
        _reset()
        pg._map_dirty = True
        await asyncio.sleep_ms(40)
        t0 = time.ticks_ms()
        app.handle((I.EV_SWIPE, I.SWIPE_LEFT, 0))
        while app.page is pg and time.ticks_diff(time.ticks_ms(), t0) < 2000:
            await asyncio.sleep_ms(2)
        d = _summary()
        d.update({"case": "swipe_away_during_render",
                  "page_changed_ms": time.ticks_diff(time.ticks_ms(), t0)})
        _out(d)
        _state(app)
        try:
            import c7map
            _out({"case": "worker", "job_info": list(c7map.job_info())})
        except (ImportError, AttributeError):
            pass
    except Exception as e:  # noqa: BLE001 - a bench
        import sys
        sys.print_exception(e)
    finally:
        S["run"] = False
        print("DONE")
        await asyncio.sleep_ms(300)
        import machine
        machine.reset()


class _Timed:
    """A coroutine wrapper that records how long each step runs (the time
    the asyncio loop spends in it before it yields)."""

    def __init__(self, name, coro):
        self.name = name
        self.coro = coro

    def send(self, v):
        t = time.ticks_us()
        try:
            return self.coro.send(v)
        finally:
            _step(self.name, time.ticks_diff(time.ticks_us(), t))

    def throw(self, *a):
        t = time.ticks_us()
        try:
            return self.coro.throw(*a)
        finally:
            _step(self.name, time.ticks_diff(time.ticks_us(), t))

    def close(self):
        return self.coro.close()


STEPS = {}


def _step(name, us):
    e = STEPS.get(name)
    if e is None:
        e = STEPS[name] = [0, 0, 0, 0]       # max us, total us, steps, steps > 50 ms
    if us > e[0]:
        e[0] = us
    e[1] += us
    e[2] += 1
    if us > 50000:
        e[3] += 1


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


try:
    SHOTS  # noqa: F821 - set by the runner: print screenshots
except NameError:
    SHOTS = False

try:
    BENCH_TASKS  # noqa: F821 - set by the runner: time every asyncio task's steps
except NameError:
    BENCH_TASKS = False

try:
    BENCH_GIL_PROBE  # noqa: F821 - set by the runner: the 10 ms GIL probe thread
except NameError:
    BENCH_GIL_PROBE = False
def _wrap_feeds():
    """Time the GNSS and nRF parsers (the two 'reader' tasks call them)."""
    from c706.devices import gnss, nrf
    for nm, cls in (("gnss.feed", gnss.Gnss), ("nrf.feed", nrf.NrfLink)):
        orig = cls.feed

        def feed(self, data, _o=orig, _n=nm):
            t = time.ticks_us()
            try:
                return _o(self, data)
            finally:
                _step(_n + " (%d B)" % (len(data) // 256 * 256), time.ticks_diff(time.ticks_us(), t))
        cls.feed = feed


if BENCH_TASKS:
    _wrap_tasks()
    _wrap_feeds()

_patch()
import c706.main as _m  # noqa: E402
try:
    BENCH_QUIET  # noqa: F821 - set by the runner: no phone link, no sensor manager
except NameError:
    BENCH_QUIET = False
if BENCH_QUIET:
    _m.register_phone_services = lambda app, hal: []
    _m.start_sensors = lambda app: None
_m.device_main()
