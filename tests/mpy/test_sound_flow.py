# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for decision 261229-084205-54: run by
tests/test_build_mpunix.py under the unix port (plain asserts, no pytest).
The sound settings gate and queue, the synthesis and the ES8311 register
driver on MicroPython's int and float behaviour."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")

from c706 import compat, config  # noqa: E402
from c706.devices import es8311  # noqa: E402
from c706.sound import Sound  # noqa: E402
from c706.sound import cues as C  # noqa: E402
from c706.sound import synth  # noqa: E402


class _Dev:
    rate = 16000
    tail_ms = 0


class _Hal:
    log = None

    def __init__(self):
        self.audio = _Dev()


class _App:
    def __init__(self):
        self.clock = compat.ManualClock(utc=1767268800, ticks=1000)
        self.hal = _Hal()
        self.settings = config.Settings(None, None, "test")
        self.powered_off = False
        self.audio = Sound(self)


def test_gate_and_queue():
    app = _App()
    s = app.audio
    assert s.cue("lap") and s.cue("radar")
    assert not s.cue("climb")                    # off by default
    app.settings.set("sounds", False)
    assert not s.cue("start")
    app.settings.set("sound_radar_keep", True)
    app.clock.advance(5000)
    assert s.gate("radar_fast") is None
    e = s._next(app.clock.ticks_ms())
    assert e is None                             # the first two went stale
    app.settings.set("sounds", True)
    s.cue("pause")
    s.cue("radar_fast")
    assert s._next(app.clock.ticks_ms())[2] == "radar_fast"


def test_synth_ints_stay_small():
    for name in ("radar_fast", "battery_critical", "key", "test"):
        pcm = synth.render(name, 16000)
        assert len(pcm) == 2 * synth.samples(name, 16000)
        peak = 0
        for i in range(0, len(pcm), 2):
            v = pcm[i] | (pcm[i + 1] << 8)
            if v >= 32768:
                v -= 65536
            if v > peak:
                peak = v
            elif -v > peak:
                peak = -v
        assert 0 < peak <= 32767 * synth.HEADROOM // 256 + 1


def test_es8311_on_a_fake_bus():
    class Bus:
        def __init__(self):
            self.r = {0xFD: 0x83, 0xFE: 0x11}

        def writeto_mem(self, a, reg, b):
            self.r[reg] = b[0]

        def readfrom_mem(self, a, reg, n):
            return bytes([self.r.get(reg, 0)])

    bus = Bus()
    c = es8311.ES8311(bus)
    assert c.chip_id() == (0x83, 0x11)
    c.start()
    assert bus.r[0x01] == 0xBF and bus.r[0x02] == 0x18
    for name in C.VOLUMES:
        c.volume(C.VOLUMES[name])
        assert 0 < bus.r[0x32] <= 0xBA


def test_test_play_passes_the_gate_one_at_a_time():
    # Sound settings > Test sounds (decision 261229-180354-92)
    app = _App()
    s = app.audio
    app.settings.set("sounds", False)
    assert not s.cue("lap") and s.history[-1] == ("lap", "off")
    assert s.test("lap") and s.testing() == "lap"
    assert "lap" not in s.last
    assert s.test("radar_fast") and s.testing() == "radar_fast"
    n = 0
    for e in s.queue:
        if e[4]:
            n += 1
    assert n == 1                                # the newer one replaced the first
    s.playing = "radar_fast"                     # as play_one() marks it
    s._test = True
    assert s.test("key") and s._stop             # a new test play cuts it short
    s._stop = False
    s.stop_test()
    assert s._stop and s.testing() == "radar_fast"
    s.playing = None
    s._test = False
    assert s.testing() is None
    assert app.settings.get("sounds") is False


def test_test_rows_cover_every_cue():
    seen = {}
    from c706.sound import names
    for g in names.list_rows():
        for r in g[1]:
            assert r[0] not in seen
            seen[r[0]] = 1
    for name in C.CUES:
        assert name in seen
    assert len(seen) == len(C.CUES)
