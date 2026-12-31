# SPDX-License-Identifier: GPL-3.0-or-later
"""The real app on the C706 in its heaviest everyday state, for build-option
trials (docs/reviews/261229-soc-usage-review.md S2 / S4): start-up, page
switches, map renders and the RAM left over.

    python tools/repl_run.py /dev/cu.usbmodem1101 tools/app_state_bench.py \
        --idle 90 --rtc-boot

Starts the app as c706_boot does (c706.main.device_main), from a fresh boot,
with a driver task that:

- notes the time from device_main() to the first full frame on the panel and,
  with --rtc-boot (repl_run passes RTC0), the time from the reset to the
  start of the app image's esp_timer (ROM, vendor bootloader, image load and
  any copy of the image into PSRAM; read from the RTC timer, which a software
  reset does not clear);
- swipes through every page twice (from the swipe to the end of the first
  frame of the new page, and that frame's own time);
- opens the map page (which opens every pack in <root>/c706/maps) at the
  views below: cold (tiles read) and three warm redraws each, until the
  current map is shown (to_fresh_ms) and the worker's job time;
- loads the largest stored route (not saved as the active one), or when there
  is none the route file ROUTE_FILE (as Nav.load does, without
  routes/index.json; tools/app_state_bench.py's caller pushes it), starts a ride
  (the recorder writes its file), shows London at z15 with the route on, and
  keeps it there 15 s;
- reads internal RAM and PSRAM (c7rt.heap(): free and largest block of each)
  and the GC heap (gc.mem_free / mem_alloc) in that state, and the lowest free
  of each sampled every 100 ms over the whole run; gc.mem_free() on this port
  adds the largest area the GC heap could still grow by, so the GC heap's own
  total and free come from micropython.mem_info() ("MEMINFO <state>" then its
  "GC: total ..." line);
- with HOTSPOT = True (prefix), starts the Wi-Fi hotspot in that state, reads
  the RAM again after 5 s, starts a 16 KB _thread as a route import over the
  hotspot does (its stack comes from internal RAM) and stops the hotspot;
- reports the stability signs: touch controller found, nRF link up (frames,
  CRC errors), BLE active, tasks that failed;
- ends the ride without saving (its file is deleted), unloads the route
  without touching routes/index.json, prints DONE and resets the device.

The GNSS receiver's own position stays out of the telemetry store while the
bench runs (as tools/map_core0_app_bench.py). One "R {json}" line per case.
"""

import gc
import json
import time

T_START = time.ticks_ms()       # device_main() is called below, at import

try:
    RTC0  # noqa: F821 - set by repl_run --rtc-boot: (ticks, hz, delay_ms)
except NameError:
    RTC0 = None

try:
    HOTSPOT  # noqa: F821 - set by the runner: start the Wi-Fi hotspot in the state
except NameError:
    HOTSPOT = False

try:
    ROUTE_FILE  # noqa: F821 - set by the runner
except NameError:
    ROUTE_FILE = "/sd/c706-bench/bench-london.c7r"

VIEWS = (
    ("London z15", 515080000, -1281000, 15, 30.0),      # Trafalgar Square
    ("Brighton z14", 508225000, -1372000, 14, 0.0),
    ("Edinburgh z15", 559533000, -31883000, 15, 300.0),
    ("Las Palmas z15", 281235000, -154363000, 15, 0.0),
)

S = {"run": True, "frames": [], "first_full_ms": None, "min": [None, None, None, None],
     "gc_min": None, "fails": 0}


def _out(d):
    print("R " + json.dumps(d))


def _rtc_ticks():
    import machine
    machine.mem32[0x6000800C] = 1 << 31         # RTC_CNTL_TIME_UPDATE
    lo = machine.mem32[0x60008010] & 0xFFFFFFFF  # RTC_CNTL_TIME_LOW0
    hi = machine.mem32[0x60008014] & 0xFFFF      # RTC_CNTL_TIME_HIGH0
    return (hi << 32) | lo


def _pre_app():
    """ms from the reset to the app's esp_timer start (None without RTC0)."""
    if RTC0 is None:
        return None
    t0, hz, delay = RTC0
    now_us = time.ticks_us()
    t1 = _rtc_ticks()
    since_reset = (t1 - t0) * 1000.0 / hz - delay
    return round(since_reset - now_us / 1000.0, 1)


PRE_APP_MS = _pre_app()


def _heap():
    try:
        import c7rt
        return list(c7rt.heap())
    except (ImportError, AttributeError):
        return None


def _sample():
    h = _heap()
    if h is None:
        return
    m = S["min"]
    for i in range(4):
        if m[i] is None or h[i] < m[i]:
            m[i] = h[i]


def _gc_sample():
    f = gc.mem_free()
    if S["gc_min"] is None or f < S["gc_min"]:
        S["gc_min"] = f


def _patch():
    import c706.app as A
    orig_frame = A.App.frame

    def frame(self, now=None):
        t = time.ticks_us()
        r = orig_frame(self, now)
        S["frames"].append(time.ticks_diff(time.ticks_us(), t) // 1000)
        if S["first_full_ms"] is None and self.full_renders >= 1:
            disp = getattr(self.hal, "display", None)
            if disp is None or getattr(disp, "ready", True):
                S["first_full_ms"] = time.ticks_diff(time.ticks_ms(), T_START)
                S["first_full_abs"] = time.ticks_ms()
        return r
    A.App.frame = frame
    orig_ui = A.App.ui_task

    async def ui_task(self):
        if not getattr(self, "_bench", False):
            self._bench = True
            import asyncio
            asyncio.create_task(_driver(self))
            asyncio.create_task(_sampler())
        await orig_ui(self)
    A.App.ui_task = ui_task
    import c706.main as M
    orig_log = M._log

    def log(msg):
        if "failed" in msg or "Traceback" in msg:
            S["fails"] += 1
        orig_log(msg)
    M._log = log


async def _sampler():
    import asyncio
    n = 0
    while S["run"]:
        _sample()
        n += 1
        if n % 10 == 0:
            _gc_sample()
        await asyncio.sleep_ms(100)


CUR = [None]


def _put(app, v):
    CUR[0] = v
    app.tel.put("lat", v[1] * 1e-7)
    app.tel.put("lon", v[2] * 1e-7)
    app.tel.put("heading", v[4])


def _hold_gnss(app):
    g = getattr(app, "gnss", None)
    if g is not None and hasattr(g, "_put"):
        orig = g._put

        def put(k, v):
            if k in ("lat", "lon", "heading", "gnss_speed", "speed"):
                return
            orig(k, v)
        g._put = put
    app.position_e7 = lambda: (CUR[0][1], CUR[0][2]) if CUR[0] is not None else (None, None)


async def _putter(app):
    import asyncio
    while S["run"]:
        if CUR[0] is not None:
            _put(app, CUR[0])
        await asyncio.sleep_ms(50)


async def _wait_fresh(app, pg, v, limit_ms=6000):
    """Until the map page shows the current map (not stale, no job)."""
    import asyncio
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < limit_ms:
        await asyncio.sleep_ms(5)
        if pg.drawn and not pg.stale and not getattr(v, "pending", False) and \
                not pg._map_dirty:
            return time.ticks_diff(time.ticks_ms(), t0)
    return -1


async def _next_frame(app, t0, limit_ms=3000):
    """ms from t0 to the end of the next App.frame, and that frame's time."""
    import asyncio
    nf = len(S["frames"])
    while len(S["frames"]) == nf and time.ticks_diff(time.ticks_ms(), t0) < limit_ms:
        await asyncio.sleep_ms(1)
    return time.ticks_diff(time.ticks_ms(), t0), (S["frames"][-1] if len(S["frames"]) > nf else -1)


async def _swipes(app, tag, rounds=2):
    import asyncio
    from c706 import input as I
    res = []
    for _ in range(rounds):
        for _ in range(len(app.pages)):
            await asyncio.sleep_ms(1200)
            t0 = time.ticks_ms()
            app.handle((I.EV_SWIPE, I.SWIPE_LEFT, 0))
            lat, fr = await _next_frame(app, t0)
            res.append((app.page.kind, lat, fr))
    by = {}
    for k, lat, fr in res:
        by.setdefault(k, []).append((lat, fr))
    for k in by:
        v = by[k]
        lats = sorted(x[0] for x in v)
        frs = sorted(x[1] for x in v)
        _out({"case": "page_switch", "state": tag, "kind": k, "n": len(v),
              "to_frame_ms_p50": lats[len(lats) // 2], "to_frame_ms_max": lats[-1],
              "frame_ms_p50": frs[len(frs) // 2], "frame_ms_max": frs[-1]})


def _heap_case(tag):
    h = _heap()
    d = {"case": "heap", "state": tag, "gc_free": gc.mem_free(), "gc_alloc": gc.mem_alloc()}
    if h is not None:
        d.update({"int_free": h[0], "int_largest": h[1], "psram_free": h[2],
                  "psram_largest": h[3]})
    gc.collect()
    h = _heap()
    d["gc_free_after_collect"] = gc.mem_free()
    try:
        import micropython
        print("MEMINFO %s" % tag)
        micropython.mem_info()      # "GC: total: T, used: U, free: F, max new split: S"
    except (ImportError, AttributeError):
        pass
    if h is not None:
        d["psram_free_after_collect"] = h[2]
        d["int_free_after_collect"] = h[0]
    _out(d)


def _biggest_route(app):
    try:
        import os
        from c706.route import store
        from c706 import compat
        best = None
        d = store.routes_dir(app.root)
        for e in store.load_index(app.root)["routes"]:
            try:
                sz = os.stat(compat.join(d, e["file"]))[6]
            except OSError:
                continue
            if best is None or sz > best[1]:
                best = (e["id"], sz, e.get("name"))
        return best
    except Exception as e:  # noqa: BLE001 - a bench
        _out({"case": "error", "where": "routes", "msg": repr(e)})
        return None


def _load_file(app, path):
    """A .c7r outside the route store made active (Nav.load without the index)."""
    try:
        from c706.route import c7r
        from c706.route.nav import ActiveRoute
        nav = app.nav
        rd = c7r.read(path, check=True)
        nav.active = ActiveRoute("bench", rd, nav.climb_size())
        nav.error = None
        nav._climb = -1
        nav._arrived = False
        app.route = nav.active.path
        app.route_marks = nav.active.marks
        nav._map_changed()
        return True
    except Exception as e:  # noqa: BLE001 - a bench
        _out({"case": "error", "where": "route file", "msg": repr(e)})
        return False


async def _hotspot(app):
    """The Wi-Fi hotspot started in this state and stopped after 5 s: its
    internal RAM and PSRAM cost (Hotspot.heap: c7rt.heap() around the start)."""
    import asyncio
    try:
        from c706.wifi.hotspot import Hotspot
        hs = Hotspot(app)
        ok = await hs.start()
        await asyncio.sleep_ms(5000)
        h = _heap()
        _out({"case": "hotspot", "on": ok, "error": hs.error,
              "heap_before": list(hs.heap[0]) if hs.heap and hs.heap[0] else None,
              "heap_on": list(hs.heap[1]) if hs.heap and hs.heap[1] else None,
              "heap_after_5s": h})
        _sample()
        # what a route import over the hotspot needs: a 16 KB _thread
        # (c706.main._in_thread; FreeRTOS takes its stack from internal RAM)
        th = {"ok": False}
        try:
            import _thread
            _thread.stack_size(16 * 1024)

            def body():
                th["ok"] = True
            _thread.start_new_thread(body, ())
            await asyncio.sleep_ms(200)
        except Exception as e:  # noqa: BLE001
            th["error"] = repr(e)
        _out({"case": "hotspot_thread", "ok": th["ok"], "error": th.get("error"),
              "heap": _heap()})
        hs.stop("bench")
        await asyncio.sleep_ms(1000)
    except Exception as e:  # noqa: BLE001 - a bench
        _out({"case": "error", "where": "hotspot", "msg": repr(e)})


def _stability(app):
    hal = app.hal
    d = {"case": "stability"}
    t = getattr(hal, "touch", None)
    dev = getattr(t, "dev", None)
    d["touch_found"] = dev is not None and bool(getattr(dev, "present", False))
    d["touch_fw"] = getattr(dev, "fw", None)
    d["nrf_ok"] = getattr(hal, "nrf_ok", None)
    link = app.devices
    p = getattr(link, "parser", None)
    if p is not None:
        d.update({"nrf_frames": p.frames, "nrf_bad_crc": p.bad_crc, "nrf_dropped": p.dropped})
    try:
        import bluetooth
        d["ble_active"] = bluetooth.BLE().active()
    except Exception as e:  # noqa: BLE001
        d["ble_active"] = repr(e)
    d["start_error"] = getattr(app, "start_error", None)
    d["logged_failures"] = S["fails"]
    d["frames"] = app.frames
    d["gc_max_ms"] = getattr(app, "gc_max_ms", None)
    _out(d)


async def _driver(app):
    import asyncio
    try:
        # first full frame: c706.main's _mark_ok_when_up condition
        t0 = time.ticks_ms()
        while S["first_full_ms"] is None and time.ticks_diff(time.ticks_ms(), t0) < 20000:
            await asyncio.sleep_ms(5)
        _out({"case": "boot", "pre_app_ms": PRE_APP_MS, "script_start_ms": T_START,
              "app_to_first_full_frame_ms": S["first_full_ms"],
              "first_full_frame_since_timer_ms": S.get("first_full_abs"),
              "boot_ms": getattr(app.hal, "boot_ms", None)})
        await asyncio.sleep_ms(6000)            # BLE, sensors, history settle
        _heap_case("idle_first_page")
        _stability(app)
        await _swipes(app, "before_map", rounds=2)

        idx = None
        for i in range(len(app.pages)):
            if app.pages[i].kind == "map":
                idx = i
                break
        if idx is None:
            _out({"case": "error", "msg": "no map page"})
            return
        _hold_gnss(app)
        _put(app, VIEWS[0])
        asyncio.create_task(_putter(app))
        t0 = time.ticks_ms()
        app.set_page(idx)
        pg = app.page
        pg.zoom = VIEWS[0][3]
        await asyncio.sleep_ms(50)
        v = pg.view
        t = await _wait_fresh(app, pg, v, 15000)
        _out({"case": "map_first_open", "to_fresh_ms": time.ticks_diff(time.ticks_ms(), t0)
              if t >= 0 else -1, "packs": len(app.map_packs or ())})
        v = pg.view
        for vw in VIEWS:
            pg.zoom = vw[3]
            _put(app, vw)
            await asyncio.sleep_ms(1500)
            pg._map_dirty = True
            t = await _wait_fresh(app, pg, v)
            _out({"case": "render_cold", "view": vw[0], "to_fresh_ms": t,
                  "job_ms": getattr(v, "job_ms", 0), "labels": v.labels_placed})
            warm = []
            jobs = []
            for _ in range(3):
                await asyncio.sleep_ms(1200)
                v.invalidate()
                pg._map_dirty = True
                warm.append(await _wait_fresh(app, pg, v))
                jobs.append(getattr(v, "job_ms", 0))
            _out({"case": "render_warm", "view": vw[0], "to_fresh_ms": warm, "job_ms": jobs})

        # the state: route loaded, ride recording, London z15
        r = _biggest_route(app)
        loaded = False
        if r is not None and app.nav is not None:
            loaded = app.nav.load(r[0], save=False)
        elif app.nav is not None:
            loaded = _load_file(app, ROUTE_FILE)
            if loaded:
                import os
                r = ("file", os.stat(ROUTE_FILE)[6], ROUTE_FILE)
        app.ride.start()
        pg.zoom = VIEWS[0][3]
        _put(app, VIEWS[0])
        await asyncio.sleep_ms(1500)
        pg._map_dirty = True
        t = await _wait_fresh(app, pg, v)
        await asyncio.sleep_ms(15000)
        rec = app.recorder
        _out({"case": "state", "route": r[2] if r else None, "route_bytes": r[1] if r else None,
              "route_loaded": loaded, "route_len": len(app.route) if app.route is not None else 0,
              "ride": app.ride.state, "recorder_file": getattr(rec, "path", None) is not None
              if rec is not None else None, "map_to_fresh_ms": t,
              "packs": len(app.map_packs or ())})
        _heap_case("map_london_route_ride")
        await _swipes(app, "riding", rounds=1)
        for _ in range(len(app.pages)):
            if app.page.kind == "map":
                break
            app.next_page()
            await asyncio.sleep_ms(300)
        await asyncio.sleep_ms(2000)
        _heap_case("riding_back_on_map")
        _stability(app)
        if HOTSPOT:
            await _hotspot(app)
        m = S["min"]
        _out({"case": "heap_min", "int_free_min": m[0], "int_largest_min": m[1],
              "psram_free_min": m[2], "psram_largest_min": m[3], "gc_free_min": S["gc_min"]})
    except Exception as e:  # noqa: BLE001 - a bench
        import sys
        sys.print_exception(e)
    finally:
        try:
            app.finish_ride(False)
        except Exception as e:  # noqa: BLE001
            _out({"case": "error", "where": "finish_ride", "msg": repr(e)})
        try:
            if app.nav is not None:
                app.nav.unload(save=False)
        except Exception as e:  # noqa: BLE001
            _out({"case": "error", "where": "unload", "msg": repr(e)})
        S["run"] = False
        print("DONE")
        await asyncio.sleep_ms(500)
        import machine
        machine.reset()


_patch()
import c706.main as _m  # noqa: E402
_m.device_main()
