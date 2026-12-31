# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for ride types and the e-bike profile (docs/design/
ebike.md): run by tests/test_build_mpunix.py under the unix port, whose
floats are single precision like the device's (plain asserts, no pytest).

The ANT+ LEV decoder's values, the ride type selector's 300 m rule on
float32 positions, a ride whose type a sensor sets (the head changed in
place, the CRC with it), e-bike records, the indoor rules, a finished ride
rewritten with another type and the same change finished from its journal,
and ANT+ preferred to BLE in the arbiter."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")

import os  # noqa: E402

from c706 import compat  # noqa: E402
from c706.compat import ManualClock  # noqa: E402
from c706.devices import ant_profiles as prof  # noqa: E402
from c706.link import store as link_store  # noqa: E402
from c706.record import fit, history, recorder, retype  # noqa: E402
from c706.sensors.arbiter import Arbiter  # noqa: E402
from c706.telemetry import ridetype as RT  # noqa: E402
from c706.telemetry.profile import Profile  # noqa: E402
from c706.telemetry.ride import Ride  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402

WORK = "build/mpy-ridetype"
T0 = 1798624800                       # 2026-12-30 10:00:00 UTC
SID = "ant:20:4242:5"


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


def _near(a, b, tol):
    return -tol <= a - b <= tol


def test_lev_decoder_values_in_single_precision():
    got = {}
    d = prof.make_decoder(prof.LEV, lambda ch, v, p: got.__setitem__(ch, v))
    d.page(bytes((3, 87, (4 << 3) | 1, 0, 0, 55, 253 & 0xFF, 0xF0 | (253 >> 8))), 0)
    assert got["ebike_battery"] == 87 and got["ebike_assist"] == 4 and got["ebike_assist_pct"] == 55
    assert _near(got["ebike_speed"] * 3.6, 25.3, 0.001)
    assert _near(got["wheel_speed"] * 3.6, 25.3, 0.001)
    d.page(bytes((2, 0x40, 0xE2, 0x01, 37, 0xF0, 0, 0xF0)), 0)          # odometer 123456 x 10 m
    assert got["ebike_odo"] == 1234560 and isinstance(got["ebike_odo"], int)
    assert got["ebike_range"] == 37000
    d.page(bytes((2, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF)), 0)     # everything at its maximum
    assert got["ebike_odo"] == 167772150 and got["ebike_range"] == 4095000
    assert _near(got["ebike_speed"] * 3.6, 409.5, 0.01)
    d.page(bytes((4, 0xFF, 0x23, 0xC1, 0xAB, 193, 0xD2, 0x04)), 0)
    assert d.cycles == 0x123 and _near(d.wh_km, 0xCAB / 10.0, 0.01)
    assert d.volts == 48.25 and _near(d.charge_km, 123.4, 0.01)
    d.page(bytes((5, 0xFF, 3 << 3, 0xF2, 0xF8, 0xFF, 0xFF, 0xFF)), 0)
    assert d.modes == 3 and d.wheel_mm == 2290 and got["ebike_mode"] == (4, 2, 3)
    assert d.mode_text() == "2/3"


def test_selector_distance_rule_on_float32_positions():
    s = RT.Selector(Profile({"ride_type": "road"}))
    s.start()
    lat = 52.6
    lon = -0.7
    # a parked bike: heard for 45 s while the ride rolls away, never moving
    for i in range(45):
        lat += 5.0 / 111195.0
        assert not s.tick(True, [(SID, "emtb", False)], lat, lon)
    assert s.type == "road"
    # a bike that travels along without showing movement: set at 300 m
    s.start()
    lat = 52.6
    n = 0
    while not s.tick(True, [(SID, "emtb", False)], lat, lon):
        lat += 4.0 / 111195.0
        n += 1
        assert n < 200
    assert s.type == "emtb" and 70 <= n <= 80, n      # 300 m at 4 m/s, float32 degrees
    # and by longitude at 52.6 degrees north
    s.start()
    lat = 52.6
    n = 0
    while not s.tick(True, [(SID, "emtb", False)], lat, lon):
        lon += 4.0 / (111195.0 * 0.6074)
        n += 1
        assert n < 200
    assert 70 <= n <= 80, n
    # its own movement: 30 s
    s.start()
    for i in range(29):
        assert not s.tick(True, [(SID, "ebike", True)], None, None)
    assert s.tick(True, [(SID, "ebike", True)], None, None) and s.type == "ebike"


def _ride(root, default="road"):
    clock = ManualClock(utc=T0, ticks=(1 << 30) - 4000)
    tel = Telemetry(clock)
    ride = Ride(tel, Profile({"tz_min": 0, "ftp": 250, "ride_type": default}))
    rec = recorder.Recorder(tel, ride, root)
    return clock, tel, ride, rec


def _tick(clock, tel, ride, t, extra=None):
    tel.put("power", 180 + (t % 40))
    tel.put("hr", 130 + (t % 20))
    tel.put("speed", 8.0)
    tel.put("alt", 100.0 + t * 0.1)
    tel.put("lat", 52.6 + t * 0.00007)
    tel.put("lon", -0.7)
    if extra:
        for k in extra:
            tel.put(k, extra[k])
    clock.advance(1000)
    ride.tick()


def _types(path):
    """(sport message, laps, session) sub_sports and the records' e-bike battery values."""
    out = [[], [], [], []]
    f = open(path, "rb")
    data = f.read()
    f.close()

    def on(g, v):
        if g == 12:
            out[0].append(v.get(1))
        elif g == 19:
            out[1].append(v.get(39))
        elif g == 18:
            out[2].append(v.get(6))
        elif g == 20 and v.get(118) is not None:
            out[3].append(v.get(118))
    fit.scan(data, on)
    return out


def test_sensor_sets_the_type_and_e_bike_records():
    root = WORK + "/a"
    _clean(root)
    clock, tel, ride, rec = _ride(root)
    votes = [(SID, "emtb", True)]
    ride.votes = lambda: votes
    ride.start()
    assert rec.rtype == "road"
    eb = {"ebike_battery": 76, "ebike_assist": 4, "ebike_range": 41000, "ebike_assist_pct": 55}
    for t in range(400):
        _tick(clock, tel, ride, t, eb if t >= 100 else None)
        if t == 200:
            ride.lap()
    assert ride.types.type == "emtb" and rec.rtype == "emtb"
    ride.stop()
    assert rec.result.state == recorder.SAVE_COMPLETE, rec.result.reason
    assert fit.check(rec.last_path) == (400, 1)            # the patched head: the CRC fits
    s, laps, sess, bat = _types(rec.last_path)
    assert s == [47] and laps == [47, 47] and sess == [47]
    assert len(bat) == 300 and bat[0] == 76
    sm = history.tail_summary(rec.last_path, "x")
    assert sm["type"] == "emtb" and sm["timer"] == 400
    _clean(root)


def test_indoor_ride_has_no_gnss_speed_distance_or_positions():
    root = WORK + "/b"
    _clean(root)
    clock, tel, ride, rec = _ride(root, "indoor")
    ride.start()
    assert tel.indoor
    for t in range(60):
        tel.put("power", 200)
        tel.put("cadence", 85)
        tel.put("gnss_speed", 1.4)                         # a drifting receiver
        tel.put("lat", 52.6 + (t % 3) * 0.00001)
        tel.put("lon", -0.7)
        clock.advance(1000)
        ride.tick()
    assert tel.get("speed") is None and ride.total.dist_mm == 0
    assert ride.state == "running" and ride.total.moving_ms == 60000
    for t in range(5):
        tel.put("power", 0)
        tel.put("cadence", 0)
        tel.put("gnss_speed", 1.4)
        clock.advance(1000)
        ride.tick()
    assert ride.state == "autopaused"
    ride.stop()
    pos = []
    f = open(rec.last_path, "rb")
    data = f.read()
    f.close()
    fit.scan(data, lambda g, v: pos.append(v.get(0)) if g == 20 else None)
    assert len(pos) >= 60 and pos == [None] * len(pos)
    assert _types(rec.last_path)[2] == [6]
    _clean(root)


def _saved(root, seconds=300):
    clock, tel, ride, rec = _ride(root)
    ride.start()
    for t in range(seconds):
        _tick(clock, tel, ride, t)
        if t == 100:
            ride.lap()
    ride.stop()
    assert rec.result.state == recorder.SAVE_COMPLETE
    return rec.last_path.rsplit("/", 1)[1][:-4]


def test_retype_a_finished_ride_in_steps():
    root = WORK + "/c"
    _clean(root)
    rid = _saved(root)
    p = retype.fit_path(root, rid)
    size = compat.file_size(p)
    h = history.get(root)
    h.hold()
    h.catch_up(5000)
    st = link_store.RideStore(root)
    job = retype.Job(root, rid, "emtb", h, st)
    n = 0
    while job.step():
        n += 1
    assert job.state == retype.DONE, job.error
    assert n >= 4 and job.records == 300 and job.changed == 4
    assert compat.file_size(p) == size and fit.check(p) == (300, 1)
    assert _types(p)[:3] == [[47], [47, 47], [47]]
    assert h.find(rid)["type"] == "emtb" and st.rows()[0][0]["type"] == "emtb"
    names = os.listdir(root + "/c706/rides")
    assert retype.JOURNAL not in names and (rid + ".fit.new") not in names
    h.unhold()
    _clean(root)


def test_retype_cut_after_its_journal_is_finished_at_start():
    root = WORK + "/d"
    _clean(root)
    rid = _saved(root)
    p = retype.fit_path(root, rid)
    job = retype.Job(root, rid, "gravel")
    while job.state < retype.SWAP:
        assert job.step()
    # the journal is written, the supply goes before the swap
    compat.atomic_write(root + "/c706/rides/" + retype.JOURNAL,
                        '{"v": 1, "id": "%s", "type": "gravel", "size": %d, "records": 300}'
                        % (rid, compat.file_size(p)))
    assert retype.file_key(p) == "road"
    recorder.unshare(root)                                 # the start-up order (main.sweep_rides)
    assert retype.recover(root) == (rid, "gravel")
    recorder.sweep(root)
    names = sorted(n for n in os.listdir(root + "/c706/rides") if ".fit" in n)
    assert names == [rid + ".fit"], names
    assert fit.check(p) == (300, 1) and _types(p)[:3] == [[46], [46, 46], [46]]
    assert retype.recover(root) is None
    # only the copy is left (cut between the removal and the rename)
    job = retype.Job(root, rid, "mtb")
    while job.state < retype.SWAP:
        assert job.step()
    compat.atomic_write(root + "/c706/rides/" + retype.JOURNAL,
                        '{"v": 1, "id": "%s", "type": "mtb", "size": %d, "records": 300}'
                        % (rid, compat.file_size(p)))
    os.remove(p)
    recorder.unshare(root)
    assert retype.recover(root) == (rid, "mtb")
    assert recorder.sweep(root) == 0
    assert fit.check(p) == (300, 1) and _types(p)[2] == [8]
    _clean(root)


def test_patch_and_crc_zeros():
    root = WORK + "/e"
    _clean(root)
    compat.makedirs(root)
    for n in (0, 1, 255, 256, 257, 3000):
        assert fit.crc_zeros(0x1234, n) == fit.crc16(0x1234, bytes(n)), n
    p = root + "/x.fit"
    w = fit.Writer(p)
    off = recorder.write_header_messages(w, T0, None, 0, "road")
    w.flush(True)
    for i in range(500):
        w.write(recorder.L_RECORD, recorder.RECORD, (fit.ts(T0 + i),) + (None,) * 11)
    w.flush(True)
    w.write(recorder.L_RECORD, recorder.RECORD, (fit.ts(T0 + 500),) + (None,) * 11)
    old = bytes(recorder.SPORT.pack(recorder.sport_values("road")))
    new = bytes(recorder.SPORT.pack(recorder.sport_values("gravel")))
    w.patch(off, old, new)                                 # on the medium, with a record buffered
    w.close()
    assert fit.check(p) == (501, 0)
    assert _types(p)[0] == [46]
    _clean(root)


def test_ant_is_preferred_to_ble_and_ble_is_the_fallback():
    clock = ManualClock(ticks=1000)
    tel = Telemetry(clock)
    arb = Arbiter(tel, clock.ticks_ms)
    ant = "ant:11"
    ble = "ble:c7:06:00:00:00:01"
    assert arb.put(ble, "power", 200, 3)
    clock.advance(250)
    assert arb.put(ant, "power", 210, 2) and tel.get("power") == 210
    for i in range(10):
        clock.advance(250)
        assert not arb.put(ble, "power", 300, 3)
    clock.advance(1000)                                    # 3.5 s without the ANT+ meter
    assert arb.put(ble, "power", 205, 3) and arb.owner("power") == ble
    clock.advance(250)
    assert arb.put(ant, "power", 215, 3) and arb.owner("power") == ant
