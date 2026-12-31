# SPDX-License-Identifier: GPL-3.0-or-later
"""The save result (decision 261230-121500-120): what the end of a ride left
on storage, read back from the file, and what the rider, the history and the
link are told. Storage faults are injected with sim.replay_faults."""

import errno
import os
import struct
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

import test_ui_helpers as H  # noqa: E402
from c706 import compat  # noqa: E402
from c706.link import store as link_store  # noqa: E402
from c706.record import fit, history, recorder  # noqa: E402
from c706.telemetry import profile, ride, store  # noqa: E402

from sim import replay_check  # noqa: E402
from sim.replay_faults import StorageFaults  # noqa: E402

needs_gfx = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")

T0 = 1782028800                 # 2026-06-21 08:00:00 UTC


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


def _files(root, suffix):
    d = os.path.join(root, recorder.RIDES_DIR)
    if not os.path.isdir(d):
        return []
    return sorted(n for n in os.listdir(d) if n.endswith(suffix))


# ---- fit.check ---------------------------------------------------------------------------------

def _good_file(tmp_path, seconds=120):
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    for i in range(seconds):
        if i == 50:
            r.lap()
        _tick(clk, tel, r, i)
    r.stop()
    return rec


def test_check_counts_the_records_of_a_whole_file(tmp_path):
    rec = _good_file(tmp_path)
    assert fit.check(rec.last_path) == (120, 1)
    assert fit.check(rec.last_path, block=64) == (120, 1)       # messages across every piece
    assert fit.check(rec.last_path, block=7) == (120, 1)
    assert len(replay_check.decode(rec.last_path)["records"]) == 120


@pytest.mark.parametrize("damage,what", [
    ("cut", "size"), ("flip", "crc"), ("header", "header crc"), ("magic", "header"),
    ("grow", "size"), ("shift", None)])
def test_check_refuses_a_damaged_file(tmp_path, damage, what):
    rec = _good_file(tmp_path)
    with open(rec.last_path, "rb") as f:
        data = bytearray(f.read())
    if damage == "cut":
        data = data[:len(data) // 2]
    elif damage == "flip":
        data[len(data) // 2] ^= 0x01              # inside a record: structure intact, CRC not
    elif damage == "header":
        data[2] ^= 0x01
    elif damage == "magic":
        data[9] = ord("X")
    elif damage == "grow":
        data += b"\x00"
    elif damage == "shift":
        # one byte lost from the middle, the header's size made to match:
        # what a header byte committed without its body looks like (finding 02)
        del data[len(data) // 2]
        struct.pack_into("<I", data, 4, len(data) - 16)
        struct.pack_into("<H", data, 12, fit.crc16(0, data, 0, 12))
    with open(rec.last_path, "wb") as f:
        f.write(data)
    with pytest.raises(ValueError) as e:
        fit.check(rec.last_path)
    if what is not None:
        assert str(e.value) == "fit " + what


def test_check_passes_io_errors_on(tmp_path):
    with pytest.raises(OSError):
        fit.check(str(tmp_path / "missing.fit"))


# ---- the result ---------------------------------------------------------------------------------

def test_a_whole_ride_is_complete(tmp_path):
    rec = _good_file(tmp_path)
    res = rec.result
    assert res.state == recorder.SAVE_COMPLETE and res.path == rec.last_path
    assert res.records == 120 and res.seconds == 120 and res.part is None and res.reason is None
    assert _files(str(tmp_path), ".ckpt") == [] and _files(str(tmp_path), recorder.PART) == []
    with open(rec.last_path, "rb") as f:
        assert fit.save_note(f.read()[-2048:]) is None      # no note in a whole file
    assert history.tail_summary(rec.last_path, "x")["gaps"] is False


def test_result_is_none_while_a_ride_is_on(tmp_path):
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    _tick(clk, tel, r, 0)
    assert rec.result is None
    r.stop()
    assert rec.result.state == recorder.SAVE_COMPLETE
    r.start()
    assert rec.result is None and rec.ticks == 0
    r.stop()


def test_ride_without_records_leaves_no_file(tmp_path):
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    r.stop()
    res = rec.result
    assert res.state == recorder.SAVE_FAILED and res.path is None and rec.last_path is None
    assert res.reason == "Nothing was recorded"
    assert os.listdir(os.path.join(str(tmp_path), recorder.RIDES_DIR)) == []


def test_storage_full_all_ride_fails_and_leaves_nothing(tmp_path, monkeypatch):
    sf = _faults(monkeypatch)
    clk, tel, r, rec = _ride(str(tmp_path))
    sf.full = True
    r.start()
    for i in range(100):
        _tick(clk, tel, r, i)
    assert rec.lost and rec.reopens == 3
    r.stop()
    res = rec.result
    assert res.state == recorder.SAVE_FAILED and res.seconds == 100 and res.records == 0
    assert "Storage error" in res.reason
    # the volume opens a file and refuses its header: no empty .part is left
    # for each attempt (reliability review R8)
    assert _files(str(tmp_path), recorder.PART) == [] and _files(str(tmp_path), ".fit") == []


def test_file_opened_again_mid_ride_is_partial_and_says_so(tmp_path, monkeypatch):
    sf = _faults(monkeypatch)
    root = str(tmp_path)
    clk, tel, r, rec = _ride(root)
    sf.full = True
    r.start()
    for i in range(100):
        if i == 30:
            sf.full = False
        _tick(clk, tel, r, i)
    r.stop()
    res = rec.result
    assert res.state == recorder.SAVE_PARTIAL and res.path == rec.last_path
    assert res.seconds == 100 and 0 < res.records < 100
    assert rec.write_errors > 0
    d = replay_check.decode(res.path)               # an independent reader takes the note
    assert len(d["records"]) == res.records
    with open(res.path, "rb") as f:
        assert fit.save_note(f.read()[-2048:]) == (res.records, 100)
    # the history: a flag in the record, kept through the catalog
    s = history.tail_summary(res.path, "20260621-080030")
    assert s["gaps"] is True and s["partial"] is False
    assert history.unpack(history.pack(s))["gaps"] is True
    h = history.History(root)
    h.hold()
    h.catch_up(5000)
    assert h.count() == 1 and h.get(0)["gaps"] is True
    # the link: the list row and the index entry
    st = link_store.RideStore(root)
    rows, _nxt = st.rows()
    assert len(rows) == 1 and rows[0]["gaps"] is True and rows[0]["synced"] is False


def test_whole_rides_have_no_gaps_key_on_the_link(tmp_path):
    rec = _good_file(tmp_path)
    rows, _nxt = link_store.RideStore(str(tmp_path)).rows()
    assert len(rows) == 1 and "gaps" not in rows[0]
    assert rec.result.state == recorder.SAVE_COMPLETE


def test_ride_saved_event_carries_the_gap(tmp_path, monkeypatch):
    from c706.link.engine import Engine
    sf = _faults(monkeypatch)
    clk, tel, r, rec = _ride(str(tmp_path))
    sf.full = True
    r.start()
    for i in range(100):
        if i == 30:
            sf.full = False                          # a file is opened at 60 s
        _tick(clk, tel, r, i)
    r.stop()
    seen = []
    eng = Engine.__new__(Engine)
    eng._store = None
    eng.event = seen.append
    eng.ride_saved(rec.last_path)
    assert seen[0]["evt"] == "ride_saved" and seen[0]["gaps"] is True
    seen[:] = []
    clk2, tel2, r2, rec2 = _ride(str(tmp_path), T0 + 7200)
    r2.start()
    for i in range(5):
        _tick(clk2, tel2, r2, i)
    r2.stop()
    eng.ride_saved(rec2.last_path)
    assert "gaps" not in seen[0]


def test_storage_failing_at_save_keeps_an_unfinished_file(tmp_path, monkeypatch):
    sf = _faults(monkeypatch)
    root = str(tmp_path)
    clk, tel, r, rec = _ride(root)
    r.start()
    for i in range(47):
        _tick(clk, tel, r, i)
    sf.full = True                                   # the volume fails as the rider saves
    r.stop()
    res = rec.result
    assert res.state == recorder.SAVE_PARTIAL and res.path is None and rec.last_path is None
    assert res.part is not None and os.path.exists(res.part)
    assert res.records == 40 and res.seconds == 47   # as of the last good write
    assert "Storage error" in res.reason
    sf.full = False
    done = recorder.recover(root)                    # the next start
    assert len(done) == 1
    assert len(replay_check.decode(done[0])["records"]) == 40


def test_file_that_does_not_read_back_is_not_promoted(tmp_path, monkeypatch):
    root = str(tmp_path)
    clk, tel, r, rec = _ride(root)
    r.start()
    for i in range(30):
        _tick(clk, tel, r, i)
    real_close = fit.Writer.close

    def close(self):
        real_close(self)
        with open(self.path, "r+b") as f:            # the medium returns something else
            f.seek(200)
            f.write(b"\xff\xff\xff")

    monkeypatch.setattr(fit.Writer, "close", close)
    r.stop()
    res = rec.result
    assert res.state == recorder.SAVE_PARTIAL and res.path is None and rec.last_path is None
    assert res.part is not None and "did not read back" in res.reason
    assert _files(root, ".fit") == []                # nothing is listed as a ride
    assert _files(root, ".ckpt") != []               # the checkpoint stays for the repair


def test_failed_rename_keeps_the_part_for_the_next_start(tmp_path, monkeypatch):
    root = str(tmp_path)
    clk, tel, r, rec = _ride(root)
    r.start()
    for i in range(30):
        _tick(clk, tel, r, i)
    real = compat.rename

    def rename(src, dst):
        if src.endswith(recorder.PART):
            raise OSError(errno.EIO, "injected")
        return real(src, dst)

    monkeypatch.setattr(compat, "rename", rename)
    r.stop()
    res = rec.result
    assert res.state == recorder.SAVE_PARTIAL and res.part and res.records == 30
    monkeypatch.setattr(compat, "rename", real)
    done = recorder.recover(root)
    assert len(done) == 1 and fit.check(done[0]) == (30, 1)


# ---- discard ------------------------------------------------------------------------------------

def test_discard_removes_the_file_the_checkpoint_and_earlier_parts(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder, "MAX_PENDING", 2000)
    sf = _faults(monkeypatch)
    root = str(tmp_path)
    clk, tel, r, rec = _ride(root)
    r.start()
    for i in range(130):
        if i == 20:
            sf.full = True                           # the first file is given up ...
        if i == 90:
            sf.full = False                          # ... and a second one opened
        _tick(clk, tel, r, i)
    assert rec.reopens >= 1 and len(_files(root, recorder.PART)) == 2
    rec.discard()
    r.stop()
    assert rec.result.state == recorder.SAVE_DISCARDED and rec.result.part is None
    assert rec.last_path is None
    assert os.listdir(os.path.join(root, recorder.RIDES_DIR)) == []
    assert recorder.recover(root) == []


def test_discard_that_cannot_remove_the_file_says_so(tmp_path, monkeypatch):
    root = str(tmp_path)
    clk, tel, r, rec = _ride(root)
    r.start()
    for i in range(12):
        _tick(clk, tel, r, i)
    monkeypatch.setattr(compat, "remove", lambda path: False)
    rec.discard()
    r.stop()
    res = rec.result
    assert res.state == recorder.SAVE_DISCARDED and res.part is not None
    assert res.reason == "The ride file could not be removed"


# ---- what the rider is told ---------------------------------------------------------------------

@needs_gfx
def test_summary_titles_follow_the_result(tmp_path, monkeypatch):
    sf = _faults(monkeypatch)
    app = H.make_app(tmp_path)
    H.settle(app)
    sf.full = True
    app.ride.start()
    H.ride(app, 40, start=False)
    sf.full = False                                  # a file is opened at 60 s
    H.ride(app, 50, start=False)
    app.finish_ride(True)
    s = app.top()
    assert s.title == "Ride saved with gaps"
    assert app.last_save.records == 30
    assert s.note == "0:00:30 of 0:01:30 recorded"
    assert app.save_line() == "Ride saved with gaps."
    assert app.last_summary["gaps"] is True
    h = app.history
    h.hold()
    assert h.count() == 1 and h.get(0)["gaps"] is True     # kept with the flag
    h.unhold()


@needs_gfx
def test_summary_for_an_unfinished_file(tmp_path, monkeypatch):
    sf = _faults(monkeypatch)
    app = H.make_app(tmp_path)
    H.settle(app)
    app.ride.start()
    H.ride(app, 25, start=False)
    sf.full = True
    app.finish_ride(True)
    s = app.top()
    assert s.title == "Ride not finished"
    assert s.note == "0:00:20 of 0:00:25 kept. The file is finished at the next start."
    assert app.save_line() == "Ride kept, not finished."
    assert app.recorder.last_path is None
    h = app.history
    h.hold()
    assert h.count() == 0                            # not in the Rides list before it is finished
    h.unhold()


@needs_gfx
def test_discard_that_fails_is_announced(tmp_path, monkeypatch):
    app = H.make_app(tmp_path)
    H.settle(app)
    app.ride.start()
    H.ride(app, 12, start=False)
    notes = []
    app.notify = lambda title, text="", timeout_ms=6000: notes.append((title, text))
    monkeypatch.setattr(compat, "remove", lambda path: False)
    app.finish_ride(False)
    assert notes == [("Ride not removed", "The ride file could not be deleted")]


@needs_gfx
def test_discard_is_silent_when_it_works(tmp_path):
    app = H.make_app(tmp_path)
    H.settle(app)
    app.ride.start()
    H.ride(app, 12, start=False)
    notes = []
    app.notify = lambda title, text="", timeout_ms=6000: notes.append((title, text))
    app.finish_ride(False)
    assert notes == [] and app.last_save.state == "discarded"
    assert os.listdir(os.path.join(str(tmp_path), recorder.RIDES_DIR)) in ([], ["history.bin"])


# ---- a message is buffered whole or not at all (reliability review R5, external review 02) ------

class _FailingBuf(bytearray):
    """A writer buffer whose n-th extend raises MemoryError (no memory to grow)."""

    fail_at = 0
    calls = 0

    def extend(self, b):
        type(self).calls += 1
        if type(self).calls == type(self).fail_at:
            raise MemoryError("injected")
        bytearray.extend(self, b)


def test_writer_takes_back_a_message_it_could_not_buffer(tmp_path):
    path = str(tmp_path / "x.fit")
    w = fit.Writer(path)
    recorder.write_header_messages(w, T0, None)
    for k in range(3):
        w.write(recorder.L_RECORD, recorder.RECORD,
                (fit.ts(T0 + k), None, None, k * 100, None, 5000, 120, 80, 200, None, None, None))
    size, crc, n = w.data_size, w.crc, w.pending()
    # the body of a record does not fit: nothing of it stays
    _FailingBuf.calls = 0
    _FailingBuf.fail_at = 1
    w._buf = _FailingBuf(w._buf)
    with pytest.raises(MemoryError):
        w.write(recorder.L_RECORD, recorder.RECORD,
                (fit.ts(T0 + 3), None, None, 300, None, 5000, 120, 80, 200, None, None, None))
    assert (w.data_size, w.crc, w.pending()) == (size, crc, n)
    # a new local number: the definition goes in, the body does not fit;
    # the definition is taken back and written again with the next message
    _FailingBuf.calls = 0
    _FailingBuf.fail_at = 2
    with pytest.raises(MemoryError):
        w.write(recorder.L_EVENT, recorder.EVENT, (fit.ts(T0 + 3), 0, 4, 0, 0))
    assert (w.data_size, w.crc, w.pending()) == (size, crc, n)
    assert w._local[recorder.L_EVENT] is None
    _FailingBuf.fail_at = 0
    w.write(recorder.L_EVENT, recorder.EVENT, (fit.ts(T0 + 3), 0, 4, 0, 0))
    total = ride.Acc()
    total.reset(T0)
    recorder.write_end_messages(w, total, T0 + 3, 0, None)
    w.close()
    assert fit.check(path) == (3, 1)
    d = replay_check.decode(path)                    # fitdecode, CRC checked
    assert len(d["records"]) == 3


def test_failed_pack_of_a_first_message_keeps_the_definition_out(tmp_path, monkeypatch):
    clk, tel, r, rec = _ride(str(tmp_path))
    orig = fit.Mesg.pack
    armed = [True]

    def pack(self, values):
        if armed[0] and self is recorder.LAP:
            armed[0] = False
            raise MemoryError("injected")
        return orig(self, values)

    monkeypatch.setattr(fit.Mesg, "pack", pack)
    r.start()
    for i in range(60):
        if i in (20, 40):
            r.lap()                                  # the first lap message fails to pack
        _tick(clk, tel, r, i)
    r.stop()
    assert rec.write_errors == 1 and r.listener_error is not None
    d = replay_check.decode(rec.last_path)
    assert len(d["records"]) == 60 and len(d["laps"]) == 2      # the lap at 20 s is the one lost
    # every record is there, a lap is not: partial, and the reason says what
    res = rec.result
    assert res.state == recorder.SAVE_PARTIAL and res.records == 60 and res.seconds == 60
    assert res.reason == "1 message could not be written"
    assert history.tail_summary(res.path, "x")["gaps"] is True


def test_record_that_cannot_be_packed_makes_the_ride_partial(tmp_path, monkeypatch):
    clk, tel, r, rec = _ride(str(tmp_path))
    orig = fit.Mesg.pack
    bad = set((8, 9))

    def pack(self, values):
        if self is recorder.RECORD and rec.ticks - 1 in bad:
            raise MemoryError("injected")
        return orig(self, values)

    monkeypatch.setattr(fit.Mesg, "pack", pack)
    r.start()
    for i in range(30):
        _tick(clk, tel, r, i)
    assert rec.write_errors == 2 and not rec.stalled and not rec.lost
    r.stop()
    res = rec.result
    assert res.state == recorder.SAVE_PARTIAL and res.records == 28 and res.seconds == 30
    assert fit.check(res.path) == (28, 1)
    assert history.tail_summary(res.path, "x")["gaps"] is True


@needs_gfx
def test_records_failing_in_a_row_raise_the_not_recording_alert(tmp_path, monkeypatch):
    app = H.make_app(tmp_path)
    H.settle(app)
    app.ride.start()
    H.ride(app, 10, start=False)
    assert app.recording_ok() and app.storage_problem() is None
    orig = fit.Mesg.pack
    broken = [True]

    def pack(self, values):
        if broken[0] and self is recorder.RECORD:
            raise ValueError("injected: a value of the wrong type")
        return orig(self, values)

    monkeypatch.setattr(fit.Mesg, "pack", pack)
    H.ride(app, recorder.STALL_N - 1, start=False)
    assert app.recording_ok()                        # a few lost records: no alert yet
    H.ride(app, 1, start=False)
    assert app.recorder.stalled and not app.recording_ok()
    assert app.storage_problem() == "Not recording: ride file error"
    H.settle(app)
    assert app.banner is not None and app.banner.key == "storage"
    broken[0] = False
    H.ride(app, 2, start=False)                      # records are written again
    assert app.recording_ok() and not app.recorder.stalled
    app.finish_ride(True)
    assert app.top().title == "Ride saved with gaps"
    assert app.last_save.records == 12 and app.last_save.seconds == 12 + recorder.STALL_N


# ---- a charger start: the cable may be pulled at any time (external review 30a) ------------------

class _Link:
    """What the app reads of the nRF link here."""

    def __init__(self, reason):
        self.reason = reason


@needs_gfx
@pytest.mark.parametrize("reason,lost_max", [(4, 2), (6, 10)])
def test_ride_on_a_charger_start_is_synced_every_two_seconds(tmp_path, reason, lost_max):
    import shutil
    app = H.make_app(tmp_path / "a")
    H.settle(app)
    app.devices = _Link(reason)
    assert app.charge_started() is (reason == 4)
    app.ride.start()
    assert app.recorder.sync_s == (recorder.CHARGE_SYNC_S if reason == 4 else recorder.SYNC_S)
    H.ride(app, 37, start=False)
    # the cable is pulled: the supply is cut with no shutdown. What is on
    # storage at that instant is all there is.
    cut = str(tmp_path / "cut")
    shutil.copytree(str(tmp_path / "a"), cut)
    done = recorder.recover(cut)
    assert len(done) == 1
    n = fit.check(done[0])[0]
    assert 37 - lost_max < n <= 37 and (reason != 4 or n >= 36)


@needs_gfx
def test_sync_interval_follows_the_start_reason_during_a_ride(tmp_path):
    app = H.make_app(tmp_path)
    H.settle(app)
    app.devices = _Link(4)
    app.ride.start()
    H.ride(app, 5, start=False)
    assert app.recorder.sync_s == recorder.CHARGE_SYNC_S
    app.devices.reason = 6                      # a hold of A: the nRF started the unit fully
    app.ride.lap()
    assert app.recorder.sync_s == recorder.SYNC_S
    app.devices = None                          # no link at all (tests, the simulator)
    app.ride.pause()
    assert app.recorder.sync_s == recorder.SYNC_S and app.charge_started() is False
    app.finish_ride(True)
    assert app.last_save.state == "complete"


# ---- a ride tick that fails every second (external review 08c) -----------------------------------

@needs_gfx
def test_ride_tick_that_fails_every_second_raises_the_alert(tmp_path, monkeypatch):
    app = H.make_app(tmp_path)
    H.settle(app)
    app.ride.start()
    H.ride(app, 5, start=False)
    assert app.recording_ok()
    real = app.ride._accumulate

    def broken(*a):
        raise ValueError("a calculation in the ride tick failed")

    monkeypatch.setattr(app.ride, "_accumulate", broken)

    def second():
        app.tel.put("speed", 8.0)
        app.clock.advance(1000)
        try:
            app.ride.tick()
        except ValueError:
            pass                                 # the supervisor starts the task again
        app.frame()

    for _ in range(4):
        second()
    assert app.recording_ok()                    # a few seconds may be late: no alert yet
    for _ in range(3):
        second()
    assert not app.recording_ok()
    assert app.storage_problem() == "Not recording: ride timer error"
    assert app.banner is not None and app.banner.key == "storage"
    monkeypatch.setattr(app.ride, "_accumulate", real)
    second()
    assert app.recording_ok() and app.storage_problem() is None
    app.finish_ride(True)
    assert app.top().title == "Ride saved" and app.last_save.records == 6


@needs_gfx
def test_ride_that_is_not_ticked_is_not_judged(tmp_path):
    # tests and tools that draw frames without running the 1 Hz tick: no alert
    app = H.make_app(tmp_path)
    H.settle(app)
    app.ride.start()
    H.ride(app, 3, start=False)
    for _ in range(60):
        app.clock.advance(250)
        app.frame()
    assert app.recording_ok() and app.storage_problem() is None
    assert app.banner is None or app.banner.key != "storage"
    app.ride.pause()
    app.clock.advance(20000)
    app.frame()
    assert app.recording_ok()


# ---- what is kept is said to be kept ------------------------------------------------------------

def test_part_given_up_mid_ride_is_reported_as_kept(tmp_path, monkeypatch):
    # 20 good seconds, then the volume is full until the end (external review
    # 01c): the first file stays for the repair, and the result says so
    monkeypatch.setattr(recorder, "MAX_PENDING", 2000)
    sf = _faults(monkeypatch)
    root = str(tmp_path)
    clk, tel, r, rec = _ride(root)
    r.start()
    for i in range(220):
        if i == 20:
            sf.full = True
        _tick(clk, tel, r, i)
    assert rec.lost and rec.reopens >= 1
    r.stop()
    res = rec.result
    assert res.state == recorder.SAVE_PARTIAL and res.path is None
    assert res.part is not None and res.records == 20 and res.seconds == 220
    sf.full = False
    done = recorder.recover(root)
    assert len(done) == 1 and fit.check(done[0]) == (20, 1)


def test_failure_while_reading_back_keeps_the_closed_file(tmp_path, monkeypatch):
    root = str(tmp_path)
    clk, tel, r, rec = _ride(root)
    r.start()
    for i in range(25):
        _tick(clk, tel, r, i)

    def no_memory(path, block=4096):
        raise MemoryError("injected")

    monkeypatch.setattr(fit, "check", no_memory)
    r.stop()
    res = rec.result
    assert res.state == recorder.SAVE_PARTIAL and res.part is not None and res.records == 25
    assert "could not be finished" in res.reason and r.listener_error is not None
    monkeypatch.undo()
    done = recorder.recover(root)
    assert len(done) == 1 and fit.check(done[0]) == (25, 1)
