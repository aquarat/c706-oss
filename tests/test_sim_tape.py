# SPDX-License-Identifier: GPL-3.0-or-later
"""Ride tapes: format, player, synthetic generator, GPX and FIT ingest."""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from sim import clock as clockmod  # noqa: E402
from sim import ingest, synth  # noqa: E402
from sim import tape as tapemod  # noqa: E402


class StepClock(clockmod.SimClock):
    def __init__(self):
        clockmod.SimClock.__init__(self, max_speed=True, utc0=synth.DEFAULT_START_UTC)


def small_tape():
    recs = [
        {"t": 0.0, "lat": 1.0, "lon": 2.0, "alt": 10.0, "speed": 5.0, "hr": 100, "power": 100, "cadence": 80, "temp": 20.0},
        {"t": 10.0, "lat": 1.001, "lon": 2.0, "alt": 20.0, "speed": 7.0, "hr": 120, "power": 200, "cadence": 90, "temp": 20.0},
        {"t": 100.0, "lat": 1.002, "lon": 2.0, "alt": 20.0, "speed": 7.0, "hr": 110, "power": None, "cadence": 90, "temp": 20.0},
        {"t": 101.0, "lat": 1.0021, "lon": 2.0, "alt": 20.0, "speed": 7.0, "hr": 110, "power": None, "cadence": 90, "temp": 20.0},
    ]
    return tapemod.Tape({"v": 1, "kind": "c706-tape", "start_utc": 1000.0}, recs)


def test_save_load_roundtrip(tmp_path):
    t = synth.generate(minutes=3)
    p = str(tmp_path / "x.tape.jsonl")
    tapemod.save(p, t)
    u = tapemod.load(p)
    assert u.header == t.header
    assert u.records == t.records
    assert u.start_utc == synth.DEFAULT_START_UTC


def test_load_rejects_backwards_time(tmp_path):
    p = tmp_path / "bad.jsonl"
    p.write_text('{"v":1}\n{"t":5}\n{"t":4}\n')
    with pytest.raises(tapemod.TapeError):
        tapemod.load(str(p))


def test_player_interpolates_and_holds_gaps():
    c = StepClock()
    pl = tapemod.TapePlayer(small_tape(), c)
    c.advance(5.0)
    s = pl.sample()
    assert abs(s["speed"] - 6.0) < 1e-9 and abs(s["hr"] - 110) < 1e-9 and abs(s["alt"] - 15.0) < 1e-9
    assert s["moving"]
    c.advance(45.0)                    # t=50: inside a 90 s gap -> stopped at the earlier record
    s = pl.sample()
    assert s["speed"] == 0.0 and s["power"] == 0.0 and s["lat"] == 1.001
    c.advance(50.5)                    # t=100.5: power is missing in the source
    s = pl.sample()
    assert s["power"] is None and s["speed"] == 7.0


def test_player_pause_seek_end_and_loop():
    c = StepClock()
    pl = tapemod.TapePlayer(small_tape(), c)
    c.advance(5.0)
    pl.pause()
    c.advance(20.0)
    s = pl.sample()
    assert pl.position() == 5.0 and s["speed"] == 0.0 and s["hr"] is not None
    pl.play()
    c.advance(1.0)
    assert pl.position() == 6.0
    pl.seek(100.0)
    c.advance(5.0)
    assert pl.position() == 101.0 and pl.ended
    assert pl.sample()["speed"] == 0.0
    lp = tapemod.TapePlayer(small_tape(), c, loop=True)
    c.advance(105.0)
    assert 3.0 < lp.position() < 5.0


def test_heading_follows_track():
    c = StepClock()
    pl = tapemod.TapePlayer(small_tape(), c)
    c.advance(3.0)
    assert abs(pl.sample()["heading"]) < 1.0 or abs(pl.sample()["heading"] - 360) < 1.0   # due north


def test_synth_is_reproducible_and_has_ride_features():
    a = synth.generate(minutes=60, seed=4)
    b = synth.generate(minutes=60, seed=4)
    assert a.records == b.records
    r = a.records
    assert len(r) == 3601
    dist = sum(x["speed"] for x in r)
    loop = a.header["meta"]["loop_m"]
    assert dist > 1.5 * loop                          # more than one lap: auto-lap by position
    stopped = [x for x in r if x["speed"] == 0.0]
    assert len(stopped) > 150                          # stops for auto-pause
    assert max(x["alt"] for x in r) - min(x["alt"] for x in r) > 60
    assert max(x["power"] for x in r) > 280 and min(x["power"] for x in r) == 0   # intervals, coasting
    assert 120 < max(x["hr"] for x in r) < 195
    assert all(x["cadence"] == 0 for x in r if x["power"] == 0)
    # the default loop stays inside the maps test pack's bounds
    assert all(-0.76 < x["lon"] < -0.68 and 52.645 < x["lat"] < 52.69 for x in r)
    # the loop closes: lap start and lap end positions coincide
    c = synth.Course(synth.DEFAULT_LAT, synth.DEFAULT_LON, 10000.0)
    a0 = c.latlon(0.0)
    a1 = c.latlon(c.length - 0.01)
    assert tapemod.haversine(a0[0], a0[1], a1[0], a1[1]) < 1.0


GPX = """<?xml version="1.0" encoding="UTF-8"?>
<gpx version="1.1" creator="test" xmlns="http://www.topografix.com/GPX/1/1"
 xmlns:gpxtpx="http://www.garmin.com/xmlschemas/TrackPointExtension/v1">
<trk><trkseg>
<trkpt lat="48.0000" lon="11.0000"><ele>500</ele><time>2026-05-01T10:00:00Z</time>
 <extensions><power>210</power><gpxtpx:TrackPointExtension><gpxtpx:hr>130</gpxtpx:hr><gpxtpx:cad>85</gpxtpx:cad><gpxtpx:atemp>17</gpxtpx:atemp></gpxtpx:TrackPointExtension></extensions></trkpt>
<trkpt lat="48.0001" lon="11.0000"><ele>501</ele><time>2026-05-01T10:00:01Z</time>
 <extensions><power>220</power><gpxtpx:TrackPointExtension><gpxtpx:hr>131</gpxtpx:hr><gpxtpx:cad>86</gpxtpx:cad></gpxtpx:TrackPointExtension></extensions></trkpt>
<trkpt lat="48.0002" lon="11.0000"><ele>502</ele><time>2026-05-01T10:00:02Z</time></trkpt>
</trkseg></trk></gpx>
"""


def test_gpx_ingest(tmp_path):
    p = tmp_path / "r.gpx"
    p.write_text(GPX)
    t = ingest.read_gpx(str(p))
    r = t.records
    assert [x["t"] for x in r] == [0.0, 1.0, 2.0]
    assert t.start_utc == 1777629600.0
    assert r[0]["hr"] == 130 and r[0]["power"] == 210 and r[0]["cadence"] == 85 and r[0]["temp"] == 17
    assert "hr" not in r[2]
    assert abs(r[1]["speed"] - 11.1) < 0.2            # 0.0001 deg of latitude in 1 s
    assert r[1]["alt"] == 501


def test_fit_ingest(tmp_path):
    pytest.importorskip("fitdecode")
    fit = pytest.importorskip("c706.record.fit")
    p = str(tmp_path / "r.fit")
    w = fit.Writer(p)
    rec = fit.Mesg(20, [(253, 4, fit.UINT32), (0, 4, fit.SINT32), (1, 4, fit.SINT32),
                        (2, 2, fit.UINT16), (3, 1, fit.UINT8), (4, 1, fit.UINT8),
                        (6, 2, fit.UINT16), (7, 2, fit.UINT16), (13, 1, fit.SINT8)])
    t0 = 1777629600
    for i in range(5):
        w.write(0, rec, [fit.ts(t0 + i), fit.semicircles(48.0 + i * 1e-4), fit.semicircles(11.0),
                         int((500 + i + 500) * 5), 130 + i, 85, int(8.0 * 1000), 200 + i, 18])
    w.close()
    t = ingest.read_fit(p)
    r = t.records
    assert len(r) == 5 and t.start_utc == t0
    assert abs(r[2]["lat"] - 48.0002) < 1e-6 and abs(r[2]["lon"] - 11.0) < 1e-6
    assert r[2]["hr"] == 132 and r[2]["power"] == 202 and r[2]["cadence"] == 85
    assert abs(r[2]["speed"] - 8.0) < 1e-6 and abs(r[2]["alt"] - 502.0) < 0.5 and r[2]["temp"] == 18
