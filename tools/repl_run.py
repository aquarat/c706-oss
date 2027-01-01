# SPDX-License-Identifier: GPL-3.0-or-later
"""Run a Python file on the C706 from a fresh boot, through the raw REPL.

    python tools/repl_run.py PORT FILE [--idle S] [--prefix "CODE"]

Resets the device into the REPL (c706_boot.request_repl(), so the app
never starts), and checks that the app's watchdog is not armed (a REPL entered
through the app's C706:REPL command keeps it armed and the device resets 30 s
later): if it is, it resets and tries again. Then it sends the optional prefix
line and the file, prints the output as it arrives, stops at a line "DONE" or
after S seconds without output (default 120), and resets the device. Used for
tools/map_core0_bench.py, tools/map_core0_app_bench.py and
tools/app_state_bench.py.

--rtc-boot times the boot itself: in the clean REPL the device calibrates its
RTC slow clock against ticks_us, notes the RTC timer, asks c706_boot for a REPL boot
(request_repl: no app, no boot window to catch) and resets itself 300 ms
later from a timer; the file gets RTC0 = (ticks, hz, 300) in its prefix. The RTC timer is not
cleared by a software reset, so the file can work out the time from that
reset to its own esp_timer start (tools/app_state_bench.py PRE_APP_MS).

Host side only (pyserial or termios; tools/bringup_repl.py).
"""

import argparse
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import bringup_repl as R  # noqa: E402


class Done(Exception):
    pass


def reopen(port):
    for _ in range(80):
        try:
            return R.Serial(port)
        except Exception:      # noqa: BLE001 - the port comes back after a reset
            time.sleep(0.25)
    raise SystemExit("serial port did not come back")


def enter(port):
    """(serial, RawRepl) in the boot window with the watchdog not armed."""
    t = None
    r = None
    for _ in range(5):
        try:
            t = reopen(port)
            r = R.RawRepl(t, print)
            r.enter()
            break
        except Exception as e:      # noqa: BLE001
            print("enter:", e)
            try:
                t.close()
            except Exception:       # noqa: BLE001
                pass
            time.sleep(2)
    for attempt in range(5):
        # request_repl(): the next boot stays in the REPL by itself. A plain
        # reset relied on catching c706_boot's 1 s Ctrl-C window after the
        # USB port came back; on the Mac the port often comes back later than
        # that, the app started and armed its watchdog, and every attempt
        # ended "watchdog armed" (seen 2026-12-31).
        t.write(b"import machine\r\ntry:\r\n import c706_boot\r\n c706_boot.request_repl()\r\n"
                b"except Exception:\r\n pass\r\nmachine.reset()\r\n\x04")
        time.sleep(0.5)
        t.close()
        try:
            t = reopen(port)
            r = R.RawRepl(t, print)
            r.enter()
        except Exception as e:      # noqa: BLE001
            print("enter:", e)
            time.sleep(2)
            continue
        out = r.exec("import c706_boot\nprint('WDT', c706_boot.watchdog_armed())\n", timeout=10)
        if "WDT False" in out:
            return t, r
        print("attempt %d: watchdog armed, resetting again" % attempt)
    raise SystemExit("no clean REPL")


RTC_CODE = """
import machine, time, c706_boot
def _r():
    machine.mem32[0x6000800C] = 1 << 31
    return ((machine.mem32[0x60008014] & 0xFFFF) << 32) | (machine.mem32[0x60008010] & 0xFFFFFFFF)
a = _r(); u = time.ticks_us()
time.sleep_ms(500)
b = _r(); v = time.ticks_us()
hz = (b - a) * 1000000.0 / time.ticks_diff(v, u)
c706_boot.request_repl()
tm = machine.Timer(0)
t0 = _r()
tm.init(mode=machine.Timer.ONE_SHOT, period=300, callback=lambda t: machine.reset())
print('RTC0', t0, hz)
"""


def rtc_boot(port, t, r):
    """Timed reset (see the module doc); returns (serial, RawRepl, prefix)."""
    out = r.exec(RTC_CODE, timeout=10)
    t0 = hz = None
    for ln in out.splitlines():
        p = ln.split()
        if len(p) == 3 and p[0] == "RTC0":
            t0, hz = int(p[1]), float(p[2])
    if t0 is None:
        raise SystemExit("no RTC0 line: %r" % out)
    print("RTC0 %d %.1f Hz" % (t0, hz))
    time.sleep(0.6)
    t.close()
    for _ in range(5):
        try:
            t = reopen(port)
            r = R.RawRepl(t, print)
            r.enter()
            break
        except Exception as e:      # noqa: BLE001
            print("enter:", e)
            time.sleep(1)
    out = r.exec("import c706_boot\nprint('WDT', c706_boot.watchdog_armed())\n", timeout=10)
    if "WDT False" not in out:
        raise SystemExit("watchdog armed after the timed reset")
    return t, r, "RTC0 = (%d, %r, 300)" % (t0, hz)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("port")
    ap.add_argument("file")
    ap.add_argument("--idle", type=int, default=120)
    ap.add_argument("--prefix", default="")
    ap.add_argument("--rtc-boot", action="store_true",
                    help="time the boot through the RTC timer (prefix RTC0)")
    a = ap.parse_args(argv)
    code = open(a.file).read()
    if a.prefix:
        code = a.prefix + "\n" + code
    t, r = enter(a.port)
    if a.rtc_boot:
        t, r, pre = rtc_boot(a.port, t, r)
        code = pre + "\n" + code

    def line(s):
        print(s)
        if s.strip() == "DONE":
            raise Done()
    try:
        out, err = r.exec_stream(code, on_line=line, idle_timeout=a.idle)
        if err.strip():
            print("STDERR", err)
    except Done:
        time.sleep(1.0)
    t.write(b"import machine\r\nmachine.reset()\r\n\x04")
    t.close()


if __name__ == "__main__":
    main()
