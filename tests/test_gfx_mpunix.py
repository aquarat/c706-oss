# SPDX-License-Identifier: GPL-3.0-or-later
"""Parity of the device binding (mod_gfx.c, in the MicroPython unix port built
by tools/mpunix.sh) and the host twin (sim/hostmods/gfx.py): the same script,
run under both, must produce the same pixels and the same results.

Skipped when build/mpunix/micropython does not exist."""

import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MPUNIX = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))

# Integer-only (MicroPython floats are single precision), runs on both.
SCRIPT = r'''
import array
import gfx
from c706 import fonts

seed = [12345]
def rnd(n):
    seed[0] = (seed[0] * 1103515245 + 12345) & 0x7FFFFFFF
    return (seed[0] >> 8) % n

out = []
s = gfx.Surface(160, 200)
s.fill(gfx.rgb(20, 22, 30))
s.fill_rect(3, 5, 77, 31, gfx.rgb(200, 40, 40))
s.blend_rect(40, 20, 90, 40, 0xFFFF, 100)
s.rect(1, 1, 158, 198, 0x07E0, t=2)
s.hline(0, 100, 160, 0xFFFF)
s.vline(80, 0, 200, 0xFFFF)
for i in range(12):
    s.line(rnd(160), rnd(200), rnd(160), rnd(200), rnd(65536), width=1 + rnd(5))
xy = array.array("h")
for i in range(40):
    xy.append(rnd(200) - 20)
    xy.append(rnd(240) - 20)
s.polyline(xy, 0xFFE0, width=3)
s.polyline(xy, 0x001F, 1, True)
s.fill_poly(xy, gfx.rgb(30, 120, 200))
s.circle(50, 150, 30, 0xF81F, fill=True)
s.circle(110, 150, 30, 0xFFFF)
s.ring(110, 150, 20, 4, 0x07FF)
s.fill_round_rect(10, 160, 60, 30, 8, 0x8410)
s.round_rect(90, 160, 60, 30, 8, 0xFFFF, 2)
vals = array.array("h", [rnd(300) for i in range(100)])
vals[37] = gfx.NO_DATA
zones = bytearray([rnd(6) for i in range(100)])
pal = array.array("H", [0x8410, 0x3A9F, 0x3DA9, 0xF660, 0xF3C3, 0xD945])
s.set_clip(5, 40, 150, 60)
s.graph(0, 40, 160, 60, vals, zones, pal, 63, 0, 300, 0)
s.graph(0, 40, 160, 60, vals, zones, pal, 63, 0, 300, 1)
s.clear_clip()
f = fonts.get("ui18b")
out.append(s.text(f, "Héllo → 23 °C ✓", 4, 104, 0xFFFF))
out.append(s.text(fonts.get("num56"), "12:34", 4, 125, 0xFFE0))
out.append(f.measure(b"\xff\xfeA\xe2\x82"))
out.append((f.height, f.ascent, f.descent))
t = gfx.Surface(40, 30)
t.blit(s, 0, 0, sx=60, sy=90)
s.blit(t, 100, 5, 0, 0, 30, 20)
s.pixel(0, 0, 0x1234)
out.append(s.pixel(0, 0))
out.append((s.width, s.height, len(s.buffer())))
errs = []
for fn in (lambda: s.polyline(array.array("h", [1, 2, 3]), 0),
           lambda: gfx.Font(b"XXXX" + bytes(12)),
           lambda: s.graph(0, 0, 10, 10, vals, bytearray(3), pal, 0, 0, 1, 0),
           lambda: s.text(None, "a", 0, 0, 0),
           lambda: s.fill_rect(0.5, 0, 1, 1, 0),
           lambda: s.blit(None, 0, 0)):
    try:
        fn()
        errs.append(None)
    except Exception as e:
        errs.append(type(e).__name__)
out.append(errs)
b = bytes(s.buffer())
h = 0
for i in range(0, len(b), 4):
    h = (h * 31 + b[i] + (b[i + 1] << 8) + (b[i + 2] << 16) + (b[i + 3] << 24)) & 0xFFFFFFFF
out.append(h)
d = gfx.Surface(4, 4)
d.deinit()
try:
    d.fill(0)
    out.append("no error")
except ValueError:
    out.append("ValueError")
print(repr(out))
'''


def _run(cmd, env):
    r = subprocess.run(cmd, capture_output=True, text=True, env=env, timeout=60)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.mark.skipif(not os.path.exists(MPUNIX), reason="build/mpunix/micropython not built")
def test_device_binding_matches_host_twin(tmp_path):
    script = tmp_path / "parity.py"
    script.write_text(SCRIPT)
    env = dict(os.environ)
    env["MICROPYPATH"] = os.path.join(ROOT, "src") + ":.frozen"
    mp = _run([MPUNIX, "-X", "heapsize=4m", str(script)], env)
    env = dict(os.environ)
    env["PYTHONPATH"] = os.pathsep.join([os.path.join(ROOT, "sim", "hostmods"), os.path.join(ROOT, "src")])
    cp = _run([sys.executable, str(script)], env)
    assert mp == cp
    assert "None" not in mp.split("[", 2)[-1]   # every error case raised
