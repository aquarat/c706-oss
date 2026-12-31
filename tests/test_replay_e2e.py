# SPDX-License-Identifier: GPL-3.0-or-later
"""Replay end to end: the real app over synthetic rides on the simulator,
faster than real time, with the replay checks (sim.replay_check). Short rides
only (a few seconds each); the long scenarios and the 24 h soak run with
C706_REPLAY_LONG=1 (tests/test_replay_long.py) or tools/replay.sh."""

import importlib
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from sim import replay, replay_check, replay_run, replay_synth  # noqa: E402


def need_app():
    try:
        importlib.import_module("c706.main")
    except ImportError as e:
        pytest.skip("c706.main not importable: %s" % e)
    try:
        import gfx
        gfx.Surface(4, 4)
    except (ImportError, OSError) as e:
        pytest.skip("host gfx library not built: %s" % e)


def run(tmp_path, segments, expect=None, start=None, **kw):
    need_app()
    raw = replay_synth.build(segments, **({"start_utc": start} if start else {}))
    tp = replay.normalise(raw, lead_in_s=30.0)
    cfg = replay_run.Config(tp, str(tmp_path / "work"), out=str(tmp_path / "out"),
                            mem_every_s=300.0, **kw)
    res = replay_run.run(cfg)
    e = replay.reference(tp)
    e.update(expect or {})
    rows, figs = replay_check.check(res, e)
    return res, rows, figs


def assert_ok(rows):
    bad = replay_check.failed(rows)
    assert not bad, replay_check.format_rows(bad)


RIDE = [dict(kind="ride", seconds=300, speed=8.0, turn=0.3),
        dict(kind="stop", seconds=60),
        dict(kind="climb", gain=40, grade=6.0, speed=5.0, hairpins=2),
        dict(kind="descent", loss=40, grade=-7.0, vmax=15.0),
        dict(kind="ride", seconds=120, speed=8.0)]


def test_ride_with_laps_and_auto_pause(tmp_path):
    res, rows, figs = run(tmp_path, RIDE, expect={"laps": 3}, laps_at=(200.0, 500.0),
                          profile={"auto_lap_m": 0})
    assert_ok(rows)
    assert res["boots"] == 1 and res["saved_by_keys"]
    # the 60 s stop was auto-paused: timer below elapsed by about that much
    assert 40 <= figs["elapsed_s"] - figs["timer_s"] <= 75
    assert len(res["shots"]) >= 1 and figs["records"] > 500


def test_power_cut_mid_ride_recovers_the_part_file(tmp_path):
    seg = [dict(kind="ride", seconds=500, speed=8.0, turn=0.3)]
    res, rows, figs = run(tmp_path, seg, faults="powercut:3@255.5", expect={"check_totals": False})
    assert_ok(rows)
    assert len(res["fit_files"]) == 2 and res["boots"] == 2
    cut = res["powercuts"][0]
    assert cut["torn_bytes"] > 0
    first = replay_check.decode(sorted(res["fit_files"])[0])
    # at most the 10 s RAM buffer (plus the torn message) is lost
    assert first["session"] is not None
    assert cut["records"] - 12 <= len(first["records"]) <= cut["records"]


def test_clock_jump_back_when_gnss_time_arrives(tmp_path):
    seg = [dict(kind="ride", seconds=300, speed=8.0, turn=0.3)]
    res, rows, figs = run(tmp_path, seg, rtc_offset_s=1800.0, gnss_fix_delay_s=120.0)
    assert_ok(rows)
    d = replay_check.decode(res["fit_files"][0])
    # moved onto the GNSS time at the end: the file starts when the ride did
    assert abs(d["records"][0][0] - (replay_synth.synth.DEFAULT_START_UTC + 2)) <= 3


def test_line_sensor_and_write_faults_do_not_stop_the_ride(tmp_path):
    seg = [dict(kind="ride", seconds=300, speed=8.0, turn=0.3)]
    res, rows, figs = run(tmp_path, seg, faults="nmeagarble@40+30,nrfgarble@75+20,nmeadup@100+20,"
                                                 "antdrop:hr@125+30,gnssloss@160+60,writeerr@230",
                          expect={"recorder_error_ok": True})
    assert_ok(rows)
    assert res["status"]["uart"]["nrf_overruns"] == 0
    assert res["storage_failures"] == 1
