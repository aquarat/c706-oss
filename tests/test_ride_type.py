# SPDX-License-Identifier: GPL-3.0-or-later
"""Ride types: the FIT mapping, how a type is chosen with no question (the
default, a paired sensor that has been present, the rider's own choice), the
indoor rules, and what the recorder writes (decisions 261230-182000-160 and
261230-182100-161)."""

import os
import shutil
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pytest  # noqa: E402

fitdecode = pytest.importorskip("fitdecode")

from c706.record import fit, history, recorder  # noqa: E402
from c706.telemetry import ride as ride_mod  # noqa: E402
from c706.telemetry import ridetype as RT  # noqa: E402
from c706.telemetry.profile import Profile  # noqa: E402
from test_record_fit import decode  # noqa: E402
from test_telemetry_ride import LAT0, LON0, M_PER_DEG_LAT, Sim  # noqa: E402

SID = "ant:20:4242:5"
PWR = "ble:c7:06:00:00:00:09"


# ---- the table --------------------------------------------------------------------------

def test_types_map_to_the_fit_profiles_numbers():
    """The numbers in ridetype.TYPES against the FIT profile fitdecode ships
    (SDK 21.171), by name."""
    from fitdecode import profile
    sport = profile.FIELD_TYPES["sport"].enum
    sub = profile.FIELD_TYPES["sub_sport"].enum
    want = {"road": "road", "gravel": "gravel_cycling", "mtb": "mountain",
            "ebike": "e_bike_fitness", "emtb": "e_bike_mountain", "indoor": "indoor_cycling"}
    assert RT.KEYS == ("road", "gravel", "mtb", "ebike", "emtb", "indoor")
    for key in RT.KEYS:
        sp, ss = RT.fit(key)
        assert sport[sp] == "cycling" and sub[ss] == want[key], key
        assert RT.from_fit(sp, ss) == key
    assert RT.fit(None) == (2, 0) and sub[0] == "generic"
    assert RT.from_fit(2, 0) is None and RT.from_fit(None, None) is None
    assert RT.from_fit(1, 7) is None                       # running is not a ride type
    # e_biking as a sport (some devices write it) reads as an e-bike type
    assert sport[21] == "e_biking"
    assert RT.from_fit(21, 0) == "ebike" and RT.from_fit(21, 47) == "emtb"
    assert [RT.label(k) for k in RT.KEYS] == ["Road", "Gravel", "Mountain bike", "E-bike",
                                             "E-mountain bike", "Indoor"]
    assert RT.label(None) == "Not set" and RT.short("emtb") == "E-MTB" and RT.short(None) == ""
    assert [RT.by_index(RT.index(k)) for k in RT.KEYS] == list(RT.KEYS)
    assert RT.index(None) == 0 and RT.by_index(0) is None and RT.by_index(15) is None


def test_the_e_bike_type_suggested_when_pairing():
    assert RT.ebike_for("road") == "ebike" and RT.ebike_for("indoor") == "ebike"
    assert RT.ebike_for("mtb") == "emtb" and RT.ebike_for("gravel") == "emtb"
    assert RT.ebike_for(None) == "ebike"


def test_merged_type():
    assert RT.merged(["road", "road"]) == "road"
    assert RT.merged([None, "gravel"]) == "gravel"
    assert RT.merged(["road", "emtb"]) == "emtb"            # a sensor or the rider said e-bike
    assert RT.merged(["ebike", "emtb"]) == "ebike"          # the first of them
    assert RT.merged([None, None]) is None and RT.merged([]) is None


def test_profile_default_and_validation():
    p = Profile()
    assert p.ride_type == "road"
    assert p.set("ride_type", "emtb") and p.ride_type == "emtb"
    assert not p.set("ride_type", "unicycle") and p.ride_type == "emtb"
    assert Profile({"ride_type": 7}).ride_type == "road"
    assert Profile(p.to_dict()).ride_type == "emtb"


# ---- the selector ---------------------------------------------------------------------------

def sel(default="road"):
    s = RT.Selector(Profile({"ride_type": default}))
    s.start()
    return s


def test_default_with_no_sensor():
    s = sel("gravel")
    for _ in range(3600):
        assert not s.tick(True, (), LAT0, LON0)
    assert (s.type, s.source, s.by) == ("gravel", "default", None)


def test_a_present_e_bike_overrides_the_default_after_30_moving_seconds():
    s = sel("road")
    v = [(SID, "emtb", True)]
    for i in range(29):
        assert not s.tick(True, v, LAT0, LON0)
        assert s.type == "road"
    assert s.tick(True, v, LAT0, LON0)                      # the 30th
    assert (s.type, s.source, s.by) == ("emtb", "sensor", SID)


def test_seconds_need_not_be_in_a_row_and_only_ride_seconds_count():
    s = sel()
    v = [(SID, "ebike", True)]
    for _ in range(20):
        s.tick(True, v)
    for _ in range(500):
        s.tick(False, v)                                    # paused: nothing counts
        s.tick(True, [(SID, "ebike", False)])               # stopped at a light
        s.tick(True, ())                                    # out of range for a moment
    assert s.type == "road"
    for _ in range(9):
        assert not s.tick(True, v)
    assert s.tick(True, v) and s.type == "ebike"


def test_what_a_sensor_set_stays_when_the_sensor_drops_out():
    s = sel()
    for _ in range(30):
        s.tick(True, [(SID, "emtb", True)])
    assert s.type == "emtb"
    for _ in range(7200):
        assert not s.tick(True, ())                         # the bike's system switched off
    assert (s.type, s.source) == ("emtb", "sensor")
    # another sensor with another type does not change it either
    for _ in range(100):
        assert not s.tick(True, [(PWR, "road", True)])
    assert s.type == "emtb"


def test_a_parked_bike_beside_the_riders_never_sets_the_type():
    """The rider's e-bike stands parked nearby, switched on, while the ride
    starts on the road bike: heard, never moving, and the ride leaves."""
    s = sel("road")
    lat = LAT0
    for i in range(45):                                     # in range for 45 s while rolling out
        lat += 5.0 / M_PER_DEG_LAT                          # 5 m/s: 225 m when it is last heard
        assert not s.tick(True, [(SID, "emtb", False)], lat, LON0)
    for i in range(3600):
        lat += 5.0 / M_PER_DEG_LAT
        assert not s.tick(True, (), lat, LON0)
    assert (s.type, s.source) == ("road", "default")


def test_a_parked_bike_beside_an_indoor_trainer_never_sets_the_type():
    s = sel("indoor")
    for i in range(7200):                                   # two hours beside it, no travel
        assert not s.tick(True, [(SID, "emtb", False)], LAT0, LON0)
    assert s.type == "indoor"
    for i in range(7200):                                   # and with no fix at all
        assert not s.tick(True, [(SID, "emtb", False)], None, None)
    assert s.type == "indoor"


def test_a_sensor_that_shows_no_movement_counts_once_it_has_travelled_with_the_ride():
    """A sensor whose data never shows riding (an e-bike that does not fill
    its speed) still sets the type: it is still heard 300 m from where it
    was first heard."""
    s = sel()
    lat = LAT0
    n = 0
    while not s.tick(True, [(SID, "ebike", False)], lat, LON0):
        lat += 4.0 / M_PER_DEG_LAT
        n += 1
        assert n < 200
    assert s.type == "ebike" and 74 <= n <= 76              # 300 m at 4 m/s
    # heard before the first fix: the distance is counted from the first fix
    s = sel()
    for _ in range(60):
        assert not s.tick(True, [(SID, "ebike", False)], None, None)
    lat = LAT0
    n = 0
    while not s.tick(True, [(SID, "ebike", False)], lat, LON0):
        lat += 4.0 / M_PER_DEG_LAT
        n += 1
    assert 74 <= n <= 76


def test_the_riders_choice_wins_and_is_not_changed_by_a_sensor():
    s = sel()
    assert s.choose("gravel") and (s.type, s.source) == ("gravel", "rider")
    for _ in range(600):
        assert not s.tick(True, [(SID, "emtb", True)], LAT0, LON0)
    assert s.type == "gravel"
    assert not s.choose("gravel") and not s.choose("nonsense")
    # and it replaces what a sensor set
    s = sel()
    for _ in range(30):
        s.tick(True, [(SID, "emtb", True)])
    assert s.choose("ebike") and (s.type, s.source, s.by) == ("ebike", "rider", None)


def test_each_ride_starts_again_from_the_default():
    p = Profile({"ride_type": "road"})
    s = RT.Selector(p)
    s.start()
    for _ in range(30):
        s.tick(True, [(SID, "emtb", True)])
    assert s.type == "emtb"
    s.start()
    assert (s.type, s.source) == ("road", "default")
    for _ in range(29):
        s.tick(True, [(SID, "emtb", True)])
    assert s.type == "road"                                 # the count started again
    p.ride_type = "gravel"
    s.idle()
    assert s.type == "gravel"


def test_two_typed_sensors_the_first_present_wins():
    s = sel()
    for i in range(40):
        v = [(PWR, "gravel", i >= 5), (SID, "emtb", True)]
        if s.tick(True, v):
            break
    assert (s.type, s.by) == ("emtb", SID)


# ---- the ride ---------------------------------------------------------------------------------

class Votes:
    def __init__(self):
        self.v = ()

    def __call__(self):
        return self.v


def ride_sim(default="road", **kw):
    sim = Sim(Profile({"ride_type": default, "auto_lap_m": 0}), **kw)
    sim.votes = Votes()
    sim.ride.votes = sim.votes
    sim.events = []
    sim.ride.listeners.append(lambda ev, r: sim.events.append(ev) if ev != "tick" else None)
    return sim


def test_ride_emits_type_once_when_a_sensor_sets_it():
    sim = ride_sim()
    sim.ride.start()
    assert sim.ride.types.type == "road"
    sim.votes.v = [(SID, "emtb", True)]
    for _ in range(60):
        sim.step(200, 90, 6.0, 0.0)
    assert sim.ride.types.type == "emtb" and sim.events.count("type") == 1
    assert sim.ride.total.timer_ms == 60000                 # the ride itself is untouched
    sim.votes.v = ()
    for _ in range(60):
        sim.step(200, 90, 6.0, 0.0)
    sim.ride.stop()
    assert sim.ride.types.type == "emtb" and sim.events.count("type") == 1


def test_nothing_is_counted_while_paused_or_auto_paused():
    sim = ride_sim()
    sim.ride.start()
    sim.votes.v = [(SID, "emtb", True)]
    for _ in range(20):
        sim.step(200, 90, 6.0, 0.0)
    sim.ride.pause()
    for _ in range(100):
        sim.step(200, 90, 6.0, 0.0)
    assert sim.ride.types.type == "road"
    sim.ride.resume()
    for _ in range(5):
        sim.step(0, 0, 0.0, 0.0)                            # auto-pause
    assert sim.ride.state == ride_mod.AUTOPAUSED
    for _ in range(100):
        sim.step(0, 0, 0.0, 0.0)
    assert sim.ride.types.type == "road"


def test_set_type_only_while_a_ride_is_on():
    sim = ride_sim()
    assert not sim.ride.set_type("gravel")
    sim.ride.start()
    assert sim.ride.set_type("gravel") and sim.events.count("type") == 1
    assert not sim.ride.set_type("gravel")                  # no change, no event
    sim.ride.stop()
    sim.step(0, 0, 0.0, 0.0)
    assert sim.ride.types.type == "road"                    # idle: the default again


def test_a_failing_votes_function_does_not_stop_the_ride():
    sim = ride_sim()
    sim.ride.raise_listener_errors = False

    def bad():
        raise RuntimeError("sensor list")
    sim.ride.votes = bad
    sim.ride.start()
    for _ in range(10):
        sim.step(200, 90, 6.0, 0.0)
    assert sim.ride.total.timer_ms == 10000 and isinstance(sim.ride.listener_error, RuntimeError)


# ---- indoor -------------------------------------------------------------------------------------

def test_indoor_speed_and_distance_come_from_the_wheel_not_gnss():
    sim = ride_sim("indoor")
    sim.ride.start()
    assert sim.tel.indoor
    for _ in range(100):
        sim.step(200, 90, 8.0, 0.0)                         # wheel 8 m/s; GNSS says the same
    d1 = sim.ride.total.distance
    assert abs(d1 - 800) < 10                               # the first count is a baseline
    # the wheel sensor falls silent: GNSS (a drifting receiver) gives neither speed nor metres
    sim.wheel = False
    for _ in range(60):
        sim.tel.put("gnss_speed", 1.5)
        sim.step(None, None, 1.5, 0.0)
    assert sim.tel.get("speed") is None
    assert sim.ride.total.distance == d1
    t = sim.ride.total
    assert t.start_lat is None and t.end_lat is None        # no positions in the totals


def test_outdoor_ride_is_unchanged_by_the_indoor_rules():
    sim = ride_sim("road")
    sim.ride.start()
    sim.wheel = False
    for _ in range(100):
        sim.step(200, 90, 8.0, 0.0)
    assert not sim.tel.indoor and abs(sim.tel.get("speed") - 8.0) < 1e-6
    assert abs(sim.ride.total.distance - 800) < 10          # GNSS steps
    assert sim.ride.total.start_lat is not None


def test_indoor_auto_pause_follows_the_wheel():
    sim = ride_sim("indoor", gnss=False)
    sim.ride.start()
    for _ in range(20):
        sim.step(200, 90, 8.0, 0.0)
    for _ in range(5):
        sim.step(0, 0, 0.0, 0.0)
    assert sim.ride.state == ride_mod.AUTOPAUSED
    sim.step(150, 80, 6.0, 0.0)
    assert sim.ride.state == ride_mod.RUNNING


def test_indoor_auto_pause_follows_power_when_there_is_no_wheel_speed():
    """A trainer ride with a power meter only: pedalling keeps the ride on,
    3 s without power or cadence pause it, and GNSS drift does not resume it."""
    sim = ride_sim("indoor", wheel=False)
    sim.ride.start()
    for _ in range(30):
        sim.step(180, 85, 0.0, 0.0)
    assert sim.ride.state == ride_mod.RUNNING and sim.ride.total.moving_ms == 30000
    for _ in range(4):
        sim.step(0, 0, 0.0, 0.0)
    assert sim.ride.state == ride_mod.AUTOPAUSED
    for _ in range(30):
        sim.tel.put("gnss_speed", 2.5)                      # drift above the resume speed
        sim.step(0, 0, 0.0, 0.0)
    assert sim.ride.state == ride_mod.AUTOPAUSED
    sim.step(120, 60, 0.0, 0.0)
    assert sim.ride.state == ride_mod.RUNNING
    assert sim.ride.total.distance == 0                     # no speed source: no distance


def test_switching_to_indoor_during_a_ride_applies_from_then_on():
    sim = ride_sim("road")
    sim.ride.start()
    sim.wheel = False
    for _ in range(50):
        sim.step(200, 90, 8.0, 0.0)
    d = sim.ride.total.distance
    assert d > 350
    assert sim.ride.set_type("indoor") and sim.tel.indoor
    for _ in range(50):
        sim.step(200, 90, 8.0, 0.0)
    assert sim.ride.total.distance == d
    sim.ride.stop()
    sim.step(0, 0, 0.0, 0.0)
    assert not sim.tel.indoor                               # the default is Road again


# ---- the recorder -------------------------------------------------------------------------------

def rec_sim(tmp_path, default="road", **kw):
    sim = ride_sim(default, **kw)
    rec = recorder.Recorder(sim.tel, sim.ride, str(tmp_path), sync_s=10, serial=1)
    return sim, rec


@pytest.mark.parametrize("key,sub", [("road", "road"), ("gravel", "gravel_cycling"),
                                     ("mtb", "mountain"), ("ebike", "e_bike_fitness"),
                                     ("emtb", "e_bike_mountain"), ("indoor", "indoor_cycling")])
def test_file_carries_the_default_type_in_sport_laps_and_session(tmp_path, key, sub):
    sim, rec = rec_sim(tmp_path, key)
    sim.ride.start()
    for i in range(90):
        sim.step(200, 90, 7.0, 0.0)
        if i == 40:
            sim.ride.lap()
    sim.ride.stop()
    m = decode(rec.last_path)
    assert [(x["sport"], x["sub_sport"], x["name"]) for x in m["sport"]] == \
        [("cycling", sub, RT.label(key))]
    assert [(x["sport"], x["sub_sport"]) for x in m["lap"]] == [("cycling", sub)] * 2
    assert (m["session"][0]["sport"], m["session"][0]["sub_sport"]) == ("cycling", sub)
    assert fit.check(rec.last_path) == (90, 1)
    assert history.tail_summary(rec.last_path, "x")["type"] == key
    has_pos = m["record"][10].get("position_lat") is not None
    assert has_pos == (key != "indoor")                      # an indoor ride has no track
    if key == "indoor":
        s = m["session"][0]
        assert s.get("start_position_lat") is None and s.get("end_position_lat") is None


def test_sensor_sets_the_type_and_the_whole_file_says_it(tmp_path):
    sim, rec = rec_sim(tmp_path, "road")
    sim.ride.start()
    part = rec.path
    head_before = open(part, "rb").read()
    sim.votes.v = [(SID, "emtb", True)]
    for _ in range(45):
        sim.step(200, 90, 7.0, 0.0)
    assert sim.ride.types.type == "emtb" and rec.rtype == "emtb"
    # changed in place: the same size at that point, only the sport message differs
    now = open(part, "rb").read()
    diff = [i for i in range(len(head_before)) if head_before[i] != now[i]]
    assert diff and min(diff) >= rec._sport_off and \
        max(diff) < rec._sport_off + recorder.SPORT.size
    sim.votes.v = ()
    for i in range(200):
        sim.step(200, 90, 7.0, 0.0)
        if i == 100:
            sim.ride.lap()
    sim.ride.stop()
    assert rec.result.state == "complete"
    m = decode(rec.last_path)                                # fitdecode checks the CRC
    assert [(x["sub_sport"], x["name"]) for x in m["sport"]] == [("e_bike_mountain",
                                                                 "E-mountain bike")]
    assert [x["sub_sport"] for x in m["lap"]] == ["e_bike_mountain"] * 2
    assert m["session"][0]["sub_sport"] == "e_bike_mountain"
    assert fit.check(rec.last_path) == (245, 1)
    assert len(m["sport"]) == 1 and len(m["record"]) == 245


def test_rider_changes_the_type_late_in_a_ride(tmp_path):
    """Hours in, with the head long on the medium and messages in the buffer."""
    sim, rec = rec_sim(tmp_path, "road")
    sim.ride.start()
    for i in range(3000):
        sim.step(200, 90, 7.0, 0.0)
        if i == 1000:
            sim.ride.lap()
    n = 3000
    while not rec.w.pending():                               # a record waits in the buffer
        sim.step(200, 90, 7.0, 0.0)
        n += 1
    assert sim.ride.set_type("gravel")
    for _ in range(500):
        sim.step(200, 90, 7.0, 0.0)
    sim.ride.stop()
    m = decode(rec.last_path)
    assert m["sport"][0]["sub_sport"] == "gravel_cycling"
    assert m["session"][0]["sub_sport"] == "gravel_cycling"
    # a lap closed before the change keeps the type it was written with
    assert [x["sub_sport"] for x in m["lap"]] == ["road", "gravel_cycling"]
    assert fit.check(rec.last_path) == (n + 500, 1)


def test_patch_while_the_sport_message_is_still_in_the_buffer(tmp_path):
    w = fit.Writer(str(tmp_path / "a.fit"))
    off = recorder.write_header_messages(w, 1767261600, None, 0, "road")
    assert w.pending() and off >= w._size
    old = bytes(recorder.SPORT.pack(recorder.sport_values("road")))
    new = bytes(recorder.SPORT.pack(recorder.sport_values("emtb")))
    w.patch(off, old, new)
    w.write(recorder.L_EVENT, recorder.EVENT, (1, 0, 0, 0, 0))
    w.close()
    m = decode(str(tmp_path / "a.fit"))
    assert m["sport"][0]["sub_sport"] == "e_bike_mountain" and m["sport"][0]["name"] == \
        "E-mountain bike"
    with pytest.raises(ValueError):
        fit.Writer(str(tmp_path / "b.fit")).patch(0, b"ab", b"cd")       # inside the header


def test_crc_zeros_matches_feeding_zero_bytes():
    for n in (0, 1, 255, 256, 257, 5000):
        assert fit.crc_zeros(0x1234, n) == fit.crc16(0x1234, bytes(n))


def test_a_ride_cut_after_the_sensor_set_the_type_is_repaired_with_it(tmp_path):
    sim, rec = rec_sim(tmp_path, "road")
    sim.ride.start()
    sim.votes.v = [(SID, "emtb", True)]
    for _ in range(95):
        sim.step(200, 90, 7.0, 0.0)
    rec.close()                                              # power cut: a .part and its checkpoint
    assert recorder.read_checkpoint(recorder.ck_path(rec.path))["type"] == "emtb"
    out = recorder.recover(str(tmp_path))
    assert len(out) == 1
    m = decode(out[0])
    assert m["sport"][0]["sub_sport"] == "e_bike_mountain"
    assert m["session"][0]["sub_sport"] == "e_bike_mountain"
    assert m["lap"][-1]["sub_sport"] == "e_bike_mountain"
    assert history.tail_summary(out[0], "x")["type"] == "emtb"


def test_a_cut_between_the_patch_and_its_checkpoint(tmp_path, monkeypatch):
    """The head says the new type and the checkpoint still holds the old
    file's CRC and type: the tail repair's read-back refuses it and the full
    repair takes the type from the head."""
    sim, rec = rec_sim(tmp_path, "road")
    sim.ride.start()
    for _ in range(25):
        sim.step(200, 90, 7.0, 0.0)
    snap = {}
    real = recorder.Recorder._sync

    def cut(self, lap_starts=False):
        if self.rtype == "emtb" and not snap:
            self.w.flush(True)                               # the patch is on the medium ...
            for p in (self.path, recorder.ck_path(self.path)):
                snap[p] = open(p, "rb").read()               # ... the checkpoint is the old one
        real(self, lap_starts)
    monkeypatch.setattr(recorder.Recorder, "_sync", cut)
    sim.votes.v = [(SID, "emtb", True)]
    for _ in range(40):
        sim.step(200, 90, 7.0, 0.0)
    assert snap and rec.rtype == "emtb"
    rec.close()
    d = tmp_path / "cut" / "c706" / "rides"
    os.makedirs(str(d))
    for p in snap:
        with open(str(d / os.path.basename(p)), "wb") as f:
            f.write(snap[p])
    ck = recorder.read_checkpoint(str(d / os.path.basename(recorder.ck_path(rec.path))))
    assert ck["type"] == "road"                              # the checkpoint before the change
    out = recorder.recover(str(tmp_path / "cut"))
    assert len(out) == 1
    m = decode(out[0])
    assert m["sport"][0]["sub_sport"] == "e_bike_mountain"
    assert m["session"][0]["sub_sport"] == "e_bike_mountain"
    assert len(m["record"]) >= 50


def test_a_type_change_that_cannot_be_written_is_tried_again_at_the_stop(tmp_path):
    sim, rec = rec_sim(tmp_path, "road")
    sim.ride.raise_listener_errors = False
    sim.ride.start()
    for _ in range(30):
        sim.step(200, 90, 7.0, 0.0)
    real = fit.Writer.patch
    calls = []

    def fail(self, off, old, new):
        calls.append(1)
        if len(calls) == 1:
            raise OSError(5, "I/O error")
        return real(self, off, old, new)
    fit.Writer.patch = fail
    try:
        assert sim.ride.set_type("mtb")
        assert rec.rtype == "road" and rec.write_errors == 1
        for _ in range(30):
            sim.step(200, 90, 7.0, 0.0)
        sim.ride.stop()
    finally:
        fit.Writer.patch = real
    assert len(calls) == 2
    m = decode(rec.last_path)
    assert m["sport"][0]["sub_sport"] == "mountain" and m["session"][0]["sub_sport"] == "mountain"


def test_old_files_without_a_type_read_as_not_set(tmp_path):
    p = str(tmp_path / "old.fit")
    w = fit.Writer(p)
    recorder.write_header_messages(w, 1767261600, None)       # as before ride types
    a = ride_mod.Acc()
    a.reset(1767261600)
    w.write(recorder.L_RECORD, recorder.RECORD, (fit.ts(1767261601),) + (None,) * 11)
    recorder.write_end_messages(w, a, 1767261660, 0, None)
    w.close()
    m = decode(p)
    assert (m["sport"][0]["sub_sport"], m["sport"][0]["name"]) == ("generic", "Ride")
    assert m["session"][0]["sub_sport"] == "generic"
    assert history.tail_summary(p, "x")["type"] is None


# ---- e-bike values in the records -----------------------------------------------------------------

def test_e_bike_record_fields(tmp_path):
    sim, rec = rec_sim(tmp_path, "emtb")
    sim.ride.start()
    for _ in range(20):
        sim.step(200, 90, 7.0, 0.0)                           # no e-bike heard yet
    eb = {"ebike_battery": 76, "ebike_assist": 4, "ebike_range": 41000, "ebike_assist_pct": 55}
    for _ in range(30):
        sim.step(200, 90, 7.0, 0.0, extra=eb)
    for _ in range(12):
        sim.step(200, 90, 7.0, 0.0)                           # e-bike values go stale
    sim.ride.stop()
    m = decode(rec.last_path)
    recs = m["record"]
    assert len(recs) == 62 and fit.check(rec.last_path) == (62, 1)
    plain = recs[5]
    assert "ebike_battery_level" not in plain and plain["power"] == 200
    e = recs[30]
    assert e["ebike_battery_level"] == 76 and e["ebike_assist_mode"] == 4
    assert e["ebike_travel_range"] == 41 and e["ebike_assist_level_percent"] == 55
    assert e["power"] == 200 and e["heart_rate"] is not None and e["distance"] > 0
    # the values time out (5 to 10 s): the last records are plain again
    assert "ebike_assist_mode" not in recs[-1]
    # the two layouts, by the number of fields
    sizes = sorted(set(len(r) for r in recs))
    assert len(sizes) == 2
    # the field numbers are the profile's
    from fitdecode import profile
    f = profile.MESSAGE_TYPES[20].fields
    assert [f[n].name for n in (117, 118, 119, 120)] == [
        "ebike_travel_range", "ebike_battery_level", "ebike_assist_mode",
        "ebike_assist_level_percent"]
    got = [x for x in recorder.RECORD_E.fields if 117 <= x[0] <= 120]
    assert got == [(117, 2, fit.UINT16), (118, 1, fit.UINT8), (119, 1, fit.UINT8),
                   (120, 1, fit.UINT8)]


def test_a_ride_with_e_bike_records_cut_off_is_repaired(tmp_path):
    sim, rec = rec_sim(tmp_path, "emtb")
    sim.ride.start()
    eb = {"ebike_battery": 76, "ebike_assist": 2}
    for _ in range(47):
        sim.step(200, 90, 7.0, 0.0, extra=eb)
    rec.close()
    part = rec.path
    keep = str(tmp_path / "copy.part")
    shutil.copy(part, keep)
    out = recorder.recover(str(tmp_path))
    m = decode(out[0])
    assert len(m["record"]) >= 40 and m["record"][-1]["ebike_battery_level"] == 76
    # and without its checkpoint (the full repair knows the layout too)
    d = tmp_path / "full" / "c706" / "rides"
    os.makedirs(str(d))
    shutil.copy(keep, str(d / "20260101-100000.fit.part"))
    out = recorder.recover(str(tmp_path / "full"))
    m = decode(out[0])
    assert len(m["record"]) >= 40 and m["record"][3]["ebike_assist_mode"] == 2
    assert m["session"][0]["sub_sport"] == "e_bike_mountain"


# ---- the event log ----------------------------------------------------------------------------------

def test_event_log_lines_name_the_type_and_never_the_sensors_number(tmp_path):
    from c706 import main
    from c706.diag import evlog
    from c706.compat import ManualClock
    root = str(tmp_path)
    ev = evlog.open_log(root, ManualClock(utc=1798624800, ticks=1000))
    try:
        sim = ride_sim("road")
        sim.ride.listeners.append(main._evlog_ride)
        sim.ride.start()
        sim.votes.v = [("ant:20:4242:5", "emtb", True)]
        for _ in range(35):
            sim.step(200, 90, 6.0, 0.0)
        sim.ride.set_type("gravel")
        sim.ride.stop()
        ev.flush()
        with open(os.path.join(root, evlog.LOG_FILE)) as f:
            text = f.read()
    finally:
        evlog.close()
    assert "ride: started (type road)" in text
    assert "ride: type emtb, set by a paired ANT+ sensor (device type 20)" in text
    assert "ride: type gravel, set by the rider" in text and "ride: ended" in text
    assert "4242" not in text
    assert main._sensor_word("ble:c7:06:00:00:00:09") == "a paired BLE sensor"
    assert main._sensor_word("ant:11:1234:5") == "a paired ANT+ sensor (device type 11)"
    assert main._sensor_word(None) == "a paired sensor"
