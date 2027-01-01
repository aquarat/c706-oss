# SPDX-License-Identifier: GPL-3.0-or-later
"""Entry point: build the app on a HAL and run its tasks.

Importing this module starts nothing.

    run(hal)          simulator and device: blocks in asyncio
    device_main()     C706 boot: builds the device HAL (c706.hal.device), opens
                      the crash log and runs; called by the frozen c706_boot.start()

Tasks: ui (input + render), stats (ride.tick at 1 Hz), sensors (the sensor
manager over ANT+ and hal.ble), and when the HAL has the byte streams: nrf
(keys, battery, RTC, sensor stream), ant (sensors) and gnss. Each driver is
optional so a partial HAL (tests, early simulator) runs.

Supervision (docs/design/architecture.md "Tasks", decision 261228-104225-28):
every long-running task runs under Supervisor.run(): an exception is logged
(console and crash log) and the task is started again after a back-off
(0.1 s doubling to 5 s; reset after a minute without a failure). The UI task
is restarted the same way, with a full redraw, then with popups and menus
closed, so a fault in one screen does not reset the unit (which would also
cost a ride recovery). MemoryError triggers gc.collect() before the restart.

Device only: a task watchdog (c706_boot.arm_watchdog, WDT_MS), armed once
hal.start() returned, fed every WDT_FEED_S while the UI makes frames (or is in
a supervised back-off): a hang in C, a Python loop that never yields or a UI
task stuck in an await resets the unit, and the reset shows in the crash log.

Start-up order: App() -> device drivers -> hal.start() (nRF, panel, a splash
right after lcd.init()) -> UI. Slow work runs after the first full frame:
the repair of rides cut off by a crash or power loss (.fit.part files listed
before the recorder can start a new one) runs in a background task, one
file per step of recorder.repair_steps(), each step in a thread on the
device so the UI keeps running.

GC: gc_task() collects right after a UI frame, at most every GC_PERIOD_MS and
only when no input is pending, so collections are short (little garbage) and
fall between frames; gc.threshold(GC_THRESHOLD) is the safety net.

BLE order: the phone's GATT services (AMS / ANCS client, our own service)
are registered on hal.ble in register_phone_services() before the sensor
manager's task starts; hal.ble.register_services() refuses (EBUSY) once any
scan or connection has run.

Event log (docs/design/diag.md "Event log", decision 261229-150311-60): _log()
prints and keeps the line in c706.diag.evlog, which device_main() opens on the
eMMC; main() runs its flush task, flushes it when a ride ends, and the
device HAL closes it before power-off.
"""

from c706 import compat
from c706.app import App
from c706.diag import evlog
from c706.diag import sensorlog

BACKOFF_MS = (100, 200, 500, 1000, 2000, 5000)
BACKOFF_RESET_MS = 60000      # a task that ran this long restarts from the first step
WDT_MS = 30000                # task watchdog timeout (device)
WDT_FEED_S = 2
WDT_NOTE_CHECKS = 5           # crash-log note after this many withheld feeds
GC_PERIOD_MS = 10000
GC_POLL_MS = 30               # under the UI's TOUCH_MS, so a frame is seen within one poll
GC_THRESHOLD = 1024 * 1024    # automatic collection after this many bytes allocated
DISPLAY_RETRY_S = (5, 20, 60, 300, 300)
MARK_OK_RETRY_S = 5           # mark_ok() again this often until c706_boot takes it
TOUCH_CHECK_MS = 1000         # touch recovery: how often hal.touch.fault is looked at
TOUCH_PROBE_MS = 10000        # a controller that never answered: probed again this often
TOUCH_RESET_GAP_MS = 60000    # at least this long between two panel resets for touch
TOUCH_RESETS_MAX = 5          # per boot; after that touch faults are only logged
RECOVER_DELAY_MS = 2000       # after the first full frame
HISTORY_DELAY_MS = 20000      # ride summaries are worked out after the repair and this


def _log(msg):
    print(msg)
    evlog.log(msg)          # RAM only here; never raises


def _record(kind, msg, e=None):
    """Crash-log record (no-op without an open log); never raises."""
    try:
        from c706.diag import crashlog
        if e is not None:
            crashlog.record(kind, msg, tb=crashlog.format_exc(e))
        else:
            crashlog.record(kind, msg)
    except Exception:
        pass


class Supervisor:
    """Runs task factories, restarting them after an exception with back-off."""

    def __init__(self, clock=None, log=_log):
        self.clock = clock
        self.log = log
        self.restarts = {}        # name -> restarts so far
        self.errors = {}          # name -> repr of the last exception
        self.backing_off = {}     # name -> True while waiting to restart

    def _ticks(self):
        return self.clock.ticks_ms() if self.clock is not None else compat.ticks_ms()

    async def run(self, name, factory, on_restart=None):
        """await factory() until it returns; on an exception log, back off,
        call on_restart(n) and call factory() again. Returns its result."""
        import asyncio
        n = 0
        self.restarts.setdefault(name, 0)
        while True:
            t0 = self._ticks()
            try:
                return await factory()
            except asyncio.CancelledError:
                raise
            except Exception as e:      # noqa: BLE001 - the point of supervision
                if compat.ticks_diff(self._ticks(), t0) >= BACKOFF_RESET_MS:
                    n = 0
                delay = BACKOFF_MS[n if n < len(BACKOFF_MS) else len(BACKOFF_MS) - 1]
                n += 1
                self.restarts[name] += 1
                self.errors[name] = repr(e)
                if self.log is not None:
                    self.log("task %s failed (%d): %r; restart in %d ms" % (name, n, e, delay))
                _record("task", "task %s died: %r" % (name, e), e)
                if isinstance(e, MemoryError):
                    _collect()
                self.backing_off[name] = True
                try:
                    await asyncio.sleep(delay / 1000)
                finally:
                    self.backing_off[name] = False
                if on_restart is not None:
                    try:
                        on_restart(n)
                    except Exception as e2:     # noqa: BLE001
                        if self.log is not None:
                            self.log("task %s restart hook: %r" % (name, e2))


def _collect():
    try:
        import gc
        gc.collect()
    except ImportError:
        pass


def ui_restart(app, n):
    """Reset what a failing frame may have left behind before the UI restarts:
    first a full redraw, from the second failure in a row also popups,
    banner and menus, from the fourth the first page."""
    if n >= 2:
        app.popup = None
        app.banner = None
        try:
            app.close_menus()
        except Exception:       # noqa: BLE001
            app.stack = []
    if n >= 4:
        try:
            app.set_page(0)
        except Exception:       # noqa: BLE001
            pass
    app.invalidate_all()


def start_devices(app, hal, sup=None):
    """Create the device drivers the HAL supports; returns (name, factory) pairs."""
    out = []
    link = None
    uart = getattr(hal, "nrf_uart", None)
    if uart is not None:
        try:
            from c706.devices.nrf import NrfLink
            # with the HAL's log (console and crash log): loader mode, handshake
            # give-up, rejected frames and handler errors are visible at bring-up
            # (review 261228-hwsw-review-2 HS4)
            link = NrfLink(uart, app.tel, hal.clock, hal.clock, getattr(hal, "log", None))
            link.add_key_handler(app.on_key)
            app.devices = link
            # reader supervised on its own (it keeps its parser state across a
            # restart); the handshake runs once
            out.append(("nrf", link.reader))
            out.append(("nrf-handshake", link.handshake))
        except ImportError:
            link = None
    if link is not None:
        try:
            from c706.devices.ant import AntManager
            ant = AntManager(link, app.tel, hal.storage_root, hal.clock,
                             int(app.profile.wheel_mm), getattr(hal, "log", None))
            app.ant = ant
            # no repeated power-on exchange while ANT channels or a scan are live:
            # on stock N74 the exchange closes them (companion spec section 5)
            link.radio_busy = ant.busy
            out.append(("ant", ant.run))
        except (ImportError, TypeError):
            pass
    g_uart = getattr(hal, "gnss_uart", None)
    if g_uart is not None:
        try:
            from c706.devices.gnss import Gnss
            from c706.devices import gnss_aid
            power = link.gps_power if link is not None else None
            # A-GNSS: <root>/c706/gnss/epo.bin when present (copied over USB)
            gn = Gnss(g_uart, app.tel, hal.clock, hal.clock, getattr(hal, "log", None),
                      power=power, epo_path=gnss_aid.epo_path(getattr(hal, "storage_root", None)))
            # GSV every fix while a sky view is on screen (its satellites parsed
            # only then), every GSV_SLOW fixes while the "IN VIEW" field is, off
            # otherwise; GLL, VTG and ZDA off (decisions 261230-110, 261231-198)
            gn.sky_on_demand = True
            gn.gsv_idle = 0
            gn.trim = True
            from c706.telemetry import sources as _sources
            _sources.ON_READ["sats_view"] = gn.want_view
            # GST every fix: the receiver's own error estimate for gnss_acc and
            # the GNSS page (decision 261231-196); the constellations of the
            # settings, checked and set after the baud lock (decision 261231-197)
            gn.gst_on = True
            app.gnss = gn
            app.apply_gnss_systems()
            out.append(("gnss", gn.run))
        except (ImportError, TypeError):
            pass
    return out


def register_phone_services(app, hal):
    """Peripheral role on hal.ble for the phone link (docs/design/ble.md,
    "Peripheral role"): GATT services, bonding, advertising, AMS media.

    This is the one place for c706.ble.peripheral.register() calls: it runs
    before start_sensors(), so before any central activity, which NimBLE
    (and Central) would refuse with EBUSY afterwards. link.setup() runs
    peripheral.start() (one gatts_register_services for every registered
    service) and sets app.media / app.phone. Returns the coroutines of the
    phone-link tasks to run.
    """
    ble = getattr(hal, "ble", None)
    if ble is None:
        return []
    from c706.ble import peripheral
    peripheral.bind(ble)        # the peripheral instance of this Central (this boot)
    # ---- other GATT services: c706.ble.peripheral.register(...) here ----
    extra = []
    try:
        # companion app link service (docs/design/link-protocol.md)
        from c706.link import gatt as link_gatt
        extra.append(link_gatt.setup(app).status_task())
    except ImportError:
        pass
    try:
        from c706.phone import link
    except ImportError:
        return extra
    try:
        return list(link.setup(app, hal)) + extra
    except Exception as e:
        # the radio did not start (no controller in QEMU, a controller fault):
        # ride without the phone rather than crash-loop at start-up
        log = getattr(hal, "log", None)
        if log is not None:
            log("phone services unavailable: %r" % (e,))
        _record("note", "phone services unavailable: %r" % (e,), e)
        app.phone_error = repr(e)
        return extra


def start_sensors(app):
    """The sensor manager's task factory (c706.sensors.manager): ANT+ through
    app.ant, BLE through hal.ble. After register_phone_services()."""
    sm = getattr(app, "sensors", None)
    if sm is None or not hasattr(sm, "run"):
        return None
    return lambda: sm.run(app)


# ---- ride recovery ---------------------------------------------------------------


def pending_parts(root):
    """Paths of cut-off rides (.fit.part) now, before a new ride can start."""
    if not root:
        return []
    try:
        from c706.record import recorder
    except ImportError:
        return []
    d = compat.join(root, recorder.RIDES_DIR)
    try:
        names = compat.listdir(d)
    except OSError:
        return []
    suffix = ".fit" + recorder.PART
    return [compat.join(d, n) for n in names if n.endswith(suffix)]


def sweep_rides(root):
    """At start, before the repair and before a ride can be recorded: names
    that a power cut inside a rename left on the same clusters are separated
    (recorder.unshare), a merge of rides that a power cut interrupted after
    its journal was written is finished (c706.record.merge.recover), so is
    a change of a ride's type (c706.record.retype.recover), then
    recorder.sweep() removes half-written copies and orphaned checkpoints.
    -> files removed."""
    if not root:
        return 0
    try:
        # first: names a cut inside a rename left on the same clusters
        # (decision 261230-164500-154); every later step removes or renames
        from c706.record import recorder
        k = recorder.unshare(root)
        if k:
            _record("note", "ride files separated after a cut rename: %d" % k)
    except Exception as e:      # noqa: BLE001 - the start goes on
        _record("note", "ride file check failed", e)
    try:
        from c706.record import merge
        done = merge.recover(root)
        if done:
            _record("note", "ride merge finished at start: %s" % done[0])
    except Exception as e:      # noqa: BLE001 - the rides are whole either way; the start goes on
        _record("note", "ride merge recovery failed", e)
    try:
        # before the sweep: the copy a journaled type change left is the ride
        from c706.record import retype
        done = retype.recover(root)
        if done:
            _record("note", "ride type change finished at start: %s" % done[0])
    except Exception as e:      # noqa: BLE001 - as above
        _record("note", "ride type recovery failed", e)
    try:
        from c706.record import recorder
        return recorder.sweep(root)
    except (ImportError, OSError):
        return 0


def repair_steps(paths, profile):
    """recorder.repair_steps() for the start-up repair: yields (part path,
    finished path or None) per file. A failed file goes to the crash log; a
    MemoryError (which the recorder's generator does not catch, and which
    ends it) is logged, followed by gc.collect(), and the remaining files
    are repaired by a fresh generator."""
    from c706.record import recorder
    paths = list(paths)
    i = 0
    while i < len(paths):
        try:
            for p, r in recorder.repair_steps(paths[i:], profile):
                i += 1
                if not r:
                    _record("note", "ride repair failed: %s" % p)
                yield p, r
        except MemoryError as e:
            _record("note", "ride repair failed: %s: %r" % (paths[i], e))
            _collect()
            p = paths[i]
            i += 1
            yield p, None


def repair_parts(paths, profile):
    """Repair the listed .fit.part files (blocking); returns the finished paths."""
    return [r for p, r in repair_steps(paths, profile) if r]


def _next_step(gen):
    """next(gen), or None once it is exhausted (for _in_thread)."""
    try:
        return next(gen)
    except StopIteration:
        return None


def _busy_step(hal, gen, flag="storage_busy"):
    """_next_step() for a thread that writes to storage: the HAL's flag
    (`storage_busy` for the ride repair, `import_busy` for the route import;
    set by the caller before the thread starts) is cleared by the thread
    itself when its step is done, so an unmount that waits on the main
    thread (hal.storage_idle) sees it without the asyncio loop running.
    One flag per writer: each is only ever assigned, never read and written
    back, so two threads cannot lose each other's update."""
    try:
        return _next_step(gen)
    finally:
        if hal is not None:
            setattr(hal, flag, False)


def recover_rides(app):
    """Repair every cut-off ride now (blocking). Kept for tools and tests."""
    return repair_parts(pending_parts(app.root), app.profile)


def _kept_unrepaired(part):
    """True when the repair left `part` on storage: as it was (tried again at
    the next start) or renamed to .bad (unreadable, kept for a tool)."""
    if compat.exists(part):
        return True
    try:
        from c706.record import recorder
        return compat.exists(recorder.bad_path(part))
    except ImportError:
        return False


def _damaged_kept(part):
    """True when the repair kept `part` as <name>.fit.bad."""
    try:
        from c706.record import recorder
        return compat.exists(recorder.bad_path(part))
    except ImportError:
        return False


def _history_found(app, path):
    """Tell the ride history and the link's ride store that the repair
    finished `path` (an open Rides list then shows it; with nothing loaded
    the next load finds it)."""
    eng = getattr(app, "link_engine", None)
    st = getattr(eng, "_store", None) if eng is not None else None
    if st is not None and hasattr(st, "changed"):
        st.changed()                  # the link's kept ride counts
    h = getattr(app, "history", None)
    if h is None:
        return
    name = path.rsplit("/", 1)[-1]
    if name.endswith(".fit"):
        try:
            h.found(name[:-4])
        except (OSError, AttributeError):
            pass


async def _in_thread(fn, *args):
    """Run fn(*args) in a _thread (device) so the asyncio loop keeps running;
    inline where there is no _thread or not on the device."""
    import asyncio
    try:
        import _thread
    except ImportError:
        return fn(*args)
    box = []

    def body():
        try:
            box.append((True, fn(*args)))
        except BaseException as e:      # noqa: BLE001 - handed to the caller
            box.append((False, e))

    try:
        _thread.stack_size(16 * 1024)
    except (AttributeError, ValueError):
        pass
    _thread.start_new_thread(body, ())
    while not box:
        await asyncio.sleep(0.1)
    ok, v = box[0]
    if not ok:
        raise v
    return v


async def recover_task(app, paths, threaded=False):
    """Repair `paths` after the first full frame (or 5 s), then tell the rider.

    One file per step of repair_steps(): with threaded=True (device) each
    step runs in a _thread while the asyncio loop keeps running, otherwise
    inline; between files the task yields to the others and stops early on
    power off (the rest stay .part files for the next start)."""
    import asyncio
    if not paths:
        return []
    waited = 0
    while app.full_renders < 1 and waited < 5000 and not app.powered_off:
        await asyncio.sleep(0.05)
        waited += 50
    await asyncio.sleep(RECOVER_DELAY_MS / 1000)
    done = []
    failed = []
    damaged = []
    gen = repair_steps(paths, app.profile)
    hal = getattr(app, "hal", None)
    app.repairing = True
    try:
        while not app.powered_off:
            if threaded:
                if hal is not None:
                    hal.storage_busy = True     # cleared by the thread (_busy_step)
                try:
                    step = await _in_thread(_busy_step, hal, gen)
                finally:
                    if hal is not None:
                        hal.storage_busy = False
            else:
                step = _next_step(gen)
            if step is None:
                break
            if step[1]:
                done.append(step[1])
                if _damaged_kept(step[0]):
                    # finished, and the original kept beside it: a part of
                    # it could not be read (decision 261230-164500-154)
                    damaged.append(step[1])
                _history_found(app, step[1])
            elif _kept_unrepaired(step[0]):
                # not repaired and still there (a file without a record is
                # removed, which is no failure): the rider is told below
                failed.append(step[0])
            await asyncio.sleep(0)
    finally:
        app.repairing = False
    app.recovered = done
    app.recover_failed = failed
    if done:
        name = done[-1].rsplit("/", 1)[-1]
        try:
            if damaged:
                # Rides > Unreadable parts lists the kept file
                app.notify("Ride recovered in part",
                           (name if len(done) == 1 else "%d rides" % len(done))
                           + ": damaged file kept", 10000)
            else:
                app.notify("Ride recovered", name if len(done) == 1 else "%d rides" % len(done))
        except Exception:       # noqa: BLE001 - a message is not worth a failure
            pass
        try:
            # a recovered ride and the ride after it that are two files of
            # one ride (storage failed during it): offer to merge them
            from c706.ui import ride_merge
            ride_merge.after_repair(app, done)
        except Exception:       # noqa: BLE001 - nor is a prompt
            pass
    if failed:
        # a ride that is in neither Rides nor the phone list (external review
        # 25h): say so, and keep the file for the next start and for a copy
        # over USB
        name = failed[-1].rsplit("/", 1)[-1]
        if name.endswith(".part"):
            name = name[:-5]
        try:
            app.notify("Ride not recovered",
                       (name if len(failed) == 1 else "%d ride files" % len(failed))
                       + ": kept on the device", 10000)
        except Exception:       # noqa: BLE001 - a message is not worth a failure
            pass
        try:
            from c706.diag import evlog
            for p in failed:
                evlog.log("ride repair failed, file kept: %s" % p.rsplit("/", 1)[-1])
        except ImportError:
            pass
    return done


async def history_task(app, after=None, delay_ms=None, step_ms=30, pause_ms=50):
    """Bring the ride history up to date in the background (decision
    261229-165631-75): once the start-up repair (`after`) is done and the
    unit has been up a while, summaries are worked out for rides without one
    (saved by an older firmware, repaired, or whose record was lost), about
    step_ms at a time with pause_ms between, then the records are let go."""
    import asyncio
    h = getattr(app, "history", None)
    if h is None:
        return 0
    if after is not None:
        try:
            await after
        except Exception:       # noqa: BLE001 - the repair's failure is its own
            pass
    await asyncio.sleep((HISTORY_DELAY_MS if delay_ms is None else delay_ms) / 1000)
    if app.powered_off:
        return 0
    done = 0
    h.hold()
    try:
        while h.pending() and not app.powered_off:
            n = h.pending()
            h.step(step_ms, getattr(app, "clock", None))
            done += n - h.pending()
            await asyncio.sleep(pause_ms / 1000)
        _sweep_graphs(app)
    finally:
        h.unhold()
    if done:
        _log("history: %d ride summaries worked out" % done)
    return done


def _sweep_graphs(app):
    """Graph sidecars of rides deleted over USB go (c706.record.series)."""
    try:
        from c706.record import history, series
        series.sweep(app.root, history.finished(app.root))
    except (ImportError, OSError):
        pass


# ---- device-only tasks ----------------------------------------------------------


async def _mark_ok_when_up(app, hal):
    """Tell the frozen boot logic (c706_boot) the app came up: after the first
    full render on a display that came up (hal.display.ready). Device only."""
    import asyncio
    disp = getattr(hal, "display", None)
    while not app.powered_off:
        if app.full_renders >= 1 and disp is not None and getattr(disp, "ready", False):
            break
        await asyncio.sleep(0.05)
    if app.powered_off:
        return False
    try:
        from c706.hal import device
    except ImportError:
        return False
    # c706_boot clears its start-failure count only once the app has run for a
    # while (FRESH_FAIL_MS): asked again until it has (finding 25e)
    while device.mark_ok() is False and not app.powered_off:
        await asyncio.sleep(MARK_OK_RETRY_S)
    return True


class Watchdog:
    """Feeds a WDT while the main loop makes progress (testable without one)."""

    def __init__(self, app, sup, wdt):
        self.app = app
        self.sup = sup
        self.wdt = wdt
        self.frames = -1
        self.feeds = 0
        self.withheld = 0
        self.stalled = 0          # withheld feeds in a row

    def progress(self):
        """True when the UI made a frame since the last call, or is waiting in
        a supervised back-off. The feeding task running at all shows the
        asyncio loop is not blocked; frames show the UI task is not stuck."""
        app = self.app
        ui = app.frames != self.frames or self.sup.backing_off.get("ui", False)
        self.frames = app.frames
        return ui

    def check(self):
        if self.progress():
            self.wdt.feed()
            self.feeds += 1
            self.stalled = 0
            return True
        self.withheld += 1
        self.stalled += 1
        if self.stalled == WDT_NOTE_CHECKS:
            # the reset follows unless a frame comes; say why first (crash log)
            _record("note", "watchdog: no UI frame for %d s, feeds withheld"
                    % (WDT_NOTE_CHECKS * WDT_FEED_S))
        return False

    async def run(self):
        import asyncio
        while not self.app.powered_off:
            self.check()
            await asyncio.sleep(WDT_FEED_S)


def _arm_watchdog():
    try:
        import c706_boot
    except ImportError:
        return None
    arm = getattr(c706_boot, "arm_watchdog", None)
    if arm is None:
        return None
    try:
        return arm(WDT_MS)
    except (OSError, ValueError) as e:
        _log("watchdog: %r" % (e,))
        return None


MAINT_COMMANDS = ("C706:REPL", "C706:DIAG", "C706:PERF")


def maint_command(app, line):
    """A line from the USB console: C706:REPL restarts into the REPL (app not
    started), C706:DIAG into the self-test, both only with no ride running;
    C706:PERF prints the run-time counters (c706.diag.perf) and goes on.
    Returns what it did (tests)."""
    line = line.strip()
    if line not in MAINT_COMMANDS:
        return None
    if line == "C706:PERF":
        import json
        from c706.diag import perf
        print("PERF " + json.dumps(perf.query(app, getattr(app, "clock", None))))
        return "perf"
    if app.ride.state != "stopped":
        print("c706: a ride is running: end it first")
        return "refused"
    try:
        import c706_boot
    except ImportError:
        print("c706: no c706_boot in this build")
        return "unavailable"
    if line == "C706:REPL":
        c706_boot.request_repl()
    else:
        c706_boot.request_diag()
    print("c706: %s requested over USB: restarting" % line[5:])
    try:
        app._save_settings()
    except Exception:       # noqa: BLE001
        pass
    try:
        app.hal.power_off_ready()      # flush and unmount before the reset
    except Exception:       # noqa: BLE001
        pass
    import machine
    machine.reset()
    return "reset"


async def usb_console_task(app):
    """Read the USB console while the app runs (device only): maintenance
    commands for host tools (tools/bringup_repl.py), and the input buffer
    stays drained, so the interrupt character keeps reaching the ISR (with a
    full buffer MicroPython's USB Serial/JTAG ISR stops reading the FIFO)."""
    import asyncio
    import sys
    try:
        import select
        p = select.poll()
        p.register(sys.stdin, select.POLLIN)
    except (ImportError, AttributeError, OSError, ValueError):
        return
    buf = ""
    while not getattr(app, "powered_off", False):
        try:
            while p.poll(0):
                c = sys.stdin.read(1)
                if not c:
                    break
                if c in "\r\n":
                    if buf:
                        maint_command(app, buf)
                    buf = ""
                elif len(buf) < 32:
                    buf += c
        except Exception:       # noqa: BLE001 - never take the app down for this
            pass
        await asyncio.sleep(0.25)


async def gc_task(app, clock=None, period_ms=GC_PERIOD_MS):
    """gc.collect() right after a UI frame when no input is pending, at most
    every period_ms. Records the last and longest collection (ms)."""
    import asyncio
    try:
        import gc
    except ImportError:
        return
    try:
        gc.threshold(GC_THRESHOLD)
    except (AttributeError, TypeError, ValueError):
        pass
    tick = clock.ticks_ms if clock is not None else compat.ticks_ms
    last = tick()
    frames = app.frames
    app.gc_ms = app.gc_max_ms = 0
    app.gc_runs = 0
    while not app.powered_off:
        await asyncio.sleep(GC_POLL_MS / 1000)
        f = app.frames
        fresh = f != frames
        frames = f
        if not fresh or len(app.events) or compat.ticks_diff(tick(), last) < period_ms:
            continue
        t0 = compat.ticks_ms()
        gc.collect()
        ms = compat.ticks_diff(compat.ticks_ms(), t0)
        app.gc_ms = ms
        app.gc_runs += 1
        sensorlog.note_gc(ms)
        if ms > app.gc_max_ms:
            app.gc_max_ms = ms
        last = tick()


async def _start_hal(app, hal, sup):
    """hal.start(); on failure log it, record it, and retry the display with
    back-off (DISPLAY_RETRY_S) instead of hammering a dead part."""
    import asyncio
    hstart = getattr(hal, "start", None)
    if hstart is None or app.devices is None:
        return True
    try:
        await hstart(app.devices)
        ok = True
    except Exception as e:      # noqa: BLE001 - lcd.init() raises MemoryError without DMA memory
        ok = False
        app.start_error = repr(e)
        _log("hal start: %r" % (e,))
        _record("note", "hal start failed: %r" % (e,), e)
    if getattr(hal, "nrf_ok", True) is False:
        _record("note", "nrf silent at start")
    app.full_renders = 0
    app.invalidate_all()       # frames before the panel was ready were dropped
    if not ok:
        asyncio.create_task(_retry_display(app, hal))
    return ok


async def _retry_display(app, hal):
    import asyncio
    disp = getattr(hal, "display", None)
    if disp is None or not hasattr(disp, "init"):
        return False
    for s in DISPLAY_RETRY_S:
        await asyncio.sleep(s)
        if app.powered_off or getattr(disp, "ready", False):
            return getattr(disp, "ready", False)
        try:
            link = app.devices
            if link is not None and hasattr(link, "reset_panel"):
                await link.reset_panel()
            disp.init()
        except Exception as e:      # noqa: BLE001 - MemoryError too, as _start_hal (finding 25a)
            _log("display retry: %r" % (e,))
            continue
        _log("display up after retry")
        t = getattr(hal, "touch", None)
        if t is not None and hasattr(t, "init"):
            try:
                t.init(on_esd=None, log=_log)
            except OSError:
                pass
        app.full_renders = 0
        app.invalidate_all()
        return True
    _record("note", "display did not come up after %d retries" % len(DISPLAY_RETRY_S))
    return False


async def touch_recover_task(app, hal, clock=None):
    """Brings a stuck touch controller back (c706.devices.touch_axs: an ESD or
    stuck event sets hal.touch.fault). As the vendor firmware does: panel and
    touch module reset through the nRF (E2 02 09, 150 ms), LCD and touch
    started again, then a full redraw. The panel blanks for a moment, so at
    most one reset per TOUCH_RESET_GAP_MS and TOUCH_RESETS_MAX per boot.
    On the owner's C706 the controller stopped sending records after a flash
    (2026-12-29) and touch stayed dead until the next start."""
    import asyncio
    t = getattr(hal, "touch", None)
    disp = getattr(hal, "display", None)
    if t is None or not hasattr(t, "fault") or disp is None:
        return 0
    if clock is None:
        clock = compat
    done = 0
    last = None
    probed = None
    while not app.powered_off:
        await asyncio.sleep(TOUCH_CHECK_MS / 1000)
        if getattr(t, "dev", True) is None:
            # the controller did not answer the probe at start (a bus error then):
            # probe again, without the panel reset, until it does (finding 25f)
            now = clock.ticks_ms()
            if probed is None or compat.ticks_diff(now, probed) >= TOUCH_PROBE_MS:
                probed = now
                try:
                    if t.init(log=_log):
                        _log("touch: controller answered after a failed first probe")
                        _record("note", "touch controller answered late")
                except OSError:
                    pass
            continue
        if not t.fault:
            continue
        now = clock.ticks_ms()
        if done >= TOUCH_RESETS_MAX or (last is not None and
                                         compat.ticks_diff(now, last) < TOUCH_RESET_GAP_MS):
            t.fault = False          # wait for the next event; the driver logged this one
            continue
        done += 1
        last = now
        _log("touch: controller reset %d of %d" % (done, TOUCH_RESETS_MAX))
        _record("note", "touch controller reset %d" % done)
        try:
            link = app.devices
            if link is not None and hasattr(link, "reset_panel"):
                await link.reset_panel()
            disp.init()
            t.init(log=_log)
        except OSError as e:
            _log("touch: reset failed: %r" % (e,))
            t.fault = False
        app.full_renders = 0
        app.invalidate_all()
    return done


# ---- main ---------------------------------------------------------------------------


async def main(hal, app=None, devices=True):
    import asyncio
    device = getattr(hal, "board", "") == "c706"
    try:
        from c706.diag import crashlog
        if crashlog.get() is not None:
            crashlog.install(asyncio.get_event_loop())
    except ImportError:
        crashlog = None
    if app is None:
        app = App(hal)
    app.recovered = []
    app.recover_failed = []
    app.start_error = None
    sup = Supervisor(hal.clock if hasattr(hal, "clock") else None)
    app.supervisor = sup
    sweep_rides(app.root)                  # half-written copies a power cut left behind
    parts = pending_parts(app.root)        # before any new ride can create a .part
    tasks = []

    def spawn(name, factory, on_restart=None):
        tasks.append(asyncio.create_task(sup.run(name, factory, on_restart)))

    if devices:
        # the nRF link must run before the device HAL can bring the panel up
        for name, factory in start_devices(app, hal, sup):
            spawn(name, factory)
    # BLE: phone services first (refused after any central activity), then sensors
    for c in register_phone_services(app, hal):
        tasks.append(asyncio.create_task(c))
    f = start_sensors(app)
    if f is not None:
        spawn("sensors", f)
    await _start_hal(app, hal, sup)
    ui = asyncio.create_task(sup.run("ui", app.ui_task, lambda n: ui_restart(app, n)))
    spawn("stats", app.stats_task)
    if getattr(app, "nav", None) is not None:
        spawn("nav", app.nav.run)        # route progress, climbs, baro calibration (1 Hz)
    if getattr(app, "audio", None) is not None:
        spawn("audio", app.audio.run)    # sound cues through hal.audio (c706.sound)
    rt = asyncio.create_task(recover_task(app, parts, threaded=device))
    tasks.append(rt)
    tasks.append(asyncio.create_task(history_task(app, rt)))
    tasks.append(asyncio.create_task(gc_task(app, getattr(hal, "clock", None))))
    if device:
        tasks.append(asyncio.create_task(usb_console_task(app)))
        tasks.append(asyncio.create_task(touch_recover_task(app, hal)))
    if device:
        tasks.append(asyncio.create_task(_mark_ok_when_up(app, hal)))
        wdt = _arm_watchdog()
        if wdt is not None:
            app.watchdog = Watchdog(app, sup, wdt)
            tasks.append(asyncio.create_task(app.watchdog.run()))
        cl = crashlog.get() if crashlog is not None else None
        if cl is not None:
            tasks.append(asyncio.create_task(cl.monitor(
                lambda: {"mv": app.tel.get("battery_mv"), "pct": app.tel.get("battery")})))
    ev = evlog.get()
    if ev is not None:
        tasks.append(asyncio.create_task(ev.run()))
        app.ride.listeners.append(_evlog_ride)
        _evlog_nav(app)
    if app.settings.get("sensor_log"):
        # sensor debug log (docs/design/diag.md "Sensor debug log"): after the
        # drivers and the sensor manager exist, so every producer is attached
        try:
            sensorlog.start(app)
        except Exception as e:      # noqa: BLE001 - a debug log is no reason not to ride
            _log("sensorlog: %r" % (e,))
    try:
        hal.app = app          # lets the simulator reach the app (screenshots, keys)
    except AttributeError:
        pass
    await ui
    for t in tasks:
        t.cancel()
    return app


def _sensor_word(sid):
    """A paired sensor for the log by its radio and, for ANT+, its device
    type: never its device number or address."""
    parts = (sid or "").split(":")
    if parts[0] == "ant" and len(parts) > 1:
        return "a paired ANT+ sensor (device type %s)" % parts[1]
    return "a paired BLE sensor" if parts[0] == "ble" else "a paired sensor"


def _evlog_ride(ev, ride):
    """Ride start / end in the event log; the end is written at once."""
    if ev == "start":
        t = getattr(ride, "types", None)
        evlog.log("ride: started" if t is None else "ride: started (type %s)" % t.type)
    elif ev == "type":
        # the default was replaced: by a paired sensor that carries a type
        # (which kind, never its number) or by the rider
        t = ride.types
        evlog.log("ride: type %s, set by %s" % (
            t.type, "the rider" if t.source == "rider" else _sensor_word(t.by)))
    elif ev == "stop":
        evlog.log("ride: ended")
        evlog.flush()
        sensorlog.flush()


def _evlog_nav(app):
    """Navigation state changes in the event log ("nav: ...", c706.route.navlog)."""
    try:
        from c706.route import navlog
        navlog.attach(app)
    except Exception as e:      # noqa: BLE001 - a log is no reason not to ride
        _log("navlog: %r" % (e,))


def run(hal, devices=True):
    """Run the firmware on `hal` until the UI task ends (power off)."""
    import asyncio
    return asyncio.run(main(hal, devices=devices))


def device_main():
    """C706 entry: c706_boot.start() (frozen main.py) imports this module and
    calls this. Builds the device HAL, opens the crash log (eMMC, else the
    coredump partition, else RAM) and records the reset cause, then runs the
    app; c706_boot.mark_ok() follows the first full render on a working
    display (see _mark_ok_when_up)."""
    from c706.hal import device
    hal = device.build(log=_log)
    try:
        evlog.open_log(hal.storage_root, hal.clock)     # first: the crash log's boot lines go in
    except Exception as e:      # noqa: BLE001
        _log("evlog: %r" % (e,))
    try:
        from c706.diag import crashlog
        crashlog.open_log(hal.storage_root, hal.clock, _log).boot()
    except Exception as e:      # noqa: BLE001 - no log is no reason not to ride
        _log("crashlog: %r" % (e,))
    run(hal)
    return "off"        # c706_boot: the app powered off (soft-off fallback)
