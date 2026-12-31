# SPDX-License-Identifier: GPL-3.0-or-later
"""The event log's wiring on CPython (c706.diag.evlog; format, flushing,
repeats and allocation budgets are in tests/mpy/test_evlog_flow.py, which
pytest runs too): main._log and hotspot._log feed it, lines from before it
opened are kept, a ride end and the device HAL's power_off_ready write it,
close() sums up pending repeats, held files are not rotated, and secrets
never reach the file."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from c706 import compat  # noqa: E402
from c706.diag import evlog  # noqa: E402


def _text(root, name=evlog.LOG_FILE):
    p = os.path.join(root, name)
    return open(p).read() if os.path.exists(p) else ""


def _clock():
    return compat.ManualClock(utc=1767020591, ticks=1000)


def test_main_log_feeds_the_event_log_and_early_lines_are_kept(tmp_path, capsys):
    from c706 import main
    evlog.close()
    main._log("storage: eMMC at /sd, 40 MHz")         # before the log is open
    root = str(tmp_path)
    ev = evlog.open_log(root, _clock())
    try:
        main._log("phone: connected h0 c7:06:ff:00:00:01")
        from c706.wifi import hotspot
        hotspot._log("wifi: tick: OSError(5)")
        ev.flush()
        lines = _text(root).splitlines()
        assert [ln.split(" ", 2)[2] for ln in lines] == [
            "evlog: start, firmware %s" % __import__("c706").VERSION,
            "storage: eMMC at /sd, 40 MHz",
            "phone: connected h0 c7:06:ff:00:00:01",
            "wifi: tick: OSError(5)"]
        assert lines[1].split(" ")[1] == "2025-12-29T15:03:11Z"
        assert "phone: connected h0" in capsys.readouterr().out       # still on the console
    finally:
        evlog.close()
    assert evlog.get() is None and not evlog.log("x")


def test_ride_end_flushes(tmp_path):
    from c706 import main
    root = str(tmp_path)
    ev = evlog.open_log(root, _clock())
    try:
        main._evlog_ride("start", None)
        main._evlog_ride("tick", None)
        assert _text(root) == ""
        main._evlog_ride("stop", None)
        t = _text(root)
        assert "ride: started" in t and t.endswith("ride: ended\n")
        assert ev.n == 0
    finally:
        evlog.close()


def test_power_off_ready_writes_the_log(tmp_path):
    from c706.hal import device
    root = str(tmp_path)
    clk = _clock()
    ev = evlog.open_log(root, clk)
    for i in range(10):
        ev.add("touch: %d bad polls" % (50 + i))
    assert _text(root) == ""

    class Fake:
        storage_root = None

    device.DeviceHAL.power_off_ready(Fake())
    t = _text(root)
    assert "touch: 52 bad polls\n" in t
    assert t.endswith("touch: 59 bad polls [7 more like this in 60 s]\n")
    assert evlog.get() is None


def test_hold_defers_rotation(tmp_path):
    root = str(tmp_path)
    ev = evlog.EventLog(root, _clock())
    old = evlog.LOG_MAX
    evlog.LOG_MAX = 100
    try:
        ev.hold()
        for i in range(5):
            ev.add("line %s" % ("x" * 40 + chr(97 + i)))
            ev.flush()
        assert ev.rotations == 0 and compat.file_size(os.path.join(root, evlog.LOG_FILE)) > 100
        ev.release()
        ev.add("after")
        ev.flush()
        assert ev.rotations == 1 and _text(root) .endswith("after\n")
        assert [n for n, p in ev.paths()] == ["events.1.log", "events.log"]
    finally:
        evlog.LOG_MAX = old


def test_secrets_are_redacted():
    assert evlog.redact("wifi: password abcd-efgh") == b"wifi: password <redacted>"
    assert evlog.redact("api Token=0123abcd") == b"api Token <redacted>"
    assert evlog.redact("phone: passkey 042195 shown") == b"phone: passkey <redacted>"
    assert evlog.redact("ble: quirk mode on") == b"ble: quirk mode on"
    assert evlog.redact("phone: connected h0") == b"phone: connected h0"


def test_a_write_error_is_retried_later(tmp_path):
    clk = _clock()
    root = str(tmp_path / "f")
    open(root, "w").close()              # a file where the directory should be
    ev = evlog.EventLog(root, clk)
    ev.add("x: failed")
    assert not ev.tick() and ev.errors == 1
    assert not ev.due()                  # waits RETRY_MS
    clk.advance(evlog.RETRY_MS)
    assert ev.due() and ev.n > 0         # nothing lost meanwhile
