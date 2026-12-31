# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for the event log (c706.diag.evlog): line format, the
flush policy, rotation and repeat suppression on the unix port's file
system, and allocation budgets (gc.mem_alloc with the collector off) for a
logged line, a suppressed repeat and an idle tick. Run by
tests/test_build_mpunix.py under the unix port (plain asserts) and by pytest
on CPython (budgets skipped there)."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")

import gc  # noqa: E402

from c706 import compat  # noqa: E402
from c706.diag import evlog  # noqa: E402

MPY = sys.implementation.name == "micropython"
WORK = "build/mpy-evlog"


def _fresh(name):
    root = WORK + "/" + name
    for f in (evlog.LOG_FILE, evlog.LOG_OLD):
        compat.remove(root + "/" + f)
    return root


def _read(path):
    try:
        with open(path) as f:
            return f.read()
    except OSError:
        return ""


def test_format_and_flush_policy():
    root = _fresh("fmt")
    clk = compat.ManualClock(utc=1767020591, ticks=5000)      # 2025-12-29T15:03:11Z
    ev = evlog.EventLog(root, clk)
    assert ev.add("phone: connected h0 c7:06:ff:00:00:01")
    assert not ev.tick()                    # buffered, not due yet
    assert _read(root + "/" + evlog.LOG_FILE) == ""
    clk.advance(evlog.FLUSH_MS)
    assert ev.tick()
    text = _read(root + "/" + evlog.LOG_FILE)
    assert text == "5.000 2025-12-29T15:03:11Z phone: connected h0 c7:06:ff:00:00:01\n", text
    # an urgent line goes out at the next tick
    ev.add("task ui failed (1): OSError(5)")
    assert ev.tick()
    assert _read(root + "/" + evlog.LOG_FILE).endswith(" task ui failed (1): OSError(5)\n")
    # no UTC yet: "-"
    ev2 = evlog.EventLog(_fresh("noutc"), None)
    ev2.add("x: y")
    ev2.flush()
    line = _read(WORK + "/noutc/" + evlog.LOG_FILE)
    assert line.split(" ")[1] == "-" and line.endswith(" x: y\n")


def test_repeats_are_summed_up():
    root = _fresh("rep")
    clk = compat.ManualClock(utc=1767020591, ticks=0)
    ev = evlog.EventLog(root, clk)
    for i in range(30):
        ev.add("touch: %d bad polls" % (50 + i))
        clk.advance(2000)
    clk.advance(evlog.REPEAT_MS)
    ev.tick()
    ev.flush()
    lines = _read(root + "/" + evlog.LOG_FILE).splitlines()
    assert len(lines) == 4, lines
    assert lines[0].endswith("touch: 50 bad polls")
    assert lines[3].endswith("touch: 79 bad polls [27 more like this in 60 s]"), lines[3]
    assert ev.suppressed == 27


def test_rotation_and_redaction():
    root = _fresh("rot")
    clk = compat.ManualClock(utc=1767020591, ticks=0)
    ev = evlog.EventLog(root, clk)
    old = evlog.LOG_MAX
    evlog.LOG_MAX = 300
    try:
        for i in range(12):
            ev.add("line %s %d" % ("abcdefghij"[i % 10] * (i + 1), i))
            ev.flush()
    finally:
        evlog.LOG_MAX = old
    assert ev.rotations >= 1
    assert compat.file_size(root + "/" + evlog.LOG_OLD) >= 300
    ev.add("wifi: started, password abcd-efgh-ijkl")
    ev.flush()
    t = _read(root + "/" + evlog.LOG_FILE)
    assert "abcd" not in t and "password <redacted>" in t


def test_allocation_budgets():
    root = _fresh("alloc")
    clk = compat.ManualClock(utc=1767020591, ticks=0)
    ev = evlog.EventLog(root, clk)
    msg = "ant: hr 12345 connected, rssi -61"
    ev.add(msg)
    ev.add("touch: 51 bad polls")
    ev.flush()
    if not MPY:
        return
    gc.collect()
    gc.disable()
    try:
        a0 = gc.mem_alloc()
        ev.add(msg)
        a1 = gc.mem_alloc()
        for i in range(5):
            ev.add("touch: 51 bad polls")
        a2 = gc.mem_alloc()
        ev.tick()                  # nothing due: no write
        a3 = gc.mem_alloc()
    finally:
        gc.enable()
    one = a1 - a0
    rep = (a2 - a1) // 5
    idle = a3 - a2
    assert one <= 384, one         # the encoded line, its timestamp, the shape iterator (224 measured)
    assert rep <= 192, rep         # a suppressed repeat: encode and shape only (140)
    assert idle <= 128, idle       # an idle once-a-second tick (96)


def test_buffer_full_drops_and_says_so():
    root = _fresh("full")
    clk = compat.ManualClock(utc=1767020591, ticks=0)
    ev = evlog.EventLog(root, clk)
    i = 0
    while ev.dropped == 0:
        ev.add("sensors: %s%s %s" % (chr(97 + i % 26), chr(97 + (i // 26) % 26), "y" * 120))
        i += 1
    assert ev.n <= evlog.BUF
    ev.flush()
    t = _read(root + "/" + evlog.LOG_FILE)
    assert "evlog: 1 lines dropped (buffer full)" in t
