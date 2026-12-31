# SPDX-License-Identifier: GPL-3.0-or-later
"""Synthetic replay rides (sim.replay_synth) and fault specs (sim.replay_faults)."""

import errno
import os
import sys
import time

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from sim import replay, replay_faults, replay_synth  # noqa: E402


def test_scenarios_build_and_are_reproducible():
    for name in replay_synth.SCENARIOS:
        a = replay_synth.scenario_tape(name)
        b = replay_synth.scenario_tape(name)
        assert a.records == b.records, name
        assert a.records[0]["t"] == 0.0 and a.header["meta"]["lead_in_s"] == 60.0
        for spec in replay_synth.SCENARIOS[name].get("faults") or ():
            replay_faults.parse(spec)


def test_scenario_shapes():
    al = replay_synth.scenario_tape("alpine")
    assert 16.0 <= max(r.get("speed", 0) for r in al.records) <= 18.0
    assert max(r.get("power") or 0 for r in al.records) == 2100
    assert max(r.get("cadence") or 0 for r in al.records) == 248
    assert any("hr" not in r for r in al.records[1:])
    ref = replay.reference(al)
    assert 550 <= ref["ascent_m"] <= 700
    sh = replay_synth.scenario_tape("short")
    assert all("lat" not in r for r in sh.records) and sh.duration < 160
    st = replay_synth.scenario_tape("stops")
    assert max(b - a for a, b in zip(st.ts, st.ts[1:])) >= 2400
    mid = replay_synth.scenario_tape("midnight")
    tz = replay_synth.SCENARIOS["midnight"]["profile"]["tz_min"] * 60
    day0 = (mid.start_utc + tz) // 86400
    day1 = (mid.start_utc + mid.duration + tz) // 86400
    assert day1 == day0 + 1
    gaps = [b - a for a, b in zip(mid.ts, mid.ts[1:])]
    assert gaps.count(20.0) > 1000                 # standing samples every 20 s overnight
    walk = [r["speed"] for r in mid.records if 0.3 < r.get("speed", 0) < 1.0]
    assert len(walk) > 200                         # around the auto-pause thresholds
    mtb = replay_synth.scenario_tape("mtb")
    assert sum(1 for r in mtb.records if "lat" not in r) >= 500


def test_soak_tape_is_long_enough_and_quick_to_build():
    t0 = time.monotonic()
    tp = replay_synth.soak_tape(24.0)
    assert tp.duration >= 24 * 3600
    assert time.monotonic() - t0 < 10


def test_power_model():
    assert replay_synth.power_for(8.0, 0.0) == pytest.approx(8 * (82 * 9.81 * 0.005 + 0.5 * 1.2 * 0.32 * 64))
    assert replay_synth.power_for(15.0, -8.0) == 0.0


def test_fault_specs():
    f = replay_faults.parse("antdrop:hr@600+120")
    assert (f.kind, f.arg, f.start, f.dur) == ("antdrop", "hr", 600.0, 120.0)
    f = replay_faults.parse("bleflood:power:400@10+5")
    assert (f.arg, f.arg2, f.dur) == ("power", "400", 5.0)
    assert replay_faults.parse("gnsscold@5").dur == 0.0
    assert len(replay_faults.parse_list("gnssloss@1+2, writeerr@3")) == 2
    for bad in ("antdrop:hr", "nosuch@3", "gnssloss@x"):
        with pytest.raises(ValueError):
            replay_faults.parse(bad)


def test_storage_faults(tmp_path):
    sf = replay_faults.StorageFaults()
    p = str(tmp_path / "a.bin")
    f = sf.open(p, "wb")
    f.write(b"abc")
    sf.full = True
    with pytest.raises(OSError) as e:
        f.write(b"x")
    assert e.value.errno == errno.ENOSPC
    with pytest.raises(OSError):
        sf.open(str(tmp_path / "b.bin"), "wb")
    assert sf.open(p, "rb").read() == b""          # reads still work (nothing flushed)
    f.close()
    sf.full = False
    g = sf.open(p, "ab")
    sf.eio_once = True
    with pytest.raises(OSError) as e:
        g.write(b"y")
    assert e.value.errno == errno.EIO
    g.write(b"z")
    g.close()
    assert open(p, "rb").read() == b"abcz"
    assert sf.failures == 3


def test_line_noise_generators():
    import random
    rnd = random.Random(1)
    for _ in range(20):
        b = replay_faults.nmea_noise(rnd)
        assert isinstance(b, bytes) and len(b) > 5
        n = replay_faults.nrf_noise(rnd)
        assert isinstance(n, bytes) and len(n) > 5
