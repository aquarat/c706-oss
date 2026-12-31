# SPDX-License-Identifier: GPL-3.0-or-later
"""Regression tests for bugs the replay harness found (docs/design/replay.md,
"Bugs found and fixed")."""

import errno
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from c706 import compat  # noqa: E402
from c706.record import fit, recorder  # noqa: E402
from c706.telemetry import profile, ride, store  # noqa: E402

from sim import replay_check  # noqa: E402
from sim.replay_faults import StorageFaults  # noqa: E402


def _ride(root, utc=1782028800):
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
    tel.put("hr", 140)
    clk.advance(1000)
    r.tick()


def test_transient_write_error_loses_no_records(tmp_path):
    """Replay 'writeerr' / 'emmcfull': one failed append used to abort the
    file, so the rest of the ride was not recorded (and the rider was not
    told). Now the messages stay in RAM and the next sync writes them."""
    sf = StorageFaults()
    old = fit.__dict__.get("open")
    fit.open = sf.open
    try:
        clk, tel, r, rec = _ride(str(tmp_path))
        r.start()
        for i in range(100):
            if i == 30:
                sf.eio_once = True              # one I/O error at the next sync
            if i == 50:
                sf.full = True                  # eMMC full for 25 s
            if i == 75:
                sf.full = False
            _tick(clk, tel, r, i)
        r.stop()
    finally:
        if old is None:
            del fit.open
        else:
            fit.open = old
    assert sf.failures >= 3
    assert rec.write_errors >= 3 and rec.error is not None and not rec.lost
    assert rec.last_path is not None and rec.last_path.endswith(".fit")
    d = replay_check.decode(rec.last_path)
    assert len(d["records"]) == 100
    ts = [x[0] for x in d["records"]]
    assert ts == sorted(ts) and len(set(ts)) == 100
    assert d["session"]["total_timer_time"] == 100.0


def test_write_errors_past_the_ram_cap_end_the_file(tmp_path, monkeypatch):
    monkeypatch.setattr(recorder, "MAX_PENDING", 2000)
    sf = StorageFaults()
    monkeypatch.setattr(fit, "open", sf.open, raising=False)
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    for i in range(20):
        _tick(clk, tel, r, i)
    sf.full = True
    for i in range(20, 200):
        _tick(clk, tel, r, i)
    assert rec.lost and rec.w is None
    sf.full = False
    r.stop()
    parts = [n for n in os.listdir(os.path.join(str(tmp_path), recorder.RIDES_DIR))
             if n.endswith(".fit.part")]
    assert len(parts) == 1
    out = recorder.recover(str(tmp_path))
    d = replay_check.decode(out[0])
    assert 10 <= len(d["records"]) <= 20


def _clock_ride(tmp_path, utc0, step_at, new_utc, n=300):
    clk, tel, r, rec = _ride(str(tmp_path), utc0)
    clk.set_utc(utc0)
    r.start()
    for i in range(n):
        if i == step_at:
            clk.set_utc(new_utc(clk))
        _tick(clk, tel, r, i)
    r.stop()
    return clk, rec, replay_check.decode(rec.last_path)


def test_clock_step_back_does_not_repeat_timestamps(tmp_path):
    """Replay 'clockjump': RTC 1 h fast until the GNSS time arrives. Every
    record after the step used to get the same timestamp (the recorder held
    the last one until the clock caught up), so the file showed 5 minutes of
    a 30 minute ride. Now the records keep 1 s spacing and the file is moved
    onto the corrected clock at the end (and named after it)."""
    true0 = 1782028800
    clk, rec, d = _clock_ride(tmp_path, true0 + 3600, 100, lambda c: c.utc() - 3600)
    ts = [x[0] for x in d["records"]]
    assert len(ts) == 300 and len(set(ts)) == 300
    assert all(b - a == 1 for a, b in zip(ts, ts[1:]))
    assert rec.retimed == -3600
    assert ts[0] == true0 + 1 and ts[-1] == clk.utc()
    assert os.path.basename(rec.last_path) == "20260621-080000.fit"
    assert d["session"]["start_time"].timestamp() == true0


def test_no_clock_at_the_start_gets_the_date_when_utc_arrives(tmp_path):
    true0 = 1782028800
    clk, rec, d = _clock_ride(tmp_path, None, 60, lambda c: true0 + 60)
    ts = [x[0] for x in d["records"]]
    assert len(set(ts)) == 300 and ts == sorted(ts)
    assert abs(ts[0] - true0) <= 2 and not os.path.basename(rec.last_path).startswith("2000")


def test_small_clock_corrections_are_followed_without_retime(tmp_path):
    true0 = 1782028800
    clk, rec, d = _clock_ride(tmp_path, true0, 150, lambda c: c.utc() + 2)
    ts = [x[0] for x in d["records"]]
    assert rec.retimed == 0 and ts[-1] == clk.utc() and len(set(ts)) == 300


def test_recovered_file_laps_add_up_and_elapsed_counts_the_pause(tmp_path):
    """Replay 'powercut' on a ride with lap presses: the recovered file's
    last lap was measured from its first record, so the laps came to 8 m
    less than the session (and the session from the first record, not from
    the start)."""
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    for i in range(300):
        if i in (100, 200):
            r.lap()
        _tick(clk, tel, r, i)
    r.pause()
    clk.advance(120000)                     # standing 2 min, then the power goes
    r.tick()
    rec.close()                             # the .part as a power cut leaves it
    out = recorder.recover(str(tmp_path))
    d = replay_check.decode(out[0])
    s = d["session"]
    laps = sum(float(x["total_distance"]) for x in d["laps"])
    assert len(d["laps"]) == 3
    assert abs(laps - float(s["total_distance"])) <= 0.5
    assert abs(float(s["total_distance"]) - d["records"][-1][1]) <= 0.5
    assert float(s["total_elapsed_time"]) >= 300


def test_ble_wheel_creeping_past_the_event_time_wrap_gives_no_speed_spike():
    """Replay of a ride with hours at walking pace: a wheel turning once
    every 64+ s while the sensor keeps notifying wraps the 16-bit 1/1024 s
    event time, and the old code turned 1 revolution over the wrapped
    0.1 s into 21 m/s."""
    from c706.ble.revs import RevCounter
    rc = RevCounter()
    now = 0
    rate, dr = rc.update(10, 0, now)
    worst = 0.0
    revs = 10
    ev = 0
    for k in range(1, 400):                  # readings every second for 400 s
        now = k * 1000
        if k % 65 == 0:                      # a revolution every 65 s (0.03 m/s)
            revs += 1
            ev = (ev + 65 * 1024 + 100) & 0xFFFF
        rate, dr = rc.update(revs, ev, now)
        if rate:
            worst = max(worst, rate)
    assert worst < 0.1, worst
    assert rc.total == 6
    # a normal wheel still reads right
    rc = RevCounter()
    rc.update(0, 0, 0)
    rate, dr = rc.update(4, 1024, 1000)
    assert rate == 4.0 and dr == 4


def test_ant_wheel_creeping_past_the_event_time_wrap_gives_no_speed_spike():
    """A replay showed a max speed far above the ride's real top speed. One
    revolution 65 s + 79 ticks after the last one wrapped the 1/1024 s event
    time to 79 ticks: 12.96 rev/s x 2.105 m."""
    from c706.devices.ant_profiles import EventRate
    er = EventRate()
    er.update(0, 0, 0)
    worst = 0.0
    for k in range(1, 66):                    # pages every second, no new event
        rate, dr = er.update(0, 0, k * 1000)
        worst = max(worst, rate or 0.0)
    rate, dr = er.update((65 * 1024 + 79) & 0xFFFF, 1, 65080)
    assert dr == 1 and rate == 0.0 and worst == 0.0
    # the next revolution 2 s later reads normally again
    rate, dr = er.update((67 * 1024 + 79) & 0xFFFF, 2, 67080)
    assert rate == 0.5 and dr == 1


def test_ble_reconnect_scan_backs_off_and_wakes():
    """Battery review M1: the reconnect scan for an absent paired BLE sensor
    used to run at 10 % for the whole ride."""
    from c706.sensors import manager as M

    class Clk:
        t = 0

        def ticks_ms(self):
            return self.t

    class Ble:
        def __init__(self):
            self.duty = None
            self.starts = 0

        def scan_start(self, owner, cb, active=True, fast=True):
            self.duty = fast
            self.starts += 1

        def scan_stop(self, owner):
            self.duty = None

    class S:
        conn = None
        kind = "hr"

    clk = Clk()
    sm = M.SensorManager(clock=clk)
    sm.ble = Ble()
    sm.ble_sensors = [S()]
    rx = 0.0
    seen = {}
    for t in range(0, 3600 * 1000, 250):         # one hour in the manager's 0.25 s steps
        clk.t = t
        sm._update_reconnect_scan(t)
        d = sm.ble.duty
        if d is not None:
            rx += 0.25 * d[1] / d[0]
        seen.setdefault(d, t)
    assert seen[M.SCAN_CONT] == 0 and seen[M.SCAN_SLOW] == M.RC_CONT_MS
    assert seen[None] == M.RC_SLOW_MS + M.RC_BURST_MS
    # 30 s continuous + 5 min at 10 % + a 3 s burst at 50 % each minute
    want = 30 + 300 * 0.1 + ((3600 - 330) / 60.0) * 3 * 0.5
    assert abs(rx - want) < 3, (rx, want)
    assert rx / 3600 < 0.05                    # was 0.10
    sm.wake_reconnect()                        # e.g. the sensor list opened
    sm._update_reconnect_scan(clk.t)
    assert sm.ble.duty == M.SCAN_CONT
    sm.ble_sensors[0].conn = object()          # all there: no scan
    sm._update_reconnect_scan(clk.t + 250)
    assert sm.ble.duty is None
    assert M.CONN_INTERVAL_US["hr"][1] >= 150000 and M.CONN_INTERVAL_US["power"][1] <= 250000


def test_repair_from_checkpoint_scans_only_the_tail(tmp_path, monkeypatch):
    """Performance review H1: repair read, parsed and CRC'd the whole .part
    (80 s on the device after a 10 h ride, estimated). With the checkpoint
    it scans only what came after the last sync."""
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    for i in range(7200):                    # 2 h, laps every 30 min
        if i and i % 1800 == 0:
            r.lap()
        _tick(clk, tel, r, i)
    live_dist = r.total.dist_mm
    pend = bytes(rec.w._buf)
    part = rec.path
    rec.w.f.write(pend[:len(pend) // 2])     # torn last write, then the power goes
    rec.w.f.close()
    rec.w = None
    assert os.path.exists(recorder.ck_path(part))
    scanned = []
    real_scan = fit.scan

    def spy(data, cb=None, defs=None):
        scanned.append(len(data))
        return real_scan(data, cb, defs)
    monkeypatch.setattr(fit, "scan", spy)
    out = recorder.recover(str(tmp_path))
    assert len(out) == 1 and not os.path.exists(part) and not os.path.exists(recorder.ck_path(part))
    assert scanned and max(scanned) < 2000    # the tail, not the 250 KB file
    d = replay_check.decode(out[0])           # CRC checked
    s = d["session"]
    laps = sum(float(x["total_distance"]) for x in d["laps"])
    assert len(d["laps"]) == 4 and s["num_laps"] == 4
    assert abs(laps - float(s["total_distance"])) <= 0.5
    assert abs(float(s["total_distance"]) - d["records"][-1][1]) <= 0.5
    assert abs(float(s["total_distance"]) * 1000 - live_dist) < 100   # minus the lost seconds
    assert float(s["total_timer_time"]) == len(d["records"])
    assert s["avg_power"] == 200 and s["avg_heart_rate"] == 140


def test_repair_steps_and_crc_helper(tmp_path):
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    for i in range(120):
        _tick(clk, tel, r, i)
    rec.close()
    part = rec.path
    steps = list(recorder.repair_steps([part, part + ".missing"]))
    assert steps[0][0] == part and steps[0][1].endswith(".fit") and steps[1][1] is None
    assert replay_check.decode(steps[0][1])["session"] is not None
    # the C helper, when present, takes the same arguments as the Python one
    data = bytes(range(256)) * 3
    assert fit.crc16(0x1234, data, 10, 600) == fit.crc16(fit.crc16(0x1234, data[10:300]), data[300:600])


def test_recorder_resets_last_path_and_reopens_after_a_failed_open(tmp_path, monkeypatch):
    """UX request: last_path belonged to the previous ride until this one
    finished; and a file that could not be opened at the start was never
    tried again."""
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    for i in range(20):
        _tick(clk, tel, r, i)
    r.stop()
    first = rec.last_path
    assert first is not None
    sf = StorageFaults()
    monkeypatch.setattr(fit, "open", sf.open, raising=False)
    sf.full = True                          # the eMMC is full when the next ride starts
    r.start()
    assert rec.last_path is None and rec.w is None and rec.lost
    for i in range(10):
        _tick(clk, tel, r, i)
    sf.full = False                         # space again
    for i in range(10, 100):
        _tick(clk, tel, r, i)
    assert rec.reopens == 1 and rec.w is not None
    r.stop()
    assert rec.last_path not in (None, first)
    d = replay_check.decode(rec.last_path)
    assert 65 <= len(d["records"]) <= 70    # from the retry 30 s in


def test_repair_without_checkpoint_still_scans_the_whole_file(tmp_path):
    clk, tel, r, rec = _ride(str(tmp_path))
    r.start()
    for i in range(600):
        _tick(clk, tel, r, i)
    rec.close()
    ck = [n for n in os.listdir(os.path.join(str(tmp_path), recorder.RIDES_DIR)) if n.endswith(recorder.CK)]
    for n in ck:
        os.remove(os.path.join(str(tmp_path), recorder.RIDES_DIR, n))
    out = recorder.recover(str(tmp_path))
    d = replay_check.decode(out[0])
    assert float(d["session"]["total_timer_time"]) == len(d["records"]) >= 590


def test_partial_write_is_overwritten_by_the_retry(tmp_path):
    """A write that fails half way leaves bytes behind; the retry starts at
    the end of the last good write, so the file stays whole messages."""
    p = str(tmp_path / "x.fit")
    w = fit.Writer(p)

    class Half:
        def __init__(self, f):
            self.f = f
            self.fail = True

        def write(self, b):
            if self.fail:
                self.fail = False
                self.f.write(bytes(b)[:len(b) // 2])
                raise OSError(errno.EIO, "half")
            return self.f.write(b)

        def __getattr__(self, n):
            return getattr(self.f, n)

    w.f = Half(w.f)
    for i in range(10):
        w.write(recorder.L_RECORD, recorder.RECORD, (1000 + i, None, None, i * 100, None, 8000,
                                                     140, 90, 200, 20, None, None))
    try:
        w.flush(True)
    except OSError:
        pass
    assert w.pending() > 0
    w.flush(True)
    w.f = w.f.f
    w.close()
    d = replay_check.decode(p)
    assert len(d["records"]) == 10
