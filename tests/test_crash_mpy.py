# SPDX-License-Identifier: GPL-3.0-or-later
"""The panic record path of c706.diag.crashlog under the MicroPython unix port
(its struct, binascii and json): parse a c706sys record built here, boot() with
a stand-in c706sys module, the coredump-partition fallback and its import.
Skipped until tools/mpunix.sh has built build/mpunix/micropython."""

import json
import os
import subprocess

import pytest

from test_crash_panic import record

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))

SCRIPT = r'''
import sys
sys.path.insert(0, sys.argv[1])
TMP = sys.argv[2]
f = open(sys.argv[3], "rb")      # a long argv string crashes the unix port's start-up
RAW = f.read(312)
BAD = f.read(312)
f.close()
import json
from c706 import compat
from c706.diag import crashlog as CL

class Sys:
    def __init__(self, raw):
        self.raw = raw
        self.clears = 0
    def crash_read(self):
        return self.raw
    def crash_clear(self):
        self.clears += 1
        self.raw = None
    def app_elf_sha(self):
        return "0001020304050607" + "ab" * 24
    def heap_info(self):
        return (200000, 150000, 90000)
    def reset_reason(self):
        return 4

class Part:
    def __init__(self):
        self.mem = bytearray(b"\xff" * (16 * 4096))
    def ioctl(self, cmd, arg):
        return 16 if cmd == 4 else 4096
    def readblocks(self, n, buf):
        buf[:] = self.mem[n * 4096:n * 4096 + len(buf)]
    def writeblocks(self, n, buf):
        self.mem[n * 4096:n * 4096 + len(buf)] = buf

res = {}
p = CL.parse_panic(RAW)
res["parse"] = [p["reason"], p["pc"], p["task"], p["bt"], p["elf"], p["up_ms"]]
res["bad"] = CL.parse_panic(BAD)
res["crc"] = CL.crc32(RAW[:308]) == int.from_bytes(RAW[308:], "little")

s = Sys(RAW)
sys.modules["c706sys"] = s
part = Part()
CL.find_partition = lambda label="coredump": part
clk = compat.ManualClock(1767225600, 1000)
cl = CL.open_log(TMP, clk)
res["msg"] = cl.boot()
res["clears"] = s.clears
rec = cl.records()[-1]
res["rec"] = [rec["kind"], rec["data"]["cause"], rec["data"]["elf_match"], len(rec["data"]["bt"])]

CL.close()
s.raw = RAW
fl = CL.CrashLog(CL.PartStore(part), clk)
CL._active = fl
res["note"] = CL.note_fallback("app did not start 3 times; staying in the REPL")
cl = CL.open_log(TMP, clk)
cl.boot("software", 3)
res["msgs"] = [r["msg"] for r in cl.records()]
print("RESULT " + json.dumps(res))
'''


def test_panic_records_under_micropython(tmp_path):
    if not os.path.exists(MPY):
        pytest.skip("no MicroPython unix port (tools/mpunix.sh)")
    script = tmp_path / "t.py"
    script.write_text(SCRIPT)
    work = tmp_path / "w"
    work.mkdir()
    recs = tmp_path / "records.bin"
    recs.write_bytes(record() + record(crc=5))
    r = subprocess.run([MPY, "-X", "heapsize=8m", str(script), SRC, str(work), str(recs)],
                       capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stdout + r.stderr
    res = json.loads([ln for ln in r.stdout.splitlines() if ln.startswith("RESULT ")][0][7:])
    assert res["parse"] == ["LoadProhibited", "0x4200abcd", "mp_task",
                            ["0x4200abcd", "0x4200b000", "0x42010010"], "0001020304050607", 123456]
    assert res["bad"] == {"valid": False, "why": "crc"} and res["crc"]
    assert res["msg"] == "LoadProhibited at 0x4200abcd in mp_task (reset: panic)"
    assert res["clears"] == 1
    assert res["rec"] == ["panic", "panic", True, 3]
    assert res["note"] is True
    assert res["msgs"][-3:] == ["[flash] LoadProhibited at 0x4200abcd in mp_task",
                                "[flash] app did not start 3 times; staying in the REPL",
                                "reset: software"]
