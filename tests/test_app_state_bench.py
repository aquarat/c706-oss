# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/app_state_bench.py and tools/repl_run.py --rtc-boot (build-option
trials of review 261229-soc-usage-review S2 / S4): the device code compiles,
the timed reset hands the RTC reading to the bench, and the bench turns it
into the time before the app's timer started."""

import ast
import os
import sys

import test_ui_helpers as H

sys.path.insert(0, os.path.join(H.ROOT, "tools"))
import repl_run  # noqa: E402

BENCH = os.path.join(H.ROOT, "tools", "app_state_bench.py")


def test_bench_and_rtc_code_compile():
    ast.parse(open(BENCH).read())
    compile(repl_run.RTC_CODE, "rtc", "exec")
    # the RTC code asks for a REPL boot and resets from a timer, after its print
    code = repl_run.RTC_CODE
    assert code.index("request_repl()") < code.index("tm.init(") < code.index("print('RTC0'")


class _Repl:
    def __init__(self, outs):
        self.outs = list(outs)
        self.sent = []

    def exec(self, code, timeout=30):
        self.sent.append(code)
        return self.outs.pop(0)

    def enter(self):
        return True


class _T:
    closed = False

    def close(self):
        self.closed = True


def test_rtc_boot_passes_the_reading(monkeypatch):
    first = _Repl(["RTC0 123456 140697.5\r\n"])
    second = _Repl(["WDT False\r\n"])
    monkeypatch.setattr(repl_run, "reopen", lambda port: _T())
    monkeypatch.setattr(repl_run.R, "RawRepl", lambda t, echo: second)
    monkeypatch.setattr(repl_run.time, "sleep", lambda s: None)
    t0 = _T()
    t, r, pre = repl_run.rtc_boot("PORT", t0, first)
    assert t0.closed and r is second
    assert pre == "RTC0 = (123456, 140697.5, 300)"
    assert "c706_boot" in second.sent[0]


def test_rtc_boot_refuses_an_armed_watchdog(monkeypatch):
    first = _Repl(["RTC0 1 140000.0\r\n"])
    second = _Repl(["WDT True\r\n"])
    monkeypatch.setattr(repl_run, "reopen", lambda port: _T())
    monkeypatch.setattr(repl_run.R, "RawRepl", lambda t, echo: second)
    monkeypatch.setattr(repl_run.time, "sleep", lambda s: None)
    try:
        repl_run.rtc_boot("PORT", _T(), first)
    except SystemExit as e:
        assert "watchdog" in str(e)
    else:
        raise AssertionError("expected SystemExit")


def test_pre_app_from_the_rtc(monkeypatch):
    """PRE_APP_MS: time since the reset (RTC ticks / hz, less the 300 ms the
    timer waited) less the app's own esp_timer time."""
    src = open(BENCH).read()
    tree = ast.parse(src)
    fns = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    mod = ast.Module(body=[fns["_pre_app"]], type_ignores=[])
    ns = {}

    class _Time:
        @staticmethod
        def ticks_us():
            return 2000000          # 2 s since the app's esp_timer started

    ns["time"] = _Time
    ns["RTC0"] = (1000000, 100000.0, 300)       # 100 kHz slow clock
    ns["_rtc_ticks"] = lambda: 1000000 + 100000 * 3 + 100000 * 1 // 2   # 3.5 s later
    exec(compile(mod, BENCH, "exec"), ns)
    # 3500 ms since the reset, 300 ms of it before the reset: 3200 - 2000 = 1200 ms
    assert ns["_pre_app"]() == 1200.0
    ns["RTC0"] = None
    assert ns["_pre_app"]() is None
