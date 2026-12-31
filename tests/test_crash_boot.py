# SPDX-License-Identifier: GPL-3.0-or-later
"""Crash-log notes outside the crash ring itself (decision 261228-213515-44):
c706_boot giving up on the app and its crash-loop power-off
(crashlog.note_fallback), the watchdog's note before it lets the unit reset,
and the "phone services unavailable" start (c706.main)."""

import importlib.util
import os
import sys
import types

import pytest

from test_robust_boot import BootDevice

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if os.path.join(ROOT, "src") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "src"))


class NoteDevice(BootDevice):
    """BootDevice whose stand-in crashlog also has note_fallback()."""

    def __init__(self):
        BootDevice.__init__(self)
        self.notes = []

    def boot(self, monkeypatch, window_ms=100):
        dev = self
        orig = importlib.util.spec_from_file_location

        def hook(name, path):
            cl = sys.modules.get("c706.diag.crashlog")
            if cl is not None:
                cl.note_fallback = dev.notes.append
            return orig(name, path)

        monkeypatch.setattr(importlib.util, "spec_from_file_location", hook)
        try:
            return BootDevice.boot(self, monkeypatch, window_ms)
        finally:
            monkeypatch.setattr(importlib.util, "spec_from_file_location", orig)


@pytest.fixture
def dev():
    return NoteDevice()


def test_giving_up_after_python_exceptions_is_noted(dev, monkeypatch):
    def app():
        raise RuntimeError("loop")

    dev.app = app
    assert [dev.boot(monkeypatch) for _ in range(3)] == ["reset", "reset", "failed"]
    assert dev.notes == ["app failed 3 times; staying in the REPL"]
    assert len(dev.records) == 3
    dev.tick(dev.mod.LOOP_REPL_MIN * 60000 + 10000)
    assert dev.powered_off == 1
    assert dev.notes[-1] == "crash-loop REPL unused for %d min without USB: powering off" \
        % dev.mod.LOOP_REPL_MIN


def test_giving_up_after_native_crashes_is_noted(dev, monkeypatch):
    class Panic(BaseException):     # a panic: start() never returns
        pass

    def app():
        raise Panic()

    dev.app = app
    for _ in range(3):
        with pytest.raises(Panic):
            dev.boot(monkeypatch)
    assert dev.notes == []
    assert dev.boot(monkeypatch) == "too-many-failures"
    assert dev.notes == ["app did not start 3 times; staying in the REPL"]


def test_a_broken_crash_log_does_not_stop_the_policy(dev, monkeypatch):
    def app():
        raise RuntimeError("loop")

    dev.app = app

    def bad(msg):
        raise OSError("flash")
    dev.notes = types.SimpleNamespace(append=bad)
    assert [dev.boot(monkeypatch) for _ in range(3)] == ["reset", "reset", "failed"]


# ---- c706.main -----------------------------------------------------------------------


def test_watchdog_notes_a_stall_once_before_the_reset(monkeypatch):
    from c706 import main as M
    rec = []
    monkeypatch.setattr(M, "_record", lambda kind, msg, e=None: rec.append((kind, msg)))

    class W:
        feeds = 0

        def feed(self):
            self.feeds += 1

    app = types.SimpleNamespace(frames=0)
    sup = types.SimpleNamespace(backing_off={})
    w = M.Watchdog(app, sup, W())
    assert w.check()                    # first call: frames changed from -1
    for _ in range(M.WDT_NOTE_CHECKS + 3):
        assert not w.check()
    assert rec == [("note", "watchdog: no UI frame for %d s, feeds withheld"
                    % (M.WDT_NOTE_CHECKS * M.WDT_FEED_S))]
    app.frames += 1
    assert w.check() and w.stalled == 0
    for _ in range(M.WDT_NOTE_CHECKS):
        w.check()
    assert len(rec) == 2


def test_phone_services_unavailable_is_noted(monkeypatch):
    from c706 import main as M
    rec = []
    monkeypatch.setattr(M, "_record", lambda kind, msg, e=None: rec.append((kind, msg, e)))
    phone = types.ModuleType("c706.phone")
    phone.__path__ = []
    link = types.ModuleType("c706.phone.link")

    def setup(app, hal):
        raise OSError(19, "no controller")
    link.setup = setup
    phone.link = link
    ble_pkg = types.ModuleType("c706.ble")
    ble_pkg.__path__ = []
    per = types.ModuleType("c706.ble.peripheral")
    per.bind = lambda ble: None
    ble_pkg.peripheral = per
    link_pkg = types.ModuleType("c706.link")
    link_pkg.__path__ = []
    gatt = types.ModuleType("c706.link.gatt")
    gatt.setup = lambda app: types.SimpleNamespace(status_task=lambda: None)
    link_pkg.gatt = gatt
    for name, mod in (("c706.phone", phone), ("c706.phone.link", link), ("c706.ble", ble_pkg),
                      ("c706.ble.peripheral", per), ("c706.link", link_pkg),
                      ("c706.link.gatt", gatt)):
        monkeypatch.setitem(sys.modules, name, mod)
    logs = []
    hal = types.SimpleNamespace(ble=object(), log=logs.append)
    app = types.SimpleNamespace()
    M.register_phone_services(app, hal)
    assert app.phone_error == repr(OSError(19, "no controller"))
    assert rec and rec[0][0] == "note" and rec[0][1].startswith("phone services unavailable:")
    assert isinstance(rec[0][2], OSError)
