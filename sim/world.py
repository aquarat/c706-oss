# SPDX-License-Identifier: GPL-3.0-or-later
"""The simulated device and its surroundings, wired together.

`Simulator(tape, ...)` builds the virtual clock's consumers: the tape player,
the two UART wires, the nRF and GNSS emulators, the panel and the HAL, and
runs the app against them:

  - app entry: `c706.main.run(hal)` (a coroutine function) when it exists,
    otherwise the simulator's own demo (`sim.demo.run`);
  - every task the app creates is tracked (context variable + task factory),
    so a soft reset (hal.reset()), an nRF reset (B+C chord, then long A) and power
    off/on can cancel the app and start it again with fresh `c706` modules,
    as a real reboot would; the emulators keep running, like the nRF does;
  - an exception escaping the app is recorded in `app_error` (the browser
    shows it; headless mode exits non-zero).

Must be constructed inside the running loop (see sim.run).
"""

import asyncio
import contextvars
import importlib
import inspect
import json
import os
import sys
import traceback
import weakref

import sim
from sim import ant_pages, clock as clockmod, hal_sim, streams
from sim.tape import TapePlayer

_APP_GEN = contextvars.ContextVar("sim_app_gen", default=0)

BLE_SENSORS = ("hr", "power", "csc")     # emulated BLE sensors in the world by default
PRESSES = ("single", "double", "long")   # AXS remote press types (NrfEmu.remote_press)
GNSS_CONDITIONS = ("urban", "tunnel", "cold")       # scripted by tape time (--gnss-condition)
GNSS_LIVE = ("open", "urban", "tunnel", "cold")     # GnssEmu.set_condition


class Simulator:
    def __init__(self, tape, clock, workdir=None, app="auto", gnss_parked=True,
                 gnss_fix_delay_s=8.0, gnss_wake_delay_s=1.0, dropouts=(), radar=False,
                 separate_speed_cadence=False, sensor_stream=True, kill_window_s=7.0,
                 battery_pct=92.0, drain_pct_per_h=4.0, qnh_pa=101325.0, paused=False,
                 loop_tape=False, seed_sensors=True, ble_sensors=BLE_SENSORS, axs=True,
                 quarq=False, gnss_conditions=(), log=None):
        sim.setup_paths()
        self.seed_sensors = seed_sensors
        self.clock = clock
        self.tape = tape
        self.workdir = workdir or sim.WORKDIR
        self.storage_root = os.path.join(self.workdir, "sd")
        self.logs = []
        self.log_seq = 0
        self._log_cb = log
        self.player = TapePlayer(tape, clock, loop=loop_tape, playing=not paused)
        # wires: towards the ESP (rx of the app's UARTs) and from it
        self.nrf_wire = streams.Wire(clock, 115200, rx_buffer=4096, name="nrf->esp")
        self.gnss_wire = streams.Wire(clock, 115200, rx_buffer=4096, name="gnss->esp")
        self.panel = hal_sim.Panel(clock)
        self.surface, self.real_gfx = hal_sim.make_surface()
        self.display = hal_sim.SimDisplay(self.panel, self.surface)
        self.touch = hal_sim.SimTouch()
        from sim import gnss_emu, nrf_emu
        self.gnss = gnss_emu.GnssEmu(clock, self.player, self.gnss_wire, parked=gnss_parked,
                                     wake_delay_s=gnss_wake_delay_s, fix_delay_s=gnss_fix_delay_s,
                                     dropouts=dropouts, conditions=gnss_conditions, log=self.log)
        sensors = ant_pages.default_sensors(tape, radar=radar,
                                            combined_speed_cadence=not separate_speed_cadence,
                                            axs=axs, quarq=quarq)
        self.nrf = nrf_emu.NrfEmu(clock, self.player, self.nrf_wire, sensors=sensors,
                                  gnss=self.gnss, panel=self.panel, battery_pct=battery_pct,
                                  drain_pct_per_h=drain_pct_per_h, sensor_stream=sensor_stream,
                                  kill_window_s=kill_window_s, qnh_pa=qnh_pa, log=self.log)
        self.nrf.on_power_off = self._esp_power_off
        self.nrf.on_power_on = self._esp_power_on
        self.nrf.on_hw_reset = self._hw_reset
        self.nrf_uart = streams.SimUart(self.nrf_wire, self.nrf.from_esp)
        self.gnss_uart = streams.SimUart(self.gnss_wire, self.gnss.from_esp)
        self.hal_clock = hal_sim.SimHalClock(clock)
        self.hal = hal_sim.SimHal(self.display, self.touch, self.nrf_uart, self.gnss_uart,
                                  self.hal_clock, self.storage_root,
                                  on_reset=self._soft_reset_requested,
                                  on_power_off_ready=lambda: self.log("app: power_off_ready"),
                                  log=self.log)
        # BLE: hal.ble always exists; the emulated sensors are discoverable, not paired
        self.ble_radio = self.hal.radio()
        if ble_sensors:
            from sim import ble_emu
            ble_emu.attach(self, tuple(ble_sensors))
        self.app_choice = app
        self.app_name = None
        self.app_gen = 0
        self.app_task = None
        self.app_error = None
        self.app_running = False
        self.boots = 0
        self._app_tasks = weakref.WeakSet()
        self._restarting = False
        self._undo = []            # compat patches to revert at shutdown
        self._mods0 = None         # c706 modules as they were before start()

    # ---- logging ----------------------------------------------------------

    def log(self, msg):
        line = "%9.3f %s" % (self.clock.monotonic(), msg)
        self.logs.append(line)
        self.log_seq += 1
        if len(self.logs) > 500:
            del self.logs[:250]
        if self._log_cb is not None:
            self._log_cb(line)

    # ---- lifecycle --------------------------------------------------------

    def seed_vendor_sensor_list(self):
        """Write the vendor's CONFIG/sensor_list.json listing the emulated ANT+
        sensors, as a C706 coming from the vendor firmware has it (the app
        imports it on first run). Leaves an existing file alone."""
        path = os.path.join(self.storage_root, "CONFIG", "sensor_list.json")
        if os.path.exists(path):
            return False
        vendor_idx = {120: 0, 122: 1, 123: 2, 121: 3, 11: 4, 17: 5, 40: 6, 34: 7, 35: 8}
        devs = []
        for s in self.nrf.sensors:
            if s.devtype in vendor_idx:
                devs.append({"ConnType": 0, "Switch": 1, "DevType": vendor_idx[s.devtype],
                             "DevID": "%d-%d" % (s.num, s.trans), "DevName": s.name})
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w") as f:
            json.dump({"DevInfo": devs}, f)
        self.log("sim: wrote vendor sensor list (%d sensors)" % len(devs))
        return True

    def start(self):
        loop = asyncio.get_running_loop()
        loop.set_task_factory(self._task_factory)
        self._mods0 = dict((k, v) for k, v in sys.modules.items() if _is_c706(k))
        if self.seed_sensors:
            self.seed_vendor_sensor_list()
        self.nrf.start()
        self.gnss.start()
        self.boot_app()

    def _task_factory(self, loop, coro, **kw):
        t = asyncio.Task(coro, loop=loop, **kw)
        if _APP_GEN.get():
            self._app_tasks.add(t)
        return t

    def _resolve_app(self):
        if self.app_choice in ("auto", "main"):
            try:
                main = importlib.import_module("c706.main")
                # c706.main.run(hal) wraps asyncio.run(); the simulator owns the
                # loop, so it awaits the coroutine (run if async, else main)
                for name in ("run", "main"):
                    fn = getattr(main, name, None)
                    if fn is not None and inspect.iscoroutinefunction(fn):
                        return "c706.main." + name, fn
                if self.app_choice == "main":
                    raise RuntimeError("c706.main has no coroutine entry (run or main)")
            except ImportError as e:
                if self.app_choice == "main" or not _missing_main(e):
                    raise
        from sim import demo
        return "sim.demo", demo.run

    def boot_app(self):
        self.app_gen += 1
        self.boots += 1
        self.app_error = None
        self.nrf.esp_boot()
        self.gnss_wire.enabled = True
        self.gnss_wire.clear()
        self.nrf_wire.clear()
        self.gnss_uart.set_baud(115200)
        self.touch.enabled = True
        # a reboot: the ESP's LCD driver is not initialised, the backlight is off
        self.display.ready = False
        self.display.pending_level = None
        self.display.level = 0
        self.panel.level = 0
        self.panel.display_on = True
        self.panel._notify(0, 0, 0, 0)
        ctx = contextvars.copy_context()
        ctx.run(_APP_GEN.set, self.app_gen)
        self.app_task = asyncio.get_running_loop().create_task(self._app_main(), context=ctx)

    async def _app_main(self):
        self.app_running = True
        try:
            if self.boots > 1:
                for name in [m for m in sys.modules if _is_c706(m)]:
                    del sys.modules[name]
            importlib.import_module("c706.compat")      # fresh module after a purge, then patched
            if not clockmod.patch_compat(self.clock, self._undo):
                self.log("sim: c706.compat has no time hooks; app time may not match")
            self.app_name, run = self._resolve_app()
            self.log("sim: boot %d, app %s" % (self.boots, self.app_name))
            await run(self.hal)
            self.log("sim: app returned")
        except asyncio.CancelledError:
            raise
        except hal_sim.SimReset:
            self.log("sim: app called hal.reset()")
        except BaseException as e:
            if isinstance(e, (KeyboardInterrupt, SystemExit)):
                raise
            self.app_error = traceback.format_exc()
            self.log("sim: app crashed: %r" % (e,))
            for line in self.app_error.rstrip().splitlines()[-6:]:
                self.log("  " + line)
        finally:
            self.app_running = False

    async def stop_app(self):
        tasks = [t for t in list(self._app_tasks) if not t.done()]
        if self.app_task is not None and not self.app_task.done():
            tasks.append(self.app_task)
        for t in tasks:
            t.cancel()
        if tasks:
            await asyncio.wait(tasks, timeout=2.0)
        self._app_tasks = weakref.WeakSet()
        self.app_task = None

    async def restart_app(self, why="restart"):
        if self._restarting:
            return
        self._restarting = True
        try:
            self.log("sim: %s" % why)
            await self.stop_app()
            self.touch.release()
            self.panel.module_power(1)
            self.boot_app()
        finally:
            self._restarting = False

    async def shutdown(self):
        """Stop the app and the emulators; put c706.compat and sys.modules back
        as they were before start() (tests share the interpreter)."""
        await self.stop_app()
        self.nrf.stop()
        self.gnss.stop()
        clockmod.unpatch(self._undo)
        if self._mods0 is not None:
            for name in [m for m in sys.modules if _is_c706(m)]:
                del sys.modules[name]
            sys.modules.update(self._mods0)
            _drop_stale_submodules(self._mods0)
        try:
            asyncio.get_running_loop().set_task_factory(None)
        except RuntimeError:
            pass

    def _spawn(self, coro):
        # sim-owned task, outside the app's context
        ctx = contextvars.Context()
        return asyncio.get_running_loop().create_task(coro, context=ctx)

    def _soft_reset_requested(self):
        self._spawn(self.restart_app("soft reset (hal.reset)"))

    def _hw_reset(self):
        self._spawn(self.restart_app("nRF reset (B+C chord, then long A)"))

    def _esp_power_off(self):
        async def off():
            await self.stop_app()
            self.panel.level = 0
            self.panel.blank()
            self.touch.enabled = False
            self.log("sim: ESP powered off (hold key A to power on)")
        self._spawn(off())

    def _esp_power_on(self):
        self._spawn(self.restart_app("power on"))

    def power_button_off(self):
        """UI: simulate the nRF cutting power (as after the app's power-off command)."""
        self.nrf.esp_off()
        self._esp_power_off()

    # ---- controls (browser, scripts) ----------------------------------------

    def ble_drop(self, kind, dropped=True):
        """Take an emulated BLE sensor away (`kind` hr | power | csc | all) or
        bring it back; returns how many peripherals changed."""
        n = self.ble_radio.drop(kind, bool(dropped))
        if n:
            self.log("sim: BLE %s %s" % (kind, "dropped" if dropped else "restored"))
        return n

    def gnss_condition(self, kind):
        """Live GNSS condition (GnssEmu.set_condition): "clear" / "open" (none),
        "urban", "tunnel", or "cold" (a cold start now). False for others."""
        if kind == "clear":
            kind = "open"
        if kind not in GNSS_LIVE:
            return False
        self.gnss.set_condition(kind)
        self.log("sim: GNSS condition %s" % kind)
        return True

    def remote_press(self, fs, kind="single"):
        """Press an AXS controller button mapped to ANT+ Function `fs`."""
        if kind not in PRESSES:
            return False
        return self.nrf.remote_press(int(fs), kind)

    # ---- status -----------------------------------------------------------

    def status(self):
        p = self.player
        return {
            "t": round(self.clock.monotonic(), 2),
            "utc": self.clock.utc(),
            "speed": self.clock.speed,
            "max_speed": self.clock.max_speed,
            "tape": {"pos": round(p.position(), 1), "duration": p.tape.duration,
                     "playing": p.playing, "ended": p.ended,
                     "name": p.tape.header.get("name", "")},
            "app": {"name": self.app_name, "running": self.app_running,
                    "error": self.app_error, "boots": self.boots, "real_gfx": self.real_gfx},
            "panel": {"on": self.panel.on and self.panel.display_on, "backlight": self.panel.level,
                      "flushes": self.panel.flushes, "dropped": self.panel.dropped,
                      "not_ready": self.display.not_ready, "lcd_ready": self.display.ready},
            "nrf": self.nrf.status(),
            "gnss": self.gnss.status(),
            "uart": {"nrf_overruns": self.nrf_wire.overruns,
                     "gnss_overruns": self.gnss_wire.overruns,
                     "gnss_garbled": self.gnss_wire.garbled},
            "ble": self.ble_radio.status(),
            "axs": self.nrf.sensor(ant_pages.T_SHIFTING) is not None,
        }


def _is_c706(name):
    return name == "c706" or name.startswith("c706.")


def _drop_stale_submodules(mods):
    """A package restored at shutdown still holds, as attributes, the
    submodules imported while the app ran (the import system sets them), and
    `from c706.ble import peripheral` would return such a module instead of
    importing a fresh one: drop attributes naming c706 modules that are not
    the ones now in sys.modules."""
    for mod in mods.values():
        d = getattr(mod, "__dict__", None)
        if d is None:
            continue
        for k in list(d.keys()):
            v = d[k]
            n = getattr(v, "__name__", None) if type(v) is type(sys) else None
            if n is not None and _is_c706(n) and sys.modules.get(n) is not v:
                try:
                    delattr(mod, k)
                except AttributeError:
                    pass


def _missing_main(e):
    name = getattr(e, "name", None) or ""
    return name in ("c706.main",)
