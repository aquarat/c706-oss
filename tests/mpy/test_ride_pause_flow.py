# SPDX-License-Identifier: GPL-3.0-or-later
"""MicroPython gate for decisions 261228-130852/-130853/-130854-30: run by
tests/test_build_mpunix.py under the unix port (plain asserts, no pytest).
Auto-pause resume at 2.0 km/h without distance while paused, the moving
reminders on a stand-in app, and the colour-vision themes."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:      # pytest on CPython also collects this file
    sys.path.append(_root + "/src")

from c706 import compat, config  # noqa: E402
from c706.telemetry import ride as R  # noqa: E402
from c706.telemetry.profile import Profile  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402
from c706.ui import alerts as A  # noqa: E402
from c706.ui import palette as PAL  # noqa: E402
from c706.ui import theme as T  # noqa: E402


def _ride():
    clock = compat.ManualClock(utc=1767268800, ticks=1000)
    tel = Telemetry(clock)
    return clock, tel, R.Ride(tel, Profile())


def _step(clock, tel, ride, kmh, revs):
    v = kmh / 3.6
    revs[0] += v / 2.105
    tel.put("wheel_revs", int(revs[0]))
    tel.put("wheel_speed", v)
    clock.advance(1000)
    ride.tick()


def test_auto_pause_resume_and_distance():
    clock, tel, ride = _ride()
    revs = [0.0]
    ride.start()
    for _ in range(30):
        _step(clock, tel, ride, 20, revs)
    for _ in range(5):
        _step(clock, tel, ride, 0, revs)
    assert ride.state == R.AUTOPAUSED
    d0 = ride.total.dist_mm
    for _ in range(60):
        _step(clock, tel, ride, 1.8, revs)      # below 2.0: paused, nothing counted
    assert ride.state == R.AUTOPAUSED and ride.total.dist_mm == d0
    for _ in range(30):
        _step(clock, tel, ride, 2.5, revs)      # pushing: counts
    assert ride.state == R.RUNNING and ride.total.dist_mm > d0 + 15000


class _Settings:
    def __init__(self):
        self.v = {"pause_warning": True, "moving_prompt": True}

    def get(self, k):
        return self.v[k]


class _App:
    def __init__(self):
        self.clock, self.tel, self.ride = _ride()
        self.settings = _Settings()
        self.popup = None
        self.shown = {}
        self.sounds = []

    def alert(self, key, title, text="", kind="alert", persistent=False, sound=None):
        self.shown[key] = (title, text, persistent)
        if sound:
            self.sounds.append(sound)

    def alert_shown(self, key):
        return key in self.shown

    def clear_alert(self, key):
        self.shown.pop(key, None)


def test_reminders():
    app = _App()
    al = A.Alerts(app)
    now = 0
    app.ride.start()
    app.ride.pause()
    for _ in range(A.PAUSE_S + 1):
        app.tel.put("gnss_speed", 15 / 3.6)
        app.clock.advance(1000)
        now += 1000
        al.check_moving(now)
    assert app.shown["paused"] == ("Ride paused", "Press C to resume", True)
    assert app.sounds == ["reminder"]
    app.clear_alert("paused")                   # the rider closes it
    al.check_moving(now + 1000)
    al.check_moving(now + 2000)
    assert "paused" not in app.shown
    app.ride.resume()
    al.check_moving(now + 3000)
    assert "paused" not in app.shown and al.paused.closed_ms is None


def test_palettes():
    for name in PAL.NAMES:
        for th in ("day", "night"):
            t = T.get(th, name)
            assert t.palette == name and len(t.zone_line("power")) == 8
            assert len(t.zone_fill("hr")) == 6 and len(t.zone_ink("power")) == 8
            assert t.fair != t.ok
    assert T.get("day", "redgreen").zone_line("hr")[4] == T.rgb(250, 230, 70)
    assert T.get("day") is T.DAY or PAL.current() != "standard"
    s = config.Settings(None, {"palette": "contrast"})
    assert s.get("palette") == "contrast"
    assert PAL.select("redgreen") and PAL.map_colour("night", "route") == 0xFFB000
    assert not PAL.select("redgreen")
    PAL.select("standard")
