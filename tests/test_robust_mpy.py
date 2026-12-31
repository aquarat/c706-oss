# SPDX-License-Identifier: GPL-3.0-or-later
"""Robustness-round code under the MicroPython unix port (32-bit floats, its
asyncio, its array and memoryview): integer UTC (a float32 epoch has 128 s
steps), the supervisor, the block-stored track, the arena, pack reads in file
order, the 1e-7 degree projection and c7rt (when the binary has it).
Skipped until tools/mpunix.sh has built build/mpunix/micropython."""

import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))
OAKHAM = os.path.join(ROOT, "tests", "data", "maps", "oakham.c7m")

SCRIPT = r'''
import sys
sys.path.insert(0, sys.argv[1])
PACK = sys.argv[2]
EXPECT = __import__("json").loads(sys.argv[3])
import json
import asyncio
from c706 import compat
from c706.hal import base
res = {}

# ---- UTC stays exact to the second at today's epoch
T = 1798416000
tk = [5000]
clk = base.UtcClock(lambda: tk[0])
clk.set_gnss(T, True)
bad = 0
for i in range(200):
    tk[0] += 1000
    g = T + i
    clk.set_gnss(g, True)
    tk[0] += 300 if i % 2 else 1300     # GNSS time of the last fix + whole seconds since
    u = clk.utc()
    if not isinstance(u, int) or u != g + (0 if i % 2 else 1):
        bad += 1
res["utc_bad"] = bad
clk2 = base.UtcClock(lambda: tk[0])
clk2.set_rtc(T)
tk[0] += 61500
res["rtc"] = clk2.utc() - T
clk3 = base.UtcClock(lambda: tk[0])
clk3.set_net(T)
tk[0] += 3999
res["net"] = clk3.utc() - T

# ---- supervisor
from c706 import main as M
M.BACKOFF_MS = (1,)
async def sup_test():
    sup = M.Supervisor(log=None)
    n = [0]
    async def f():
        n[0] += 1
        if n[0] < 3:
            raise ValueError("x")
        return n[0]
    r = await sup.run("t", f)
    return r, sup.restarts["t"]
res["sup"] = list(asyncio.run(sup_test()))

# ---- track blocks and decimation
from c706.maps import overlay, proj
p = overlay.Path(max_points=2000)
for i in range(5000):
    p.append_world(268435456 + 10 * i, 175000000 + (i % 7))
res["track_n"] = len(p)
res["track_dec"] = p.decimations
pc = p.pts.pieces(overlay.BLOCK - 3, 10)
res["pieces"] = [[f, c] for a, f, c in pc]
t, rng = p.ranges(15, 0, 0, proj.WORLD, proj.WORLD)
res["ranges"] = len(rng)

# ---- arena
from c706.maps.arena import Arena
a = Arena(4096)
ok = True
for i in range(300):
    v = a.put(i % 50, bytes([i % 50]) * (50 + (i * 7) % 300))
    for k in list(a.entries)[:3]:
        if bytes(a.entries[k][2]) != bytes([k]) * a.entries[k][1]:
            ok = False
res["arena_ok"] = ok and a.used <= a.size

# ---- pack fetch in file order
from c706.maps.pack import Pack
pk = Pack(PACK)
li = pk.level_for(15)
lev = pk.levels[li]
coords = []
for y in range(lev.y0, lev.y1 + 1):
    for x in range(lev.x0, lev.x1 + 1):
        coords.append((x, y))
from c706.maps import fmt
coords.sort(key=lambda c: fmt.morton(c[0], c[1]))   # as MapView does over 32 tiles
b0 = pk.seeks_back
out = []
i = 0
while i < len(coords):
    i += pk.fetch(li, coords[i:i + 32], out)
res["seeks_back"] = pk.seeks_back - b0
res["tiles"] = len([d for d in out if d is not None])
res["dir_ram"] = pk.dir_bytes > 0

# ---- projection: e7 integers exact on float32
res["e7"] = [list(proj.world(la, lo)) for la, lo in EXPECT["e7_in"]]

# ---- c7rt
try:
    import c7rt
    b = c7rt.Buffer(1000)
    mv = memoryview(b)
    mv[10:13] = b"abc"
    from c706.devices.nrf import crc16_xmodem
    from c706.record import fit
    data = bytes(range(256)) * 3
    res["c7rt"] = [len(b), bytes(mv[10:13]) == b"abc",
                   c7rt.crc16_xmodem(data) == crc16_xmodem(data),
                   c7rt.crc16_fit(0x1234, data) == fit.crc16(0x1234, data),
                   c7rt.heap() is None]
    b.deinit()
except ImportError:
    res["c7rt"] = None
print("RESULT " + json.dumps(res))
'''


def _expect():
    sys.path.insert(0, SRC)
    from c706.maps import proj
    pts = [(526705000, -7270000), (514545000, -25879000), (-338688000, 1512093000),
           (749000000, 1794000000)]
    return {"e7_in": pts, "e7_out": [list(proj.world(a, b)) for a, b in pts]}


@pytest.mark.skipif(not os.path.exists(MPY), reason="no MicroPython unix port (tools/mpunix.sh)")
def test_robust_under_micropython(tmp_path):
    exp = _expect()
    script = tmp_path / "robust_mpy.py"
    script.write_text(SCRIPT)
    r = subprocess.run([MPY, "-X", "heapsize=8M", str(script), SRC, OAKHAM,
                        json.dumps({"e7_in": exp["e7_in"]})],
                       capture_output=True, text=True, timeout=120)
    lines = [ln for ln in r.stdout.splitlines() if ln.startswith("RESULT ")]
    assert lines, r.stdout + r.stderr
    res = json.loads(lines[-1][7:])
    assert res["utc_bad"] == 0
    assert res["rtc"] == 61 and res["net"] == 3
    assert res["sup"] == [3, 2]
    assert res["track_n"] <= 2000 and res["track_dec"] >= 1
    assert res["pieces"] == [[509, 4], [0, 7]]
    assert res["ranges"] >= 1
    assert res["arena_ok"]
    assert res["seeks_back"] == 0 and res["tiles"] > 0 and res["dir_ram"]
    for got, want in zip(res["e7"], exp["e7_out"]):
        assert abs(got[0] - want[0]) <= 1 and abs(got[1] - want[1]) <= 1, (got, want)
    if res["c7rt"] is not None:
        # unix port: no heap_caps, so heap() is None
        assert res["c7rt"] == [1000, True, True, True, True]


FAT_SCRIPT = r'''
import vfs


class RAMBD:
    def __init__(self, blocks):
        self.data = bytearray(blocks * 512)
        self.reads = 0

    def readblocks(self, n, buf, off=0):
        self.reads += 1
        s = n * 512 + off
        buf[:] = memoryview(self.data)[s:s + len(buf)]

    def writeblocks(self, n, buf, off=0):
        s = n * 512 + off
        self.data[s:s + len(buf)] = buf

    def ioctl(self, op, arg):
        if op == 4:
            return len(self.data) // 512
        if op == 5:
            return 512
        return 0


bd = RAMBD(16 * 1024)                   # 8 MB
vfs.VfsFat.mkfs(bd)
vfs.mount(vfs.VfsFat(bd), "/r")
f = open("/r/p.c7m", "wb")
for i in range(1536):                   # 6 MB
    f.write(bytes([i & 255]) * 4096)
f.close()
offs = []
x = 7
for i in range(100):
    x = (x * 1103515245 + 12345) & 0x7FFFFFFF
    offs.append((x % 1500) * 4096 + 100)
buf = bytearray(512)
out = {}
for mode in ("rb", "r+b"):
    f = open("/r/p.c7m", mode)
    bd.reads = 0
    ok = True
    for o in offs:
        f.seek(o)
        f.readinto(buf)
        ok = ok and buf[0] == (o // 4096) & 255
    out[mode] = [bd.reads, ok]
    f.close()
print("RESULT", out["rb"][0], out["r+b"][0], out["rb"][1] and out["r+b"][1])
'''


@pytest.mark.skipif(not os.path.exists(MPY), reason="no MicroPython unix port (tools/mpunix.sh)")
def test_fat_fast_seek_on_read_only_files(tmp_path):
    """firmware/patches/0002: a file opened "rb" seeks through its cluster map
    (block reads per random seek do not depend on the offset); "r+b" walks
    the FAT chain. Needs a unix port built from the patched checkout."""
    script = tmp_path / "fat.py"
    script.write_text(FAT_SCRIPT)
    r = subprocess.run([MPY, "-X", "heapsize=24M", str(script)], capture_output=True,
                       text=True, timeout=120)
    line = [ln for ln in r.stdout.splitlines() if ln.startswith("RESULT")]
    assert line, r.stdout + r.stderr
    fast, slow, ok = line[-1].split()[1:]
    assert ok == "True"
    if int(fast) * 1.5 > int(slow):
        pytest.skip("unix port built without the fast seek patch (%s vs %s reads)" % (fast, slow))
    assert int(fast) <= 2 * 100 + 4         # a data block (and at most a FAT block) per seek
