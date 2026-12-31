# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for decision 261230-114500-119 (UTC seconds are integers
end to end; external review finding 21d): run by tests/test_build_mpunix.py
under the unix port (plain asserts, no pytest). Its floats are single
precision, as on the ESP32: a float holds today's date in 128 s steps, so
every check here is exact to the second and fails there as soon as an epoch
passes through a float. CPython's doubles hide that."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")

import os  # noqa: E402

from c706 import compat  # noqa: E402
from c706.compat import ManualClock  # noqa: E402
from c706.devices import gnss, timeutil  # noqa: E402
from c706.hal.base import UtcClock  # noqa: E402
from c706.record import fit, history, recorder  # noqa: E402
from c706.telemetry import sources  # noqa: E402
from c706.telemetry.profile import Profile  # noqa: E402
from c706.telemetry.ride import Ride  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402

WORK = "build/mpy-utc"
T0 = 1798632000 + 97                  # 2026-12-30 12:01:37 UTC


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


def _nmea(body):
    c = 0
    for ch in body:
        c ^= ord(ch)
    return ("$%s*%02X\r\n" % (body, c)).encode()


def _rmc(t, fix=True, frac="000"):
    y, mo, d, hh, mm, ss = timeutil.civil_from_unix(t)
    return _nmea("GNRMC,%02d%02d%02d.%s,%s,5236.0000,N,00042.0000,W,15.5,0.0,%02d%02d%02d,,,A" % (
        hh, mm, ss, frac, "A" if fix else "V", d, mo, y % 100))


def _rig():
    mc = ManualClock(None, (1 << 30) - 20000)       # the tick counter wraps during the test
    uc = UtcClock(mc.ticks_ms)
    tel = Telemetry(uc)
    g = gnss.Gnss(None, tel, clock=mc)
    g.utc_clock = uc
    return mc, uc, tel, g


def test_gnss_time_is_whole_seconds_every_second():
    mc, uc, tel, g = _rig()
    for i in range(300):                            # five minutes: over two 128 s steps
        mc.advance(1000)
        g.feed(_rmc(T0 + i, frac="50"))
        u = uc.utc()
        assert isinstance(u, int) and u == T0 + i, (i, u)
        assert isinstance(g.utc_s, int) and g.utc_s == T0 + i
        assert isinstance(tel.get("utc"), int) and tel.utc() == T0 + i
    assert uc.source == "gnss"


def test_clock_setters_take_whole_seconds():
    mc = ManualClock(None, 1000)
    uc = UtcClock(mc.ticks_ms)
    uc.set_rtc(T0)
    assert uc.utc() == T0 and uc.source == "rtc"
    mc.advance(5000)
    assert uc.utc() == T0 + 5
    uc.set_net(T0 + 9)
    assert uc.utc() == T0 + 9 and uc.source == "net"
    # a float from any caller is stored as an int: utc() can never be a float
    for setter in (uc.set_rtc, uc.set_net, uc.set_gnss):
        setter(float(T0))
        assert isinstance(uc.utc(), int)
    uc2 = UtcClock(mc.ticks_ms)
    uc2.set_gnss(T0 + 3, False)                     # a date without a fix
    mc.advance(2000)
    assert uc2.utc() == T0 + 5 and uc2.source == "gnss_nofix"


def test_rtc_offset_learned_from_gnss_is_exact():
    mc, uc, tel, g = _rig()
    uc.set_rtc(T0 - 40)                             # the nRF RTC is 40 s slow
    mc.advance(1000)
    g.feed(_rmc(T0 + 1))
    assert uc.utc() == T0 + 1
    mc.advance(10000)                               # the fix is lost: RTC + learned offset
    uc.set_rtc(T0 - 40 + 11)
    u = uc.utc()
    assert uc.source == "rtc" and u == T0 + 11, (uc.source, u - T0)
    assert uc.gnss_utc() is None


def test_ride_file_times_follow_the_clock_exactly():
    root = WORK + "/ride"
    _clean(root)
    mc, uc, tel, g = _rig()
    prof = Profile({"tz_min": 60})
    ride = Ride(tel, prof)
    rec = recorder.Recorder(tel, ride, root)
    true = [T0]

    def step(fix):
        mc.advance(1000)
        true[0] += 1
        uc.set_rtc(true[0])
        g.feed(_rmc(true[0], fix))
        tel.put("speed", 8.0)
        ride.tick()

    for _ in range(5):
        step(True)
    t_start = true[0]
    ride.start()
    assert isinstance(ride.total.start_utc, int) and ride.total.start_utc == t_start
    for i in range(200):
        step(i < 190)                               # no fix for the last 10 s
    ride.stop()
    assert rec.retimed == 0, rec.retimed            # no clock correction: nothing stepped
    assert rec.last_path is not None
    assert rec.last_path.endswith(recorder.ride_name(t_start, 60)), rec.last_path
    ts = []
    f = open(rec.last_path, "rb")
    data = f.read()
    f.close()
    fit.scan(data, lambda gn, fl: ts.append(fl.get(253) + fit.EPOCH_UNIX) if gn == 20 else None)
    assert len(ts) == 200 and ts[0] == t_start + 1 and ts[-1] == true[0], (len(ts), ts[0] - t_start,
                                                                          ts[-1] - true[0])
    for i in range(1, len(ts)):
        assert ts[i] - ts[i - 1] == 1
    s = history.tail_summary(rec.last_path, "x")
    assert s["start"] == t_start and s["elapsed"] == 200 and s["tz"] == 60, s
    back = history.unpack(history.pack(dict(s, id="20261230-130142")))
    assert back["start"] == t_start
    _clean(root)


class _Matcher:
    state = "on"
    along = 1000.0

    def update(self, *a):
        pass

    def left(self):
        return 3000.0


class _Active:
    matcher = _Matcher()
    tracker = None
    name = "r"

    def asc_left(self):
        return None


class _RideGet:
    state = "running"

    def get(self, k):
        return 7.5 if k == "speed_avg_moving" else None


class _App:
    root = None
    stack = ()
    popup = None

    def __init__(self, tel):
        self.tel = tel
        self.ride = _RideGet()

    def position_e7(self):
        return 526000000, -7000000


def test_arrival_time_and_time_fields_are_exact():
    from c706.route.nav import Nav
    mc = ManualClock(T0, 1000)
    tel = Telemetry(mc)
    nav = Nav(_App(tel))
    nav.active = _Active()
    nav.tick()
    eta = tel.get("route_eta")
    assert isinstance(eta, int) and eta == T0 + 400, eta - T0     # 3000 m at 7.5 m/s
    mc.advance(1000)
    assert sources._time_to_go(tel, None) == 399
    assert sources._clock(tel, None) == T0 + 1


def test_sun_times_are_whole_seconds():
    from c706.telemetry.sun import Sun
    s = Sun()
    s.set_position(52.6, -0.7)
    r = s.today(T0, 0)
    assert isinstance(r[0], int) and isinstance(r[1], int)
    day = (T0 // 86400) * 86400
    # 30 December at 52.6 N: up at about 08:15 UTC, down at about 15:55 UTC
    assert 8 * 3600 < r[0] - day < 8 * 3600 + 1800, r[0] - day
    assert 15 * 3600 + 2400 < r[1] - day < 16 * 3600 + 600, r[1] - day
    assert s.is_day(T0, 0) is True
