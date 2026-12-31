# SPDX-License-Identifier: GPL-3.0-or-later
"""The full repair of a damaged ride file (decision 261230-164500-154, fable
review 261230 ride-4 and ride-6): it goes on past a damaged region where the
messages can be found again, reads its copy back before the copy gets a
name, keeps a damaged original as <name>.fit.bad, and works in pieces
without a file-sized buffer (the unix port test runs it in a small heap).

Synthetic rides only."""

import asyncio
import errno
import os
import random
import struct
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from c706 import compat  # noqa: E402
from c706 import main as M  # noqa: E402
from c706.record import fit, history, recorder  # noqa: E402
from c706.telemetry import profile, ride, store  # noqa: E402

from sim import replay_check  # noqa: E402

T0 = 1782028800                 # 2026-06-21 08:00:00 UTC
STEP = 3600
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))
NAME = "20260621-080000.fit"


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
    tel.put("power", 200 + i % 50)
    tel.put("hr", 120 + i % 30)
    clk.advance(1000)
    r.tick()


def _cut_off(root, seconds=600, ckpt=False, laps=()):
    """A ride cut by a power loss: its .part (and checkpoint when asked)."""
    clk, tel, r, rec = _ride(root)
    r.start()
    for i in range(seconds):
        if i in laps:
            r.lap()
        _tick(clk, tel, r, i)
    rec.close()
    part = rec._parts[0]
    if not ckpt:
        os.remove(recorder.ck_path(part))
    return part


def _layout(path):
    """(offsets of the record headers, offsets of the definition headers)."""
    with open(path, "rb") as f:
        data = f.read()
    recs = []
    fit.scan(data, lambda g, d, o, fl: recs.append(o - 1) if g == 20 else None, None, True)
    defs = {}
    pos = data[0]
    known = {}
    end = len(data)
    declared = struct.unpack_from("<I", data, 4)[0]
    if declared:
        end = pos + declared
    while pos < end:
        h = data[pos]
        if h & 0x40:
            nf = data[pos + 5]
            g = data[pos + 3] | (data[pos + 4] << 8)
            defs.setdefault(g, pos)
            known[h & 15] = sum(data[pos + 6 + 3 * j + 1] for j in range(nf))
            pos += 6 + 3 * nf
        else:
            if h not in known:
                break
            pos += 1 + known[h]
    return recs, defs, len(data)


def _poke(path, off, data):
    with open(path, "r+b") as f:
        f.seek(off)
        f.write(data)


def _flip(path, off):
    with open(path, "rb") as f:
        f.seek(off)
        b = f.read(1)
    _poke(path, off, bytes([b[0] ^ 0xFF]))


def _names(root):
    return sorted(os.listdir(os.path.join(root, recorder.RIDES_DIR)))


def _decoded(path):
    """The repaired file through an independent reader (CRC checked): its
    records in order, one second or more apart."""
    d = replay_check.decode(path)
    ts = [r[0] for r in d["records"]]
    assert ts == sorted(ts) and len(set(ts)) == len(ts)
    assert d["session"] is not None
    return d


def _recover(root):
    done = recorder.recover(root)
    assert not [n for n in _names(root) if n.endswith(".tmp") or n.endswith(".part")]
    return done


# ---- one damaged byte ------------------------------------------------------------------------

@pytest.mark.parametrize("k", [0, 1, 300, 598])
def test_one_damaged_record_costs_it_and_the_message_before(tmp_path, k):
    """The record with the damaged byte cannot be read; the message before
    it is left out too (the damage may have begun inside it: nothing in a
    FIT message says so)."""
    root = str(tmp_path)
    part = _cut_off(root)
    recs, _, size = _layout(part)
    _flip(part, recs[k])
    done = _recover(root)
    assert _names(root) == [NAME, NAME + ".bad"]
    want = 599 if k == 0 else 598                       # before record 0: the start event
    assert fit.check(done[0]) == (want, 1)              # read back: whole, with a session
    d = _decoded(done[0])
    assert len(d["records"]) == want
    # the original is kept as it was, under a name the repair leaves alone
    assert os.path.getsize(os.path.join(root, recorder.RIDES_DIR, NAME + ".bad")) == size
    assert recorder.recover(root) == [] and _names(root) == [NAME, NAME + ".bad"]
    rides, bad = history.scan(root)
    assert list(rides) == [NAME[:-4]] and [n for n, _ in bad] == [NAME + ".bad"]


def test_damaged_last_record_is_a_torn_end(tmp_path):
    """Nothing can be found after the last record: a short unreadable end is
    what a power cut leaves, and no .bad is kept for it."""
    root = str(tmp_path)
    part = _cut_off(root)
    recs, _, _ = _layout(part)
    _flip(part, recs[599])
    done = _recover(root)
    assert _names(root) == [NAME] and fit.check(done[0]) == (599, 1)


def test_damage_in_a_definition_keeps_the_messages_under_it(tmp_path):
    """The record definition's header byte is gone: the records are read
    with the layout this firmware writes."""
    root = str(tmp_path)
    part = _cut_off(root)
    _, defs, _ = _layout(part)
    _flip(part, defs[20])
    done = _recover(root)
    assert fit.check(done[0]) == (600, 1)
    d = _decoded(done[0])
    assert len(d["records"]) == 600 and d["records"][0][3] == 200
    assert NAME + ".bad" in _names(root)


def test_a_definition_damaged_into_another_layout(tmp_path):
    """A field size in the record definition changed: the definition still
    looks like one. The records are found again with the firmware's own."""
    root = str(tmp_path)
    part = _cut_off(root)
    _, defs, _ = _layout(part)
    off = defs[20] + 6 + 3 * 6 + 1          # the size of the seventh field (heart rate)
    _poke(part, off, b"\x03")
    done = _recover(root)
    n, sessions = fit.check(done[0])
    assert n >= 598 and sessions == 1
    d = replay_check.decode(done[0])
    good = [r for r in d["records"] if r[3] is not None and 200 <= r[3] < 250]
    assert len(good) >= 598


def test_damaged_file_header_keeps_the_ride(tmp_path):
    root = str(tmp_path)
    part = _cut_off(root)
    _poke(part, 0, b"\xa5" * 14)
    done = _recover(root)
    assert fit.check(done[0]) == (600, 1)
    d = _decoded(done[0])
    assert len(d["records"]) == 600
    assert _names(root) == [NAME, NAME + ".bad"]


def test_damaged_head_gets_a_file_id(tmp_path):
    """The file's first messages are gone: the copy starts with a file_id of
    its own, or a reader would refuse it."""
    import fitdecode
    root = str(tmp_path)
    part = _cut_off(root)
    _poke(part, 14, bytes(60))
    done = _recover(root)
    assert fit.check(done[0]) == (600, 1)
    with fitdecode.FitReader(done[0], check_crc=fitdecode.CrcCheck.RAISE) as fr:
        first = [m for m in fr if isinstance(m, fitdecode.FitDataMessage)][0]
    assert first.name == "file_id" and first.get_value("type") == "activity"


# ---- damaged regions -------------------------------------------------------------------------

@pytest.mark.parametrize("fill", ["zero", "ff", "random", "stale"])
def test_three_damaged_blocks(tmp_path, fill):
    root = str(tmp_path)
    part = _cut_off(root, laps=(200, 400))
    recs, _, size = _layout(part)
    rnd = random.Random(7)
    with open(part, "rb") as f:
        orig = f.read()
    for at in (recs[50] + 7, recs[290] + 3, recs[500] + 20):
        if fill == "zero":
            blk = bytes(512)
        elif fill == "ff":
            blk = b"\xff" * 512
        elif fill == "random":
            blk = bytes(rnd.getrandbits(8) for _ in range(512))
        else:
            # a block of an older ride: whole records, an hour earlier
            blk = b""
            for j in range(18):
                rec = bytearray(orig[recs[j]:recs[j + 1]])
                t = struct.unpack_from("<I", rec, 1)[0]
                struct.pack_into("<I", rec, 1, t - 3600)
                blk += bytes(rec)
            blk = blk[5:517]
        _poke(part, at, blk)
    done = _recover(root)
    n, sessions = fit.check(done[0])
    assert sessions == 1 and 600 - 3 * 20 <= n < 600
    d = _decoded(done[0])
    ts = [r[0] for r in d["records"]]
    assert ts[0] >= T0 and ts[-1] <= T0 + 601           # nothing from the damaged blocks
    assert all(r[3] is not None and 200 <= r[3] < 250 for r in d["records"])
    assert NAME + ".bad" in _names(root)
    assert os.path.getsize(os.path.join(root, recorder.RIDES_DIR, NAME + ".bad")) == size


def test_unreadable_from_the_middle_on(tmp_path):
    """Nothing can be found again: the records before the damage are the
    ride, and the original is kept for a tool."""
    root = str(tmp_path)
    part = _cut_off(root)
    recs, _, size = _layout(part)
    rnd = random.Random(3)
    _poke(part, recs[300], bytes(rnd.getrandbits(8) for _ in range(size - recs[300])))
    done = _recover(root)
    assert fit.check(done[0]) == (300, 1)
    assert _names(root) == [NAME, NAME + ".bad"]


def test_no_message_is_made_from_random_bytes():
    """The search needs several messages in a row whose times follow each
    other: 300 KB of random bytes hold none."""
    import io
    rnd = random.Random(11)
    head = bytes(fit.header(0))
    buf = bytearray(head)
    m = recorder.EVENT
    buf.append(0x40 | 5)
    buf.extend(m.definition)
    buf.append(5)
    buf.extend(bytes(m.pack((fit.ts(T0), 0, 0, 0, 0))))
    good = len(buf)
    buf.extend(bytes(rnd.getrandbits(8) for _ in range(300000)))
    sv = fit.Salvage(io.BytesIO(bytes(buf)), len(buf), recorder._assumed())
    n = 0
    while sv.next() is not None:
        n += 1
    assert n == 1 and sv.tail == len(buf) - good and sv.skipped == 0


def test_file_without_a_record_is_removed_or_kept_by_size(tmp_path):
    d = tmp_path / recorder.RIDES_DIR
    d.mkdir(parents=True)
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    rec.close()                                         # started, not one second ridden
    assert recorder.recover(str(tmp_path)) == [] and _names(str(tmp_path)) == []
    part = _cut_off(str(tmp_path))
    recs, _, size = _layout(part)
    _poke(part, recs[0], b"\xff" * (size - recs[0]))    # every record unreadable
    assert recorder.recover(str(tmp_path)) == []
    assert _names(str(tmp_path)) == [NAME + ".bad"]


# ---- with a checkpoint -----------------------------------------------------------------------

def test_checkpoint_repair_is_read_back_and_falls_to_the_full_repair(tmp_path):
    """The repair from a checkpoint reads only the end of the file; a
    damaged message before it used to be listed as a ride no reader takes."""
    root = str(tmp_path)
    part = _cut_off(root, ckpt=True)
    recs, _, _ = _layout(part)
    _flip(part, recs[300])
    done = _recover(root)
    assert fit.check(done[0]) == (598, 1)
    d = _decoded(done[0])
    assert len(d["records"]) == 598
    assert _names(root) == [NAME, NAME + ".bad"]


def test_checkpoint_repair_with_a_changed_value_keeps_every_record(tmp_path):
    """A byte inside a record changed: the file's CRC no longer holds, the
    messages do. Every one is copied and the copy is whole."""
    root = str(tmp_path)
    part = _cut_off(root, ckpt=True)
    recs, _, _ = _layout(part)
    _flip(part, recs[300] + 20)
    done = _recover(root)
    assert fit.check(done[0]) == (600, 1)
    assert _names(root) == [NAME]


def test_checkpoint_repair_of_a_sound_file_is_unchanged(tmp_path):
    root = str(tmp_path)
    _cut_off(root, ckpt=True)
    done = _recover(root)
    assert fit.check(done[0]) == (600, 1) and _names(root) == [NAME]
    d = _decoded(done[0])
    assert len(d["laps"]) == 1 and d["session"]["total_timer_time"] == 600


def test_long_unreadable_end_after_the_checkpoint_goes_to_the_full_repair(tmp_path):
    root = str(tmp_path)
    part = _cut_off(root, ckpt=True)
    with open(part, "ab") as f:
        f.write(b"\xff" * 6000)                         # more than a torn write
    done = _recover(root)
    assert fit.check(done[0]) == (600, 1)
    assert _names(root) == [NAME, NAME + ".bad"]


# ---- the journaled path ----------------------------------------------------------------------

def test_journaled_file_damaged_in_the_middle_is_salvaged_and_corrected(tmp_path):
    root = str(tmp_path)
    clk, tel, r, rec = _ride(root)
    r.start()
    for i in range(600):
        if i == 60:
            clk.set_utc(clk.utc() + STEP)
        _tick(clk, tel, r, i)
    rec.urgent = True                                   # critical battery: journal only
    r.stop()
    part = rec.result.part
    assert rec.result.shift == STEP and fit.check(part) == (600, 1)
    recs, _, size = _layout(part)
    _flip(part, recs[300])
    done = _recover(root)
    assert [os.path.basename(p) for p in done] == ["20260621-090000.fit"]
    assert _names(root) == [NAME + ".bad", "20260621-090000.fit"]
    assert fit.check(done[0]) == (598, 1)
    d = _decoded(done[0])
    # the ride's own session (its totals count the lost second too), on the clock
    assert d["session"]["total_timer_time"] == 600
    assert abs(d["records"][0][0] - (T0 + STEP)) <= 2


# ---- failures of the repair itself -----------------------------------------------------------

def test_copy_that_does_not_read_back_keeps_the_original(tmp_path, monkeypatch):
    root = str(tmp_path)
    part = _cut_off(root)
    size = os.path.getsize(part)
    monkeypatch.setattr(recorder, "_reads_back", lambda p: False)
    assert recorder.recover(root) == []
    assert _names(root) == [NAME + ".bad"]
    assert os.path.getsize(os.path.join(root, recorder.RIDES_DIR, NAME + ".bad")) == size


class _Full:
    """open() that refuses writes to the repair's copy after `limit` bytes."""

    def __init__(self, limit):
        self.limit = limit
        self.on = True

    def open(self, path, mode="r", *a, **kw):
        f = open(path, mode, *a, **kw)
        if not self.on or not path.endswith(".tmp"):
            return f
        outer = self

        class F:
            def write(self, b):
                outer.limit -= len(b)
                if outer.limit < 0:
                    raise OSError(errno.ENOSPC, "injected")
                return f.write(b)

            def __getattr__(self, k):
                return getattr(f, k)
        return F()


def test_storage_error_during_the_copy_leaves_the_part_and_no_copy(tmp_path, monkeypatch):
    root = str(tmp_path)
    part = _cut_off(root)
    full = _Full(5000)
    monkeypatch.setattr(recorder, "open", full.open, raising=False)
    assert recorder.recover(root) == []
    assert _names(root) == [NAME + ".part"]             # as it was; no .tmp
    full.on = False
    done = recorder.recover(root)
    assert fit.check(done[0]) == (600, 1) and _names(root) == [NAME]


def test_power_cut_after_the_copy_got_its_name(tmp_path, monkeypatch):
    """The copy has its name and the damaged original is still a .part: the
    next start repairs again and ends in the same state; the ride is listed
    once."""
    root = str(tmp_path)
    part = _cut_off(root)
    recs, _, _ = _layout(part)
    _flip(part, recs[10])

    class Cut(BaseException):
        pass

    real = compat.rename

    def rename(src, dst):
        if dst.endswith(recorder.BAD):
            raise Cut()
        return real(src, dst)

    monkeypatch.setattr(compat, "rename", rename)
    with pytest.raises(Cut):
        recorder.repair(part)
    monkeypatch.setattr(compat, "rename", real)
    assert _names(root) == [NAME, NAME + ".part"]
    assert history.scan(root)[0] == {}                  # not listed while its .part is there
    done = _recover(root)
    assert fit.check(done[0]) == (598, 1) and _names(root) == [NAME, NAME + ".bad"]


# ---- what the rider is told ------------------------------------------------------------------

class _App:
    def __init__(self, root):
        self.root = root
        self.profile = None
        self.full_renders = 1
        self.powered_off = False
        self.notes = []

    def notify(self, title, text=None, ms=None):
        self.notes.append((title, text))


def test_rider_is_told_when_a_recovered_ride_has_a_damaged_original(tmp_path, monkeypatch):
    root = str(tmp_path)
    part = _cut_off(root)
    recs, _, _ = _layout(part)
    _flip(part, recs[100])
    monkeypatch.setattr(M, "RECOVER_DELAY_MS", 0)
    app = _App(root)
    done = asyncio.run(M.recover_task(app, M.pending_parts(root)))
    assert len(done) == 1 and app.recover_failed == []
    assert app.notes == [("Ride recovered in part", NAME + ": damaged file kept")]


# ---- memory (ride-6) -------------------------------------------------------------------------

MPY_SCRIPT = r'''
import sys, gc
sys.path.insert(0, sys.argv[1])
from c706.record import recorder, fit
gc.collect()
free = gc.mem_free()
done = recorder.recover(sys.argv[2])
print("RESULT %d %d" % (len(done), free))
'''


@pytest.mark.parametrize("damage", [False, True])
def test_six_hour_part_is_repaired_in_a_small_heap(tmp_path, damage):
    """fable review 261230 ride-6: the full repair held the file twice in
    memory; a 6 h part (about 630 KB) failed with 1.3 MB free at every
    start. It now works in pieces: here in a 400 KB heap, modules included."""
    if not os.path.exists(MPY):
        pytest.skip("no MicroPython unix port (tools/mpunix.sh)")
    root = str(tmp_path / "sd")
    part = _cut_off(root, 6 * 3600)
    size = os.path.getsize(part)
    assert size > 600000
    if damage:
        recs, _, _ = _layout(part)
        _poke(part, recs[9000] + 5, bytes(2048))
    script = str(tmp_path / "repair.py")
    with open(script, "w") as f:
        f.write(MPY_SCRIPT)
    r = subprocess.run([MPY, "-X", "heapsize=400k", script, os.path.join(ROOT, "src"), root],
                       capture_output=True, text=True, timeout=300)
    line = [ln for ln in r.stdout.splitlines() if ln.startswith("RESULT ")]
    assert line, r.stdout + r.stderr
    n_done, free = [int(x) for x in line[0].split()[1:]]
    assert n_done == 1 and free < size
    n, sessions = fit.check(os.path.join(root, recorder.RIDES_DIR, NAME))
    assert sessions == 1
    if damage:
        assert 21600 - 80 <= n < 21600 and NAME + ".bad" in _names(root)
    else:
        assert n == 21600 and _names(root) == [NAME]
