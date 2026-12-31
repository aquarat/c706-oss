# SPDX-License-Identifier: GPL-3.0-or-later
"""Independent review 2026-12-30, track `ride` (everything that writes,
repairs, re-times or merges a ride file). Each test states the wanted
behaviour and fails today; the markers are strict, so a fix turns its test
into a failure of the marker until the marker is removed (convention:
decision 261230-110000-118).

Synthetic rides only (the positions are the other ride tests' made-up ones)."""

import asyncio
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from c706 import compat  # noqa: E402
from c706.link.store import RideStore  # noqa: E402
from c706.record import fit, recorder  # noqa: E402
from c706.telemetry import profile, ride, store  # noqa: E402

from sim import replay_check  # noqa: E402
from sim.replay_faults import StorageFaults  # noqa: E402

T0 = 1782028800                 # 2026-06-21 08:00:00 UTC


class PowerCut(BaseException):
    """The supply went: nothing after this runs (no handler in the firmware
    catches it)."""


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


def _saved(root, utc, seconds=60):
    clk, tel, r, rec = _ride(root, utc)
    r.start()
    for i in range(seconds):
        _tick(clk, tel, r, i)
    r.stop()
    assert rec.result.state == recorder.SAVE_COMPLETE
    return os.path.basename(rec.last_path)[:-4]


# ---- ride-1 ------------------------------------------------------------------------------------

# fable review 261230 ride-1, fixed for the ride index: compat.atomic_write is not atomic on
# the device's FAT (rename onto an existing name is unlink, then rename): a cut between the two
# left no index.json, and every ride's synced flag (and a merged ride's `parts`) was lost. The
# other files written that way (settings, profile, bonds) are still open in the review.
def test_synced_flags_survive_a_power_cut_inside_fats_rename(tmp_path, monkeypatch):
    root = str(tmp_path)
    a = _saved(root, T0)
    b = _saved(root, T0 + 3600)
    st = RideStore(root)
    asyncio.run(st.ack(a))
    assert RideStore(root).synced_ids() == {a}
    real_rename = os.rename
    real_remove = os.remove

    def fat_rename(src, dst):
        # MicroPython's FAT VFS (extmod/vfs_fat.c fat_vfs_rename): f_rename
        # refuses a name that exists (FR_EXIST), the target is unlinked and
        # f_rename is called again. The supply goes between the two.
        if os.path.exists(dst):
            real_remove(dst)
            raise PowerCut()
        return real_rename(src, dst)

    monkeypatch.setattr(os, "rename", fat_rename)
    with pytest.raises(PowerCut):
        asyncio.run(st.ack(b))
    monkeypatch.setattr(os, "rename", real_rename)
    # the next start: ride a was synced before the cut and still is
    assert a in RideStore(root).synced_ids()


# ---- ride-2 ------------------------------------------------------------------------------------

# fable review 261230 ride-2, fixed: a ride whose file was given up after storage errors,
# opened again and ended before the next record was "failed / Nothing was recorded", although
# the first file is kept with its records and recovered at the next start (the case e9719e4
# fixed for _left_behind, missed in _finish_file)
def test_ride_end_names_the_kept_part_when_the_new_file_has_no_record(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder, "MAX_PENDING", 2000)
    sf = StorageFaults()
    for m in (fit, recorder, compat):
        monkeypatch.setattr(m, "open", sf.open, raising=False)
    root = str(tmp_path)
    clk, tel, r, rec = _ride(root)
    r.start()
    for i in range(200):
        if i == 40:
            sf.full = True              # the volume fills: the file is given up
        _tick(clk, tel, r, i)
    assert rec.lost
    sf.full = False
    r.lap()                             # a lap opens a new file ...
    assert rec.recording()
    r.stop()                            # ... and the ride ends before its next second
    res = rec.result
    # the first file is on storage with 40 records, and the next start
    # finishes it: the rider must not read "Ride not saved"
    done = recorder.recover(root)
    assert len(done) == 1 and fit.check(done[0])[0] >= 30
    assert res.state == recorder.SAVE_PARTIAL and res.part is not None and res.records >= 30
    assert res.path is None and res.seconds == 200


# ---- ride-3 ------------------------------------------------------------------------------------

# fable review 261230 ride-3, fixed: fit.Mesg.pack returns the message type's one shared
# buffer, and Writer.write buffers it some bytecodes later: the start-up repair (its own thread
# on the device) and the recorder of a ride that is on used the same EVENT / LAP / SESSION
# objects, so a thread switch between the two steps put one file's values in the other. The
# repair's writers now pack in copies of the types (recorder._RepairWriter); the trigger below
# fires on any event type being packed, the repair's copy included.
def test_repair_keeps_its_own_message_when_the_live_ride_packs_one_meanwhile(tmp_path,
                                                                             monkeypatch):
    old = str(tmp_path / "old")
    clk, tel, r, rec = _ride(old)
    r.start()
    for i in range(30):
        _tick(clk, tel, r, i)
    rec.close()                         # cut off: a .part for the repair
    part = rec._parts[0]
    # the ride that is on while the repair runs
    lclk, ltel, lr, live = _ride(str(tmp_path / "live"), T0 + 7200)
    lr.start()
    for i in range(5):
        _tick(lclk, ltel, lr, i)
    orig = fit.Mesg.pack
    st = {"armed": True, "busy": False}

    def pack(self, values):
        body = orig(self, values)
        if st["armed"] and not st["busy"] and self.global_num == recorder.EVENT.global_num:
            # the other thread gets the interpreter here, between the pack
            # and the buffer: the rider shifts, the live recorder packs an
            # event of its own
            st["armed"] = False
            st["busy"] = True
            live.gear_change(1, 5, False, True)
            st["busy"] = False
        return body

    monkeypatch.setattr(fit.Mesg, "pack", pack)
    done = recorder.repair(part)
    monkeypatch.setattr(fit.Mesg, "pack", orig)
    assert not st["armed"]              # the live ride did pack an event in between
    assert done is not None and fit.check(done) == (30, 1)
    d = replay_check.decode(done)
    last = d["records"][-1][0]
    # the repaired ride's own timer stop, at its own last second: no event
    # of the other ride, two hours later
    assert all(abs(t - last) < 60 for t, _, _ in d["events"])
    assert [(e, k) for _, e, k in d["events"]][-1] == ("timer", "stop_all")


# ---- ride-4 ------------------------------------------------------------------------------------

def _cut_off(root, seconds=600):
    clk, tel, r, rec = _ride(root)
    r.start()
    for i in range(seconds):
        _tick(clk, tel, r, i)
    rec.close()                         # the supply goes: a .part and its checkpoint
    return rec._parts[0]


def _damage_record(path, k):
    """Flip the header byte of record number k (one bad byte on the medium)."""
    with open(path, "rb") as f:
        data = f.read()
    offs = []
    fit.scan(data, lambda g, d, o, fl: offs.append(o - 1) if g == 20 else None, None, True)
    with open(path, "r+b") as f:
        f.seek(offs[k])
        f.write(bytes([data[offs[k]] ^ 0xFF]))
    return len(data)


def _kept_bytes(root):
    d = os.path.join(root, recorder.RIDES_DIR)
    return max([os.path.getsize(os.path.join(d, n)) for n in os.listdir(d)] or [0])


# fable review 261230 ride-4, fixed (decision 261230-164500-154): the full-scan repair stopped
# at the first byte it could not parse and removed the original: one bad byte at the first
# record of a 600 s part (no checkpoint) deleted the whole file, 599 intact records with it
def test_repair_keeps_a_part_it_cannot_read_past_its_first_messages(tmp_path):
    root = str(tmp_path)
    part = _cut_off(root)
    os.remove(recorder.ck_path(part))   # as a part without a valid checkpoint
    size = _damage_record(part, 0)
    done = recorder.recover(root)
    # the bytes are still there for a tool (a .bad, or the .part itself)
    assert _kept_bytes(root) >= size - 4096
    # and the ride is in the list with the records after the damage
    assert len(done) == 1 and fit.check(done[0]) == (599, 1)


# fable review 261230 ride-4, fixed: a file closed whole at Save with a clock correction left
# to do (the journal) and one bad byte in the middle at the next start was cut at that byte by
# the full-scan repair and the original removed
def test_journaled_file_damaged_in_the_middle_keeps_the_records_after_the_damage(tmp_path):
    root = str(tmp_path)
    clk, tel, r, rec = _ride(root)
    r.start()
    for i in range(600):
        if i == 60:
            clk.set_utc(clk.utc() + 3600)       # the clock steps: a correction is due
        _tick(clk, tel, r, i)
    rec.urgent = True                           # critical battery: journal only
    r.stop()
    part = rec.result.part
    assert rec.result.shift == 3600 and fit.check(part) == (600, 1)
    size = _damage_record(part, 300)
    done = recorder.recover(root)
    assert _kept_bytes(root) >= size - 4096     # not only the first 300 records
    assert len(done) == 1 and fit.check(done[0]) == (598, 1)


# ---- ride-5 ------------------------------------------------------------------------------------

# fable review 261230 ride-5, fixed for records: positions reached the file through the
# float `lat` / `lon` channels (24 bits on the device). The app hands the recorder the
# driver's integers; tests/mpy/test_position_flow.py checks the arithmetic on 32-bit floats.
def test_records_take_the_fix_in_integers_from_the_gnss_driver(tmp_path):
    import test_ui_helpers as UH
    if not UH.HAVE_GFX:
        pytest.skip("host gfx library not built")
    from c706.devices.gnss import Gnss
    from test_triage_nav import _Uart, _rmc
    import test_route_helpers as RH
    pts = RH.walk([(90, 400)], spacing=8.0)
    app = UH.make_app(tmp_path)
    app.gnss = Gnss(_Uart(), app.tel, clock=app.clock)
    rec = app.recorder
    assert rec is not None and rec.position is not None
    want = []
    app.ride.start()
    for i in range(20):
        app.clock.advance(1000)
        app.gnss.feed(_rmc(pts[i][0], pts[i][1], True))
        app.tel.put("speed", 8.0)
        want.append((app.gnss.lat_e7, app.gnss.lon_e7))
        app.ride.tick()
    app.ride.stop()
    got = []
    with open(rec.last_path, "rb") as f:
        fit.scan(f.read(), lambda g, f_: got.append((f_.get(0), f_.get(1))) if g == 20 else None)
    assert len(got) == 20 and len(set(want)) == 20
    for (la, lo), (sla, slo) in zip(want, got):
        assert (sla, slo) == (fit.semicircles_e7(la), fit.semicircles_e7(lo))
        # semicircles back to 1e-7 degrees: the fix, to one unit (1.1 cm)
        assert abs(((sla * 1800000000 + (1 << 30)) >> 31) - la) <= 1
        assert abs(((slo * 1800000000 + (1 << 30)) >> 31) - lo) <= 1
