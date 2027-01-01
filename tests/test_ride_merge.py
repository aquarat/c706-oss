# SPDX-License-Identifier: GPL-3.0-or-later
"""Merging the parts of one outing into one FIT activity (c706.record.merge,
decisions 261230-135000-142, 261230-135100-143 and 261230-135300-145): the merged file's
structure and totals, parts with different definitions, with developer
fields and without a session, a file opened again mid-ride, the journaled
swap under a power cut at every stage, the guards, and the history, the
graph cache and the link's index afterwards. All rides are synthetic."""

import json
import os
import struct
import sys
import tracemalloc

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from c706 import compat  # noqa: E402
from c706.link import store as link_store  # noqa: E402
from c706.record import fit, history, merge, recorder, series  # noqa: E402
from c706.record.fit import Mesg, STRING, UINT8, UINT16, UINT32  # noqa: E402
from c706.telemetry import profile, ride, store  # noqa: E402

from sim.replay_faults import StorageFaults  # noqa: E402

T0 = 1798624800                 # 2026-12-30 10:00:00 UTC, a Wednesday
EPOCH = fit.EPOCH_UNIX


# ---- synthetic rides -----------------------------------------------------------------------

def _ride(root, utc, tz=0):
    clk = compat.ManualClock(utc, (1 << 30) - 3000)
    tel = store.Telemetry(clk)
    r = ride.Ride(tel, profile.Profile({"ftp": 250, "tz_min": tz}))
    rec = recorder.Recorder(tel, r, root)
    return clk, tel, r, rec


def _tick(clk, tel, r, i, speed=8.0, power=True):
    tel.put("speed", speed)
    tel.put("lat", 52.6 + i * 8.0 / 111195.0)
    tel.put("lon", -0.7)
    tel.put("alt", 100.0 + i * 0.1)
    tel.put("hr", 130 + i % 30)
    tel.put("cadence", 80 + i % 10)
    tel.put("temp", 12)
    if power:
        tel.put("power", 180 + i % 60)
    clk.advance(1000)
    r.tick()


def whole(root, utc, seconds, lap_at=None, tz=0, power=True):
    """A ride recorded and saved; -> its id."""
    clk, tel, r, rec = _ride(root, utc, tz)
    r.start()
    for i in range(seconds):
        if lap_at is not None and i == lap_at:
            r.lap()
        _tick(clk, tel, r, i, power=power)
    r.stop()
    assert rec.result.state == recorder.SAVE_COMPLETE
    return os.path.basename(rec.last_path)[:-4]


def cut(root, utc, seconds, lap_at=None, repair=True, tz=0):
    """A ride cut off by a power loss and finished by the start-up repair
    (repair=False: left without a session, as a .fit); -> its id."""
    clk, tel, r, rec = _ride(root, utc, tz)
    r.start()
    for i in range(seconds):
        if lap_at is not None and i == lap_at:
            r.lap()
        _tick(clk, tel, r, i)
    rec.close()
    part = rec.path
    if repair:
        done = recorder.recover(root)
        assert len(done) == 1
        return os.path.basename(done[0])[:-4]
    os.rename(part, part[:-5])
    os.remove(recorder.ck_path(part))
    return os.path.basename(part)[:-9]


def rides_dir(root):
    return os.path.join(str(root), recorder.RIDES_DIR)


def names(root):
    return sorted(os.listdir(rides_dir(root)))


def path(root, rid):
    return os.path.join(rides_dir(root), rid + ".fit")


def decode(p):
    """{global number: [fields]} and the order of the global numbers, read
    with the repo's FIT reader."""
    with open(p, "rb") as f:
        data = f.read()
    by = {}
    order = []

    def on(g, fields):
        by.setdefault(g, []).append(fields)
        order.append(g)

    end = fit.scan(data, on)
    assert end == len(data) - 2                  # every byte of the data is a whole message
    return by, order


def fitdecode_frames(p):
    fitdecode = pytest.importorskip("fitdecode")
    out = []
    with fitdecode.FitReader(p, check_crc=fitdecode.CrcCheck.RAISE) as fr:
        for frame in fr:
            if frame.frame_type == fitdecode.FIT_FRAME_DATA:
                out.append(frame)
    return out


def check_totals(p):
    """The session of merged file `p` against the union of its records, its
    laps and its events; -> (by, order)."""
    by, order = decode(p)
    recs = by[20]
    sess = by[18]
    assert len(sess) == 1 and len(by[34]) == 1 and len(by[0]) == 1
    assert fit.MESG_SAVE_NOTE not in by
    s = sess[0]
    n = len(recs)
    ts = [r[253] for r in recs]
    assert ts == sorted(ts) and len(set(ts)) == n            # in time order, no repeats
    dist = [r[5] for r in recs]
    assert dist == sorted(dist)                               # one rising count
    first = min(m[253] for g in by for m in by[g] if m.get(253))
    last = max(m[253] for g in by for m in by[g] if m.get(253))
    assert s[8] == n * 1000                                   # timer: one second per record
    assert s[7] == (last - first) * 1000 and s[7] >= s[8]     # elapsed: the gaps included
    assert s[2] == first and s[253] == last
    assert s[9] == dist[-1]                                   # distance, cm
    pw = [r[7] for r in recs if r.get(7) is not None]
    if pw:
        assert s[20] == int(sum(pw) / len(pw) + 0.5) and s[21] == max(pw)
        assert s[48] == sum(pw)                               # work, J
        assert s[34] is not None                              # normalised power
    else:
        assert s[20] is None and s[34] is None
    hr = [r[3] for r in recs if r.get(3)]
    assert s[16] == int(sum(hr) / len(hr) + 0.5) and s[17] == max(hr)
    assert s[15] == max(r[6] for r in recs)                   # max speed
    laps = by[19]
    assert s[26] == len(laps)
    assert [m[254] for m in laps] == list(range(len(laps)))
    assert s[22] == sum(m[21] or 0 for m in laps)             # ascent: from the laps
    assert s[23] == sum(m[22] or 0 for m in laps)
    assert s[11] == sum(m[11] or 0 for m in laps)             # calories
    assert sum(m[8] for m in laps) == s[8]                    # the laps cover every record
    assert abs(sum(m[9] for m in laps) - (dist[-1] - 0)) <= 800 * len(laps)
    assert by[34][0][0] == s[8]                               # activity: total timer time
    return by, order


def timer_events(by):
    return [(m[253], m[1]) for m in by[21] if m[0] == recorder.EVENT_TIMER]


# ---- two and three parts ---------------------------------------------------------------------

def test_two_parts_with_a_gap(tmp_path):
    root = str(tmp_path)
    a = cut(root, T0, 600, lap_at=300, tz=60)
    b = whole(root, T0 + 900, 400, tz=60)
    assert (a, b) == ("20261230-110000", "20261230-111500")
    m = merge.Merge(root, [b, a])                    # any order: sorted by start
    steps = 0
    while m.step():
        steps += 1
        assert 0.0 <= m.progress() <= 1.0
    assert m.state == "done" and m.id == "20261230-110000-1" and m.error is None
    assert steps > 20                                # a block per step
    assert names(root) == ["20261230-110000-1.fit", "history.bin", "index.json"]
    p = path(root, m.id)
    assert fit.check(p) == (1000, 1)
    by, order = check_totals(p)
    # the gap is a timer stop and a timer start, nothing private
    assert timer_events(by) == [(fit.ts(T0), 0), (fit.ts(T0 + 600), 4), (fit.ts(T0 + 900), 0),
                                (fit.ts(T0 + 1300), 4)]
    # laps kept, a boundary at the join
    assert [(m_[253], m_[24]) for m_ in by[19]] == [
        (fit.ts(T0 + 300), 0), (fit.ts(T0 + 600), 7), (fit.ts(T0 + 1300), 7)]
    # file_id, creator, device info, zones and sport once, from the first part
    for g in (0, 49, 23, 7, 12):
        assert len(by[g]) == 1
    assert by[0][0][4] == fit.ts(T0)
    assert order[-2:] == [18, 34] and order[0] == 0
    s = by[18][0]
    assert s[7] == 1300000 and s[8] == 1000000
    # the second part counted from zero: its distance is added
    d = [r[5] for r in by[20]]
    assert d[599] <= d[600] < d[601] and d[601] - d[599] < 2000
    # the summary the history and the link read from the tail
    hs = history.tail_summary(p, m.id)
    assert hs["start"] == T0 and hs["tz"] == 60 and not hs["gaps"] and not hs["partial"]
    assert hs["elapsed"] == 1300 and hs["timer"] == 1000 and hs["laps"] == 3
    assert link_store.fit_summary(p) == (T0, 1300, hs["dist"], False)


def test_two_parts_decode_with_fitdecode(tmp_path):
    root = str(tmp_path)
    a = cut(root, T0, 300)
    b = whole(root, T0 + 400, 200)
    m = merge.Merge(root, [a, b])
    assert m.run() == a + "-1"
    frames = fitdecode_frames(path(root, m.id))
    kinds = [f.name for f in frames]
    assert kinds.count("record") == 500 and kinds.count("session") == 1
    assert kinds.count("activity") == 1 and kinds.count("lap") == 2
    assert kinds[-2:] == ["session", "activity"]
    assert not [k for k in kinds if k.startswith("unknown")]
    sess = [f for f in frames if f.name == "session"][0]
    assert sess.get_value("total_timer_time") == 500.0
    assert sess.get_value("total_elapsed_time") == 600.0
    ev = [(f.get_value("event"), f.get_value("event_type")) for f in frames if f.name == "event"]
    assert ev == [("timer", "start"), ("timer", "stop_all"), ("timer", "start"),
                  ("timer", "stop_all")]


def test_three_parts(tmp_path):
    root = str(tmp_path)
    a = cut(root, T0, 200)
    b = cut(root, T0 + 300, 250, lap_at=100)
    c = whole(root, T0 + 700, 150)
    m = merge.Merge(root, [a, b, c])
    assert m.run() == a + "-1"
    p = path(root, m.id)
    assert fit.check(p) == (600, 1)
    by, _ = check_totals(p)
    assert len(by[19]) == 4
    ev = timer_events(by)
    assert [e[1] for e in ev] == [0, 4, 0, 4, 0, 4]
    assert by[18][0][7] == 850000 and by[18][0][8] == 600000
    assert names(root) == [a + "-1.fit", "history.bin", "index.json"]


def test_merging_by_repeating_gives_the_same_ride(tmp_path):
    one = str(tmp_path / "one")
    two = str(tmp_path / "two")
    for root in (one, two):
        cut(root, T0, 200)
        cut(root, T0 + 300, 250, lap_at=100)
        whole(root, T0 + 700, 150)
    ids = sorted(n[:-4] for n in names(one) if n.endswith(".fit"))
    assert merge.Merge(one, ids).run() == ids[0] + "-1"
    first = merge.Merge(two, ids[:2]).run()
    assert first == ids[0] + "-1"
    second = merge.Merge(two, [first, ids[2]]).run()
    assert second == ids[0] + "-2"                   # a new id every time
    a, _ = check_totals(path(one, ids[0] + "-1"))
    b, _ = check_totals(path(two, second))
    assert a[18] == b[18] and a[19] == b[19] and a[20] == b[20] and a[21] == b[21]


# ---- a file opened again mid-ride (a storage fault) ----------------------------------------

def _faults(monkeypatch):
    sf = StorageFaults()
    for mod in (fit, recorder, compat):
        monkeypatch.setattr(mod, "open", sf.open, raising=False)
    return sf


def reopened(root, monkeypatch, seconds=400, fail_at=100, back_at=200, lap_at=None):
    """A ride whose storage failed from fail_at to back_at: its first file
    is given up and repaired at the next start, a second one is opened and
    saved with whole-ride totals and a save note. -> (first id, second id, ride)."""
    monkeypatch.setattr(recorder, "MAX_PENDING", 2000)
    sf = _faults(monkeypatch)
    clk, tel, r, rec = _ride(root, T0)
    r.start()
    for i in range(seconds):
        if i == fail_at:
            sf.full = True
        if i == back_at:
            sf.full = False
        if lap_at is not None and i == lap_at:
            r.lap()
        _tick(clk, tel, r, i)
    r.stop()
    assert rec.reopens >= 1 and rec.result.state == recorder.SAVE_PARTIAL
    b = os.path.basename(rec.last_path)[:-4]
    done = recorder.recover(root)
    assert len(done) == 1
    return os.path.basename(done[0])[:-4], b, r


def test_reopened_file_and_its_first_part(tmp_path, monkeypatch):
    root = str(tmp_path)
    a, b, r = reopened(root, monkeypatch)
    ia = merge.part_info(root, a)
    ib = merge.part_info(root, b)
    assert ib["early"] and not ia["early"] and merge.linked(ia, ib) and not merge.linked(ib, ia)
    pb = path(root, b)
    assert history.tail_summary(pb, b)["gaps"]                 # the part says it is one
    nb = fit.check(pb)[0]
    na = fit.check(path(root, a))[0]
    assert na + nb < 400                                       # seconds without a file
    whole_dist = history.tail_summary(pb, b)["dist"]
    m = merge.Merge(root, [a, b])
    assert m.run() == a + "-1"
    p = path(root, m.id)
    assert fit.check(p) == (na + nb, 1)
    by, _ = check_totals(p)
    # the second file carried on the ride's distance: nothing is added to it,
    # and the merged distance is the whole ride's
    hs = history.tail_summary(p, m.id)
    assert abs(hs["dist"] - whole_dist) <= 1 and abs(hs["dist"] - r.total.dist_mm // 1000) <= 1
    assert hs["timer"] == na + nb and hs["elapsed"] >= 399 and not hs["gaps"]
    # the lap that began in the first file is written again for the second
    # file's stretch: the laps add up to the records, not to more
    laps = by[19]
    assert len(laps) == 2 and laps[1][2] >= fit.ts(T0) + 200
    assert laps[0][8] == na * 1000 and laps[1][8] == nb * 1000
    # ascent and calories: the ride's own, split between the two laps
    assert abs(by[18][0][22] - int(r.total.ascent + 0.5)) <= 1
    assert abs(by[18][0][11] - int(r.total.kcal() + 0.5)) <= 1
    ev = timer_events(by)
    assert [e[1] for e in ev] == [0, 4, 0, 4] and ev[2][0] - ev[1][0] >= 90


def test_save_note_is_not_carried_into_the_merged_file(tmp_path, monkeypatch):
    root = str(tmp_path)
    a, b, _ = reopened(root, monkeypatch, lap_at=300)
    with open(path(root, b), "rb") as f:
        assert fit.save_note(f.read()[-2048:]) is not None
    assert merge.Merge(root, [a, b]).run()
    by, _ = decode(path(root, a + "-1"))
    assert fit.MESG_SAVE_NOTE not in by
    assert not [g for g in by if g >= 0xFF00]
    for f in fitdecode_frames(path(root, a + "-1")):
        assert not f.name.startswith("unknown")


# ---- different definitions, developer fields, no session -----------------------------------

SLIM = Mesg(20, ((253, 4, UINT32), (5, 4, UINT32), (6, 2, UINT16), (3, 1, UINT8)))


def slim_part(root, utc, seconds):
    """A whole FIT file whose records use another definition under the
    recorder's local number, without lap, session or activity."""
    rid = recorder.ride_name(utc)[:-4]
    w = fit.Writer(path(root, rid))
    recorder.write_header_messages(w, utc, profile.Profile({}))
    w.write(recorder.L_EVENT, recorder.EVENT, (fit.ts(utc), 0, 0, 0, 0))
    for i in range(seconds):
        w.write(recorder.L_RECORD, SLIM, (fit.ts(utc + 1 + i), 800 * (i + 1), 8000, 120 + i % 5))
    w.close()
    return rid


def test_parts_with_different_record_definitions(tmp_path):
    root = str(tmp_path)
    a = whole(root, T0, 120)
    b = slim_part(root, T0 + 200, 60)
    c = whole(root, T0 + 300, 80)
    m = merge.Merge(root, [a, b, c])
    assert m.run() == a + "-1"
    p = path(root, m.id)
    assert fit.check(p) == (260, 1)
    by, order = check_totals(p)
    recs = by[20]
    assert recs[119].get(7) is not None and 7 not in recs[120] and recs[180].get(7) is not None
    assert [r[3] for r in recs[120:180]] == [120 + i % 5 for i in range(60)]
    # the slim part had no lap and no stop: both are written at its join
    assert [e[1] for e in timer_events(by)] == [0, 4, 0, 4, 0, 4]
    assert len(by[19]) == 3 and by[19][1][8] == 60000
    frames = fitdecode_frames(p)
    assert [f.name for f in frames].count("record") == 260


def dev_part(root, utc, seconds):
    """A FIT file whose records carry a developer field (uint16 "sweets")."""
    rid = recorder.ride_name(utc)[:-4]
    body = bytearray()

    def put(local, mesg, values, tail=b"", dev=b""):
        body.append((0x60 if dev else 0x40) | local)
        body.extend(mesg.definition)
        body.extend(dev)
        body.append(local)
        body.extend(mesg.pack(values))
        body.extend(tail)

    put(0, recorder.FILE_ID, (4, 255, 706, None, fit.ts(utc), "C706 MP OSS"))
    put(1, Mesg(207, ((3, 1, UINT8), (2, 2, UINT16))), (0, 255))
    put(2, Mesg(206, ((0, 1, UINT8), (1, 1, UINT8), (2, 1, UINT8), (3, 16, STRING),
                      (8, 8, STRING))), (0, 0, 0x84, "sweets", "n"))
    put(3, recorder.EVENT, (fit.ts(utc), 0, 0, 0, 0))
    rec = Mesg(20, ((253, 4, UINT32), (5, 4, UINT32), (6, 2, UINT16), (7, 2, UINT16)))
    put(6, rec, (fit.ts(utc + 1), 800, 8000, 150), struct.pack("<H", 1000),
        bytes((1, 0, 2, 0)))
    for i in range(1, seconds):
        body.append(6)
        body.extend(rec.pack((fit.ts(utc + 1 + i), 800 * (i + 1), 8000, 150 + i)))
        body.extend(struct.pack("<H", 1000 + i))
    with open(path(root, rid), "wb") as f:
        f.write(fit.header(len(body)))
        f.write(body)
        f.write(struct.pack("<H", fit.crc16(0, body)))
    return rid


def test_developer_fields_pass_through(tmp_path):
    root = str(tmp_path)
    a = whole(root, T0, 100)
    b = dev_part(root, T0 + 200, 50)
    assert fit.check(path(root, b)) == (50, 0)        # the reader accepts developer fields
    c = whole(root, T0 + 300, 70)
    m = merge.Merge(root, [a, b, c])
    assert m.run() == a + "-1"
    p = path(root, m.id)
    assert fit.check(p) == (220, 1)
    by, _ = check_totals(p)
    assert len(by[206]) == 1 and len(by[207]) == 1
    frames = fitdecode_frames(p)
    recs = [f for f in frames if f.name == "record"]
    assert len(recs) == 220
    sweets = [f.get_value("sweets") for f in recs[100:150]]
    assert sweets == list(range(1000, 1050))
    assert not recs[99].has_field("sweets") and not recs[150].has_field("sweets")
    assert recs[150].get_value("power") is not None      # the definition is back


def test_part_without_a_session(tmp_path):
    root = str(tmp_path)
    a = cut(root, T0, 300, lap_at=120, repair=False)
    assert history.tail_summary(path(root, a), a) is None
    b = whole(root, T0 + 400, 200)
    info = merge.part_info(root, a)
    assert info["first"] == T0 and info["last"] is None
    m = merge.Merge(root, [a, b])
    assert m.run() == a + "-1"
    p = path(root, m.id)
    assert fit.check(p) == (500, 1)
    by, _ = check_totals(p)
    assert len(by[19]) == 3 and by[19][1][24] == 7        # the open lap is closed at the join
    assert [e[1] for e in timer_events(by)] == [0, 4, 0, 4]


def test_ride_without_power(tmp_path):
    root = str(tmp_path)
    a = whole(root, T0, 200, power=False)
    b = whole(root, T0 + 300, 200, power=False)
    assert merge.Merge(root, [a, b]).run()
    by, _ = check_totals(path(root, a + "-1"))
    assert by[18][0][11] > 0                               # calories from the laps (heart rate)


# ---- the guards ------------------------------------------------------------------------------

def _unchanged(root, before):
    assert names(root) == before


def test_overlapping_rides_are_refused(tmp_path):
    root = str(tmp_path)
    a = whole(root, T0, 300)
    b = whole(root, T0 + 100, 300)                         # starts before the first ends
    before = names(root)
    m = merge.Merge(root, [a, b])
    assert m.run() is None
    assert m.state == "failed" and m.error == "These rides overlap in time"
    _unchanged(root, before)


def test_refused_inputs(tmp_path):
    root = str(tmp_path)
    a = whole(root, T0, 60)
    b = whole(root, T0 + 100, 60)
    before = names(root)
    for ids, text in (([a], "Two rides are needed"), ([a, a], "Not a ride: " + a),
                      ([a, "../x"], "Not a ride: ../x"),
                      ([a, "20200101-000000"], "20200101-000000.fit cannot be read")):
        m = merge.Merge(root, ids)
        assert m.run() is None and m.error == text, ids
    with open(path(root, b) + ".part", "wb") as f:
        f.write(b"x")
    m = merge.Merge(root, [a, b])
    assert m.run() is None and m.error == b + " is still being recorded"
    os.remove(path(root, b) + ".part")
    _unchanged(root, before)


def test_damaged_part_is_refused_and_nothing_changes(tmp_path):
    root = str(tmp_path)
    a = whole(root, T0, 300)
    b = whole(root, T0 + 400, 300)
    with open(path(root, b), "r+b") as f:
        f.seek(3000)
        f.write(b"\x55")
    before = names(root)
    m = merge.Merge(root, [a, b])
    assert m.run() is None
    assert m.state == "failed" and m.error == b + ".fit is damaged"
    _unchanged(root, before)
    assert fit.check(path(root, a)) == (300, 1)


def test_no_free_space_is_said_before_anything_is_written(tmp_path, monkeypatch):
    root = str(tmp_path)
    a = whole(root, T0, 60)
    b = whole(root, T0 + 100, 60)
    monkeypatch.setattr(merge, "free_bytes", lambda r: 1000)
    before = names(root)
    m = merge.Merge(root, [a, b])
    assert m.run() is None and m.error == "Not enough free storage: 1 MB needed"
    _unchanged(root, before)


def test_write_error_leaves_the_parts(tmp_path, monkeypatch):
    root = str(tmp_path)
    a = whole(root, T0, 300)
    b = whole(root, T0 + 400, 300)
    before = names(root)
    sf = StorageFaults()
    monkeypatch.setattr(merge, "open", sf.open, raising=False)
    m = merge.Merge(root, [a, b])
    for _ in range(6):
        assert m.step()
    sf.full = True
    while m.step():
        pass
    assert m.state == "failed" and m.error.startswith("Storage error")
    _unchanged(root, before)


def test_cancel_removes_the_copy(tmp_path):
    root = str(tmp_path)
    a = whole(root, T0, 300)
    b = whole(root, T0 + 400, 300)
    before = names(root)
    m = merge.Merge(root, [a, b])
    for _ in range(8):
        m.step()
    assert a + "-1.fit.mrg" in names(root)
    assert m.cancel() and m.state == "failed" and m.error == "Cancelled"
    _unchanged(root, before)
    assert not m.step()


def test_a_merged_file_that_does_not_read_back_is_not_swapped_in(tmp_path, monkeypatch):
    root = str(tmp_path)
    a = whole(root, T0, 300)
    b = whole(root, T0 + 400, 300)
    before = names(root)
    m = merge.Merge(root, [a, b])
    while m.phase < merge.CHECK:
        m.step()
    m.chk.close()
    with open(m.tmp, "r+b") as f:                           # a bit flips on the medium
        f.seek(5000)
        f.write(b"\xaa")
    m.chk = fit.Check(m.tmp)
    while m.step():
        pass
    assert m.state == "failed" and m.error.startswith("The merged file did not read back")
    _unchanged(root, before)


# ---- power cuts ------------------------------------------------------------------------------

class Cut(BaseException):
    """The supply goes: nothing after this runs."""


def _cut_after(monkeypatch, name, n):
    """compat.<name> as seen by the merge raises Cut on its n-th call (the
    call itself is not made); n == 0: the call is made, then Cut."""
    real = getattr(compat, name)
    calls = [0]

    def fn(*a):
        calls[0] += 1
        if n and calls[0] == n:
            raise Cut()
        r = real(*a)
        if not n:
            raise Cut()
        return r

    monkeypatch.setattr(compat, name, fn)
    return real


def _start(root):
    """What the next start does before anything else (c706.main.sweep_rides)."""
    from c706 import main
    main.sweep_rides(root)


def _two(tmp_path):
    root = str(tmp_path)
    a = whole(root, T0, 300, lap_at=100)
    b = whole(root, T0 + 400, 300)
    h = history.History(root)
    h.hold()
    h.catch_up(5000)
    h.unhold()
    return root, a, b


def _one_ride(root, rid):
    assert [n for n in names(root) if n.endswith(".fit") or ".fit." in n] == [rid + ".fit"]
    assert merge.JOURNAL not in names(root)
    assert fit.check(path(root, rid)) == (600, 1)
    h = history.History(root)
    h.hold()
    h.catch_up(5000)
    assert h.count() == 1 and h.get(0)["id"] == rid and h.get(0)["timer"] == 600
    h.unhold()


def _both_parts(root, a, b):
    assert [n for n in names(root) if n.endswith(".fit") or ".fit." in n] == [a + ".fit",
                                                                              b + ".fit"]
    assert merge.JOURNAL not in names(root)
    assert fit.check(path(root, a)) == (300, 1) and fit.check(path(root, b)) == (300, 1)


def test_power_cut_while_copying(tmp_path):
    root, a, b = _two(tmp_path)
    m = merge.Merge(root, [a, b])
    for _ in range(12):
        m.step()
    assert a + "-1.fit.mrg" in names(root)
    m._close()                                               # the handles die with the supply
    _start(root)
    _both_parts(root, a, b)


def test_power_cut_before_the_journal_is_in_place(tmp_path, monkeypatch):
    root, a, b = _two(tmp_path)
    m = merge.Merge(root, [a, b])
    while m.phase < merge.SWAP:
        m.step()
    real = _cut_after(monkeypatch, "rename", 1)              # the journal's own rename
    with pytest.raises(Cut):
        m.step()
    monkeypatch.setattr(compat, "rename", real)
    assert merge.JOURNAL + ".tmp" in names(root)
    _start(root)
    _both_parts(root, a, b)
    assert merge.JOURNAL + ".tmp" not in names(root)


def test_power_cut_after_the_journal(tmp_path, monkeypatch):
    root, a, b = _two(tmp_path)
    m = merge.Merge(root, [a, b])
    while m.phase < merge.SWAP:
        m.step()
    real = _cut_after(monkeypatch, "rename", 2)              # the merged file's rename
    with pytest.raises(Cut):
        m.step()
    monkeypatch.setattr(compat, "rename", real)
    assert merge.JOURNAL in names(root) and a + "-1.fit.mrg" in names(root)
    _start(root)
    _one_ride(root, a + "-1")


def test_power_cut_after_the_rename(tmp_path, monkeypatch):
    root, a, b = _two(tmp_path)
    m = merge.Merge(root, [a, b])
    while m.phase < merge.SWAP:
        m.step()
    real = _cut_after(monkeypatch, "remove", 1)              # before the first part goes
    with pytest.raises(Cut):
        m.step()
    monkeypatch.setattr(compat, "remove", real)
    assert {a + ".fit", b + ".fit", a + "-1.fit", merge.JOURNAL} <= set(names(root))
    _start(root)
    _one_ride(root, a + "-1")


def test_power_cut_between_the_parts(tmp_path, monkeypatch):
    root, a, b = _two(tmp_path)
    m = merge.Merge(root, [a, b])
    while m.phase < merge.SWAP:
        m.step()
    real = _cut_after(monkeypatch, "remove", 2)              # one part gone, one left
    with pytest.raises(Cut):
        m.step()
    monkeypatch.setattr(compat, "remove", real)
    assert a + ".fit" not in names(root) and b + ".fit" in names(root)
    _start(root)
    _one_ride(root, a + "-1")


def test_power_cut_before_the_journal_is_removed(tmp_path, monkeypatch):
    root, a, b = _two(tmp_path)
    m = merge.Merge(root, [a, b])
    while m.phase < merge.SWAP:
        m.step()
    real = _cut_after(monkeypatch, "remove", 3)              # the journal's removal
    with pytest.raises(Cut):
        m.step()
    monkeypatch.setattr(compat, "remove", real)
    assert merge.JOURNAL in names(root)
    assert merge.recover(root) == (a + "-1", [a, b])
    _one_ride(root, a + "-1")
    assert merge.recover(root) is None                       # once


@pytest.mark.parametrize("which", [0, 1])
def test_finished_part_shorter_than_its_header_says_is_refused(tmp_path, which):
    """fable review 261230 ride-8: a finished part whose end is gone (the
    file is shorter than the size in its header) merged as far as it went,
    962 of 1,200 records, without a notice. Decision 143: a damaged part
    stops the merge."""
    root = str(tmp_path)
    ids = [whole(root, T0, 1200), whole(root, T0 + 1300, 300)]
    bad = ids[which]
    size = os.path.getsize(path(root, bad))
    with open(path(root, bad), "r+b") as f:
        f.truncate(size * 4 // 5)
    before = names(root)
    assert merge.part_info(root, bad)["short"]
    assert not merge.part_info(root, ids[1 - which])["short"]
    m = merge.Merge(root, ids)
    assert m.run() is None
    assert m.state == "failed" and m.error == bad + ".fit is damaged"
    _unchanged(root, before)
    # a part that loses its end during the merge is refused as well
    with pytest.raises(merge.MergeError):
        merge._Part(path(root, bad), bad)


def test_journal_without_a_good_merged_file_keeps_the_parts(tmp_path, monkeypatch):
    root, a, b = _two(tmp_path)
    m = merge.Merge(root, [a, b])
    while m.phase < merge.SWAP:
        m.step()
    real = _cut_after(monkeypatch, "rename", 2)
    with pytest.raises(Cut):
        m.step()
    monkeypatch.setattr(compat, "rename", real)
    with open(m.tmp, "r+b") as f:                            # the copy is torn after all
        f.truncate(4000)
    _start(root)
    _both_parts(root, a, b)


def test_bad_journal_is_dropped(tmp_path):
    root, a, b = _two(tmp_path)
    for text in ("{", json.dumps({"v": 1, "id": "../x", "parts": [a, b]}),
                 json.dumps({"v": 1, "id": a + "-1", "parts": [a]}),
                 json.dumps({"v": 1, "id": a + "-1", "parts": [a, b], "records": 600})):
        with open(os.path.join(rides_dir(root), merge.JOURNAL), "w") as f:
            f.write(text)
        assert merge.recover(root) is None
        _both_parts(root, a, b)


def test_rename_error_in_the_swap_is_finished_at_the_next_start(tmp_path, monkeypatch):
    root, a, b = _two(tmp_path)
    m = merge.Merge(root, [a, b])
    while m.phase < merge.SWAP:
        m.step()
    real = compat.rename
    calls = [0]

    def rename(src, dst):
        calls[0] += 1
        if calls[0] == 2:
            raise OSError(5)
        return real(src, dst)

    monkeypatch.setattr(compat, "rename", rename)
    assert not m.step()
    assert m.state == "pending" and m.error.startswith("Storage error")
    monkeypatch.setattr(compat, "rename", real)
    assert {a + ".fit", b + ".fit"} <= set(names(root))      # nothing was removed
    _start(root)
    _one_ride(root, a + "-1")


# ---- bookkeeping ---------------------------------------------------------------------------

def test_history_and_totals_after_a_merge(tmp_path):
    root = str(tmp_path)
    a = cut(root, T0, 600)
    b = whole(root, T0 + 900, 400)
    other = whole(root, T0 - 86400, 500)                     # the day before: untouched
    h = history.History(root)
    h.hold()
    h.catch_up(5000)
    assert h.count() == 3
    sa = h.find(a)
    sa["route"] = "Example loop"
    h.add(sa)
    week = dict((t[0], t[1:]) for t in h.totals(T0 + 3600, 0))["week"]
    assert week[0] == 3
    m = merge.Merge(root, [a, b], h)
    assert m.run() == a + "-1"
    assert h.count() == 2 and h.find(a) is None and h.find(b) is None
    s = h.find(m.id)
    assert s["timer"] == 1000 and s["elapsed"] == 1300 and s["route"] == "Example loop"
    assert s["size"] == os.path.getsize(path(root, m.id)) and not s["gaps"]
    week2 = dict((t[0], t[1:]) for t in h.totals(T0 + 3600, 0))["week"]
    # one ride less, and nothing counted twice: distance, moving time, ascent
    assert week2[0] == 2
    assert abs(week2[1] - week[1]) <= 2 and week2[2] == week[2] and abs(week2[3] - week[3]) <= 2
    assert h.neighbours(m.id)[0]["id"] == other and h.neighbours(m.id)[1] is None
    h.unhold()
    # a fresh load from the files agrees (the catalog is a cache)
    os.remove(os.path.join(rides_dir(root), history.CATALOG))
    h2 = history.History(root)
    h2.hold()
    h2.catch_up(5000)
    assert h2.count() == 2 and h2.find(m.id)["timer"] == 1000
    assert dict((t[0], t[1:]) for t in h2.totals(T0 + 3600, 0))["week"][1:] == week2[1:]
    h2.unhold()


def test_graph_sidecars_of_the_parts_go(tmp_path):
    root = str(tmp_path)
    a = cut(root, T0, 300)
    b = whole(root, T0 + 400, 300)
    for rid in (a, b):
        size = os.path.getsize(path(root, rid))
        ser = series.build_all(path(root, rid), rid, size, 300, 2400)
        assert series.save(root, rid, ser)
    gdir = os.path.join(root, series.GRAPHS_DIR)
    assert sorted(os.listdir(gdir)) == [a + ".c7g", b + ".c7g"]
    series.GRAPHS.want(root, {"id": a, "size": os.path.getsize(path(root, a))})
    m = merge.Merge(root, [a, b])
    assert m.run()
    assert os.listdir(gdir) == [] and series.GRAPHS.key is None
    # the merged ride's graphs are built from its own file
    s = history.tail_summary(path(root, m.id), m.id)
    ser = series.build_all(path(root, m.id), m.id, s["size"], s["timer"], s["dist"])
    assert ser.records == 600 and ser.n == 600


def test_link_index_holds_one_unsynced_ride_that_names_its_parts(tmp_path):
    import asyncio
    root = str(tmp_path)
    a = cut(root, T0, 300)
    b = whole(root, T0 + 400, 300)
    st = link_store.RideStore(root)
    asyncio.run(st.ack(a))
    asyncio.run(st.ack(b))
    assert st.counts() == (2, 0)
    m = merge.Merge(root, [a, b], None, st)
    assert m.run() == a + "-1"
    rows, nxt = st.rows()
    assert nxt is None and len(rows) == 1
    assert rows[0]["id"] == m.id and rows[0]["synced"] is False and rows[0]["parts"] == [a, b]
    assert rows[0]["dur"] == 700 and "gaps" not in rows[0]
    assert st.counts() == (1, 1)
    # a store that reads the index again sees the same; the parts are gone
    st2 = link_store.RideStore(root)
    assert st2.rows()[0] == rows and st2.synced_ids() == set()
    asyncio.run(st2.ack(m.id))
    assert st2.rows()[0][0]["synced"] and st2.rows()[0][0]["parts"] == [a, b]


def test_new_id_skips_names_in_use_and_ids_the_index_knows(tmp_path):
    root = str(tmp_path)
    a = whole(root, T0, 60)
    whole(root, T0, 60)                                      # the same second: <a>-1
    assert merge.new_id(root, a) == a + "-2"
    assert merge.new_id(root, a, {a + "-2": {}}) == a + "-3"
    assert merge.new_id(root, a + "-1") == a + "-2"


# ---- memory ----------------------------------------------------------------------------------

def _peak(root, ids):
    m = merge.Merge(root, ids)
    tracemalloc.start()
    while m.step():
        pass
    peak = tracemalloc.get_traced_memory()[1]
    tracemalloc.stop()
    assert m.state == "done"
    return peak


def test_memory_does_not_grow_with_the_ride(tmp_path):
    short = str(tmp_path / "short")
    long_ = str(tmp_path / "long")
    ids_s = [cut(short, T0, 300), whole(short, T0 + 400, 300)]
    ids_l = [cut(long_, T0, 6000), whole(long_, T0 + 7000, 6000)]
    ps = _peak(short, ids_s)
    pl = _peak(long_, ids_l)
    assert os.path.getsize(path(long_, ids_l[0] + "-1")) > 300000
    # 20 times the records, the same RAM. (The absolute figure here is
    # CPython's two file buffers; tests/mpy/test_merge_flow.py measures the
    # heap on the MicroPython unix port.)
    assert pl < ps + 16384


# ---- merging by repeating, one merge at a time (review of the first version) -----------------

def faulted(root, monkeypatch, utc, windows, seconds=600, lap_at=None):
    """A ride whose storage fails in each of `windows` [(from, to)]: every
    file but the last is given up and repaired at the next start. ->
    (ids oldest first, ride)."""
    monkeypatch.setattr(recorder, "MAX_PENDING", 2000)
    sf = _faults(monkeypatch)
    clk, tel, r, rec = _ride(root, utc)
    r.start()
    for i in range(seconds):
        sf.full = False
        for a, b in windows:
            if a <= i < b:
                sf.full = True
        if lap_at is not None and i == lap_at:
            r.lap()
        _tick(clk, tel, r, i)
    r.stop()
    last = os.path.basename(rec.last_path)[:-4]
    monkeypatch.undo()
    done = sorted(os.path.basename(p)[:-4] for p in recorder.recover(root))
    return done + [last], r


def _figures(p):
    by, _ = check_totals(p)
    s = by[18][0]
    return (s[9], s[11], s[22], s[8], [(m[11], m[21], m[8]) for m in by[19]])


def test_one_lap_across_three_files_by_repeating(tmp_path, monkeypatch):
    """Two storage faults and no lap pressed: the lap's calories and ascent
    are split over three pieces, the same in one go and by repeating."""
    one = str(tmp_path / "one")
    two = str(tmp_path / "two")
    ids, r = faulted(one, monkeypatch, T0, [(100, 200), (300, 400)])
    assert len(ids) == 3
    m = merge.Merge(one, ids)
    assert m.run()
    a = _figures(path(one, m.id))
    assert abs(a[1] - int(r.total.kcal() + 0.5)) <= 1 and abs(a[2] - int(r.total.ascent + 0.5)) <= 1
    assert abs(a[0] - r.total.dist_mm // 10) <= 1
    ids, _ = faulted(two, monkeypatch, T0, [(100, 200), (300, 400)])
    first = merge.Merge(two, ids[:2]).run()
    second = merge.Merge(two, [first, ids[2]]).run()
    assert _figures(path(two, second)) == a


def test_ride_after_another_then_its_second_file_by_repeating(tmp_path, monkeypatch):
    """A cut-off ride, then a ride from zero whose file was opened again:
    the second ride's distance is added once, whatever the order."""
    def build(root):
        a = cut(root, T0, 300)
        (b1, b2), r = faulted(root, monkeypatch, T0 + 600, [(100, 200)], 400)
        da = decode(path(root, a))[0][20][-1][5]
        return a, b1, b2, da + r.total.dist_mm // 10

    r1 = str(tmp_path / "1")
    a, b1, b2, true = build(r1)
    m = merge.Merge(r1, [a, b1, b2])
    assert m.run()
    assert abs(_figures(path(r1, m.id))[0] - true) <= 2
    r2 = str(tmp_path / "2")
    a, b1, b2, true = build(r2)
    first = merge.Merge(r2, [a, b1]).run()
    second = merge.Merge(r2, [first, b2]).run()
    assert abs(_figures(path(r2, second))[0] - true) <= 2
    r3 = str(tmp_path / "3")
    a, b1, b2, true = build(r3)
    first = merge.Merge(r3, [b1, b2]).run()
    second = merge.Merge(r3, [a, first]).run()
    assert abs(_figures(path(r3, second))[0] - true) <= 2


def test_lap_that_ended_where_the_fault_began_is_not_taken_off(tmp_path, monkeypatch):
    """The earlier file ends on a lap message: the next file's first lap is
    another lap, and keeps its own calories and ascent."""
    root = str(tmp_path)
    a, b, r = reopened(root, monkeypatch, lap_at=95, fail_at=100)
    m = merge.Merge(root, [a, b])
    assert m.run()
    f = _figures(path(root, m.id))
    assert abs(f[1] - int(r.total.kcal() + 0.5)) <= 1 and abs(f[2] - int(r.total.ascent + 0.5)) <= 1


def test_merged_ids_are_not_used_again_and_parts_are_handed_on(tmp_path):
    import asyncio
    root = str(tmp_path)
    a = whole(root, T0, 60)
    b = whole(root, T0 + 100, 60)
    c = whole(root, T0 + 200, 60)
    d = whole(root, T0 + 300, 60)
    st = link_store.RideStore(root)
    m1 = merge.Merge(root, [a, b], None, st).run()
    asyncio.run(st.ack(m1))
    m2 = merge.Merge(root, [m1, c], None, st).run()
    m3 = merge.Merge(root, [m2, d], None, st).run()
    assert (m1, m2, m3) == (a + "-1", a + "-2", a + "-3")
    rows = st.rows()[0]
    assert len(rows) == 1 and rows[0]["id"] == m3 and not rows[0]["synced"]
    assert rows[0]["parts"] == [a, b, m1, c, m2, d]           # every ride it stands for
    # without the index (it is a cache) the -N still goes up
    root2 = str(tmp_path / "2")
    a = whole(root2, T0, 60)
    b = whole(root2, T0 + 100, 60)
    c = whole(root2, T0 + 200, 60)
    m1 = merge.Merge(root2, [a, b]).run()
    os.remove(os.path.join(rides_dir(root2), link_store.INDEX))
    m2 = merge.Merge(root2, [m1, c]).run()
    os.remove(os.path.join(rides_dir(root2), link_store.INDEX))
    d = whole(root2, T0 + 300, 60)
    assert merge.Merge(root2, [m2, d]).run() == a + "-3"


def test_settling_twice_keeps_the_synced_flag(tmp_path):
    import asyncio
    root = str(tmp_path)
    a = whole(root, T0, 60)
    b = whole(root, T0 + 100, 60)
    st = link_store.RideStore(root)
    m = merge.Merge(root, [a, b], None, st).run()
    asyncio.run(st.ack(m))
    merge.settle(root, m, [a, b], None, None, st)             # the bookkeeping repeated
    assert st.synced(m) and st.rows()[0][0]["parts"] == [a, b]


def test_later_merge_finishes_an_earlier_one_first(tmp_path, monkeypatch):
    """A part of merge 1 cannot be removed: its journal stays. Merge 2 does
    not write over it: it finishes merge 1 first."""
    root = str(tmp_path)
    a = whole(root, T0, 60)
    b = whole(root, T0 + 100, 60)
    c = whole(root, T0 + 5000, 60)
    d = whole(root, T0 + 5100, 60)
    real = compat.remove
    monkeypatch.setattr(compat, "remove",
                        lambda p: False if p.endswith(b + ".fit") else real(p))
    m1 = merge.Merge(root, [a, b])
    assert m1.run() and m1.left_over == 1 and merge.JOURNAL in names(root)
    m2 = merge.Merge(root, [c, d])
    assert m2.run() is None                                   # still cannot be removed
    assert m2.error == "An earlier merge is not finished: restart the unit"
    assert {c + ".fit", d + ".fit", merge.JOURNAL} <= set(names(root))
    monkeypatch.undo()
    m2 = merge.Merge(root, [c, d])
    assert m2.run() == c + "-1"
    assert [n for n in names(root) if ".fit" in n] == [a + "-1.fit", c + "-1.fit"]
    assert merge.JOURNAL not in names(root)
    h = history.History(root)
    h.hold()
    h.catch_up(5000)
    assert h.count() == 2 and sum(h.get(k)["timer"] for k in range(2)) == 240
    h.unhold()


def test_swap_is_refused_when_a_part_changed_meanwhile(tmp_path):
    root = str(tmp_path)
    a = whole(root, T0, 300)
    b = whole(root, T0 + 400, 300)
    m = merge.Merge(root, [a, b])
    while m.phase < merge.SWAP:
        m.step()
    os.remove(path(root, b))                                 # deleted while the merge ran
    assert not m.step()
    assert m.state == "failed" and m.error == "A ride changed during the merge"
    assert [n for n in names(root) if ".fit" in n] == [a + ".fit"]
    assert merge.JOURNAL not in names(root)


def test_failed_last_write_closes_the_copy_before_it_is_removed(tmp_path, monkeypatch):
    import builtins
    root = str(tmp_path)
    a = whole(root, T0, 300)
    b = whole(root, T0 + 400, 300)
    state = {"full": False, "open": 0, "removed_open": False}

    class F:
        def __init__(self, f):
            self._f = f
            state["open"] += 1

        def write(self, data):
            if state["full"]:
                raise OSError(28)
            return self._f.write(data)

        def close(self):
            state["open"] -= 1
            return self._f.close()

        def __getattr__(self, name):
            return getattr(self._f, name)

    def op(p, mode="r", *rest):
        f = builtins.open(p, mode, *rest)
        return F(f) if p.endswith(".mrg") and "w" in mode else f

    real = compat.remove

    def rm(p):
        if p.endswith(".mrg") and state["open"]:
            state["removed_open"] = True
        return real(p)

    monkeypatch.setattr(merge, "open", op, raising=False)
    monkeypatch.setattr(compat, "remove", rm)
    m = merge.Merge(root, [a, b])
    while m.phase < merge.FINISH:
        m.step()
    state["full"] = True
    while m.step():
        pass
    assert m.state == "failed" and m.error.startswith("Storage error")
    assert not state["removed_open"] and state["open"] == 0
    assert [n for n in names(root) if ".fit" in n] == [a + ".fit", b + ".fit"]


def test_power_cut_before_the_bookkeeping_keeps_parts_and_route(tmp_path, monkeypatch):
    root, a, b = _two(tmp_path)
    h = history.History(root)
    h.hold()
    s = h.find(a)
    s["route"] = "Example loop"
    h.add(s)
    h.unhold()
    m = merge.Merge(root, [a, b], h)
    while m.phase < merge.SWAP:
        m.step()

    def cut_now(*args, **kw):
        raise Cut()

    monkeypatch.setattr(merge, "settle", cut_now)            # the parts are gone, then the cut
    with pytest.raises(Cut):
        m.step()
    monkeypatch.undo()
    assert merge.JOURNAL in names(root)                      # still there: the next start settles
    assert merge.recover(root) == (a + "-1", [a, b])
    rows = link_store.RideStore(root).rows()[0]
    assert rows[0]["parts"] == [a, b]
    h2 = history.History(root)
    h2.hold()
    h2.catch_up(5000)
    assert h2.count() == 1 and h2.get(0)["route"] == "Example loop"
    h2.unhold()


def test_cut_off_part_damaged_in_the_middle_is_refused(tmp_path):
    root = str(tmp_path)
    a = cut(root, T0, 600, repair=False)
    b = whole(root, T0 + 700, 100)
    with open(path(root, a), "rb") as f:
        data = f.read()
    pos = []
    fit.scan(data, lambda g, d, off, fl: pos.append(off - 1), None, True)
    with open(path(root, a), "r+b") as f:
        f.seek(pos[60])
        f.write(b"\x0f")                                     # a local number never defined
    before = names(root)
    m = merge.Merge(root, [a, b])
    assert m.run() is None and m.error == a + ".fit is damaged"
    _unchanged(root, before)


def test_journal_that_names_another_ride_removes_nothing(tmp_path):
    root = str(tmp_path)
    a = whole(root, T0, 60)
    b = whole(root, T0 + 100, 60)
    c = whole(root, T0 + 9000, 30)
    for doc in ({"v": 1, "id": c, "parts": [a, b], "records": 120},
                {"v": 1, "id": c, "parts": [a, b], "records": 30,
                 "size": os.path.getsize(path(root, c)) + 1},
                {"v": 1, "id": c, "parts": [a, b], "records": 120,
                 "size": os.path.getsize(path(root, c))}):
        with open(os.path.join(rides_dir(root), merge.JOURNAL), "w") as f:
            f.write(json.dumps(doc))
        assert merge.recover(root) is None
        assert [n for n in names(root) if ".fit" in n] == [a + ".fit", b + ".fit", c + ".fit"]
        assert merge.JOURNAL not in names(root)
