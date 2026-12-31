# SPDX-License-Identifier: GPL-3.0-or-later
"""Device drivers under the MicroPython unix port (32-bit floats like the
ESP32-S3). Skipped until tools/mpunix.sh has built build/mpunix/micropython.

The same script runs under MicroPython and CPython; the results must agree.
"""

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
import asyncio
from c706 import compat
from c706.telemetry import store
from c706.devices import nrf, ant, ant_profiles, gnss, gnss_aid, touch_axs, timeutil
from c706.hal import base

res = {}
clk = compat.ManualClock(1767261600, (1 << 30) - 5000)
tel = store.Telemetry(clk)
utc = base.UtcClock(clk.ticks_ms)
s = base.ByteStream()
link = nrf.NrfLink(s, tel, clock=clk, utc=utc)
keys = []
link.add_key_handler(lambda i, e: keys.append([i, e]))
mgr = ant.AntManager(link, tel, root=ROOT, clock=clk)
res["crc"] = nrf.crc16_xmodem(b"123456789")
res["panel"] = list(nrf.build_frame(2, 0x10, bytes((0xE2, 2, 9, 0, 0, 2, 0, 0))))
link.feed(nrf.mode_reply_frame(1))
res["phase0"] = link.phase
link.feed(nrf.build_frame(4, 0x10, bytes((0xE2, 2, 0, 0, 0xFF, 4, 0, 0xFF))))
res["phase1"] = link.phase
link.feed(nrf.identity_frame())
link.feed(nrf.build_frame(4, 0x10, bytes((0xF0, 2, 1, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF))))
res["phase2"] = link.phase
res["version"] = link.identity["version"]
res["f0"] = link.status_f0
link.feed(nrf.build_frame(4, 0x10, bytes((0xF1, 1, 0, 0, 0, 0xFC, 0, 4))))
link.feed(nrf.build_frame(4, 0x10, bytes((0xF1, 0, 1, 2, 3, 4, 5, 6, 0x12, 0x34))))
link.feed(nrf.build_frame(4, 0x10, bytes((0xF1, 0x0A, 0x38, 0xFF))))
res["accel_raw"] = link.accel_raw
res["accel"] = link.accel
res["mag"] = link.mag_raw
res["ntc"] = link.ntc_c
link.feed(nrf.build_frame(4, 0x10, bytes((0x49, 4, 0, 0xFF, 0xFF, 0xFF, 2, 0x80))))
res["rejects"] = sorted(link.rejects.items())
link.feed(nrf.build_frame(4, 0, bytes((0x52, 0xFF, 0xFF, 0xFF, 0xF7, 0x10, 0x64, 0xFF))))
link.feed(nrf.build_frame(4, 0, bytes((0x53, 0xFF, 5, 0x3A, 0x0C, 0x91, 8, 0x7E))))
link.feed(nrf.build_frame(4, 0x10, bytes((0xF1, 3, 0xAD, 0x0B, 0xBC, 0x2B, 0x92, 0))))
link.feed(nrf.build_frame(4, 0x10, bytes((0x49, 3, 0, 0, 0, 0, 1, 0x80))))
for ch in ("battery", "battery_mv", "temp", "pressure"):
    res[ch] = tel.get(ch)
res["baro_alt"] = round(tel.get("baro_alt"), 1)
res["ready0"] = link.ant_ready()
clk.advance(8000)
res["ready1"] = link.ant_ready()
mgr.pair(120, 6898, 1)
mgr.start()
for i in range(20):
    clk.advance(50)
    mgr.pump()
frames = nrf.FrameParser().feed(bytes(s.tx))
res["tx"] = [[f[1], f[2], list(f[3])] for f in frames]
# HR, power, cadence pages
for i in range(4):
    bt = (1024 * i) & 0xFFFF
    link.feed(nrf.build_frame(4, 120, bytes((0x04, 0, 0, 0, bt & 0xFF, bt >> 8, i, 70 + i))))
    clk.advance(250)
link.feed(nrf.build_frame(4, 11, bytes((0x10, 250, 0xB4, 88, 0xE8, 0xFD, 200, 0))))
link.feed(nrf.build_frame(4, 11, bytes((0x10, 252, 0xB4, 88, 0x40, 0x00, 210, 0))))
link.feed(nrf.build_frame(4, 122, bytes((0, 0xFF, 0xFF, 0xFF, 0x00, 0xFF, 0xFF, 0xFF))))
link.feed(nrf.build_frame(4, 122, bytes((0, 0xFF, 0xFF, 0xFF, 0x00, 0x03, 0x00, 0x00))))
for ch in ("hr", "rr", "power", "balance", "cadence"):
    res[ch] = tel.get(ch)
res["keys"] = keys
res["rtc"] = link.rtc_utc
res["fw_none"] = link.fw is None
# GNSS
g = gnss.Gnss(base.ByteStream(), tel, clock=clk, utc=utc)
g.feed(b"$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47\r\n")
g.feed(gnss_aid.pair_frame("GNRMC,095853.50,A,3352.12345,S,15112.54321,W,12.5,271.3,170926,,,A"))
g.feed(gnss_aid.pair_frame("GNGSA,A,3,05,07,,,,,,,,,,,2.1,1.2,1.7,1"))
g.feed(gnss_aid.pair_frame("GPGSV,3,1,11,05,40,083,46"))
res["lat_e7"] = g.lat_e7
res["lon_e7"] = g.lon_e7
res["lat"] = round(tel.get("lat"), 4)
res["gnss_speed"] = round(tel.get("gnss_speed"), 3)
res["heading"] = tel.get("heading")
res["sats"] = tel.get("sats")
res["fix"] = tel.get("fix")
res["sats_view"] = tel.get("sats_view")
res["utc"] = tel.get("utc")
res["clock_src"] = [utc.utc() is not None, utc.source]
res["pair590"] = gnss_aid.time_frame(1549789258).decode()
rec = bytearray(72)
rec[0:4] = bytes((0x20, 0x43, 0x06, 16))
rec[68:72] = rec[0:4]
res["pair471"] = gnss_aid.record_frame(rec).decode()
res["civil"] = list(timeutil.civil_from_unix(1709164800))
# touch
r = touch_axs.parse_record(bytes((0, 1, 0x80, 0x78, 1, 0x5d, 1, 2, 255, 255, 255, 255, 255, 255, 0x54)))
res["touch"] = list(r)
res["round"] = list(base.round_rect(5, 7, 10, 1))

# asyncio handshake against a scripted nRF
async def hs():
    st = base.ByteStream()
    l2 = nrf.NrfLink(st, None, clock=clk)
    n = [0]
    def on_write(b):
        for f in nrf.FrameParser().feed(b):
            if f[3][:3] == bytes((0xE2, 2, 0)):
                n[0] += 1
                if n[0] == 2:
                    st.feed(nrf.reason_frame(6))
    st.on_write = on_write
    t = asyncio.create_task(l2.reader())
    await l2.handshake(period_ms=40)
    t.cancel()
    return [l2.alive, n[0]]
res["handshake"] = asyncio.run(hs())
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
def test_devices_agree_on_micropython_and_cpython(tmp_path):
    a = run([MPY], str(tmp_path), "mpy")
    b = run([sys.executable], str(tmp_path), "cpy")
    for k in b:
        va, vb = a[k], b[k]
        if isinstance(vb, float):
            assert abs(va - vb) <= 1e-4 * max(1.0, abs(vb)), (k, va, vb)
        else:
            assert va == vb, (k, va, vb)
    assert b["crc"] == 0x31C3 and b["handshake"] == [True, 2]
    assert [b["phase0"], b["phase1"], b["phase2"]] == ["app", "reason", "guard"]
    assert b["version"] == "1.156" and b["f0"] == 1 and b["rejects"] == []
    assert b["accel_raw"] == [0, -1024, 1024] and b["accel"] == [0.0, -1.0, 1.0]
    assert b["mag"] == [0x0201, 0x0403, 0x0605] and b["ntc"] == -2.0
    assert b["keys"] == [[4, 1], [4, 1], [3, 1]]        # a double click reaches compat handlers as two
    assert b["tx"] == [[2, 1, [0x17, 120, 0xF2, 0x1A, 1, 0, 0x19, 0]]]
    assert b["power"] == 300 and b["hr"] == 73 and b["rr"] == 1000
    assert b["cadence"] == 60.0          # the cadence sensor outranks the power meter's 88
    assert b["lat_e7"] == -338687241 and b["fix"] == 3      # -(33 + 52.12345 / 60)
