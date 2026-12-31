# SPDX-License-Identifier: GPL-3.0-or-later
"""Auto-pause thresholds (owner decision 261228-130852-30): pause below
1.5 km/h for 3 s, resume above 2.0 km/h, nothing (distance included) counted
while auto-paused; the old default 3.0 in a version 1 profile moves to 2.0."""

import json

import pytest

from test_telemetry_ride import Sim
from c706.telemetry import ride as R
from c706.telemetry.profile import DEFAULTS, Profile, profile_path


def kmh(v):
    return v / 3.6


def run(sim, speed_kmh, seconds, power=150):
    for _ in range(seconds):
        sim.step(power, 80, kmh(speed_kmh), 0.0)


def test_defaults():
    p = Profile()
    assert p.auto_pause is True
    assert p.auto_pause_kmh == 1.5 and DEFAULTS["auto_pause_kmh"] == 1.5
    assert p.auto_resume_kmh == 2.0 and DEFAULTS["auto_resume_kmh"] == 2.0


@pytest.mark.parametrize("wheel,gnss", [(True, True), (False, True), (True, False)])
def test_pushing_the_bike_resumes_and_counts(wheel, gnss):
    sim = Sim(wheel=wheel, gnss=gnss)
    sim.ride.start()
    run(sim, 20, 60)
    run(sim, 0, 10)                        # stop: auto-paused after 3 s
    assert sim.ride.state == R.AUTOPAUSED
    run(sim, 2.5, 120)                     # pushing at 2.5 km/h: above 2.0
    assert sim.ride.state == R.RUNNING
    t = sim.ride.total
    assert t.timer_s == pytest.approx(60 + 3 + 120, abs=2)
    # GNSS steps below its 2 km/h floor count as standing; 2.5 km/h is above it
    assert t.distance == pytest.approx((20 * 60 + 2.5 * 120) / 3.6, rel=0.03)


def test_walking_pace_below_resume_stays_paused_and_counts_nothing():
    sim = Sim()
    sim.ride.start()
    run(sim, 20, 60)
    run(sim, 0, 5)
    assert sim.ride.state == R.AUTOPAUSED
    d0 = sim.ride.total.dist_mm
    t0 = sim.ride.total.timer_ms
    lap0 = sim.ride.lap_acc.dist_mm
    run(sim, 1.8, 300)                     # 150 m of creeping, never above 2.0 km/h
    r = sim.ride
    assert r.state == R.AUTOPAUSED
    assert r.total.dist_mm == d0 and r.lap_acc.dist_mm == lap0    # no distance while auto-paused
    assert r.total.timer_ms == t0
    assert r.total.elapsed_ms > t0 + 299000
    run(sim, 15, 10)
    assert r.state == R.RUNNING
    # the creep is not added on resume (wheel revs and GNSS fix follow along)
    assert r.total.dist_mm - d0 == pytest.approx(15 / 3.6 * 10 * 1000, rel=0.15)


def test_resume_never_below_the_pause_speed():
    p = Profile({"auto_pause_kmh": 5.0, "auto_resume_kmh": 2.0})
    sim = Sim(profile=p)
    sim.ride.start()
    run(sim, 20, 10)
    run(sim, 3, 5)
    assert sim.ride.state == R.AUTOPAUSED
    run(sim, 3, 10)                        # above "resume" but below "pause"
    assert sim.ride.state == R.AUTOPAUSED
    run(sim, 6, 2)
    assert sim.ride.state == R.RUNNING


def test_manual_pause_counts_nothing_and_never_resumes():
    sim = Sim()
    sim.ride.start()
    run(sim, 20, 30)
    sim.ride.pause()
    d0 = sim.ride.total.dist_mm
    run(sim, 25, 60)
    assert sim.ride.state == R.PAUSED and sim.ride.total.dist_mm == d0


def _write(tmp_path, d):
    path = profile_path(str(tmp_path))
    p = Profile()
    p.save(path)                           # makes the directory
    with open(path, "w") as f:
        json.dump(d, f)
    return path


def test_version_1_profile_moves_the_old_default(tmp_path):
    path = _write(tmp_path, {"version": 1, "auto_resume_kmh": 3.0, "ftp": 250})
    p = Profile.load(path)
    assert p.auto_resume_kmh == 2.0 and p.ftp == 250
    p.save(path)
    with open(path) as f:
        d = json.load(f)
    assert d["version"] == 2 and d["auto_resume_kmh"] == 2.0


def test_chosen_resume_speeds_are_kept(tmp_path):
    path = _write(tmp_path, {"version": 1, "auto_resume_kmh": 4.0})
    assert Profile.load(path).auto_resume_kmh == 4.0
    path = _write(tmp_path, {"version": 2, "auto_resume_kmh": 3.0})
    assert Profile.load(path).auto_resume_kmh == 3.0     # chosen after the change


def test_resume_menu_item(tmp_path):
    import test_ui_helpers as H
    if not H.HAVE_GFX:
        pytest.skip("host gfx library not built")
    from c706.ui import settings
    app = H.make_app(tmp_path)
    m = settings.ride_menu(app)
    m.build()
    labels = [it.label for it in m.items]
    assert "Resume above" in labels
    it = m.items[labels.index("Resume above")]
    assert it.get() == 2.0
    it.put(2.5)
    assert app.profile.auto_resume_kmh == 2.5
    assert Profile.load(profile_path(str(tmp_path))).auto_resume_kmh == 2.5


def test_c_during_auto_pause_pauses_and_pushing_does_not_resume():
    # review 261228-ux-review-2 U1: C while auto-paused must pause, not resume
    sim = Sim()
    sim.ride.start()
    run(sim, 20, 60)
    run(sim, 0, 5)
    assert sim.ride.state == R.AUTOPAUSED
    sim.ride.toggle()                      # the C key
    assert sim.ride.state == R.PAUSED
    d0 = sim.ride.total.dist_mm
    run(sim, 2.9, 120)                     # pushing the bike into the cafe
    assert sim.ride.state == R.PAUSED and sim.ride.total.dist_mm == d0
    sim.ride.toggle()                      # C again resumes
    assert sim.ride.state == R.RUNNING
