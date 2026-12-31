# SPDX-License-Identifier: GPL-3.0-or-later
"""Real-ride replay, part 3: run the real app over a ride tape, faster than
real time, and collect what the checks need.

run(cfg) builds the simulated device (sim.world.Simulator) on a max-speed
virtual clock (time jumps from timer to timer: a 10 h ride takes minutes)
and runs `c706.main` headless:

  - the device clock is the device's own `c706.hal.base.UtcClock`, fed by
    the nRF RTC frames and the GNSS (`hal.clock.set_rtc / set_gnss`), not the
    simulator's always-right clock, so a wrong RTC (cfg.rtc_offset_s,
    cfg.rtc_unset) makes the time jump when the GNSS time arrives, as on the
    device; it is rebuilt at every boot;
  - the rider profile (cfg.profile) is written to the simulated eMMC;
  - sensors: "ant" (the vendor's sensor list pairs the emulated ANT+ HR,
    power, speed/cadence and the AXS groupset), "ble" (the emulated BLE HR,
    power and speed/cadence, paired in sensors.json; the AXS groupset over
    ANT+), or "both";
  - the rider presses C (start) after the tape's standing lead-in, and at
    the end of the tape holds C, moves to "Save ride" with D and presses C;
  - faults (sim.replay_faults) are injected on schedule;
  - every cfg.sample_s: crashed app tasks, the ride state; every
    cfg.mem_every_s: gc object count, optionally tracemalloc; screenshots
    every cfg.shots_every_s.

Returns a dict (see Result keys at the end of run()). sim.replay_check
decodes the FIT files and compares them with the reference figures.
"""

import asyncio
import gc
import json
import os
import time
import traceback

import sim
from sim import clock as clockmod
from sim import png
from sim.replay_faults import Injector, parse_list
from sim.world import Simulator

DEFAULT_PROFILE = {"max_hr": 185, "lthr": 165, "ftp": 250, "weight_kg": 72.0, "tz_min": 0,
                   "auto_pause": True, "auto_lap_m": 0}
BLE_ADDRS = {"hr": "c7:06:b1:e0:00:01", "power": "c7:06:b1:e0:00:02", "csc": "c7:06:b1:e0:00:03"}


class Config:
    def __init__(self, tape, workdir, out=None, **kw):
        self.tape = tape
        self.workdir = workdir
        self.out = out
        self.profile = dict(DEFAULT_PROFILE)
        self.profile.update(kw.pop("profile", None) or {})
        self.sensors = kw.pop("sensors", "ant")
        self.axs = kw.pop("axs", True)
        self.quarq = kw.pop("quarq", False)
        self.faults = parse_list(kw.pop("faults", None))
        self.device_clock = kw.pop("device_clock", True)
        self.rtc_offset_s = kw.pop("rtc_offset_s", 0.0)
        self.rtc_unset = kw.pop("rtc_unset", False)
        self.battery_pct = kw.pop("battery_pct", 92.0)
        self.drain_pct_per_h = kw.pop("drain_pct_per_h", 4.0)   # the emulator's default
        self.gnss_fix_delay_s = kw.pop("gnss_fix_delay_s", 8.0)
        self.start_at = kw.pop("start_at", None)       # default: the tape's lead-in
        self.end_at = kw.pop("end_at", None)           # default: tape end + 5 s
        self.laps_at = list(kw.pop("laps_at", ()))     # lap presses (key A), virtual s
        self.extra_s = kw.pop("extra_s", 15.0)         # run on after saving
        self.sample_s = kw.pop("sample_s", 60.0)
        self.mem_every_s = kw.pop("mem_every_s", 1800.0)
        self.tracemalloc = kw.pop("tracemalloc", False)
        self.shots_every_s = kw.pop("shots_every_s", 0.0)
        self.verbose = kw.pop("verbose", False)
        self.log_keep = kw.pop("log_keep", 400)
        if kw:
            raise TypeError("unknown replay options: %s" % ", ".join(sorted(kw)))


def make_device_clock(clock):
    from c706.hal.base import UtcClock
    return UtcClock(ticks=clock.ticks_ms)


class ReplaySim(Simulator):
    """Simulator with the device's clock logic and per-boot hooks."""

    def __init__(self, tape, clock, cfg, **kw):
        self.cfg = cfg
        self.boot_hooks = []
        Simulator.__init__(self, tape, clock, **kw)

    def boot_app(self):
        if self.cfg.device_clock:
            self.hal.clock = make_device_clock(self.clock)
        for h in self.boot_hooks:
            h(self)
        Simulator.boot_app(self)


def _write_json(path, doc):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as f:
        json.dump(doc, f)


def seed_storage(s, cfg):
    root = s.storage_root
    _write_json(os.path.join(root, "c706", "config", "profile.json"), cfg.profile)
    if cfg.sensors in ("ble", "both"):
        from sim import ant_pages
        entries = []
        if cfg.sensors == "both":
            kinds = {ant_pages.T_HR: "hr", ant_pages.T_POWER: "power", ant_pages.T_SPDCAD: "csc",
                     ant_pages.T_SHIFTING: "shifting"}
        else:
            kinds = {ant_pages.T_SHIFTING: "shifting"}
        for x in s.nrf.sensors:
            if x.devtype in kinds:
                entries.append({"type": x.devtype, "num": x.num, "trans": x.trans, "radio": "ant",
                                "kind": kinds[x.devtype]})
        for kind in ("hr", "power", "csc"):
            if s.ble_radio.find(kind) is not None:
                entries.append({"radio": "ble", "addr": BLE_ADDRS[kind], "addr_type": 1,
                                "kind": kind})
        _write_json(os.path.join(root, "c706", "config", "sensors.json"),
                    {"version": 2, "imported": True, "sensors": entries})


def rides_dir(s):
    return os.path.join(s.storage_root, "c706", "rides")


def list_files(s):
    d = rides_dir(s)
    if not os.path.isdir(d):
        return [], []
    names = sorted(os.listdir(d))
    return ([os.path.join(d, n) for n in names if n.endswith(".fit")],
            [os.path.join(d, n) for n in names if n.endswith(".fit.part")])


class Runner:
    def __init__(self, cfg, clock):
        self.cfg = cfg
        self.clock = clock
        self.logs = []
        self.task_errors = []
        self.loop_errors = []
        self.mem = []
        self.samples = []
        self.shots = []
        self.events = []
        self.start_presses = 0
        self.ride_started_at = []
        self.saved_by_keys = None
        self.powercuts = []
        self.restarts = {}        # "boot:task" -> restarts by c706.main's supervisor

    def log(self, line):
        self.logs.append(line)
        if len(self.logs) > self.cfg.log_keep * 2:
            del self.logs[:self.cfg.log_keep]
        if self.cfg.verbose:
            print(line, flush=True)

    def note(self, msg):
        self.events.append((round(self.clock.monotonic(), 1), msg))
        self.s.log("replay: " + msg)

    @property
    def app(self):
        return getattr(self.s.hal, "app", None)

    # ---- rider actions ----------------------------------------------------------

    async def press(self, key, hold=0.1):
        await self.s.nrf.click(key, hold)

    async def start_ride(self):
        for attempt in range(4):
            app = self.app
            if app is not None and app.ride.state != "stopped":
                return True
            await self.press(2)                      # C: start
            self.start_presses += 1
            await asyncio.sleep(2.0)
            app = self.app
            if app is not None and app.ride.state != "stopped":
                self.ride_started_at.append(round(self.clock.monotonic(), 1))
                self.note("ride started (attempt %d)" % (attempt + 1))
                return True
            self.note("start press %d did not start the ride" % (attempt + 1))
            await asyncio.sleep(3.0)
        return False

    async def end_ride(self):
        app = self.app
        if app is None or app.ride.state == "stopped":
            self.note("end: no ride running")
            return False
        await self.press(2, 1.5)                     # hold C (first hold ~1.26 s): End ride popup
        await asyncio.sleep(1.5)
        # move to "Save" with D, as a rider reading the popup would
        for _ in range(4):
            pop = getattr(self.app, "popup", None)
            opts = getattr(pop, "OPTIONS", None)
            sel = getattr(pop, "sel", None)
            if opts is None or sel is None or str(opts[sel]).lower().startswith("save"):
                break
            await self.press(3)                      # D: next choice
            await asyncio.sleep(0.4)
        await self.press(2)                          # C: select
        await asyncio.sleep(2.0)
        app = self.app
        rec = app.recorder if app is not None else None
        ok = app is not None and app.ride.state == "stopped" and rec is not None and \
            rec.last_path is not None
        self.saved_by_keys = bool(ok)
        if not ok and app is not None and app.ride.state != "stopped":
            self.note("End ride by keys did not save: finishing through the app")
            app.finish_ride(True)
        else:
            self.note("ride saved by keys")
        return ok

    async def powercut(self, off_s):
        """Power lost mid-ride: RAM lost, torn write, everything off, boot."""
        s = self.s
        app = self.app
        rec = app.recorder if app is not None else None
        torn = 0
        part = None
        if rec is not None and rec.w is not None and rec.w.f is not None:
            w = rec.w
            part = rec.path
            buf = bytes(w._buf)
            if len(buf) > 4:
                torn = len(buf) // 2 + 1
                raw = getattr(w.f, "_f", w.f)
                raw.write(buf[:torn])                # the write in progress when power went
                raw.flush()
            w._buf = bytearray()
            raw = getattr(w.f, "_f", w.f)
            raw.close()
            w.f = None
        at = round(self.clock.monotonic(), 1)
        self.powercuts.append({"t": at, "part": part, "torn_bytes": torn,
                               "records": rec.records if rec is not None else None})
        self.note("power cut (%d torn bytes)" % torn)
        await s.stop_app()
        s.nrf.ant_reset()
        s.nrf.esp_off()
        s.gnss.power(0)
        s.ble_radio.reboot()
        await asyncio.sleep(off_s)
        s.nrf.esp_boot()
        await s.restart_app("power restored after a cut")
        await asyncio.sleep(45.0)
        await self.start_ride()

    async def lap_presses(self):
        for t in sorted(self.cfg.laps_at):
            await asyncio.sleep(max(0.0, t - self.clock.monotonic()))
            app = self.app
            if app is None or app.ride.state == "stopped":
                self.note("lap press at %g s: no ride running" % t)
                continue
            n = app.ride.laps_done
            await self.press(0)                      # A: lap
            await asyncio.sleep(0.5)
            if self.app is None or self.app.ride.laps_done != n + 1:
                self.note("lap press at %g s did not make a lap" % t)

    # ---- monitoring ---------------------------------------------------------------

    def _check_tasks(self):
        for t in list(self.s._app_tasks):
            if t.done() and not t.cancelled():
                e = t.exception()
                if e is not None and id(t) not in self._seen:
                    self._seen.add(id(t))
                    name = getattr(t.get_coro(), "__qualname__", repr(t))
                    tb = "".join(traceback.format_exception(type(e), e, e.__traceback__))[-1500:]
                    self.task_errors.append({"t": round(self.clock.monotonic(), 1), "task": name,
                                             "error": repr(e), "tb": tb})
                    self.note("app task %s died: %r" % (name, e))

    def _mem(self):
        gc.collect()
        row = {"t": round(self.clock.monotonic()), "objects": len(gc.get_objects())}
        if self.cfg.tracemalloc:
            import tracemalloc
            cur, peak = tracemalloc.get_traced_memory()
            row["traced"] = cur
            snap = tracemalloc.take_snapshot()
            c706 = 0
            for st in snap.statistics("filename"):
                fn = st.traceback[0].filename
                if os.sep + "c706" + os.sep in fn:
                    c706 += st.size
            row["traced_c706"] = c706
        app = self.app
        if app is not None and app.recorder is not None and app.recorder.w is not None:
            row["fit_buf"] = app.recorder.w.pending()
        self.mem.append(row)

    async def monitor(self):
        next_mem = 0.0
        next_shot = self.cfg.shots_every_s or None
        while True:
            await asyncio.sleep(min(self.cfg.sample_s, self.cfg.shots_every_s or self.cfg.sample_s))
            now = self.clock.monotonic()
            self._check_tasks()
            if self.injector.storage.full or self.injector.storage.eio_once:
                self.injector.storage.install(self.s)
            app = self.app
            sup = getattr(app, "supervisor", None) if app is not None else None
            if sup is not None:
                # c706.main restarts a failing task with back-off: count them
                for k, n in getattr(sup, "restarts", {}).items():
                    key = "%d:%s" % (self.s.boots, k)
                    if n:
                        self.restarts[key] = n
            if app is not None:
                r = app.ride
                self.samples.append((round(now), r.state, r.total.elapsed_ms, r.total.timer_ms,
                                     r.total.dist_mm))
            if now >= next_mem:
                self._mem()
                next_mem = now + self.cfg.mem_every_s
            if next_shot is not None and now >= next_shot and self.cfg.out:
                path = os.path.join(self.cfg.out, "shot-%06d.png" % int(round(now)))
                png.save(path, self.s.panel.gram, 320, 480)
                self.shots.append(path)
                next_shot += self.cfg.shots_every_s

    # ---- main ----------------------------------------------------------------------

    async def main(self):
        cfg = self.cfg
        tape = cfg.tape
        loop = asyncio.get_running_loop()
        self._seen = set()

        def on_loop_error(lp, ctx):
            self.loop_errors.append(str(ctx.get("message")) + " " + repr(ctx.get("exception")))
        loop.set_exception_handler(on_loop_error)
        kinds = ()
        if cfg.sensors in ("ble", "both"):
            kinds = ("hr", "power", "csc")
        s = ReplaySim(tape, self.clock, cfg, workdir=cfg.workdir, app="main",
                      gnss_fix_delay_s=cfg.gnss_fix_delay_s, ble_sensors=kinds, axs=cfg.axs,
                      quarq=cfg.quarq, seed_sensors=cfg.sensors == "ant", log=self.log,
                      battery_pct=cfg.battery_pct, drain_pct_per_h=cfg.drain_pct_per_h)
        self.s = s
        s.nrf.rtc_offset_s = cfg.rtc_offset_s
        s.nrf.rtc_valid = not cfg.rtc_unset
        seed_storage(s, cfg)
        self.injector = Injector(s, cfg.faults, s.log, on_powercut=self.powercut)
        if cfg.tracemalloc:
            import tracemalloc
            tracemalloc.start(1)
        wall0 = time.monotonic()
        s.start()
        mon = asyncio.ensure_future(self.monitor())
        inj = asyncio.ensure_future(self.injector.run())
        lead = (tape.header.get("meta") or {}).get("lead_in_s", 30.0)
        start_at = cfg.start_at if cfg.start_at is not None else max(20.0, lead)
        end_at = cfg.end_at if cfg.end_at is not None else tape.duration + 5.0
        await asyncio.sleep(start_at)
        started = await self.start_ride()
        if not started:
            self.note("the ride could not be started")
        laps = asyncio.ensure_future(self.lap_presses())
        # sleep in steps so a crash ends the run early
        while self.clock.monotonic() < end_at:
            await asyncio.sleep(min(600.0, end_at - self.clock.monotonic()))
            if s.app_error:
                break
        if not s.app_error:
            await self.end_ride()
            await asyncio.sleep(cfg.extra_s)
        self._check_tasks()
        self._mem()
        wall = time.monotonic() - wall0
        app = self.app
        res = {
            "wall_s": round(wall, 1), "virtual_s": round(self.clock.monotonic(), 1),
            "app_error": s.app_error, "boots": s.boots,
            "task_errors": self.task_errors, "loop_errors": self.loop_errors[:20],
            "task_restarts": self.restarts,
            "listener_error": None, "recorder_error": None,
            "start_presses": self.start_presses, "ride_started_at": self.ride_started_at,
            "saved_by_keys": self.saved_by_keys, "powercuts": self.powercuts,
            "faults": self.injector.applied,
            "fault_notes": [(repr(f), f.notes) for f in self.injector.faults if f.notes],
            "storage_failures": self.injector.storage.failures,
            "mem": self.mem, "samples": self.samples[-5:], "shots": list(self.shots),
            "events": self.events,
            "status": {"nrf_kills": s.nrf.kills, "ant_silent": s.nrf.ant_silent,
                       "uart": {"nrf_overruns": s.nrf_wire.overruns,
                                "gnss_overruns": s.gnss_wire.overruns,
                                "gnss_garbled": s.gnss_wire.garbled},
                       "gnss": s.gnss.status(), "ble_notifications": s.ble_radio.notifications,
                       "ble_scan_rx_s": round(getattr(s.ble_radio, "scan_rx_s", 0.0), 1),
                       "ble_scan_on_s": round(getattr(s.ble_radio, "scan_on_s", 0.0), 1),
                       "ble_conn_events": int(getattr(s.ble_radio, "conn_events", 0)),
                       "ble_intervals_ms": [round(getattr(x, "itvl", 0) * 1.25, 1)
                                            for x in s.ble_radio.links.values()],
                       "panel_flushes": s.panel.flushes},
        }
        if app is not None:
            res["listener_error"] = repr(app.ride.listener_error) if app.ride.listener_error else None
            rec = app.recorder
            if rec is not None:
                res["recorder_error"] = repr(rec.error) if rec.error else None
                res["recorder_records"] = rec.records
                res["last_path"] = rec.last_path
            res["clock_source"] = getattr(s.hal.clock, "source", None)
            res["sensors_summary"] = _safe(lambda: app.sensors.summary())
        fits, parts = list_files(s)
        res["fit_files"] = fits
        res["parts_left"] = parts
        if cfg.out:
            final = os.path.join(cfg.out, "final.png")
            png.save(final, s.panel.gram, 320, 480)
            res["shots"].append(final)
        res["log_tail"] = s.logs[-60:]
        mon.cancel()
        inj.cancel()
        laps.cancel()
        await s.shutdown()
        if cfg.tracemalloc:
            import tracemalloc
            tracemalloc.stop()
        return res


def _safe(fn):
    try:
        return fn()
    except Exception as e:  # noqa: BLE001 - reporting only
        return repr(e)


def run(cfg):
    """Run one replay; returns the result dict."""
    sim.setup_paths()
    if cfg.out:
        os.makedirs(cfg.out, exist_ok=True)
    utc0 = cfg.tape.start_utc
    clock = clockmod.SimClock(utc0=utc0, max_speed=True)
    r = Runner(cfg, clock)
    with asyncio.Runner(loop_factory=lambda: clockmod.new_loop(clock)) as ar:
        return ar.run(r.main())
