# SPDX-License-Identifier: GPL-3.0-or-later
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from c706 import compat  # noqa: E402


def test_ticks_semantics():
    m = compat.TICKS_MAX
    assert compat.ticks_diff(5, m - 4) == 10
    assert compat.ticks_diff(m - 4, 5) == -10
    assert compat.ticks_add(m, 1) == 0
    assert compat.ticks_add(0, -1) == m
    a = compat.ticks_ms()
    compat.sleep_ms(2)
    assert compat.ticks_diff(compat.ticks_ms(), a) >= 1


def test_const_and_shim():
    assert compat.const(5) == 5
    assert compat.micropython.native(len) is len


def test_manual_clock_and_monotonic():
    c = compat.ManualClock(utc=1000, ticks=compat.TICKS_MAX - 10)
    mono = compat.Monotonic(c)
    c.advance(1500)
    assert c.utc() == 1001 and isinstance(c.utc(), int)
    assert mono.ms() == 1500
    for _ in range(5):
        c.advance(compat.TICKS_HALF - 1)
        mono.ms()
    assert mono.ms() == 1500 + 5 * (compat.TICKS_HALF - 1)
    c.set_utc(None)
    assert c.utc() is None


def test_files(tmp_path):
    d = str(tmp_path / "a" / "b" / "c")
    compat.makedirs(d)
    compat.makedirs(d)
    assert compat.isdir(d) and not compat.isdir(d + "/x")
    p = compat.join(d, "f.json")
    assert compat.read_text(p) is None
    compat.atomic_write(p, "one")
    compat.atomic_write(p, "two")
    assert compat.read_text(p) == "two"
    assert not compat.exists(p + ".tmp")
    compat.atomic_write(p + ".bin", b"\x00\x01")
    assert compat.file_size(p + ".bin") == 2
    assert compat.listdir(d) == ["f.json", "f.json.bin"]
    compat.rename(p + ".bin", p)
    assert compat.file_size(p) == 2
    assert compat.remove(p) and not compat.remove(p)
    assert compat.join("/sd", "c706/x") == "/sd/c706/x"
    assert compat.join("/sd/", "", "x") == "/sd/x"
