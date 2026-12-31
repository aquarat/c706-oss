# SPDX-License-Identifier: GPL-3.0-or-later
"""Start-up policy of the C706 firmware (frozen; main.py calls start()).

Everything is frozen and there is no filesystem in flash, so there is no
main.py to delete to stop the app. Ways back to the REPL:

1. Ctrl-C during the start window (WINDOW_MS after reset; the window is
   announced on the USB-Serial-JTAG console). A host tool can send 0x03
   repeatedly while the device resets.
2. request_repl() then machine.reset(): the next boot only stays in the REPL
   (one shot). For the app's own menus or the device layer (for example when a
   key is held at power-on, which only the app can see through the nRF).
3. Start failures: the boot count is raised before the app is imported and
   cleared by mark_ok(), which the app calls once it is running, and by a
   restart the app asks for (request_repl(), request_diag(), planned_reset()). After
   MAX_FAILS starts without mark_ok() (Python exceptions, panics, watchdog
   resets), the next boot stays in the REPL and clears the count, so the reset
   after that tries the app again. A power-on reset clears the count too.
4. A soft reset from the raw REPL (mpremote) does not run main.py at all.

Self-test: request_diag() then machine.reset() makes the next boot run
c706.diag.run() instead of the app (one shot; docs/design/diag.md).

Watchdog (decision 261228-104225-28): the app arms the task watchdog through
arm_watchdog() once it runs (c706.main feeds it from real main-loop
progress). machine.WDT cannot be disarmed, so whenever start() returns to the
REPL with the watchdog armed, a 5 s machine.Timer keeps feeding it ("parked"):
a hang in C during a REPL session still resets, an idle REPL does not.

Boot loop: when start() gives up after MAX_FAILS (a crash loop), the REPL
stays up for at most LOOP_REPL_MIN minutes unless a USB host is connected
(USB frames seen, c706sys.usb_host()); then the unit powers off through the nRF,
so a crashing unit in a bag does not drain its battery. stay() cancels the
power-off from the REPL.

Soft off (reviews 261228-reliability-review-2 R3 and 261228-first-flash-review-2
F2): after the app powered off (device_main() returns "off") the nRF should
cut the ESP's power. If the ESP still runs OFF_GRACE_MS later without a USB
host, power_off() sends the power-off frame again and, if the power stays on,
deep-sleeps for OFF_SLEEP_MS with the OFF flag in RTC memory (a real power cut
clears that memory). Each timer wake listens OFF_LISTEN_MS: a USB host keeps
the REPL up (esptool and the console stay reachable; the countdown restarts
when it goes), key A held or clicked on the nRF link starts the app, anything
else sends the frame again and sleeps again. So the unit never sits awake
draining the cell, and never sleeps beyond reach of USB for more than a minute.

Crash log: an exception out of the app is recorded (crashlog.record_exception);
giving up after MAX_FAILS and the crash-loop power-off write a note
(crashlog.note_fallback), with any panic record still waiting in RTC memory,
to the open log or else the coredump partition ring (the eMMC is not mounted
here; the next app start on the eMMC imports it). Decision 261228-213515-44.

The state lives in RTC slow memory (machine.RTC().memory()): it survives
software, panic and watchdog resets, and is cleared at power-on. c706_boot
owns that memory; the app must not call RTC().memory() itself.

c706.main contract: importing it starts nothing; c706.main.device_main() builds
the device HAL, runs the app and returns only when the app exits on purpose
(then the REPL starts).
"""

import sys
import time

import machine
import micropython

WINDOW_MS = 1000  # Ctrl-C window before the app starts
MAX_FAILS = 3  # starts without mark_ok() before staying in the REPL
FRESH_FAIL_MS = 60000  # a crash after this long running counts as the first
LOOP_REPL_MIN = 10  # crash-loop REPL: power off after this long without USB
OFF_GRACE_MS = 30000  # after the app powered off: still running this long -> soft off
OFF_SLEEP_MS = 60000  # soft off: deep sleep between checks
OFF_LISTEN_MS = 1500  # soft off: listen for USB / key A after each wake
TICK_MS = 5000  # REPL timer period (watchdog feed, power-off check)
TIMER_ID = 3  # machine.Timer used for the REPL timer

_MAGIC = b"C7BT"
_FLAG_REPL = 0x01
_FLAG_DIAG = 0x02
_FLAG_OFF = 0x04  # soft off: the app powered off, the power stayed on

_wdt = None  # machine.WDT once the app armed it
_timer = None
_off_at = None  # ticks_ms deadline of the REPL power-off, or None
_off_ms = 0  # its length (restarted from here while a USB host is connected)
_off_why = ""  # the note written when it fires
_t0 = None  # ticks_ms when start() ran the app (mark_ok() counts from here)


def _read():
    """Return (flags, fails) from RTC memory, (0, 0) when not ours."""
    try:
        m = machine.RTC().memory()
    except Exception:
        return 0, 0
    if len(m) >= 8 and bytes(m[:4]) == _MAGIC:
        return m[4], m[5]
    return 0, 0


def _write(flags, fails):
    machine.RTC().memory(_MAGIC + bytes((flags & 0xFF, min(fails, 255), 0, 0)))


def request_repl():
    """Make the next boot stay in the REPL (one shot). Call before machine.reset().
    A restart the app asks for is not a failed start: the count is cleared
    with it (see planned_reset())."""
    flags, _fails = _read()
    _write(flags | _FLAG_REPL, 0)


def planned_reset():
    """The app is about to reset on purpose (USB maintenance, the self-test,
    the map installer's restart): this start did not fail. Without this, such
    a restart within FRESH_FAIL_MS of the start left the count raised, and the
    third in a row ended in "app did not start 3 times" (independent review
    261230 sens-2). Call before machine.reset()."""
    _clear_fails()


def mark_ok():
    """Tell the boot logic the app is up. The start-failure count is cleared
    only once the app has run FRESH_FAIL_MS: an app that draws its first frame
    and fails seconds later, at every start, used to clear the count each time
    and reset without limit (reliability review 2 R7, external review 261230
    finding 25e). Returns False when it is too early (call again later)."""
    if _t0 is not None and time.ticks_diff(time.ticks_ms(), _t0) < FRESH_FAIL_MS:
        return False
    _clear_fails()
    return True


def _clear_fails():
    flags, fails = _read()
    if fails:
        _write(flags, 0)


def failures():
    """Starts since the last mark_ok() (including the current one)."""
    return _read()[1]


def request_diag():
    """Make the next boot run the self-test instead of the app (one shot).
    Clears the start-failure count like request_repl()."""
    flags, _fails = _read()
    _write(flags | _FLAG_DIAG, 0)


# ---- watchdog ---------------------------------------------------------------


def _add(t, ms):
    f = getattr(time, "ticks_add", None)
    return f(t, ms) if f is not None else t + ms


def arm_watchdog(timeout_ms):
    """Arm the task watchdog (cannot be disarmed); returns the WDT to feed."""
    global _wdt
    _wdt = machine.WDT(timeout=timeout_ms)
    return _wdt


def watchdog_armed():
    return _wdt is not None


def _tick(_t=None):
    """REPL timer: feed a parked watchdog, run the crash-loop power-off."""
    global _off_at
    if _wdt is not None:
        _wdt.feed()
    if _off_at is None:
        return
    if usb_host():
        _off_at = _add(time.ticks_ms(), _off_ms)
        return
    if time.ticks_diff(time.ticks_ms(), _off_at) >= 0:
        _off_at = None
        print("c706: " + _off_why)
        _note(_off_why)
        power_off()


def _start_timer():
    global _timer
    if _timer is not None:
        return True
    T = getattr(machine, "Timer", None)
    if T is None:
        return False
    try:
        _timer = T(TIMER_ID)
        _timer.init(period=TICK_MS, mode=T.PERIODIC, callback=_tick)
    except (ValueError, OSError):
        _timer = None
        return False
    return True


def _to_repl(crash_loop=False, what="crash-loop REPL"):
    """Going back to the REPL: park the watchdog; after a crash loop, or for
    the REPL asked for from the menu, arm the power-off unless a USB host is
    connected."""
    global _off_at, _off_ms, _off_why
    if crash_loop:
        _off_ms = LOOP_REPL_MIN * 60000
        _off_why = "%s unused for %d min without USB: powering off" % (what, LOOP_REPL_MIN)
        _off_at = _add(time.ticks_ms(), _off_ms)
        print("c706: powering off in %d min unless a USB host is connected;"
              " c706_boot.stay() keeps the REPL" % LOOP_REPL_MIN)
    if _wdt is not None or _off_at is not None:
        if _wdt is not None:
            _wdt.feed()
        _start_timer()


def stay():
    """Cancel the crash-loop power-off (the watchdog stays parked)."""
    global _off_at
    _off_at = None


def usb_host():
    """True when a USB host sends frames (c706sys.usb_host(), device only);
    False otherwise or where unknown (unix port, QEMU)."""
    try:
        import c706sys
        return bool(c706sys.usb_host())
    except (ImportError, AttributeError, OSError):
        return False


def _arm_off(ms):
    """Power off after ms in the REPL unless a USB host is connected (the
    countdown restarts while one is)."""
    global _off_at, _off_ms, _off_why
    _off_ms = ms
    _off_why = "power stayed on after the power-off, no USB host: powering off again"
    _off_at = _add(time.ticks_ms(), ms)
    _start_timer()


def power_off():
    """Power off through the nRF (c706.hal.device.power_off_now). If the power
    stays on: with a USB host, stay in the REPL and try again when it goes;
    without, deep sleep OFF_SLEEP_MS (soft off, see the module docstring)."""
    flags, fails = _read()
    _write(flags | _FLAG_OFF, fails)
    try:
        from c706.hal import device
        device.power_off_now()
        time.sleep_ms(2000)
    except Exception as e:
        _print_exception(e)
    if usb_host():
        print("c706: power stayed on; USB host connected: REPL")
        _arm_off(OFF_GRACE_MS)
        return
    ds = getattr(machine, "deepsleep", None)
    if ds is not None:
        ds(OFF_SLEEP_MS)


def _woke_from_deepsleep():
    rc = getattr(machine, "reset_cause", None)
    ds = getattr(machine, "DEEPSLEEP_RESET", None)
    try:
        return rc is not None and ds is not None and rc() == ds
    except Exception:
        return False


def _key_a():
    """True when key A shows on the nRF link within OFF_LISTEN_MS (passive:
    nothing is sent to the nRF)."""
    try:
        from c706.hal import device
        f = getattr(device, "key_a_seen", None)
        return bool(f(OFF_LISTEN_MS)) if f is not None else False
    except Exception as e:
        _print_exception(e)
        return False


def _off_wake(flags, fails):
    """A wake from the soft-off sleep. Returns None to start the app, or a
    reason string when start() should return."""
    if not _woke_from_deepsleep():
        _write(flags & ~_FLAG_OFF, fails)      # any other reset: start normally
        return None
    if _key_a():
        _write(flags & ~_FLAG_OFF, fails)
        print("c706: key A while off: starting")
        return None
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < OFF_LISTEN_MS:
        if usb_host():
            print("c706: off; USB host connected: REPL (powers off again when it goes)")
            _arm_off(OFF_GRACE_MS)
            return "off-usb"
        time.sleep_ms(100)
    power_off()
    return "off-sleep"


def _record(e, where):
    try:
        from c706.diag import crashlog
        crashlog.record_exception(e, "app", where)
    except Exception:
        pass


def _note(msg):
    """Crash-log note when the app is given up on: the open log, else /sd or the
    coredump partition (no eMMC mount here: the crash may be in that driver).
    A panic record still in RTC memory goes with it (decision 261228-213515-44)."""
    try:
        from c706.diag import crashlog
        crashlog.note_fallback(msg)
    except Exception:
        pass


def _print_exception(e):
    pe = getattr(sys, "print_exception", None)
    if pe is not None:
        pe(e)
    else:
        print(repr(e))


def _window(ms):
    """Ctrl-C window. Returns True when Ctrl-C arrived."""
    micropython.kbd_intr(3)
    print("c706: starting app in %d ms; Ctrl-C for the REPL" % ms)
    try:
        t0 = time.ticks_ms()
        while time.ticks_diff(time.ticks_ms(), t0) < ms:
            time.sleep_ms(20)
    except KeyboardInterrupt:
        return True
    return False


def start(window_ms=WINDOW_MS):
    """Run the app unless a REPL is due. Returns why it returned (for tests)."""
    flags, fails = _read()
    if flags & _FLAG_OFF:
        why = _off_wake(flags, fails)
        if why is not None:
            return why
        flags, fails = _read()
    if flags & _FLAG_REPL:
        _write(flags & ~_FLAG_REPL, fails)
        print("c706: REPL requested; app not started")
        # left in it without a USB host, the unit stayed on until the cell was
        # empty: the same power-off as the crash-loop REPL (finding 30e)
        _to_repl(crash_loop=True, what="USB maintenance REPL")
        return "repl-requested"
    if flags & _FLAG_DIAG:
        _write(flags & ~_FLAG_DIAG, fails)
        print("c706: self-test requested")
        try:
            import c706.diag
            c706.diag.run(charge_cycle=True)
        except Exception as e:
            _print_exception(e)
        return "diag"
    if fails >= MAX_FAILS:
        _write(flags, 0)
        print("c706: app did not start %d times; REPL (reset to try again)" % fails)
        _note("app did not start %d times; staying in the REPL" % fails)
        _to_repl(crash_loop=True)
        return "too-many-failures"
    if _window(window_ms):
        print("c706: Ctrl-C; app not started")
        return "ctrl-c"

    global _t0
    _write(flags, fails + 1)
    t0 = _t0 = time.ticks_ms()
    try:
        import c706.main as app

        entry = getattr(app, "device_main", None)
        res = entry() if entry is not None else None
    except KeyboardInterrupt:
        print("c706: app interrupted; REPL")
        _clear_fails()  # stopped from the console: not a failed start
        _to_repl()
        return "interrupted"
    except Exception as e:
        _print_exception(e)
        _record(e, "device_main")
        flags, fails = _read()
        if time.ticks_diff(time.ticks_ms(), t0) >= FRESH_FAIL_MS:
            fails = 1
            _write(flags, fails)
        if fails >= MAX_FAILS:
            _write(flags, 0)
            print("c706: app failed %d times; REPL (reset to try again)" % fails)
            _note("app failed %d times; staying in the REPL" % fails)
            _to_repl(crash_loop=True)
            return "failed"
        print("c706: app failed (%d of %d); resetting" % (fails, MAX_FAILS))
        if _wdt is not None:
            _wdt.feed()
        time.sleep_ms(1000)  # give the USB host time to read the traceback
        machine.reset()
        return "reset"
    _clear_fails()  # the app returned: a short run that ended on purpose is no failure
    if res == "off":
        # the app powered off: the nRF should cut the power within seconds
        print("c706: app powered off; REPL until the power goes")
        _to_repl()
        _arm_off(OFF_GRACE_MS)
        return "off"
    print("c706: app exited; REPL")
    _to_repl()
    return "exited"
