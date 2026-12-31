# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for the ride history (c706.record.history): run by
tests/test_build_mpunix.py under the unix port (plain asserts, no pytest;
32-bit floats). A synthetic ride recorded there gives the same summary from
its FIT session as from its totals, a copy without the session is worked
out from its records, and the catalog appends, reloads, forgets and totals
as on CPython."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")

import os  # noqa: E402

from c706 import compat  # noqa: E402
from c706.compat import ManualClock  # noqa: E402
from c706.record import history, recorder  # noqa: E402
from c706.telemetry.profile import Profile  # noqa: E402
from c706.telemetry.ride import Ride  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402

WORK = "build/mpy-history"
T0 = 1798538400                       # 2026-12-29 10:00:00 UTC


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


def _ride(root, seconds, t0, stop=True):
    clock = ManualClock(utc=t0, ticks=1000)
    tel = Telemetry(clock)
    prof = Profile({"tz_min": 60, "ftp": 250, "auto_lap_m": 2000})
    ride = Ride(tel, prof)
    rec = recorder.Recorder(tel, ride, root)
    ride.start()
    for t in range(seconds):
        tel.put("power", 180 + (t % 40))
        tel.put("hr", 130 + (t % 20))
        tel.put("cadence", 88)
        tel.put("speed", 8.0 + (t % 10) * 0.1)
        tel.put("alt", 100.0 + (t % 300) * 0.2)
        clock.advance(1000)
        ride.tick()
    if stop:
        ride.stop()
    return ride, rec


def test_session_summary_and_records_scan():
    root = WORK + "/a"
    _clean(root)
    ride, rec = _ride(root, 400, T0)
    rid = rec.last_path.rsplit("/", 1)[1][:-4]
    assert rid == "20261229-110000", rid
    a = history.tail_summary(rec.last_path, rid)
    b = history.from_acc(ride.total, ride.laps_done, ride.profile, None, rid, 60,
                         ride.types.type)
    b["size"] = compat.file_size(rec.last_path)
    for k in a:
        assert a[k] == b[k], (k, a[k], b[k])
    assert a["timer"] == 400 and a["laps"] == ride.laps_done and a["power_avg"]
    r = history.unpack(history.pack(a))
    for k in a:
        assert r[k] == a[k] or abs(r[k] - a[k]) < 0.002, k
    # a ride cut off before its session: its totals come from the records
    ride2, rec2 = _ride(root, 300, T0 + 3600, stop=False)
    rec2.close()
    part = rec2.path
    os.rename(part, part[:-5])
    os.remove(recorder.ck_path(part))
    p = part[:-5]
    d = history.Derive(p, p.rsplit("/", 1)[1][:-4], compat.file_size(p))
    while d.step():
        pass
    s = d.result
    assert s["partial"] and abs(s["timer"] - 300) <= 1 and s["tz"] == 60, s
    assert abs(s["dist"] - int(ride2.total.dist_mm / 1000 + 0.5)) <= 1


def test_catalog():
    root = WORK + "/b"
    _clean(root)
    _ride(root, 120, T0)
    _ride(root, 120, T0 - 7 * 86400)
    h = history.History(root)
    h.hold()
    assert h.pending() == 2 and h.count() == 0
    h.catch_up()
    assert h.count() == 2 and h.get(0)["id"] == "20261229-110000"
    tot = h.totals(T0, 60)
    assert tot[0][0] == "week" and tot[0][1] == 1 and tot[3][1] == 2, tot
    h.unhold()
    h.hold()
    assert h.pending() == 0 and h.count() == 2
    h.forget("20261222-110000")
    assert h.count() == 1
    h.unhold()
    h.hold()
    assert h.count() == 1
    h.unhold()
    assert history._route_bytes("\u00e9" * 30) == ("\u00e9" * 12).encode()
    _clean(WORK)
