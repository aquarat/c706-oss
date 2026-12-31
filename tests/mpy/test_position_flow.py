# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for the positions in a ride file (fable review 261230
ride-5): run by tests/test_build_mpunix.py under the unix port, whose floats
are single precision like the device's (plain asserts, no pytest). A record
holds the fix to a semicircle when the recorder is given it in integers, and
the float path adds no error beyond the float's own step."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")

import os  # noqa: E402

from c706 import compat  # noqa: E402
from c706.compat import ManualClock  # noqa: E402
from c706.record import fit, recorder  # noqa: E402
from c706.telemetry.profile import Profile  # noqa: E402
from c706.telemetry.ride import Ride  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402

WORK = "build/mpy-position"
T0 = 1798632000                       # 2026-12-30 12:00:00 UTC

# made-up fixes in 1e-7 degrees, spread over the range (the far east and
# west are where single precision is coarsest)
FIXES = ((526000001, -7000003), (-338678123, 1512093017), (356894999, 1396917001),
         (377749295, -1224194155), (-1234567, 1799999000), (899999999, -1799999000),
         (10, -10), (0, 0), (473769111, 85417023))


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


def _exact(e7):
    """Semicircles of e7, rounded half away from zero, worked out another
    way than the firmware does (a division with remainder by 1.8e9)."""
    a = -e7 if e7 < 0 else e7
    q = (a * 2147483648) // 1800000000
    r = (a * 2147483648) - q * 1800000000
    if 2 * r >= 1800000000:
        q += 1
    return -q if e7 < 0 else q


def test_e7_to_semicircles_is_exact():
    for la, lo in FIXES:
        for e7 in (la, lo):
            assert fit.semicircles_e7(e7) == _exact(e7), e7
    assert fit.semicircles_e7(None) is None
    # 180 degrees east does not fit a sint32 and 2**31 - 1 means "invalid":
    # both ends stay inside the field
    assert fit.semicircles_e7(1800000000) == 2147483646
    assert fit.semicircles_e7(1799999999) == 2147483646
    assert fit.semicircles_e7(-1800000000) == -2147483646


def test_float_degrees_lose_only_the_floats_own_step():
    # the float nearest to the fix is all the channel can hold; the
    # conversion must not add to that. On a double build the bound is the
    # rounding to a semicircle.
    for la, lo in FIXES:
        for e7 in (la, lo):
            deg = e7 / 1e7
            back = int(deg * 1e7 + (0.5 if deg >= 0 else -0.5))
            got = fit.semicircles(deg)
            # the float's distance from the fix, in semicircles, plus one
            slack = abs(_exact(back) - _exact(e7)) + 2
            a = deg if deg >= 0 else -deg
            step = 1
            while step * 16777216 < a * 11930465:     # one float step in semicircles
                step *= 2
            assert abs(got - _exact(e7)) <= slack + step, (e7, got, _exact(e7), step)
    assert fit.semicircles(None) is None
    assert fit.semicircles(0.0) == 0 and fit.semicircles(90.0) == 1073741824
    assert fit.semicircles(-90.0) == -1073741824 and fit.semicircles(180.0) == 2147483646


def _ride(root):
    clock = ManualClock(utc=T0, ticks=(1 << 30) - 4000)
    tel = Telemetry(clock)
    ride = Ride(tel, Profile({"tz_min": 0}))
    rec = recorder.Recorder(tel, ride, root)
    return clock, tel, ride, rec


def _positions(path):
    out = []

    def on(g, f):
        if g == 20:
            out.append((f.get(0), f.get(1)))

    with open(path, "rb") as f:
        fit.scan(f.read(), on)
    return out


def test_records_hold_the_fix_to_a_semicircle():
    root = WORK + "/exact"
    _clean(root)
    clock, tel, ride, rec = _ride(root)
    fix = [None, None]
    rec.position = lambda: (fix[0], fix[1])
    ride.start()
    for la, lo in FIXES:
        fix[0] = la
        fix[1] = lo
        tel.put("lat", la / 1e7)
        tel.put("lon", lo / 1e7)
        tel.put("speed", 6.0)
        clock.advance(1000)
        ride.tick()
    ride.stop()
    assert rec.result.state == recorder.SAVE_COMPLETE
    got = _positions(rec.last_path)
    assert len(got) == len(FIXES)
    for k in range(len(FIXES)):
        la, lo = FIXES[k]
        assert got[k] == (_exact(la), _exact(lo)), (k, got[k])
        # and back in 1e-7 degrees: within one unit (1.1 cm)
        back = (got[k][1] * 1800000000 + (1 << 30)) >> 31
        assert -1 <= back - lo <= 1


def test_integers_of_another_position_are_not_taken():
    """The integers are used only while they are the position the lat / lon
    channels hold: a provider that lags (or has no fix) leaves the float
    channels to the record."""
    root = WORK + "/other"
    _clean(root)
    clock, tel, ride, rec = _ride(root)
    fix = [526000001, -7000003]
    rec.position = lambda: (fix[0], fix[1])
    ride.start()
    for la, lo in ((526000001, -7000003), (526100000, -7000003), (526200000, -7100000)):
        tel.put("lat", la / 1e7)
        tel.put("lon", lo / 1e7)
        tel.put("speed", 6.0)
        clock.advance(1000)
        ride.tick()
    fix[0] = fix[1] = None
    tel.put("lat", 52.63)
    tel.put("lon", -0.71)
    clock.advance(1000)
    ride.tick()
    ride.stop()
    got = _positions(rec.last_path)
    assert got[0] == (_exact(526000001), _exact(-7000003))
    for k, (la, lo) in ((1, (526100000, -7000003)), (2, (526200000, -7100000)),
                        (3, (526300000, -7100000))):
        assert abs(got[k][0] - _exact(la)) <= 80 and abs(got[k][1] - _exact(lo)) <= 80, (k, got[k])
        assert got[k] != (_exact(526000001), _exact(-7000003))
