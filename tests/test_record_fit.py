# SPDX-License-Identifier: GPL-3.0-or-later
"""FIT recording: decode the output with fitdecode, check what Strava reads,
and recover files cut off by a crash."""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest  # noqa: E402

fitdecode = pytest.importorskip("fitdecode")

from c706.record import fit, recorder  # noqa: E402
from c706.telemetry.profile import Profile  # noqa: E402
from test_telemetry_ride import Sim, T0, schedule  # noqa: E402


def decode(path):
    """dict name -> list of {field: value} and the frames' CRC check."""
    out = {}
    with fitdecode.FitReader(path, check_crc=fitdecode.CrcCheck.RAISE) as fr:
        for frame in fr:
            if frame.frame_type == fitdecode.FIT_FRAME_DATA:
                d = {}
                for f in frame.fields:
                    d[f.name] = f.value
                out.setdefault(frame.name, []).append(d)
    return out


def record_ride(tmp_path, sched, profile=None, stop=True, sync_s=10):
    sim = Sim(profile or Profile({"auto_lap_m": 10000}))
    rec = recorder.Recorder(sim.tel, sim.ride, str(tmp_path), sync_s=sync_s, serial=1234)
    sim.ride.start()
    for s in sched:
        sim.step(*s, extra={"balance": 52})
    if stop:
        sim.ride.stop()
    return sim, rec


@pytest.fixture(scope="module")
def two_hours(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("rides")
    sim, rec = record_ride(tmp, schedule())
    return sim, rec, decode(rec.last_path)


def test_crc_known_value():
    # FIT SDK example: CRC of the 12 header bytes is stored in the header
    h = fit.header(1234)
    assert fit.crc16(0, h) == 0   # a block followed by its own CRC checks to 0


def test_file_name_and_rename(two_hours):
    sim, rec, msgs = two_hours
    assert rec.last_path.endswith("/c706/rides/20260101-100000.fit")
    assert os.path.exists(rec.last_path)
    assert not os.path.exists(rec.last_path + ".part")


def test_messages_present(two_hours):
    sim, rec, msgs = two_hours
    for name in ("file_id", "file_creator", "device_info", "sport", "event", "record",
                 "lap", "session", "activity", "zones_target"):
        assert name in msgs, name
    fid = msgs["file_id"][0]
    assert fid["type"] == "activity"
    assert fid["manufacturer"] == "development"
    assert fid["serial_number"] == 1234
    # the MP OSS firmware on a C706 (decision 270101-120500-204)
    assert fid["product"] == 706 and fid["product_name"] == "C706 MP OSS"
    me = [d for d in msgs["device_info"] if d.get("device_index") == "creator" or
          d.get("device_index") == 0]
    assert me and me[0]["manufacturer"] == "development"
    assert me[0]["product_name"] == "C706 MP OSS"


def test_records(two_hours):
    sim, rec, msgs = two_hours
    recs = msgs["record"]
    assert len(recs) == len(sim.samples) == rec.records
    r = recs[1000]
    for k in ("timestamp", "position_lat", "position_long", "distance", "altitude",
              "speed", "heart_rate", "cadence", "power", "temperature", "left_right_balance"):
        assert r.get(k) is not None, k
    deg = 180.0 / 2 ** 31
    assert abs(r["position_lat"] * deg - 51.5) < 0.2
    assert abs(r["position_long"] * deg + 0.12) < 1e-6
    assert recs[-1]["distance"] == pytest.approx(sim.ride.total.distance, abs=0.02)
    ts = [x["timestamp"] for x in recs]
    assert ts == sorted(ts)


def test_session_fields_strava_reads(two_hours):
    sim, rec, msgs = two_hours
    s = msgs["session"][0]
    t = sim.ride.total
    assert s["sport"] == "cycling"
    assert s["total_timer_time"] == pytest.approx(t.timer_s, abs=0.01)
    assert s["total_elapsed_time"] == pytest.approx(t.elapsed_s, abs=0.01)
    assert s["total_distance"] == pytest.approx(t.distance, abs=0.02)
    assert s["avg_power"] == round(t.pwr_avg())
    assert s["max_power"] == 300
    assert s["normalized_power"] == round(t.np())
    assert s["avg_heart_rate"] == round(t.hr_avg())
    assert s["total_ascent"] == round(t.ascent)
    assert s["total_calories"] == round(t.kcal())
    assert s["total_work"] == t.work_j
    assert s["num_laps"] == len(msgs["lap"])
    assert s["start_time"].timestamp() == T0
    assert len(s["time_in_power_zone"]) == 8
    a = msgs["activity"][0]
    assert a["num_sessions"] == 1
    assert a["total_timer_time"] == pytest.approx(t.timer_s, abs=0.01)


def test_laps_sum_to_session(two_hours):
    sim, rec, msgs = two_hours
    laps = msgs["lap"]
    assert len(laps) == sim.ride.laps_done
    assert sum(l["total_distance"] for l in laps) == pytest.approx(msgs["session"][0]["total_distance"], abs=0.1)
    assert sum(l["total_timer_time"] for l in laps) == pytest.approx(msgs["session"][0]["total_timer_time"], abs=0.01)
    assert laps[-1]["lap_trigger"] == "session_end"
    assert laps[0]["lap_trigger"] == "distance"


def test_timer_events(two_hours):
    sim, rec, msgs = two_hours
    ev = [(e["event"], e["event_type"]) for e in msgs["event"]]
    assert ev[0] == ("timer", "start")
    assert ("timer", "stop_all") in ev
    assert ev.count(("timer", "start")) == 2   # start + auto-resume after the stop


def _cut_ride(tmp_path, seconds, sync_s):
    sim, rec = record_ride(tmp_path, schedule()[:seconds], stop=False, sync_s=sync_s)
    part = rec.path
    rec.w.f.close()       # power cut: the RAM buffer is lost
    rec.w.f = None
    rec.w = None
    return sim, part


def test_recover_after_power_cut(tmp_path):
    sim, part = _cut_ride(tmp_path, 1234, sync_s=10)
    assert part.endswith(".fit.part")
    out = recorder.recover(str(tmp_path), Profile())
    assert len(out) == 1 and out[0] == part[:-5]
    assert not os.path.exists(part)
    msgs = decode(out[0])
    recs = msgs["record"]
    # lost at most the last sync interval
    assert 1234 - 10 - 3 <= len(recs) <= 1234
    s = msgs["session"][0]
    assert s["total_distance"] == pytest.approx(recs[-1]["distance"], abs=0.1)
    assert s["total_timer_time"] == len(recs)
    assert s["avg_power"] > 0 and s["max_power"] == 300
    assert "activity" in msgs and msgs["lap"][-1]["lap_trigger"] == "session_end"


def test_recover_torn_message(tmp_path):
    sim, part = _cut_ride(tmp_path, 300, sync_s=1)
    size = os.path.getsize(part)
    with open(part, "r+b") as f:
        f.truncate(size - 7)   # half a record
    out = recorder.recover(str(tmp_path), Profile())
    msgs = decode(out[0])
    assert len(msgs["record"]) >= 295


def test_recover_drops_empty_file(tmp_path):
    sim, rec = record_ride(tmp_path, [], stop=False, sync_s=1)
    part = rec.path
    rec.close()
    assert recorder.recover(str(tmp_path)) == []
    assert not os.path.exists(part)


def test_recover_finished_session_without_header(tmp_path):
    sim, rec = record_ride(tmp_path, schedule()[:200])
    path = rec.last_path
    with open(path, "r+b") as f:     # header not patched: crash during close()
        f.seek(0)
        f.write(bytes(fit.header(0)))
    part = path + ".part"
    os.rename(path, part)
    out = recorder.recover(str(tmp_path))
    msgs = decode(out[0])
    assert len(msgs["session"]) == 1 and len(msgs["activity"]) == 1


def test_no_clock_still_records(tmp_path):
    sim = Sim()
    sim.clock.set_utc(None)
    rec = recorder.Recorder(sim.tel, sim.ride, str(tmp_path))
    sim.ride.start()
    for s in schedule()[:20]:
        sim.step(*s)
    sim.ride.stop()
    assert os.path.basename(rec.last_path).startswith("20000101-")
    assert len(decode(rec.last_path)["record"]) == 20


def test_civil():
    assert recorder.civil(0) == (1970, 1, 1, 0, 0, 0)
    assert recorder.civil(951782400) == (2000, 2, 29, 0, 0, 0)
    assert recorder.civil(T0) == (2026, 1, 1, 10, 0, 0)
    assert recorder.ride_name(T0, 60) == "20260101-110000.fit"
