# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for merging rides (c706.record.merge, decision
261230-135100-143): run by tests/test_build_mpunix.py under the unix port
(plain asserts, no pytest). Two parts recorded by the real recorder (one cut
off and repaired, one saved) are merged in steps; the merged file is read
back, its totals are those of its records, the parts are gone and the
history counts the outing once. The heap a merge needs does not grow with
the ride, and a merge cut after its journal is finished by recover()."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")

import gc  # noqa: E402
import os  # noqa: E402

from c706 import compat  # noqa: E402
from c706.compat import ManualClock  # noqa: E402
from c706.link import store as link_store  # noqa: E402
from c706.record import fit, history, merge, recorder  # noqa: E402
from c706.telemetry.profile import Profile  # noqa: E402
from c706.telemetry.ride import Ride  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402

WORK = "build/mpy-merge"
T0 = 1798624800                       # 2026-12-30 10:00:00 UTC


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


def _ride(root, t0):
    clock = ManualClock(utc=t0, ticks=(1 << 30) - 4000)
    tel = Telemetry(clock)
    ride = Ride(tel, Profile({"tz_min": 0, "ftp": 250}))
    rec = recorder.Recorder(tel, ride, root)
    return clock, tel, ride, rec


def _tick(clock, tel, ride, t):
    tel.put("power", 180 + (t % 40))
    tel.put("hr", 130 + (t % 20))
    tel.put("speed", 8.0)
    tel.put("alt", 100.0 + t * 0.1)
    tel.put("lat", 52.6 + t * 0.00007)
    tel.put("lon", -0.7)
    clock.advance(1000)
    ride.tick()


def _parts(root, n1, n2, gap=300):
    """A ride cut off after n1 s and repaired, and one of n2 s saved `gap`
    seconds later; -> their ids."""
    clock, tel, ride, rec = _ride(root, T0)
    ride.start()
    for t in range(n1):
        if t == n1 // 2:
            ride.lap()
        _tick(clock, tel, ride, t)
    rec.close()
    done = recorder.recover(root)
    assert len(done) == 1
    a = done[0].rsplit("/", 1)[-1][:-4]
    clock, tel, ride, rec = _ride(root, T0 + n1 + gap)
    ride.start()
    for t in range(n2):
        _tick(clock, tel, ride, t)
    ride.stop()
    assert rec.result.state == recorder.SAVE_COMPLETE
    return a, rec.last_path.rsplit("/", 1)[-1][:-4]


def _rides(root):
    return sorted(n for n in os.listdir(root + "/" + recorder.RIDES_DIR) if ".fit" in n)


def test_two_parts_merge_in_steps():
    root = WORK + "/two"
    _clean(root)
    a, b = _parts(root, 600, 400)
    h = history.History(root)
    h.hold()
    h.catch_up(5000)
    assert h.count() == 2
    st = link_store.RideStore(root)
    m = merge.Merge(root, [a, b], h, st)
    steps = 0
    last = 0.0
    while m.step():
        steps += 1
        p = m.progress()
        assert last <= p <= 1.0, (last, p)
        last = p
    assert m.state == "done" and m.id == a + "-1", (m.state, m.error)
    assert steps > 30
    assert _rides(root) == [a + "-1.fit"]
    path = merge.fit_path(root, m.id)
    assert fit.check(path) == (1000, 1)
    s = h.find(m.id)
    assert h.count() == 1 and s["timer"] == 1000 and s["elapsed"] == 1300
    assert s["laps"] == 3 and not s["gaps"] and s["power_avg"] and s["np"]
    assert h.totals(T0 + 3600, 0)[3][1] == 1             # all rides: one
    h.unhold()
    rows, nxt = st.rows()
    assert len(rows) == 1 and rows[0]["parts"] == [a, b] and not rows[0]["synced"]
    # the records in time order, one distance count, a stop and a start at the join
    f = open(path, "rb")
    data = f.read()
    f.close()
    ts = []
    dist = []
    ev = []
    notes = []

    def on(g, fields):
        if g == 20:
            ts.append(fields[253])
            dist.append(fields[5])
        elif g == 21 and fields[0] == 0:
            ev.append(fields[1])
        elif g >= 0xFF00:
            notes.append(g)

    assert fit.scan(data, on) == len(data) - 2
    assert len(ts) == 1000 and ts == sorted(ts) and dist == sorted(dist)
    assert ev == [0, 4, 0, 4] and notes == []
    _clean(root)


def test_merge_cut_after_its_journal_is_finished_at_the_start():
    root = WORK + "/cut"
    _clean(root)
    a, b = _parts(root, 200, 200)
    m = merge.Merge(root, [a, b])
    while m.phase < merge.SWAP:
        m.step()
    real = compat.rename
    n = [0]

    def rename(src, dst):
        n[0] += 1
        if n[0] == 2:
            raise KeyboardInterrupt()         # the supply goes before the merged file is named
        return real(src, dst)

    compat.rename = rename
    try:
        m.step()
        raise AssertionError("not cut")
    except KeyboardInterrupt:
        pass
    finally:
        compat.rename = real
    assert _rides(root) == [a + "-1.fit.mrg", a + ".fit", b + ".fit"]
    assert merge.recover(root) == (a + "-1", [a, b])
    assert _rides(root) == [a + "-1.fit"]
    assert fit.check(merge.fit_path(root, a + "-1")) == (400, 1)
    assert recorder.sweep(root) == 0
    _clean(root)


def test_failed_merge_leaves_the_parts():
    root = WORK + "/fail"
    _clean(root)
    a, b = _parts(root, 200, 200, gap=-100)       # the second starts before the first ends
    m = merge.Merge(root, [a, b])
    assert m.run() is None and m.error == "These rides overlap in time"
    assert _rides(root) == [a + ".fit", b + ".fit"]
    _clean(root)


def _heap(root, ids):
    m = merge.Merge(root, ids)
    gc.collect()
    base = gc.mem_alloc()
    peak = 0
    while m.step():
        gc.collect()
        used = gc.mem_alloc() - base
        if used > peak:
            peak = used
    assert m.state == "done", m.error
    return peak


def test_heap_does_not_grow_with_the_ride():
    if not hasattr(gc, "mem_alloc"):
        return                        # CPython collects this file too: see tests/test_ride_merge.py
    short = WORK + "/short"
    long_ = WORK + "/long"
    _clean(short)
    _clean(long_)
    ids_s = _parts(short, 300, 300)
    ids_l = _parts(long_, 3000, 3000)
    hs = _heap(short, ids_s)
    hl = _heap(long_, ids_l)
    # live heap between steps: the block, the output buffer, the totals
    assert hl < hs + 4096 and hl < 32768, (hs, hl)
    _clean(short)
    _clean(long_)
