# SPDX-License-Identifier: GPL-3.0-or-later
"""c706_boot additions of the robustness round: the self-test boot option, the
crash record from start()'s except branch, the parked watchdog in the REPL
and the crash-loop power-off (decision 261228-104225-28)."""

import sys
import time
import types

import pytest

from test_build_boot import Device


class Timer:
    PERIODIC = 1
    made = []

    def __init__(self, tid):
        self.tid = tid
        self.cb = None
        Timer.made.append(self)

    def init(self, period, mode, callback):
        self.period = period
        self.cb = callback


class WDT:
    def __init__(self, timeout):
        self.timeout = timeout
        self.feeds = 0

    def feed(self):
        self.feeds += 1


class BootDevice(Device):
    def __init__(self):
        Device.__init__(self)
        self.usb = False
        self.powered_off = 0
        self.deepsleeps = 0
        self.diag_runs = []
        self.records = []
        self.cause = 1                  # machine.reset_cause(): 1 power-on, 4 deep sleep
        self.key_a = False
        self.sleep_ms = []

    def boot(self, monkeypatch, window_ms=100):
        dev = self
        Timer.made = []
        real = Device.boot

        def patched_setitem(mp):
            m = sys.modules["machine"]
            m.Timer = Timer
            m.WDT = WDT
            def deepsleep(ms=None):
                dev.deepsleeps += 1
                dev.sleep_ms.append(ms)
            m.deepsleep = deepsleep
            m.reset_cause = lambda: dev.cause
            m.DEEPSLEEP_RESET = 4
            rt = types.ModuleType("c706sys")
            rt.usb_host = lambda: dev.usb
            mp.setitem(sys.modules, "c706sys", rt)
            diag = types.ModuleType("c706.diag")
            diag.__path__ = []
            diag.run = lambda **kw: dev.diag_runs.append(kw)
            cl = types.ModuleType("c706.diag.crashlog")
            cl.record_exception = lambda e, kind, where: dev.records.append((repr(e), kind, where))
            diag.crashlog = cl
            mp.setitem(sys.modules, "c706.diag", diag)
            mp.setitem(sys.modules, "c706.diag.crashlog", cl)
            hal = types.ModuleType("c706.hal")
            hal.__path__ = []
            device = types.ModuleType("c706.hal.device")
            device.power_off_now = lambda: setattr(dev, "powered_off", dev.powered_off + 1)
            device.key_a_seen = lambda ms: dev.key_a
            hal.device = device
            mp.setitem(sys.modules, "c706.hal", hal)
            mp.setitem(sys.modules, "c706.hal.device", device)

        # Device.boot builds machine / c706 stand-ins and runs start(); add ours
        # between the two by wrapping spec execution
        import importlib.util
        orig = importlib.util.spec_from_file_location

        def spec_hook(name, path):
            patched_setitem(monkeypatch)
            sys.modules["c706"].diag = sys.modules["c706.diag"]
            sys.modules["c706"].hal = sys.modules["c706.hal"]
            return orig(name, path)

        monkeypatch.setattr(importlib.util, "spec_from_file_location", spec_hook)
        monkeypatch.setattr(time, "ticks_add", lambda a, b: a + b, raising=False)
        try:
            return real(self, monkeypatch, window_ms)
        finally:
            monkeypatch.setattr(importlib.util, "spec_from_file_location", orig)

    def tick(self, ms):
        """Let the REPL timer run for ms of device time."""
        t = Timer.made[-1]
        end = self.now + ms
        while self.now < end:
            self.now += t.period
            t.cb(t)


@pytest.fixture
def dev():
    return BootDevice()


def test_request_diag_runs_the_selftest_once(dev, monkeypatch):
    dev.app = lambda: None
    dev.boot(monkeypatch)
    dev.mod.request_diag()
    assert dev.boot(monkeypatch) == "diag"
    assert dev.diag_runs == [{"charge_cycle": True}]
    assert dev.boot(monkeypatch) == "exited"


def test_app_exception_goes_to_the_crash_log(dev, monkeypatch):
    def app():
        raise ValueError("boom")

    dev.app = app
    assert dev.boot(monkeypatch) == "reset"
    assert dev.records == [("ValueError('boom')", "app", "device_main")]


def test_watchdog_is_parked_when_the_app_exits(dev, monkeypatch):
    def app():
        w = dev.mod.arm_watchdog(30000)
        assert w.timeout == 30000 and dev.mod.watchdog_armed()

    dev.app = app
    assert dev.boot(monkeypatch) == "exited"
    w = dev.mod._wdt
    n = w.feeds
    dev.tick(60000)                     # an idle REPL for a minute: fed every 5 s
    assert w.feeds - n == 12
    assert dev.powered_off == 0         # not a crash loop: no power-off


def test_no_timer_without_watchdog_on_a_clean_exit(dev, monkeypatch):
    dev.app = lambda: None
    assert dev.boot(monkeypatch) == "exited"
    assert Timer.made == []


def test_crash_loop_repl_powers_off_without_usb(dev, monkeypatch):
    def app():
        raise RuntimeError("loop")

    dev.app = app
    assert [dev.boot(monkeypatch) for _ in range(3)] == ["reset", "reset", "failed"]
    dev.tick(dev.mod.LOOP_REPL_MIN * 60000 - 10000)
    assert dev.powered_off == 0
    dev.tick(20000)
    assert dev.powered_off == 1 and dev.deepsleeps == 1


def test_crash_loop_repl_stays_while_usb_is_connected(dev, monkeypatch):
    class Panic(BaseException):
        pass

    def app():
        raise Panic()

    dev.app = app
    for _ in range(3):
        with pytest.raises(Panic):
            dev.boot(monkeypatch)
    assert dev.boot(monkeypatch) == "too-many-failures"
    dev.usb = True
    dev.tick(3 * dev.mod.LOOP_REPL_MIN * 60000)
    assert dev.powered_off == 0
    dev.usb = False                     # unplugged: the countdown starts again
    dev.tick(dev.mod.LOOP_REPL_MIN * 60000 + 10000)
    assert dev.powered_off == 1


def test_stay_cancels_the_power_off(dev, monkeypatch):
    def app():
        raise RuntimeError("loop")

    dev.app = app
    for _ in range(3):
        dev.boot(monkeypatch)
    dev.mod.stay()
    dev.tick(3 * dev.mod.LOOP_REPL_MIN * 60000)
    assert dev.powered_off == 0



# ---- soft off (reviews 261228-reliability-review-2 R3, first-flash-review-2 F2) ----

def test_power_stays_on_after_the_app_powered_off_then_soft_off(dev, monkeypatch):
    dev.app = lambda: "off"
    assert dev.boot(monkeypatch) == "off"
    dev.tick(dev.mod.OFF_GRACE_MS - 5000)
    assert dev.powered_off == 0                   # the nRF normally cuts power by now
    dev.tick(10000)
    assert dev.powered_off == 1 and dev.deepsleeps == 1
    assert dev.sleep_ms == [dev.mod.OFF_SLEEP_MS]  # a timer wake, never an endless sleep
    # wake from that sleep: no USB, no key -> the frame again and back to sleep
    dev.cause = 4
    assert dev.boot(monkeypatch) == "off-sleep"
    assert dev.powered_off == 2 and dev.deepsleeps == 2


def test_soft_off_wake_with_usb_keeps_the_repl(dev, monkeypatch):
    dev.app = lambda: "off"
    dev.boot(monkeypatch)
    dev.tick(dev.mod.OFF_GRACE_MS + 5000)
    dev.cause = 4
    dev.usb = True
    assert dev.boot(monkeypatch) == "off-usb"
    n = dev.powered_off
    dev.tick(10 * 60000)
    assert dev.powered_off == n                   # reachable while the host is there
    dev.usb = False
    dev.tick(dev.mod.OFF_GRACE_MS + 5000)
    assert dev.powered_off == n + 1


def test_soft_off_wake_with_key_a_starts_the_app(dev, monkeypatch):
    runs = []
    dev.app = lambda: runs.append(1) or "off"
    dev.boot(monkeypatch)
    dev.tick(dev.mod.OFF_GRACE_MS + 5000)
    dev.cause = 4
    dev.key_a = True
    assert dev.boot(monkeypatch) == "off" and len(runs) == 2


def test_a_power_on_reset_clears_soft_off(dev, monkeypatch):
    runs = []
    dev.app = lambda: runs.append(1) or "off"
    dev.boot(monkeypatch)
    dev.tick(dev.mod.OFF_GRACE_MS + 5000)
    dev.cause = 1                                 # software / other reset with the flag set
    assert dev.boot(monkeypatch) == "off" and len(runs) == 2
