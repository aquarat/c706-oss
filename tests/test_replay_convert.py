# SPDX-License-Identifier: GPL-3.0-or-later
"""Replay converter (sim.replay): streams / FIT / tapes -> normalised tapes,
reference figures, the 1 Hz CSV. Synthetic data only (no real rides)."""

import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from sim import replay, synth  # noqa: E402
from sim import tape as tapemod  # noqa: E402


def streams(n=300, gap_at=None, gap=0, moving_gap=None, loc=True, every=1):
    """Made-up streams riding north from the simulator's default area."""
    t = []
    x = 0
    while len(t) < n:
        t.append(x)
        x += every
        if gap_at is not None and len(t) == gap_at:
            x += gap
    lat0 = synth.DEFAULT_LAT
    d = {"time": t, "velocity_smooth": [], "heart_rate": [], "watts": [], "cadence": [],
         "altitude": [], "distance": [], "temp": [], "moving": []}
    if loc:
        d["location"] = []
    dist = 0.0
    for i, ti in enumerate(t):
        stopped = gap_at is not None and i == gap_at - 1 and moving_gap is False
        v = 0.0 if stopped else 8.0
        # the distance stream grows only while riding: over a paused source
        # device's gap (gap_at) or a stop it stays where it was
        if i and not (gap_at is not None and i == gap_at) and not stopped:
            dist += 8.0 * (ti - t[i - 1])
        d["velocity_smooth"].append(v)
        d["heart_rate"].append(130 + i % 7)
        d["watts"].append(0 if stopped else 200)
        d["cadence"].append(0 if stopped else 88)
        d["altitude"].append(100.0 + ti * 0.05)
        d["distance"].append(dist)
        d["temp"].append(18)
        d["moving"].append(not stopped)
        if loc:
            d["location"].append([lat0 + dist / 111195.0, synth.DEFAULT_LON])
    return d


def test_streams_to_tape_fields_and_lead_in():
    raw = replay.from_streams(streams(120), "x", start_utc=1782028800.0)
    assert len(raw.records) == 120
    r = raw.records[10]
    assert r["speed"] == 8.0 and r["hr"] == 133 and r["power"] == 200 and r["cadence"] == 88
    assert r["lat"] > synth.DEFAULT_LAT and r["moving"] is True
    tp = replay.normalise(raw, lead_in_s=60)
    assert tp.records[0]["t"] == 0.0 and tp.records[0]["speed"] == 0.0
    assert tp.records[0]["power"] == 0.0 and tp.records[0]["hr"] == 130
    assert tp.records[1]["t"] == 60.0
    assert tp.start_utc == 1782028800.0 - 60
    assert tp.header["meta"]["lead_in_s"] == 60 and tp.header["meta"]["source_duration_s"] == 119


def test_moving_gaps_are_filled_and_stops_are_not():
    # smart recording: a sample every 20 s while moving -> 1 Hz
    tp = replay.normalise(replay.from_streams(streams(50, every=20)), lead_in_s=0)
    assert tp.header["meta"]["filled"] == 49 * 19
    ts = tp.ts
    assert all(b - a == 1.0 for a, b in zip(ts, ts[1:]))
    # a 120 s gap stays a gap (an auto-paused source device)
    tp = replay.normalise(replay.from_streams(streams(100, gap_at=50, gap=120)), lead_in_s=0)
    assert tp.header["meta"]["filled"] == 0
    assert max(b - a for a, b in zip(tp.ts, tp.ts[1:])) == 121.0
    # a 20 s gap after a standing sample is not filled
    tp = replay.normalise(replay.from_streams(streams(100, gap_at=50, gap=20, moving_gap=False)),
                          lead_in_s=0)
    assert tp.header["meta"]["filled"] == 0


def test_duplicate_and_backwards_samples_dropped_and_no_location():
    d = streams(30, loc=False)
    d["time"][5] = d["time"][4]
    d["time"][9] = 2
    raw = replay.from_streams(d)
    assert len(raw.records) == 28
    assert all("lat" not in r for r in raw.records)


def test_reference_figures():
    tp = replay.normalise(replay.from_streams(streams(600, gap_at=300, gap=300)), lead_in_s=60)
    ref = replay.reference(tp)
    assert ref["elapsed_s"] == 600 + 300
    assert abs(ref["moving_s"] - 599) <= 2
    assert abs(ref["distance_m"] - 599 * 8.0) < 20
    assert ref["power_avg"] == pytest.approx(200, abs=1)
    assert ref["np"] == pytest.approx(200, abs=1)
    assert ref["cadence_avg"] == pytest.approx(88, abs=0.5)
    assert 130 <= ref["hr_avg"] <= 136 and ref["hr_max"] == 136
    assert ref["ascent_m"] == pytest.approx(0.05 * 899, abs=4)


def test_np_matches_definition():
    assert replay.np_of([100] * 29) is None
    p = [100] * 60 + [300] * 60
    # hand computation: 30 s rolling means, 4th power mean, 4th root
    means = []
    for i in range(29, len(p)):
        means.append(sum(p[i - 29:i + 1]) / 30.0)
    want = (sum(m ** 4 for m in means) / len(means)) ** 0.25
    assert replay.np_of(p) == pytest.approx(want)


def test_csv_rows_apply_stops(tmp_path):
    tp = replay.normalise(replay.from_streams(streams(100, gap_at=50, gap=60)), lead_in_s=30)
    path = tmp_path / "t.csv"
    n = replay.write_csv(tp, str(path))
    lines = path.read_text().splitlines()
    assert lines[0] == ",".join(replay.CSV_FIELDS)
    assert n == len(lines) - 1 == int(tp.duration) + 1
    row = lines[1 + 30 + 49 + 20].split(",")      # inside the 60 s gap
    assert float(row[4]) == 0.0 and float(row[6]) == 0.0 and row[5] != ""


def test_load_input_json_jsonl_and_fit(tmp_path):
    p = tmp_path / "s.json"
    p.write_text(json.dumps(streams(40)))
    raw = replay.load_input(str(p), start_utc=1782028800.0)
    assert len(raw.records) == 40 and raw.start_utc == 1782028800.0
    tp = replay.normalise(raw)
    tapemod.save(str(tmp_path / "t.jsonl"), tp)
    back = replay.load_input(str(tmp_path / "t.jsonl"))
    assert len(back.records) == len(tp.records)
    # a FIT file written by the recorder, read through sim.ingest
    from c706 import compat
    from c706.record.recorder import Recorder
    from c706.telemetry import profile, ride, store
    clk = compat.ManualClock(1782028800, 0)
    tel = store.Telemetry(clk)
    r = ride.Ride(tel, profile.Profile({}))
    rec = Recorder(tel, r, str(tmp_path))
    r.start()
    for i in range(30):
        tel.put("speed", 7.0)
        tel.put("lat", 52.6 + i * 7.0 / 111195.0)
        tel.put("lon", -0.7)
        tel.put("power", 180)
        clk.advance(1000)
        r.tick()
    r.stop()
    raw = replay.load_input(rec.last_path)
    tp = replay.normalise(raw, lead_in_s=10)
    assert tp.records[1]["t"] == 10.0 and tp.records[-1]["power"] == 180
