# SPDX-License-Identifier: GPL-3.0-or-later
"""c706.diag under the MicroPython unix port (32-bit floats, its asyncio,
its json and file API): the crash ring, the taps, the step runner with a
timeout, and a short self-test on NullHAL with a scripted nRF.
Skipped until tools/mpunix.sh has built build/mpunix/micropython."""

import json
import os
import subprocess

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))

SCRIPT = r'''
import sys
sys.path.insert(0, sys.argv[1])
TMP = sys.argv[2]
import json
import asyncio
from c706 import compat
from c706.diag import crashlog as CL
from c706.diag import core, tap, steps, captures, devhal
import c706.diag as D
from c706.hal import base
from c706.devices import nrf as N

res = {}
clk = compat.ManualClock(1767225600, (1 << 30) - 2000)
cl = CL.open_log(TMP, clk)
res["store"] = cl.kind
cl.boot("power_on")
cl.boot("task_watchdog", 6)
for i in range(40):
    clk.advance(CL.SAME_MS + CL.REFILL_MS)
    cl.record("note", "n%d" % i)
try:
    raise ValueError("mpy")
except ValueError as e:
    clk.advance(CL.SAME_MS)
    cl.record_exception(e, where="t")
cl2 = CL.CrashLog(CL.FileStore(TMP + "/" + CL.FILE), clk)
recs = cl2.records()
res["n"] = len(recs)
res["last"] = recs[-1]["msg"]
res["tb"] = "ValueError: mpy" in recs[-1]["tb"]
res["boots"] = cl2.state["boots"]

def nmea(body):
    x = 0
    for ch in body:
        x ^= ord(ch)
    return ("$%s*%02X\r\n" % (body, x)).encode()

st = tap.NmeaStats()
st(0, nmea("GNRMC,,V,,,,,,,,,,N") + nmea("PAIR001,590,0") + b"\xff\xfe" + b"$GNGGA,bad*00\r\n")
res["types"] = sorted(st.types.keys())
c = tap.CapFile(TMP + "/cap/x.txt", 60, clk)
for i in range(10):
    c.write("line %d" % i)
c.close()
res["cap"] = [c.lines, c.dropped]

async def hang(ctx, r):
    r.data["x"] = 1
    await asyncio.sleep(10)

async def main():
    hal = base.NullHAL(root=TMP)
    # an nRF that answers the power-on command
    link_ok = []
    def on_write(b):
        if b"\xe2\x02\x00\x00\x00\x01" in b and not link_ok:
            link_ok.append(1)
            hal.nrf_uart.feed(N.build_frame(5, 0x10, bytes((0xE2, 2, 1, 0, 0, 0, 0, 0))))
            hal.nrf_uart.feed(N.build_frame(4, 0x10, bytes((0xE2, 2, 0, 0, 0xFF, 4, 0, 0xFF))))
            hal.nrf_uart.feed(N.build_frame(4, 0x01, bytes((1, 1, 0, 0, 0, 0, 0, 0, 42, 11))))
            hal.nrf_uart.feed(N.build_frame(4, 0x00, bytes((0x52, 0xFF, 0xFF, 0xFF, 0xF7, 0x10, 0x64, 0xFF))))
    hal.nrf_uart.on_write = on_write
    rep = await D.selftest(hal, log=lambda m: None, interactive=False,
                           steps=("system", "storage", "nrf", "gnss", "crashlog"),
                           emmc_test_mb=1, nrf_observe_s=1, gnss_first_s=1, gnss_fix_s=0)
    r = {}
    for s in rep["steps"]:
        r[s["name"]] = s["status"]
        if s["status"] == "error":
            print("ERROR", s["name"], s["data"].get("traceback"))
    res["steps"] = r
    res["fw"] = rep["facts"].get("nrf_fw")
    res["mv"] = rep["facts"].get("battery_mv")
    rig = core.Rig(hal)
    ctx = core.Context(hal, rig, None, core.Prompter(rig, None, False), {}, lambda m: None,
                       {"facts": {}, "_order": []})
    rr = await core.run_step(ctx, "hang", hang, 1)
    res["hang"] = [rr.status, rr.data.get("x")]

asyncio.run(main())
print("RESULT " + json.dumps(res))
'''


def test_diag_under_micropython(tmp_path):
    if not os.path.exists(MPY):
        pytest.skip("no MicroPython unix port (tools/mpunix.sh)")
    script = tmp_path / "t.py"
    script.write_text(SCRIPT)
    work = tmp_path / "w"
    work.mkdir()
    r = subprocess.run([MPY, "-X", "heapsize=16m", str(script), SRC, str(work)],
                       capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    line = [ln for ln in r.stdout.splitlines() if ln.startswith("RESULT ")][0]
    res = json.loads(line[7:])
    assert res["store"] == "file"
    assert res["n"] == 32 and res["last"].startswith("t: ValueError") and res["tb"]
    assert res["boots"] == {"power_on": 1, "task_watchdog": 1}
    assert res["types"] == ["GNRMC", "PAIR001"]
    assert res["cap"][0] < 10 and res["cap"][1] > 0
    assert res["steps"]["system"] == "pass" and res["steps"]["storage"] == "pass"
    assert res["steps"]["nrf"] in ("pass", "warn") and res["fw"] == "1.142" and res["mv"] == 4343
    assert res["steps"]["gnss"] == "fail"
    assert res["hang"] == ["timeout", 1]
