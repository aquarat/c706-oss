# SPDX-License-Identifier: GPL-3.0-or-later
"""AXS decoder, remote controls and the power / BLE helpers under the
MicroPython unix port; the same script under CPython must agree.
Skipped until tools/mpunix.sh has built build/mpunix/micropython."""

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
from c706 import controls as C
from c706.telemetry import store
from c706.devices import nrf, ant, axs, ant_profiles
from c706.hal import base
from c706.ble import quarq, axs_adv, adv

res = {}
clk = compat.ManualClock(1767261600, (1 << 30) - 3000)      # across the ticks wrap
tel = store.Telemetry(clk)
axs.define_channels(tel)
s = base.ByteStream()
link = nrf.NrfLink(s, tel, clock=clk)
mgr = ant.AntManager(link, tel, root=ROOT, clock=clk)
q = []
rc = C.RemoteControls(ROOT, clk, q.append)
mgr.add_event_handler(rc.ant_event)
link.feed(nrf.build_frame(4, 0x10, bytes((0xE2, 2, 0, 0, 0xFF, 4, 0, 0xFF))))   # reason 4
clk.advance(8000)
axs.save_drivetrain(ROOT, "48-35", "10-33")
def page(t, b):
    link.feed(nrf.build_frame(4, t, bytes(b)))
    clk.advance(250)
page(34, (1, 3, 0xFF, 6 | (1 << 5), 12 | (2 << 5), 0, 0, 0))
page(34, (2, 9, 0, 0, 0, 0, 0, 0xFF))
page(34, (2, 11, 0x02, 0x21, 0, 0, 0, 0xFF))
page(34, (0x52, 0xFF, 0x24, 0, 0, 0, 0xE6, 0x27))
page(34, (0x52, 0xFF, 0x34, 0, 0, 0, 0xF3, 0x32))
page(11, (1, 0xAC, 1, 0xFF, 0xFF, 0xFF, 0x05, 0xFD))     # the meter's own auto zero: no banner
res["cal_sent"] = mgr.send_page(11, ant_profiles.BikePower.zero_request())
page(11, (1, 0xAC, 1, 0xFF, 0xFF, 0xFF, 0x06, 0xFD))     # the answer to our request
res["gears"] = list(tel.get("gears"))
res["bat_shift"] = tel.get("bat_shift")
res["bat_rd"] = tel.get("bat_axs_rd")
res["queue"] = [list(e) for e in q]
rc.set_action("axs:f1", C.LONG, "lap")
rc2 = C.RemoteControls(ROOT, clk, None)
res["f1_long"] = rc2.action_for("axs:f1", C.LONG)
q2 = []
rc3 = C.RemoteControls(None, clk, q2.append)
rc3.tap("x")
clk.advance(100)
rc3.tap("x")
rc3.tap("y")
clk.advance(500)
rc3.tick()
rc3.edge("z", True)
clk.advance(800)
rc3.tick()
rc3.edge("z", False)
res["taps"] = [list(e) for e in q2]
mgr.tick()
for i in range(10):
    clk.advance(50)
    mgr.pump()
res["tx"] = [list(f[3]) for f in nrf.FrameParser().feed(bytes(s.tx)) if f[2] == 34]
res["cps"] = [quarq.is_quarq("Quarq DZERO"), quarq.ble_power_sensor(None) is None]
a = adv.Advert(0, bytes(6))
a.update(0, adv.build(manufacturer=(0x0933, bytes((0, 0, 1, 2, 0, 4, 5, 0xB6, 0x1F, 3, 0x80, 0x64)))), -50)
r = axs_adv.parse(a)
res["adv"] = [r["mv"], r["pct"]]
print(json.dumps(res))
'''


def run(cmd, tmp, name):
    script = os.path.join(tmp, "s.py")
    with open(script, "w") as f:
        f.write(SCRIPT)
    root = os.path.join(tmp, name)
    os.makedirs(root)
    out = subprocess.run(cmd + [script, SRC, root], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr + out.stdout
    return json.loads(out.stdout.strip().splitlines()[-1])


@pytest.mark.skipif(not os.path.exists(MPY), reason="MicroPython unix port not built")
def test_axs_and_controls_agree_on_micropython_and_cpython(tmp_path):
    a = run([MPY], str(tmp_path), "mpy")
    b = run([sys.executable], str(tmp_path), "cpy")
    assert a == b
    assert b["gears"] == [2, 7, 48, 15]
    assert b["bat_shift"] == 50 and b["bat_rd"] == 80
    assert b["queue"] == [[C_EV_REMOTE, "axs:f1", "long"], [C_EV_REMOTE, "axs:f2", "single"],
                          [21, "Power meter zeroed", "Offset -762"]]
    assert b["cal_sent"] is True
    assert b["f1_long"] == "lap"
    assert b["taps"] == [[C_EV_REMOTE, "x", "double"], [C_EV_REMOTE, "y", "single"],
                         [C_EV_REMOTE, "z", "long"]]
    assert b["tx"][0] == [0x46, 0xFF, 0xFF, 2, 0xFF, 4, 0x52, 1]
    assert b["cps"] == [True, True] and b["adv"] == [8118, 100]


C_EV_REMOTE = 20
