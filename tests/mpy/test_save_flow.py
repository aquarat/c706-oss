# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for the save result (decision 261230-121500-120): run by
tests/test_build_mpunix.py under the unix port (plain asserts, no pytest).
The finished file is read back with fit.check there as on CPython, a damaged
one is refused, a ride whose storage failed for a while is "partial" with
its save note, and a discard leaves nothing."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")

import os  # noqa: E402

from c706 import compat  # noqa: E402
from c706.compat import ManualClock  # noqa: E402
from c706.link import store as link_store  # noqa: E402
from c706.record import fit, history, recorder  # noqa: E402
from c706.telemetry.profile import Profile  # noqa: E402
from c706.telemetry.ride import Ride  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402

WORK = "build/mpy-save"
T0 = 1798632000                       # 2026-12-30 12:00:00 UTC


def _clean(d):
    if not compat.isdir(d):
        return
    for n in os.listdir(d):
        p = d + "/" + n
        if compat.isdir(p):
            _clean(p)
        else:
            os.remove(p)
    os.rmdir(d)


class _Full:
    """open() for the recorder's modules that refuses writes while .full."""

    def __init__(self):
        self.full = False

    def open(self, path, mode="r"):
        if self.full and ("w" in mode or "a" in mode or "+" in mode):
            raise OSError(28)
        return open(path, mode)

    def install(self):
        fit.open = self.open
        recorder.open = self.open

    def remove(self):
        fit.open = open
        recorder.open = open


def _ride(root, t0=T0):
    clock = ManualClock(utc=t0, ticks=(1 << 30) - 4000)
    tel = Telemetry(clock)
    ride = Ride(tel, Profile({"tz_min": 0}))
    rec = recorder.Recorder(tel, ride, root)
    return clock, tel, ride, rec


def _tick(clock, tel, ride, t):
    tel.put("power", 180 + (t % 40))
    tel.put("hr", 130 + (t % 20))
    tel.put("speed", 8.0)
    tel.put("lat", 52.6 + t * 0.00007)
    tel.put("lon", -0.7)
    clock.advance(1000)
    ride.tick()


def test_whole_ride_reads_back_complete():
    root = WORK + "/whole"
    _clean(root)
    clock, tel, ride, rec = _ride(root)
    ride.start()
    for t in range(400):
        if t == 150:
            ride.lap()
        _tick(clock, tel, ride, t)
    ride.stop()
    res = rec.result
    assert res.state == recorder.SAVE_COMPLETE and res.records == 400 and res.seconds == 400
    assert fit.check(res.path) == (400, 1)
    assert fit.check(res.path, 50) == (400, 1)
    f = open(res.path, "rb")
    data = bytearray(f.read())
    f.close()
    assert fit.save_note(bytes(data[-2048:])) is None
    data[len(data) // 2] ^= 1
    f = open(res.path, "wb")
    f.write(data)
    f.close()
    try:
        fit.check(res.path)
        raise AssertionError("a wrong CRC passed")
    except ValueError as e:
        assert str(e) == "fit crc"
    f = open(res.path, "wb")
    f.write(data[:len(data) - 40])
    f.close()
    try:
        fit.check(res.path)
        raise AssertionError("a cut file passed")
    except ValueError as e:
        assert str(e) == "fit size"
    _clean(root)


def test_partial_ride_carries_its_note():
    root = WORK + "/gap"
    _clean(root)
    sf = _Full()
    sf.install()
    try:
        clock, tel, ride, rec = _ride(root)
        sf.full = True
        ride.start()
        for t in range(100):
            if t == 30:
                sf.full = False
            _tick(clock, tel, ride, t)
        ride.stop()
    finally:
        sf.remove()
    res = rec.result
    assert res.state == recorder.SAVE_PARTIAL and res.path is not None
    assert res.records == 40 and res.seconds == 100, (res.records, res.seconds)
    assert rec.write_errors > 0
    rid = res.path.rsplit("/", 1)[-1][:-4]
    s = history.tail_summary(res.path, rid)
    assert s["gaps"] is True and history.unpack(history.pack(s))["gaps"] is True
    rows, nxt = link_store.RideStore(root).rows()
    assert len(rows) == 1 and rows[0]["gaps"] is True
    _clean(root)


def test_failed_and_discarded_rides_leave_nothing():
    root = WORK + "/none"
    _clean(root)
    sf = _Full()
    sf.install()
    try:
        clock, tel, ride, rec = _ride(root)
        sf.full = True
        ride.start()
        for t in range(40):
            _tick(clock, tel, ride, t)
        ride.stop()
    finally:
        sf.remove()
    assert rec.result.state == recorder.SAVE_FAILED and rec.result.seconds == 40
    assert rec.last_path is None
    clock, tel, ride, rec = _ride(root, T0 + 3600)
    ride.start()
    for t in range(25):
        _tick(clock, tel, ride, t)
    rec.discard()
    ride.stop()
    assert rec.result.state == recorder.SAVE_DISCARDED and rec.result.part is None
    left = [n for n in os.listdir(root + "/" + recorder.RIDES_DIR)]
    assert left == [], left
    assert recorder.recover(root) == []
    _clean(root)


def test_message_that_cannot_be_packed_leaves_a_readable_file():
    # reliability review R5 / external review 02: one failed pack used to
    # shift every later message by a byte
    root = WORK + "/pack"
    _clean(root)
    clock, tel, ride, rec = _ride(root)
    real = recorder.RECORD.pack
    state = [0]

    def pack(values):
        state[0] += 1
        if state[0] == 9:
            raise MemoryError()
        return real(values)

    recorder.RECORD.pack = pack
    try:
        ride.start()
        for t in range(30):
            _tick(clock, tel, ride, t)
        ride.stop()
    finally:
        del recorder.RECORD.pack
    res = rec.result
    assert res.state == recorder.SAVE_PARTIAL and res.path is not None, res.state
    assert res.records == 29 and res.seconds == 30 and rec.write_errors == 1
    assert fit.check(res.path) == (29, 1)
    assert ride.listener_error is not None
    _clean(root)


def _stepped(root, urgent):
    clock, tel, ride, rec = _ride(root)
    ride.start()
    for t in range(400):
        if t == 60:
            clock.set_utc(clock.utc() + 3600)       # the clock was an hour slow
        if t == 200:
            ride.lap()
        _tick(clock, tel, ride, t)
    rec.urgent = urgent
    ride.stop()
    return clock, rec


def _record_times(path):
    ts = []
    f = open(path, "rb")
    data = f.read()
    f.close()
    fit.scan(data, lambda g, fl: ts.append(fl.get(253) + fit.EPOCH_UNIX) if g == 20 else None)
    return ts


def test_clock_correction_is_a_copy_that_reads_back():
    # decision 261230-124500-121 (external review 03, reliability review R1)
    root = WORK + "/shift"
    _clean(root)
    clock, rec = _stepped(root, False)
    res = rec.result
    assert res.state == recorder.SAVE_COMPLETE and res.shift == 0 and rec.retimed == 3600
    assert res.path.endswith("20261230-130000.fit"), res.path
    assert sorted(os.listdir(root + "/" + recorder.RIDES_DIR)) == ["20261230-130000.fit"]
    assert fit.check(res.path) == (400, 1)
    ts = _record_times(res.path)
    assert ts[0] == T0 + 3600 + 1 and ts[-1] == clock.utc() and len(ts) == 400
    s = history.tail_summary(res.path, "20261230-130000")
    assert s["start"] == T0 + 3600 and s["laps"] == 2, s
    _clean(root)


def test_correction_put_off_is_made_at_the_next_start():
    root = WORK + "/later"
    _clean(root)
    clock, rec = _stepped(root, True)
    res = rec.result
    assert res.state == recorder.SAVE_COMPLETE and res.path is None and res.shift == 3600
    names = sorted(os.listdir(root + "/" + recorder.RIDES_DIR))
    assert names == ["20261230-120000.fit.ckpt", "20261230-120000.fit.part"], names
    assert fit.check(res.part) == (400, 1)
    assert _record_times(res.part)[0] == T0 + 1                 # as written
    # a piece of a copy left by a power cut is swept away first
    f = open(root + "/" + recorder.RIDES_DIR + "/20261230-130000.fit.new", "wb")
    f.write(b"half")
    f.close()
    assert recorder.sweep(root) == 1
    done = recorder.recover(root)
    assert len(done) == 1 and done[0].endswith("20261230-130000.fit"), done
    assert sorted(os.listdir(root + "/" + recorder.RIDES_DIR)) == ["20261230-130000.fit"]
    assert fit.check(done[0]) == (400, 1)
    assert _record_times(done[0])[0] == T0 + 3600 + 1
    _clean(root)


def test_profile_numbers_that_are_not_finite_are_refused():
    # external review 08a, 25b: 1e999 in profile.json loads as inf; int(inf)
    # raised out of Profile.load and an infinite weight stopped the ride tick
    from c706.telemetry import profile as P
    path = WORK + "/profile.json"
    compat.makedirs(WORK)
    f = open(path, "w")
    f.write('{"version": 2, "weight_kg": 1e999, "max_hr": 1e999, "ftp": 250, '
            '"wheel_mm": -1e999, "hr_zones": [60, 70, 80, 90, 1e999], "tz_min": -300}')
    f.close()
    p = P.Profile.load(path)
    assert p.weight_kg == P.DEFAULTS["weight_kg"] and p.max_hr == P.DEFAULTS["max_hr"]
    assert p.wheel_mm == P.DEFAULTS["wheel_mm"] and p.hr_zones == P.DEFAULTS["hr_zones"]
    assert p.ftp == 250 and p.tz_min == -300
    nan = float("nan")
    q = P.Profile({"weight_kg": nan, "ftp": nan, "auto_pause_kmh": float("inf")})
    assert q.weight_kg == P.DEFAULTS["weight_kg"] and q.ftp == P.DEFAULTS["ftp"]
    assert q.auto_pause_kmh == P.DEFAULTS["auto_pause_kmh"]
    os.remove(path)
