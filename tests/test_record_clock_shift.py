# SPDX-License-Identifier: GPL-3.0-or-later
"""The clock correction at the end of a ride (decision 261230-124500-121,
external review 03, reliability review R1): a corrected copy takes the
file's place once it has been read back, a journal in the checkpoint
sidecar says what is left to do, and an error or a power cut at any point
keeps a readable ride. Faults are injected into the copy and into the steps
around it."""

import builtins
import errno
import os
import shutil
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

import test_power_source as PS  # noqa: E402
import test_ui_helpers as H  # noqa: E402
from c706 import compat  # noqa: E402
from c706 import main as M  # noqa: E402
from c706.record import fit, recorder  # noqa: E402
from c706.telemetry import profile, ride, store  # noqa: E402

from sim import replay_check  # noqa: E402

needs_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")

T0 = 1782028800                 # 2026-06-21 08:00:00 UTC
STEP = 3600                     # the clock was an hour slow


class PowerCut(BaseException):
    """The supply went: nothing after this runs (not an Exception, so no
    handler in the firmware catches it)."""


def _ride(root, utc=T0):
    clk = compat.ManualClock(utc, (1 << 30) - 3000)
    tel = store.Telemetry(clk)
    r = ride.Ride(tel, profile.Profile({}))
    rec = recorder.Recorder(tel, r, root)
    return clk, tel, r, rec


def _tick(clk, tel, r, i):
    tel.put("speed", 8.0)
    tel.put("lat", 52.6 + i * 8.0 / 111195.0)
    tel.put("lon", -0.7)
    tel.put("power", 200)
    clk.advance(1000)
    r.tick()


def _stepped_ride(root, seconds=300, stop=True, laps=()):
    """A ride whose clock steps forward by STEP at 60 s."""
    clk, tel, r, rec = _ride(root)
    r.start()
    for i in range(seconds):
        if i == 60:
            clk.set_utc(clk.utc() + STEP)
        if i in laps:
            r.lap()
        _tick(clk, tel, r, i)
    if stop:
        r.stop()
    return clk, tel, r, rec


def _names(root):
    return sorted(os.listdir(os.path.join(root, recorder.RIDES_DIR)))


def _times(path):
    return [x[0] for x in replay_check.decode(path)["records"]]


class _Cut:
    """open() for c706.record.fit: the corrected copy (<name>.fit.new) takes
    `limit` bytes, then every write raises `exc`."""

    def __init__(self, limit, exc):
        self.limit = limit
        self.exc = exc
        self.armed = True
        self.opened = 0

    def open(self, path, mode="r", *a, **kw):
        f = builtins.open(path, mode, *a, **kw)
        if self.armed and "w" in mode and path.endswith(recorder.NEW):
            self.opened += 1
            return _CutFile(f, self)
        return f


class _CutFile:
    def __init__(self, f, ctl):
        self.f = f
        self.ctl = ctl
        self.left = ctl.limit

    def write(self, b):
        if len(b) > self.left:
            self.f.write(bytes(b[:self.left]))
            self.f.flush()
            self.left = 0
            raise self.ctl.exc
        self.left -= len(b)
        return self.f.write(b)

    def __getattr__(self, k):
        return getattr(self.f, k)


# ---- fit.retime: a copy, never the source -------------------------------------------------------

def test_retime_writes_a_shifted_copy_and_leaves_the_source(tmp_path):
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    for i in range(200):
        if i in (50, 120):
            r.lap()
        _tick(clk, tel, r, i)
    r.stop()
    src = rec.last_path
    with open(src, "rb") as f:
        before = f.read()
    a = replay_check.decode(src)
    for block in (4096, 512, 64):
        dst = str(tmp_path / ("out%d.fit" % block))
        n = fit.retime(src, dst, 7200, block)
        with open(src, "rb") as f:
            assert f.read() == before                      # the source is only read
        assert fit.check(dst) == (200, 1)
        b = replay_check.decode(dst)                       # fitdecode, CRC checked
        assert [t + 7200 for t, *_ in a["records"]] == [t for t, *_ in b["records"]]
        for k in ("start_time", "timestamp"):
            assert (b["session"][k] - a["session"][k]).total_seconds() == 7200
        for la, lb in zip(a["laps"], b["laps"]):
            assert (lb["start_time"] - la["start_time"]).total_seconds() == 7200
            assert (lb["timestamp"] - la["timestamp"]).total_seconds() == 7200
        # 200 records, 3 laps and the session with two times each, the events,
        # the file id, the device infos and the activity (two)
        assert n > 200 + 6 + 2
    with open(str(tmp_path / "out4096.fit"), "rb") as f1, open(str(tmp_path / "out64.fit"), "rb") as f2:
        assert f1.read() == f2.read()                      # the piece size changes nothing


def test_retime_refuses_a_file_it_cannot_walk(tmp_path):
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    for i in range(50):
        _tick(clk, tel, r, i)
    r.stop()
    with open(rec.last_path, "rb") as f:
        data = bytearray(f.read())
    del data[400]                                          # every later message is shifted
    bad = str(tmp_path / "bad.fit")
    with open(bad, "wb") as f:
        f.write(data)
    with pytest.raises(ValueError):
        fit.retime(bad, str(tmp_path / "out.fit"), 60)
    with pytest.raises(ValueError):
        fit.retime(str(tmp_path / "bad.fit"), str(tmp_path / "out.fit"), 60, 64)


# ---- the correction at Save ---------------------------------------------------------------------

def test_stepped_clock_moves_the_file_through_a_copy(tmp_path, monkeypatch):
    root = str(tmp_path)
    seen = []
    real = recorder.apply_shift

    def spy(part, final, off, records=None):
        seen.append((os.path.basename(part), os.path.basename(final), off, records,
                     os.path.exists(part)))
        return real(part, final, off, records)

    monkeypatch.setattr(recorder, "apply_shift", spy)
    clk, tel, r, rec = _stepped_ride(root, laps=(100,))
    res = rec.result
    assert res.state == recorder.SAVE_COMPLETE and res.path == rec.last_path and res.shift == 0
    assert rec.retimed == STEP
    assert seen == [("20260621-080000.fit.part", "20260621-090000.fit", STEP, 300, True)]
    assert _names(root) == ["20260621-090000.fit"]         # no .part, .ckpt or .new left
    ts = _times(res.path)
    assert len(ts) == 300 and ts[0] == T0 + STEP + 1 and ts[-1] == clk.utc()
    assert fit.check(res.path) == (300, 1)


def test_ride_without_a_step_is_not_copied(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(recorder, "apply_shift", lambda *a: calls.append(a))
    monkeypatch.setattr(fit, "retime", lambda *a: calls.append(a))
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    for i in range(300):
        if i == 100:
            clk.set_utc(clk.utc() + 2)                     # within the slack: followed
        _tick(clk, tel, r, i)
    r.stop()
    assert calls == [] and rec.retimed == 0
    assert rec.result.state == recorder.SAVE_COMPLETE and rec.result.shift == 0


def test_write_error_in_the_copy_keeps_the_ride_and_the_next_start_corrects_it(tmp_path,
                                                                             monkeypatch):
    root = str(tmp_path)
    cut = _Cut(6000, OSError(errno.EIO, "injected: write cut short"))
    monkeypatch.setattr(fit, "open", cut.open, raising=False)
    clk, tel, r, rec = _stepped_ride(root)
    res = rec.result
    assert cut.opened == 1
    # all of the ride is kept, whole and read back; only its times wait
    assert res.state == recorder.SAVE_COMPLETE and res.path is None and res.shift == STEP
    assert "clock correction failed" in res.reason and rec.last_path is None
    assert _names(root) == ["20260621-080000.fit.ckpt", "20260621-080000.fit.part"]
    assert fit.check(res.part) == (300, 1)
    assert _times(res.part)[0] == T0 + 1                   # untouched: still on the old clock
    cut.armed = False
    done = recorder.recover(root)
    assert [os.path.basename(p) for p in done] == ["20260621-090000.fit"]
    assert _names(root) == ["20260621-090000.fit"]
    ts = _times(done[0])
    assert len(ts) == 300 and ts[0] == T0 + STEP + 1 and ts[-1] - ts[0] == 299


@pytest.mark.parametrize("limit", [0, 14, 5000, 9000])
def test_power_cut_while_the_copy_is_written(tmp_path, monkeypatch, limit):
    root = str(tmp_path)
    cut = _Cut(limit, PowerCut())
    monkeypatch.setattr(fit, "open", cut.open, raising=False)
    clk, tel, r, rec = _stepped_ride(root, stop=False)
    with pytest.raises(PowerCut):
        r.stop()
    # what the cut leaves: the whole ride, its journal and a piece of a copy
    assert _names(root) == ["20260621-080000.fit.ckpt", "20260621-080000.fit.part",
                            "20260621-090000.fit.new"]
    part = os.path.join(root, recorder.RIDES_DIR, "20260621-080000.fit.part")
    assert fit.check(part) == (300, 1)
    cut.armed = False
    # the next start
    assert M.sweep_rides(root) == 1                        # the piece of a copy goes
    parts = M.pending_parts(root)
    assert parts == [part]
    done = M.repair_parts(parts, None)
    assert _names(root) == ["20260621-090000.fit"]
    ts = _times(done[0])
    assert len(ts) == 300 and ts[0] == T0 + STEP + 1 and ts[-1] - ts[0] == 299


def test_power_cut_between_the_rename_and_the_removal(tmp_path, monkeypatch):
    root = str(tmp_path)
    real = compat.remove

    def remove(path):
        if path.endswith(recorder.PART):
            raise PowerCut()
        return real(path)

    monkeypatch.setattr(compat, "remove", remove)
    clk, tel, r, rec = _stepped_ride(root, stop=False)
    with pytest.raises(PowerCut):
        r.stop()
    monkeypatch.setattr(compat, "remove", real)
    # both are there: the corrected file and the original with its journal
    assert _names(root) == ["20260621-080000.fit.ckpt", "20260621-080000.fit.part",
                            "20260621-090000.fit"]
    done = recorder.recover(root)
    # one ride, corrected once (made again from the original, not shifted twice)
    assert _names(root) == ["20260621-090000.fit"] and len(done) == 1
    ts = _times(done[0])
    assert len(ts) == 300 and ts[0] == T0 + STEP + 1


def test_power_cut_before_the_journal_is_removed(tmp_path, monkeypatch):
    root = str(tmp_path)
    real = compat.remove

    def remove(path):
        if path.endswith(recorder.CK):
            raise PowerCut()
        return real(path)

    monkeypatch.setattr(compat, "remove", remove)
    clk, tel, r, rec = _stepped_ride(root, stop=False)
    with pytest.raises(PowerCut):
        r.stop()
    monkeypatch.setattr(compat, "remove", real)
    assert _names(root) == ["20260621-080000.fit.ckpt", "20260621-090000.fit"]
    assert M.sweep_rides(root) == 1                        # a journal without its file
    assert M.pending_parts(root) == [] and _names(root) == ["20260621-090000.fit"]
    assert _times(os.path.join(root, recorder.RIDES_DIR, "20260621-090000.fit"))[0] == T0 + STEP + 1


def test_correction_that_fails_again_keeps_the_file_uncorrected(tmp_path, monkeypatch):
    root = str(tmp_path)
    cut = _Cut(6000, OSError(errno.ENOSPC, "injected: no space left"))
    monkeypatch.setattr(fit, "open", cut.open, raising=False)
    clk, tel, r, rec = _stepped_ride(root)
    assert rec.result.shift == STEP
    done = recorder.recover(root)                          # the volume is still full
    assert cut.opened == 2
    # one try at the next start, then the ride is listed as it is
    assert _names(root) == ["20260621-080000.fit"]
    assert [os.path.basename(p) for p in done] == ["20260621-080000.fit"]
    assert fit.check(done[0]) == (300, 1) and _times(done[0])[0] == T0 + 1
    assert recorder.recover(root) == []


def test_no_correction_without_a_journal(tmp_path, monkeypatch):
    root = str(tmp_path)
    clk, tel, r, rec = _stepped_ride(root, stop=False)
    calls = []
    monkeypatch.setattr(recorder, "apply_shift", lambda *a: calls.append(a))

    def no_journal(rec_, path, doc):
        raise OSError(errno.EIO, "injected")

    monkeypatch.setattr(recorder, "write_checkpoint", no_journal)
    r.stop()
    res = rec.result
    assert calls == []
    assert res.state == recorder.SAVE_COMPLETE and res.path.endswith("20260621-080000.fit")
    assert res.reason == "Its times are 3600 s off: the clock correction could not be started"
    assert _names(root) == ["20260621-080000.fit"]
    assert fit.check(res.path) == (300, 1)


def test_corrected_name_that_is_taken_keeps_the_files_own_name(tmp_path):
    root = str(tmp_path)
    d = os.path.join(root, recorder.RIDES_DIR)
    os.makedirs(d)
    with open(os.path.join(d, "20260621-090000.fit"), "wb") as f:
        f.write(b"another ride")
    clk, tel, r, rec = _stepped_ride(root)
    assert rec.result.state == recorder.SAVE_COMPLETE
    assert rec.last_path.endswith("20260621-080000.fit")
    assert _names(root) == ["20260621-080000.fit", "20260621-090000.fit"]
    assert _times(rec.last_path)[0] == T0 + STEP + 1       # corrected all the same
    with open(os.path.join(d, "20260621-090000.fit"), "rb") as f:
        assert f.read() == b"another ride"


def test_journal_with_a_bad_name_is_not_followed(tmp_path, monkeypatch):
    root = str(tmp_path)
    cut = _Cut(100, OSError(errno.EIO, "injected"))
    monkeypatch.setattr(fit, "open", cut.open, raising=False)
    clk, tel, r, rec = _stepped_ride(root)
    part = rec.result.part
    cut.armed = False
    for bad in ("../x.fit", "x.txt", 7):
        work = str(tmp_path / ("w%s" % abs(hash(str(bad)))))
        shutil.copytree(root, work)
        p2 = os.path.join(work, recorder.RIDES_DIR, os.path.basename(part))
        fake = recorder.Recorder.__new__(recorder.Recorder)
        fake._ckf = None
        recorder.write_checkpoint(fake, recorder.ck_path(p2),
                                  {"v": 1, "seq": 99, "done": 1, "shift": STEP, "final": bad})
        fake._ckf.close()
        done = recorder.recover(work)
        assert [os.path.basename(x) for x in done] == ["20260621-080000.fit"]
        assert _names(work) == ["20260621-080000.fit"]


def test_journal_over_a_damaged_file_falls_back_to_the_repair(tmp_path, monkeypatch):
    root = str(tmp_path)
    cut = _Cut(100, OSError(errno.EIO, "injected"))
    monkeypatch.setattr(fit, "open", cut.open, raising=False)
    clk, tel, r, rec = _stepped_ride(root)
    part = rec.result.part
    cut.armed = False
    size = os.path.getsize(part)
    with open(part, "r+b") as f:
        f.truncate(size - 700)                             # the end of the file is gone
    done = recorder.recover(root)
    # every whole message is kept (the cut is a torn end, not damage: no
    # .bad), and the correction of the journal is made on the repaired file
    # (fable review 261230 ride-4; it used to stay an hour off)
    assert len(done) == 1 and _names(root) == ["20260621-090000.fit"]
    n, sessions = fit.check(done[0])
    assert 270 <= n <= 300 and sessions == 1
    d = replay_check.decode(done[0])
    assert abs(d["records"][0][0] - (T0 + STEP)) <= 2


def test_sweep_removes_only_what_a_power_cut_leaves(tmp_path):
    root = str(tmp_path)
    d = os.path.join(root, recorder.RIDES_DIR)
    os.makedirs(d)
    keep = ["20260101-100000.fit", "20260102-100000.fit.part", "20260102-100000.fit.ckpt",
            "history.bin", "index.json"]
    drop = ["20260103-100000.fit.new", "20260104-100000.fit.tmp", "20260105-100000.fit.ckpt"]
    for n in keep + drop:
        with open(os.path.join(d, n), "wb") as f:
            f.write(b"x")
    assert recorder.sweep(root) == 3
    assert _names(root) == sorted(keep)
    assert recorder.sweep(root) == 0
    assert recorder.sweep(str(tmp_path / "none")) == 0     # no rides directory yet


# ---- critical battery: no copy now --------------------------------------------------------------

def test_urgent_stop_journals_the_correction_for_the_next_start(tmp_path, monkeypatch):
    root = str(tmp_path)
    calls = []
    real = recorder.apply_shift
    monkeypatch.setattr(recorder, "apply_shift",
                        lambda *a: calls.append(a) or real(*a))
    clk, tel, r, rec = _stepped_ride(root, stop=False)
    rec.urgent = True
    r.stop()
    res = rec.result
    assert calls == []                                     # the file is not written twice now
    assert res.state == recorder.SAVE_COMPLETE and res.path is None and res.shift == STEP
    assert res.reason is None and fit.check(res.part) == (300, 1)
    assert _names(root) == ["20260621-080000.fit.ckpt", "20260621-080000.fit.part"]
    done = recorder.recover(root)
    assert len(calls) == 1 and _names(root) == ["20260621-090000.fit"]
    assert _times(done[0])[0] == T0 + STEP + 1


@needs_gfx
def test_critical_battery_shutdown_puts_the_correction_off(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(recorder, "apply_shift", lambda *a: calls.append(a))
    app = PS.make(tmp_path)
    notes = []
    real = app.notify
    app.notify = lambda title, text="", timeout_ms=6000: \
        notes.append((title, text)) or real(title, text, timeout_ms)
    app.ride.start()
    H.ride(app, 20, start=False)
    app.clock.set_utc(app.clock.utc() + STEP)            # the right time arrives
    H.ride(app, 20, start=False)
    PS.run(app, 40, mv=3000, pct=2)
    assert app.power.reason == "battery" and app.ride.state == "stopped"
    res = app.last_save
    said = [text for title, text in notes if title == "Battery empty"]
    assert res.state == "complete" and res.shift == STEP
    assert calls == [] and res.part is not None and res.path is None
    assert fit.check(res.part)[1] == 1                     # whole, read back, kept
    assert said == ["Ride saved. Powering off."]
    s = [x for x in app.stack if getattr(x, "title", None) == "Ride saved"]
    assert s and s[0].note == "Its times are corrected at the next start."
    # the same ride ended by the rider is corrected at once
    app2 = H.make_app(tmp_path / "b")
    H.settle(app2)
    app2.ride.start()
    H.ride(app2, 20, start=False)
    app2.clock.set_utc(app2.clock.utc() + STEP)
    H.ride(app2, 20, start=False)
    app2.finish_ride(True)
    assert len(calls) == 1 and app2.recorder.urgent is False
