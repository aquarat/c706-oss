# SPDX-License-Identifier: GPL-3.0-or-later
"""ANT+ channel rules under the MicroPython unix port; the same script under
CPython must agree (full identities, data before status, status 4 / 5,
backoff, scan end markers and deadline, teardown, standby, calibration
guard). Skipped until tools/mpunix.sh has built build/mpunix/micropython."""

import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))

SCRIPT = r'''
import sys
sys.path.insert(0, sys.argv[1])
ROOT = sys.argv[2]
import json
from c706 import compat
from c706.telemetry import store
from c706.devices import nrf, ant
from c706.hal import base

res = {}
clk = compat.ManualClock(1767261600, (1 << 30) - 20000)     # across the ticks wrap
tel = store.Telemetry(clk)
s = base.ByteStream()
link = nrf.NrfLink(s, tel, clock=clk)
m = ant.AntManager(link, tel, root=ROOT, clock=clk)
REASON = nrf.build_frame(4, 0x10, bytes((0xE2, 2, 0, 0, 0xFF, 4, 0, 0xFF)))

def rx(cmd, b):
    link.feed(nrf.build_frame(4, cmd, bytes(b)))

def st(t, n, tr, code):
    rx(1, (0x17, t, n & 0xFF, n >> 8, tr, code, 0xFF, 0xFF))

def later(ms):
    while ms > 0:
        clk.advance(500)
        ms -= 500
        m.tick()

def sent():
    return [[f[2]] + list(f[3]) for f in nrf.FrameParser().feed(s.take())]

link.feed(REASON)
later(8000)
m.pair(120, 0x01F2, 1)
m.pair(11, 0x07D1, 5)
m.start()
later(1000)
res["open"] = sent()
rx(120, (4, 0xFF, 0xFF, 0xFF, 0, 4, 1, 66))            # data before status 3
st(120, 0x02F2, 1, 3)                                  # same low byte, other strap
st(120, 0x01F2, 1, 3)
st(120, 0x01F2, 1, 3)
hr = m.find(120)
res["hr"] = [hr.state, hr.confirmed, hr.pages, tel.get("hr")]
later(4000)
st(120, 0x01F2, 1, 4)                                  # stale: lost
st(120, 0x01F2, 1, 4)                                  # 1.156: closed
res["hr_after"] = [hr.state, hr.fails, hr.losses]
later(1500)
res["reopen"] = sent()
st(11, 0x07D1, 5, 3)
m.close_all()
later(1000)
res["close"] = sent()
st(11, 0x07D1, 5, 4)
later(60000)
res["quiet"] = sent()
m.scan(2)
later(500)
res["scan_req"] = sent()
rx(0x10, (0xF3, 3, 0x78, 0x34, 0x12, 1, 0xD8, 1))
rx(0x10, (0xF3, 3, 0x78, 0, 0, 1, 0xD8, 1))
rx(0x10, (0xF3, 3, 0x7B, 0x11, 0x22, 1, 0xC5, 0))
res["scan"] = [[x.dev_type, x.num, x.trans, x.rssi] for x in m.scan_results]
res["scan_end"] = [m.scan_end, list(m.scan_end_raw), m.counts["scan_bad"]]
m.scan(5)
later(9000)
res["deadline"] = [m.scan_end, sent()]
link.feed(REASON)                                      # second exchange: teardown
res["teardown"] = [hr.bound, hr.state, m.counts["teardowns"]]
later(8500)
res["rebind"] = sent()
print(json.dumps(res))
'''


def run(cmd, tmp, name):
    script = os.path.join(tmp, "ant_s.py")
    with open(script, "w") as f:
        f.write(SCRIPT)
    root = os.path.join(tmp, name)
    os.makedirs(root)
    out = subprocess.run(cmd + [script, SRC, root], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr + out.stdout
    return json.loads(out.stdout.strip().splitlines()[-1])


def open_(t, n, tr):
    return [1, 0x17, t, n & 0xFF, n >> 8, tr, 0, 0x19, 0]


def check(b):
    assert b["open"] == [open_(120, 0x01F2, 1), open_(11, 0x07D1, 5)]
    assert b["hr"] == ["connected", True, 1, 66]
    assert b["hr_after"] == ["timeout", 1, 1]
    assert b["reopen"] == [open_(120, 0x01F2, 1)]
    assert sorted(x[2] for x in b["close"]) == [11, 120]
    assert b["quiet"] == []
    assert b["scan_req"] == [[0x10, 0xE1, 2, 0, 5, 0, 0xFF, 0, 0]]     # clamped to 5 s
    assert b["scan"] == [[120, 0x1234, 1, -40]]
    assert b["scan_end"] == ["terminator", [0xF3, 3, 0x7B, 0x11, 0x22, 1, 0xC5, 0], 1]
    assert b["deadline"] == ["deadline", [[0x10, 0xE1, 2, 0, 5, 0, 0xFF, 0, 0], [0x10, 0xE1, 2, 0, 0, 0, 0xFF, 0, 0]]]
    assert b["teardown"][0] is False and b["teardown"][1] == "idle"
    assert b["rebind"] == []                          # close_all: nothing wanted any more


def test_ant_rules_under_cpython(tmp_path):
    check(run([sys.executable], str(tmp_path), "cpy"))


@pytest.mark.skipif(not os.path.exists(MPY), reason="MicroPython unix port not built")
def test_ant_rules_agree_on_micropython_and_cpython(tmp_path):
    a = run([MPY], str(tmp_path), "mpy")
    b = run([sys.executable], str(tmp_path), "cpy")
    assert a == b
    check(a)
