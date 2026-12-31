# SPDX-License-Identifier: GPL-3.0-or-later
"""Sound cues under the MicroPython unix port: what rendering a cue into a
preallocated buffer allocates (nothing per sample), what a muted cue costs,
that the rendering matches CPython's within the float32 wavetable rounding,
and that the audio task plays, pre-empts and idles on MicroPython's asyncio
(Event, float sleeps). Skipped until tools/mpunix.sh has built
build/mpunix/micropython."""

import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))
sys.path.insert(0, SRC)

SCRIPT = r'''
import sys
sys.path.insert(0, sys.argv[1])
import gc
import json
import asyncio
from c706 import compat, config
from c706.sound import Sound, synth
from c706.sound import cues as C


class Dev:
    rate = 16000
    tail_ms = 10

    def __init__(self):
        self.played = []
        self.opens = 0
        self.closes = 0
        self.db = None

    def open(self):
        self.opens += 1
        return True

    def close(self):
        self.closes += 1

    def volume(self, db):
        self.db = db

    async def play(self, pcm, name, stop):
        rec = [name, False]
        self.played.append(rec)
        n = len(pcm)
        off = 0
        while off < n:
            if stop():
                return False
            await asyncio.sleep_ms(16)
            off += 512
        rec[1] = True
        return True


class Hal:
    log = None

    def __init__(self):
        self.audio = Dev()


class App:
    def __init__(self):
        self.clock = compat.SystemClock() if hasattr(compat, "SystemClock") else None
        self.hal = Hal()
        self.settings = config.Settings(None, None, "test")
        self.powered_off = False
        self.audio = Sound(self)


res = {}
# rendering into a preallocated buffer: the generator and per-note bigints only
synth.table(C.BRIGHT)
synth.table(C.SINE)
n = 2 * synth.samples("radar_fast", 16000)
buf = bytearray(n)
mv = memoryview(buf)
gc.collect()
gc.disable()
a0 = gc.mem_alloc()
for _ in synth.steps("radar_fast", 16000, mv):
    pass
a1 = gc.mem_alloc()
gc.enable()
res["render_alloc"] = a1 - a0
res["render_bytes"] = n
res["pcm"] = list(buf[:2000])

# a muted cue (a key click with key clicks off): the history entry only
app = App()
for _ in range(20):
    app.audio.cue("key")
gc.collect()
gc.disable()
a0 = gc.mem_alloc()
for _ in range(10):
    app.audio.cue("key")
a1 = gc.mem_alloc()
gc.enable()
res["muted_alloc_10"] = a1 - a0


async def main():
    t = asyncio.create_task(app.audio.run())
    app.audio.cue("stop")
    await asyncio.sleep_ms(120)
    app.audio.cue("radar")
    await asyncio.sleep_ms(600)
    res["played"] = app.hal.audio.played
    await asyncio.sleep_ms(1800)
    res["closes"] = app.hal.audio.closes
    res["opens"] = app.hal.audio.opens
    app.powered_off = True
    app.audio.cue("sounds_on")
    await asyncio.sleep_ms(100)
    t.cancel()

asyncio.run(main())
print("RESULT " + json.dumps(res))
'''


need_mpy = pytest.mark.skipif(not os.path.exists(MPY), reason="build/mpunix/micropython not built")


@need_mpy
def test_sound_on_micropython(tmp_path):
    script = tmp_path / "snd.py"
    script.write_text(SCRIPT)
    r = subprocess.run([MPY, str(script), SRC], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    res = None
    for line in r.stdout.splitlines():
        if line.startswith("RESULT "):
            res = json.loads(line[7:])
    assert res is not None, r.stdout + r.stderr
    # nothing per sample: 8 KB of PCM rendered for a few hundred bytes
    assert res["render_alloc"] < 1024, res["render_alloc"]
    # a muted cue: one small history entry each (bounded list, popped)
    assert res["muted_alloc_10"] <= 10 * 64, res["muted_alloc_10"]
    # the same samples as CPython, within the float32 wavetable rounding
    from c706.sound import synth
    ref = synth.render("radar_fast", 16000)[:2000]
    worst = 0
    for i in range(0, 2000, 2):
        a = int.from_bytes(bytes(ref[i:i + 2]), "little", signed=True)
        b = int.from_bytes(bytes(res["pcm"][i:i + 2]), "little", signed=True)
        worst = max(worst, abs(a - b))
    assert worst <= 4, worst
    assert res["played"] == [["stop", False], ["radar", True]]
    assert res["opens"] == 1 and res["closes"] == 1
