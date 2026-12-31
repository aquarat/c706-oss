# SPDX-License-Identifier: GPL-3.0-or-later
"""The recorder's timeline (decision 261228-102549-22) after the external
review's findings 21a, 21b, 21c and 21e: a second of its own for every
record, start times of the session and the laps on the same timeline as the
records, and elapsed time counted once in a repair from a checkpoint."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from c706 import compat  # noqa: E402
from c706.record import fit, recorder  # noqa: E402
from c706.telemetry import profile, ride, store  # noqa: E402

from sim import replay_check  # noqa: E402
from sim.replay_faults import StorageFaults  # noqa: E402

T0 = 1782028800                 # 2026-06-21 08:00:00 UTC


def _ride(root, utc=T0):
    clk = compat.ManualClock(utc, (1 << 30) - 3000)
    tel = store.Telemetry(clk)
    r = ride.Ride(tel, profile.Profile({}))
    rec = recorder.Recorder(tel, r, root)
    return clk, tel, r, rec


def _tick(clk, tel, r, ms=1000):
    tel.put("speed", 8.0)
    tel.put("power", 200)
    clk.advance(ms)
    r.tick()


def _event_times(path):
    out = []
    with open(path, "rb") as f:
        data = f.read()
    fit.scan(data, lambda g, fl: out.append((g, fl.get(253) + fit.EPOCH_UNIX))
             if g in (20, 21) else None)
    return out


def test_ticks_that_come_early_or_late_repeat_no_second(tmp_path):
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    gaps = [1000, 990, 1010, 1000, 985, 1015, 1000, 1000, 940, 1060] * 6
    for ms in gaps:
        _tick(clk, tel, r, ms)
    r.stop()
    ts = [x[0] for x in replay_check.decode(rec.last_path)["records"]]
    assert len(ts) == 60 and len(set(ts)) == 60 and ts == sorted(ts)
    # the file is never more than a second ahead of the clock for it
    assert 0 <= ts[-1] - clk.utc() <= 1
    assert rec.retimed == 0 and rec.result.state == recorder.SAVE_COMPLETE


def test_events_between_records_take_no_second_of_their_own(tmp_path):
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    for i in range(10):
        _tick(clk, tel, r)
    r.pause()                               # in the same second as the tenth record
    r.resume()
    r.lap()
    for i in range(10):
        _tick(clk, tel, r)
    r.stop()
    ev = _event_times(rec.last_path)
    recs = [t for g, t in ev if g == 20]
    assert recs == [T0 + 1 + i for i in range(20)]         # the events moved no record
    d = replay_check.decode(rec.last_path)
    assert d["session"]["start_time"].timestamp() == T0
    assert [lap["start_time"].timestamp() for lap in d["laps"]] == [T0, T0 + 10]


def test_step_forward_inside_the_slack_is_followed(tmp_path):
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    for i in range(20):
        if i == 10:
            clk.set_utc(clk.utc() + 2)
        _tick(clk, tel, r)
    r.stop()
    ts = [x[0] for x in replay_check.decode(rec.last_path)["records"]]
    assert len(set(ts)) == 20 and ts[-1] == clk.utc() and rec.retimed == 0


def test_step_back_inside_the_slack_leaves_the_file_ahead_by_the_step(tmp_path):
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    for i in range(40):
        if i == 10:
            clk.set_utc(clk.utc() - 2)
        _tick(clk, tel, r)
    r.stop()
    ts = [x[0] for x in replay_check.decode(rec.last_path)["records"]]
    assert ts == [T0 + 1 + i for i in range(40)]            # one second each, no repeat
    assert ts[-1] - clk.utc() == 2 and rec.retimed == 0     # within the slack: no correction


def test_file_opened_again_mid_ride_dates_the_ride_start(tmp_path, monkeypatch):
    sf = StorageFaults()
    for m in (fit, recorder, compat):
        monkeypatch.setattr(m, "open", sf.open, raising=False)
    clk, tel, r, rec = _ride(str(tmp_path))
    sf.full = True
    r.start()
    for i in range(100):
        if i == 30:
            sf.full = False
        if i == 80:
            r.lap()
        _tick(clk, tel, r)
    r.stop()
    d = replay_check.decode(rec.last_path)
    first = d["records"][0][0]
    assert first == T0 + 61                                  # the file begins a minute in
    assert d["session"]["start_time"].timestamp() == T0     # the ride began before it
    assert d["session"]["total_elapsed_time"] == 100.0
    laps = d["laps"]
    assert [lap["start_time"].timestamp() for lap in laps] == [T0, T0 + 80]
    for lap in laps:
        span = (lap["timestamp"] - lap["start_time"]).total_seconds()
        assert abs(span - lap["total_elapsed_time"]) <= 1


def test_repair_from_a_checkpoint_starts_the_session_at_the_files_first_timestamp(tmp_path):
    clk, tel, r, rec = _ride(str(tmp_path), None)            # no clock at all
    r.start()
    for i in range(27):
        _tick(clk, tel, r)
    rec.close()                                              # power-off mid-ride
    done = recorder.recover(str(tmp_path))
    d = replay_check.decode(done[0])
    assert len(d["records"]) == 27
    s = d["session"]
    assert s["total_elapsed_time"] == 27.0 and s["total_timer_time"] == 27.0
    assert s["start_time"].timestamp() == recorder.NO_UTC_BASE
    assert s["start_time"].timestamp() < d["records"][0][0]
