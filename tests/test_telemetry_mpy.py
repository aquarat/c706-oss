# SPDX-License-Identifier: GPL-3.0-or-later
"""Telemetry and recording under the MicroPython unix port (single-precision
floats like the ESP32). Skipped until tools/mpunix.sh has built
build/mpunix/micropython.

The same 20-minute ride script runs under MicroPython and CPython; the
results must agree and the FIT file MicroPython wrote must decode.
"""

import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))

MODULES = ("c706", "c706.compat", "c706.telemetry", "c706.telemetry.store",
           "c706.telemetry.sources", "c706.telemetry.units", "c706.telemetry.zones",
           "c706.telemetry.profile", "c706.telemetry.ride", "c706.telemetry.sun",
           "c706.record", "c706.record.fit", "c706.record.recorder")

SCRIPT = r'''
import sys
sys.path.insert(0, sys.argv[1])
OUT = sys.argv[2]
import json
from c706 import compat
from c706.telemetry import store, ride, sources, units, zones, profile, sun
from c706.record import fit, recorder

clk = compat.ManualClock(1767261600, (1 << 30) - 5000)
tel = store.Telemetry(clk)
p = profile.Profile({"auto_lap_m": 2000, "weight_kg": 72})
r = ride.Ride(tel, p)
rec = recorder.Recorder(tel, r, OUT, 10, 99)
r.start()
lat = 51.5
alt = 100.0
revs = 0
for i in range(1200):
    hard = (i // 120) % 2 == 1
    pw = 300 if hard else 150
    spd = 9.0 if hard else 7.0
    dalt = 0.3 if i >= 600 else 0.0
    if 300 <= i < 330:
        spd = 0.0
        pw = 0
    alt += dalt
    lat += spd / 111194.9
    revs += spd / 2.105
    tel.put("power", pw)
    tel.put("hr", 100 + pw // 4)
    tel.put("cadence", 90 if pw else 0)
    tel.put("wheel_revs", int(revs))
    tel.put("wheel_speed", spd)
    tel.put("lat", lat)
    tel.put("lon", -0.12)
    tel.put("baro_alt", alt)
    tel.put("temp", 17.5)
    clk.advance(1000)
    r.tick()
fmt = {}
for sid in sources.SOURCES:
    s = sources.SOURCES[sid]
    t = s.format(tel, r, None, p)
    fmt[sid] = t[0] + " " + t[1]
r.stop()
t = r.total
res = {
    "timer": t.timer_s, "elapsed": t.elapsed_s, "dist": t.distance,
    "pavg": t.pwr_avg(), "np": t.np(), "hr": t.hr_avg(), "cad": t.cad_avg(),
    "asc": t.ascent, "kcal": t.kcal(), "laps": r.laps_done,
    "hz": list(t.hr_zone_s), "pz": list(t.power_zone_s),
    "path": rec.last_path, "records": rec.records, "fmt": fmt,
    "sunrise": sun.compute(1782043200, 51.5, -0.12)[0],
}
print("RESULT " + json.dumps(res))
'''


def run(exe, script, out):
    r = subprocess.run([exe, script, SRC, out], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stdout + r.stderr
    for line in r.stdout.splitlines():
        if line.startswith("RESULT "):
            return json.loads(line[7:])
    raise AssertionError("no result: " + r.stdout + r.stderr)


need_mpy = pytest.mark.skipif(not os.path.exists(MPY), reason="build/mpunix/micropython not built")


@need_mpy
@pytest.mark.parametrize("mod", MODULES)
def test_imports(mod):
    r = subprocess.run([MPY, "-c", "import sys; sys.path.insert(0, %r); import %s" % (SRC, mod)],
                       capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr


@need_mpy
def test_same_results_as_cpython(tmp_path):
    script = tmp_path / "ride.py"
    script.write_text(SCRIPT)
    (tmp_path / "mp").mkdir()
    (tmp_path / "cp").mkdir()
    mp = run(MPY, str(script), str(tmp_path / "mp"))
    cp = run(sys.executable, str(script), str(tmp_path / "cp"))
    for k in ("timer", "elapsed", "laps", "records", "hz", "pz", "sunrise"):
        assert mp[k] == cp[k], k
    for k in ("dist", "pavg", "np", "hr", "cad", "asc", "kcal"):
        assert mp[k] == pytest.approx(cp[k], rel=2e-3), k
    diff = [k for k in cp["fmt"] if mp["fmt"][k] != cp["fmt"][k]]
    # float32 can move a last digit; nothing more
    assert len(diff) <= 3, [(k, mp["fmt"][k], cp["fmt"][k]) for k in diff]
    fitdecode = pytest.importorskip("fitdecode")
    n = 0
    with fitdecode.FitReader(mp["path"], check_crc=fitdecode.CrcCheck.RAISE) as fr:
        for frame in fr:
            if frame.frame_type == fitdecode.FIT_FRAME_DATA and frame.name == "record":
                n += 1
    assert n == mp["records"]
