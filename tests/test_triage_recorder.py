# SPDX-License-Identifier: GPL-3.0-or-later
"""Regression tests for confirmed findings of the external review, recorder
part (docs/reviews/261230-external-review-triage.md, findings 01, 02, 03, 21).

Every test states the wanted behaviour. Those of open findings are marked
xfail(strict=True): the suite stays green while the finding is open, and the
test turns into a failure ("XPASS(strict)") when a fix lands, so the marker is
then removed (decision 261230-110000-118). Tests without a mark belong to
findings that are fixed.
"""

import builtins
import errno
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

import test_ui_helpers as H  # noqa: E402
from c706 import compat  # noqa: E402
from c706.devices import gnss  # noqa: E402
from c706.hal.base import UtcClock  # noqa: E402
from c706.record import fit, history, recorder  # noqa: E402
from c706.telemetry import profile, ride, store  # noqa: E402

from sim import replay_check  # noqa: E402
from sim.replay_faults import StorageFaults  # noqa: E402

T0 = 1782028800                 # 2026-06-21 08:00:00 UTC
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))


def _ride(root, utc=T0):
    clk = compat.ManualClock(utc, (1 << 30) - 3000)
    tel = store.Telemetry(clk)
    r = ride.Ride(tel, profile.Profile({}))
    rec = recorder.Recorder(tel, r, root)
    return clk, tel, r, rec


def _tick(clk, tel, r, i, speed=8.0):
    tel.put("speed", speed)
    tel.put("lat", 52.6 + i * 8.0 / 111195.0)
    tel.put("lon", -0.7)
    tel.put("power", 200)
    tel.put("hr", 140)
    clk.advance(1000)
    r.tick()


def _faults(monkeypatch):
    sf = StorageFaults()
    for m in (fit, recorder, compat):
        monkeypatch.setattr(m, "open", sf.open, raising=False)
    return sf


def _lap_span_errors(d):
    """Per lap: (timestamp - start_time) - total_elapsed_time, in seconds."""
    out = []
    for lap in d["laps"]:
        span = (lap["timestamp"] - lap["start_time"]).total_seconds()
        out.append(span - lap["total_elapsed_time"])
    return out


# ---- 01: reopening the file --------------------------------------------------------------------

# finding 01a, fixed: the end-of-ride lap opened a new file when the ride had none, so a ride
# without one record ended with 'Ride saved' and its full totals. No file is opened by that lap
# now, and the save result is checked against the file (decision 261230-121500-120)
@pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")
def test_ride_without_a_record_is_not_called_saved(tmp_path, monkeypatch):
    sf = _faults(monkeypatch)
    app = H.make_app(tmp_path)
    sf.full = True                        # no space when the ride starts
    H.ride(app, 15)
    assert not app.recording_ok()         # the rider is told while riding
    sf.full = False                       # space is back at Save
    app.finish_ride(True)
    assert app.top().title == "Ride not saved"


# finding 01b, fixed in part: a file opened again after a failure reset the ride's failed-write
# count, so a ride that kept 40 of 100 s reported no error. The count now carries on, the save
# result is 'partial' and the file carries a save note; one ride identity across the files is
# still open (the owner's design choice)
def test_reopened_file_keeps_the_rides_error_count(tmp_path, monkeypatch):
    sf = _faults(monkeypatch)
    clk, tel, r, rec = _ride(str(tmp_path))
    sf.full = True
    r.start()
    for i in range(100):
        if i == 30:
            sf.full = False
        _tick(clk, tel, r, i)
    r.stop()
    d = replay_check.decode(rec.last_path)
    assert len(d["records"]) < 100 and d["session"]["total_timer_time"] == 100.0
    # "failed writes this ride" (Recorder.write_errors) or the summary's
    # partial flag has to say that part of the ride is missing
    s = history.tail_summary(rec.last_path, "ride")
    assert rec.write_errors > 0 or rec.lost or s["partial"]


# finding 01c, fixed for this case: after a file was given up, the file opened at the end-of-ride
# lap carried the whole ride's totals and the recovered first part was counted again in the
# history. No file is opened at that lap now. A file opened again mid-ride still carries whole-
# ride totals (the owner's design choice)
def test_ride_split_by_a_storage_fault_is_counted_once(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder, "MAX_PENDING", 2000)
    sf = _faults(monkeypatch)
    root = str(tmp_path)
    clk, tel, r, rec = _ride(root)
    r.start()
    for i in range(220):
        if i == 20:
            sf.full = True                # full until the rider saves
        _tick(clk, tel, r, i)
    assert rec.lost
    sf.full = False
    r.stop()
    recorder.recover(root)                # the next start finishes the first part
    h = history.History(root)
    h.hold()
    h.catch_up(5000)
    assert h.pending() == 0
    moving = dict((x[0], x[3]) for x in h.totals(None, 0))["all"]
    assert moving <= 220                  # 220 s were ridden


# ---- 02: an exception while a message is packed ----------------------------------------------

def _ride_with_one_pack_failure(tmp_path, monkeypatch):
    clk, tel, r, rec = _ride(str(tmp_path))
    orig = fit.Mesg.pack
    armed = [False]

    def pack(self, values):
        if armed[0] and self is recorder.RECORD:
            armed[0] = False
            raise MemoryError("injected")
        return orig(self, values)

    monkeypatch.setattr(fit.Mesg, "pack", pack)
    r.start()
    for i in range(30):
        if i == 8:
            armed[0] = True               # the ninth record of 30
        _tick(clk, tel, r, i)
    r.stop()
    return r, rec


# finding 02a (reliability review R5), fixed: Writer.write put the header byte in the buffer
# before packing the body, so one failed pack made the rest of the FIT file undecodable. A message
# is now packed whole before any byte of it is buffered
def test_one_failed_pack_keeps_the_file_decodable(tmp_path, monkeypatch):
    r, rec = _ride_with_one_pack_failure(tmp_path, monkeypatch)
    d = replay_check.decode(rec.last_path)          # fitdecode, CRC checked
    assert len(d["records"]) >= 29


# finding 02b (reliability review R5), fixed: Recorder.on_event handled OSError only; another
# exception was kept in ride.listener_error and the recorder reported nothing. It is now counted
# as a failed write and the save result says so
def test_one_failed_pack_is_reported(tmp_path, monkeypatch):
    r, rec = _ride_with_one_pack_failure(tmp_path, monkeypatch)
    assert r.listener_error is not None             # the exception did happen
    assert rec.error is not None or rec.write_errors > 0


# ---- 03: the clock correction at Save ----------------------------------------------------------

class _HalfWrite:
    """A file that stores `limit` bytes, then fails every write."""

    def __init__(self, f, limit):
        self.f = f
        self.left = limit

    def write(self, b):
        if len(b) > self.left:
            self.f.write(bytes(b[:self.left]))
            self.f.flush()
            self.left = 0
            raise OSError(errno.EIO, "injected: write cut short")
        self.left -= len(b)
        return self.f.write(b)

    def __getattr__(self, k):
        return getattr(self.f, k)


# finding 03 (reliability review R1), fixed (decision 261230-124500-121): fit.retime rewrote the
# finished file in place; a failed write left a half-shifted file with a wrong CRC, renamed to
# .fit and shown as saved. The correction is now a copy that takes the file's place once it has
# been read back. The fault of this test moved with it: the write that is cut short is the
# copy's. (More faults in tests/test_record_clock_shift.py.)
def test_failed_clock_correction_leaves_a_valid_file(tmp_path, monkeypatch):
    armed = [False]

    def fopen(path, mode="r", *a, **kw):
        f = builtins.open(path, mode, *a, **kw)
        return _HalfWrite(f, 5000) if armed[0] and "w" in mode else f

    monkeypatch.setattr(fit, "open", fopen, raising=False)
    root = str(tmp_path)
    clk, tel, r, rec = _ride(root)
    r.start()
    for i in range(300):
        if i == 60:
            clk.set_utc(clk.utc() + 3600)           # the clock was an hour slow
        _tick(clk, tel, r, i)
    armed[0] = True
    r.stop()
    rides = os.path.join(root, recorder.RIDES_DIR)
    # the only copy is as it was: whole, readable, not yet listed as a ride
    assert rec.last_path is None and rec.result.part is not None and rec.result.shift == 3600
    assert fit.check(rec.result.part) == (300, 1)
    assert [n for n in os.listdir(rides) if n.endswith(".fit")] == []
    armed[0] = False
    done = recorder.recover(root)                   # the next start corrects it
    fits = [n for n in os.listdir(rides) if n.endswith(".fit")]
    assert len(done) == 1 and fits == [os.path.basename(done[0])]
    d = replay_check.decode(done[0])                # raises on a wrong CRC
    ts = [x[0] for x in d["records"]]
    assert len(ts) == 300 and ts[-1] - ts[0] == 299 and ts[-1] == clk.utc()


# ---- 21: the clock and the recovered timeline --------------------------------------------------

# finding 21a (reliability review R9), fixed: a ride started without a clock got session and lap
# start_time equal to its end once the time arrived. Start times now come from the recorder's own
# timeline, which the clock correction moves with the records
def test_start_time_of_a_ride_started_without_a_clock(tmp_path):
    clk, tel, r, rec = _ride(str(tmp_path), None)
    r.start()
    for i in range(300):
        if i == 280:
            clk.set_utc(T0 + 280)
        _tick(clk, tel, r, i)
    r.stop()
    d = replay_check.decode(rec.last_path)
    first = d["records"][0][0]
    assert d["session"]["start_time"].timestamp() <= first
    assert d["laps"][0]["start_time"].timestamp() <= first


# finding 21b (reliability review R9), fixed: lap start_time was clock time and was shifted again
# by the clock correction, so laps begun after a 90 s clock step started 90 s late. It is the
# timeline's value at the lap before
def test_lap_start_times_after_a_clock_step(tmp_path):
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    for i in range(300):
        if i == 60:
            clk.set_utc(clk.utc() + 90)
        if i in (100, 200):
            r.lap()
        _tick(clk, tel, r, i)
    r.stop()
    assert rec.retimed == 90
    d = replay_check.decode(rec.last_path)
    assert len(d["laps"]) == 3
    assert max(abs(e) for e in _lap_span_errors(d)) <= 2


# finding 21c, fixed: the timeline followed a clock step back inside the 2.5 s slack, so records
# repeated a timestamp (decision 261228-102549-22 says they never do). A record now always gets a
# later second than the one before; the file stays ahead of the clock by the step
def test_small_step_back_repeats_no_timestamp(tmp_path):
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    for i in range(20):
        if i == 10:
            clk.set_utc(clk.utc() - 2)
        _tick(clk, tel, r, i)
    r.stop()
    ts = [x[0] for x in replay_check.decode(rec.last_path)["records"]]
    assert len(ts) == 20 and len(set(ts)) == 20


def _nmea(body):
    c = 0
    for ch in body:
        c ^= ord(ch)
    return ("$%s*%02X\r\n" % (body, c)).encode()


# finding 21d, fixed (decision 261230-114500-119): the GNSS parser handed the clock a float
# epoch; in single precision, as on the ESP32, that is today's date in 128 s steps
def test_gnss_time_reaches_the_clock_as_an_integer():
    mc = compat.ManualClock(None, 1000)
    uc = UtcClock(mc.ticks_ms)
    g = gnss.Gnss(None, store.Telemetry(uc), clock=mc)
    g.utc_clock = uc
    mc.advance(1000)
    g.feed(_nmea("GNRMC,120001.000,A,5236.0000,N,00042.0000,W,10.0,90.0,301226,,,A"))
    assert uc.utc() == 1798632001
    assert isinstance(uc.utc(), int) and isinstance(g.utc_s, int)


_MPY_CLOCK = r'''
import sys
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[2])
from c706.compat import ManualClock
from c706.telemetry import store, ride, profile
from c706.devices import gnss as G
from c706.hal.base import UtcClock
from c706.record import recorder, fit


def nmea(body):
    c = 0
    for ch in body:
        c ^= ord(ch)
    return ("$%s*%02X\r\n" % (body, c)).encode()


mc = ManualClock(None, 5000)
uc = UtcClock(mc.ticks_ms)
tel = store.Telemetry(uc)
g = G.Gnss(None, tel, clock=mc)
g.utc_clock = uc
r = ride.Ride(tel, profile.Profile({}))
rec = recorder.Recorder(tel, r, sys.argv[3])
true = 1798632000 + 97                  # 2026-12-30 12:01:37 UTC


def step(fix):
    global true
    mc.advance(1000)
    true += 1
    uc.set_rtc(true)                    # the nRF RTC: whole seconds, right
    sod = true % 86400
    g.feed(nmea("GNRMC,%02d%02d%02d.000,%s,5236.0000,N,00042.0000,W,15.5,0.0,301226,,,A" % (
        sod // 3600, (sod // 60) % 60, sod % 60, "A" if fix else "V")))
    tel.put("speed", 8.0)
    r.tick()


for i in range(5):
    step(True)
r.start()
for i in range(60):
    step(i < 50)                        # no fix for the last 10 s (indoors at Save)
r.stop()
ts = []
fit.scan(open(rec.last_path, "rb").read(),
         lambda gn, f: ts.append(f.get(253) + fit.EPOCH_UNIX) if gn == 20 else None)
print("RESULT %d %d" % (rec.retimed, ts[-1] - true))
'''


# finding 21d, fixed: under MicroPython's single-precision floats a ride with a right RTC and
# a GNSS fix was recorded up to 64 s off, and losing the fix before Save shifted the file
# (fit.retime). With integer GNSS time there is no correction at all for this ride.
def test_ride_times_under_single_precision_floats(tmp_path):
    if not os.path.exists(MPY):
        pytest.skip("no MicroPython unix binary (tools/mpunix.sh)")
    script = tmp_path / "clock.py"
    script.write_text(_MPY_CLOCK)
    p = subprocess.run([MPY, str(script), os.path.join(ROOT, "src"),
                        os.path.join(ROOT, "sim", "hostmods"), str(tmp_path)],
                       capture_output=True, text=True, timeout=60)
    assert p.returncode == 0, p.stderr
    line = [x for x in p.stdout.splitlines() if x.startswith("RESULT")][0]
    retimed, err = [int(x) for x in line.split()[1:]]
    assert retimed == 0 and abs(err) <= 2


# finding 21e, fixed: a ride repaired from a checkpoint and tail records counted elapsed time from
# the start event to the last record inclusive: 28 s for 27 s
def test_repair_from_a_checkpoint_counts_elapsed_once(tmp_path):
    a = tmp_path / "a"
    a.mkdir()
    clk, tel, r, rec = _ride(str(a))
    r.start()
    for i in range(27):
        _tick(clk, tel, r, i)
    rec.close()                           # power-off mid-ride: flushed, checkpoint at 20 s
    b = tmp_path / "b"
    shutil.copytree(str(a), str(b))
    for n in os.listdir(os.path.join(str(b), recorder.RIDES_DIR)):
        if n.endswith(recorder.CK):
            os.remove(os.path.join(str(b), recorder.RIDES_DIR, n))
    full = replay_check.decode(recorder.recover(str(b))[0])     # no checkpoint: whole scan
    assert full["session"]["total_elapsed_time"] == 27.0
    tail = replay_check.decode(recorder.recover(str(a))[0])
    assert len(tail["records"]) == 27
    assert tail["session"]["total_elapsed_time"] == 27.0
