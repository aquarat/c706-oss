# SPDX-License-Identifier: GPL-3.0-or-later
"""Start-up policy of the frozen firmware (firmware/boards/MAGENE_C706/modules/
c706_boot.py), run on CPython with stand-ins for machine, micropython, the
MicroPython time functions and c706.main."""

import importlib.util
import os
import sys
import time
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BOOT = os.path.join(ROOT, "firmware", "boards", "MAGENE_C706", "modules", "c706_boot.py")


class Device:
    """RTC memory that survives resets, a clock, a reset counter."""

    def __init__(self):
        self.rtc = b""
        self.now = 0
        self.resets = 0
        self.kbd = []
        self.ctrl_c_at = None  # ms after which sleep raises KeyboardInterrupt
        self.app = None  # callable run as c706.main.device_main

    def boot(self, monkeypatch, window_ms=100):
        dev = self

        class RTC:
            def memory(self, data=None):
                if data is None:
                    return dev.rtc
                dev.rtc = bytes(data)

        def reset():
            dev.resets += 1

        machine = types.ModuleType("machine")
        machine.RTC = RTC
        machine.reset = reset
        mpy = types.ModuleType("micropython")
        mpy.kbd_intr = dev.kbd.append
        monkeypatch.setitem(sys.modules, "machine", machine)
        monkeypatch.setitem(sys.modules, "micropython", mpy)

        def ticks_ms():
            return dev.now

        def sleep_ms(ms):
            dev.now += ms
            if dev.ctrl_c_at is not None and dev.now >= dev.ctrl_c_at:
                dev.ctrl_c_at = None
                raise KeyboardInterrupt

        monkeypatch.setattr(time, "ticks_ms", ticks_ms, raising=False)
        monkeypatch.setattr(time, "ticks_diff", lambda a, b: a - b, raising=False)
        monkeypatch.setattr(time, "sleep_ms", sleep_ms, raising=False)

        pkg = types.ModuleType("c706")
        pkg.__path__ = []
        main = types.ModuleType("c706.main")
        if dev.app is not None:
            main.device_main = dev.app
        pkg.main = main
        monkeypatch.setitem(sys.modules, "c706", pkg)
        monkeypatch.setitem(sys.modules, "c706.main", main)

        spec = importlib.util.spec_from_file_location("c706_boot_under_test", BOOT)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        self.mod = mod
        return mod.start(window_ms)


@pytest.fixture
def dev():
    return Device()


def test_normal_start_runs_app_and_counts_until_mark_ok(dev, monkeypatch):
    calls = []

    def app():
        calls.append(1)
        assert dev.mod.failures() == 1
        dev.mod.mark_ok()

    dev.app = app
    assert dev.boot(monkeypatch) == "exited"
    assert calls == [1]
    assert dev.mod.failures() == 0
    assert dev.kbd[0] == 3  # Ctrl-C enabled for the window


def test_ctrl_c_in_window_keeps_repl(dev, monkeypatch):
    dev.app = lambda: pytest.fail("app must not start")
    dev.ctrl_c_at = 40
    assert dev.boot(monkeypatch) == "ctrl-c"


def test_request_repl_is_one_shot(dev, monkeypatch):
    dev.app = lambda: None
    dev.boot(monkeypatch)
    dev.mod.request_repl()
    assert dev.boot(monkeypatch) == "repl-requested"
    assert dev.boot(monkeypatch) == "exited"


def test_exception_resets_then_repl_after_max_fails(dev, monkeypatch):
    def app():
        raise ValueError("boom")

    dev.app = app
    results = [dev.boot(monkeypatch) for _ in range(3)]
    assert results == ["reset", "reset", "failed"]
    assert dev.resets == 2
    # the count was cleared when it gave up, so the next reset tries again
    assert dev.boot(monkeypatch) == "reset"


def test_crash_loop_without_python_exception_ends_in_repl(dev, monkeypatch):
    """A panic or watchdog reset during the app never returns to Python: the
    count raised before the import is what stops the loop."""

    class Panic(BaseException):
        pass

    def app():
        raise Panic()

    dev.app = app
    for _ in range(3):
        with pytest.raises(Panic):
            dev.boot(monkeypatch)
    assert dev.boot(monkeypatch) == "too-many-failures"
    assert dev.mod.failures() == 0


def test_long_run_then_crash_counts_as_first_failure(dev, monkeypatch):
    def app():
        dev.now += 120000
        raise RuntimeError("late")

    dev.app = app
    dev.rtc = b"C7BT" + bytes((0, 2, 0, 0))
    assert dev.boot(monkeypatch) == "reset"
    assert dev.mod.failures() == 1


def test_foreign_rtc_memory_is_ignored(dev, monkeypatch):
    dev.app = lambda: None
    dev.rtc = b"something else entirely"
    assert dev.boot(monkeypatch) == "exited"


def test_keyboard_interrupt_in_app_returns_to_repl(dev, monkeypatch):
    def app():
        raise KeyboardInterrupt

    dev.app = app
    assert dev.boot(monkeypatch) == "interrupted"
    assert dev.resets == 0
