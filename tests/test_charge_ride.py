# SPDX-License-Identifier: GPL-3.0-or-later
"""Charging while riding stays possible (owner, decision
261230-135200-144): a unit started by a charger (nRF power-on reason 4)
records a ride like any other, nothing switches it off or pauses it for a
charger or a cable, and a ride cut by a pulled cable is recovered and can be
merged with the ride recorded after it (docs/design/power.md, "Charger
start"). Synthetic rides only."""

import asyncio
import os
import shutil

import pytest

import test_ui_helpers as H

if not H.HAVE_GFX:
    pytest.skip(H.GFX_ERROR, allow_module_level=True)

from c706 import input as I  # noqa: E402
from c706.record import fit, recorder  # noqa: E402
from c706.ui import ride_merge as RM  # noqa: E402
from c706.ui.pages import summary as S  # noqa: E402
from c706.ui.popups import Confirm  # noqa: E402


class _Link:
    """What the app reads of the nRF link here."""

    def __init__(self, reason):
        self.reason = reason


def make(root, reason=4, settings=None):
    app = H.make_app(root, settings=settings)
    app.devices = _Link(reason)
    H.settle(app)
    return app


def run(app, seconds, step_ms=250, speed=None):
    for _ in range(int(seconds * 1000 // step_ms)):
        app.clock.advance(step_ms)
        if speed is not None:
            app.tel.put("speed", speed)
        app.frame()


def rides(root):
    d = os.path.join(str(root), recorder.RIDES_DIR)
    return sorted(n for n in os.listdir(d) if ".fit" in n)


def test_ride_on_a_charger_start_is_recorded_and_saved(tmp_path):
    app = make(tmp_path)
    assert app.charge_started()
    app.start_pause()                                # key C: nothing refuses the start
    assert app.ride.state == "running" and app.recorder.recording()
    H.ride(app, 90, start=False)
    assert app.recording_ok() and app.storage_problem() is None
    assert app.popup is None                         # no prompt, no warning about the charger
    assert app.banner is None or app.banner.kind not in ("warn", "alert")
    app.finish_ride(True)
    assert app.top().title == "Ride saved" and app.last_save.state == recorder.SAVE_COMPLETE
    assert fit.check(app.recorder.last_path) == (90, 1)


@pytest.mark.parametrize("host", [None, True, False])
def test_idle_power_off_never_ends_a_ride_on_a_charger(tmp_path, host):
    """A stationary rider with the unit on a power bank or a computer (or a
    cable the policy cannot confirm) for longer than the idle time: running,
    paused or auto-paused, the unit stays on and the ride is not ended."""
    app = make(tmp_path, settings={"auto_off_min": 1})
    if host is not None:
        app.hal.usb_host = lambda: host
    app.ride.start()
    H.ride(app, 20, start=False)
    for state in ("running", "paused"):
        if state == "paused":
            app.ride.pause()
        run(app, 150, speed=0.0)
        assert not app.powered_off and app.power.warning is None
        assert app.ride.state != "stopped"
    app.ride.resume()
    H.ride(app, 5, start=False)
    assert app.recorder.records >= 25


def test_pulled_cable_then_the_next_ride_is_offered_for_a_merge(tmp_path):
    """The owner's case: a ride on a charger start, the cable is pulled (the
    supply goes with no shutdown), the unit is started again and the ride
    goes on as a second file. The first is recovered with at most 2 s lost;
    at the end of the second the rider is asked, and one ride results."""
    from c706 import main
    a = make(tmp_path / "a")
    a.ride.start()
    H.ride(a, 300, start=False)
    cut = str(tmp_path / "cut")
    shutil.copytree(str(tmp_path / "a"), cut)        # what storage holds at that instant
    assert rides(cut) == [n for n in rides(cut) if n.endswith((".part", ".ckpt"))]
    b = make(cut, reason=6)                          # started again with key A
    b.clock.set_utc(a.clock.utc() + 120)
    main.sweep_rides(cut)
    b.full_renders = 1
    main.RECOVER_DELAY_MS, keep = 0, main.RECOVER_DELAY_MS
    try:
        done = asyncio.run(main.recover_task(b, main.pending_parts(cut)))
    finally:
        main.RECOVER_DELAY_MS = keep
    assert len(done) == 1 and b.recovered == done
    n1 = fit.check(done[0])[0]
    assert 298 <= n1 <= 300                          # the 2 s sync of a charger start
    if b.banner is not None:
        b.close_popup(b.banner)                      # "Ride recovered"
    b.ride.start()
    H.ride(b, 200, start=False)
    b.finish_ride(True)
    assert isinstance(b.top(), S.SummaryScreen) and b.top().title == "Ride saved"
    p = b.popup
    assert isinstance(p, Confirm) and p.title == "This ride is in 2 parts"
    b.events.put((I.EV_KEY, I.KEY_C, I.CLICK))
    b.frame()
    s = b.top()
    assert isinstance(s, RM.MergeScreen) and len(s.ids) == 2
    b.events.put((I.EV_KEY, I.KEY_C, I.CLICK))       # Merge
    b.frame()
    for _ in range(4000):
        if b.merge_job is None:
            break
        b.clock.advance(33)
        b.frame()
    assert s.state == "done"
    left = [n for n in rides(cut) if n.endswith(".fit")]
    assert left == [s.merged[0] + ".fit"] and len(rides(cut)) == 1
    assert fit.check(os.path.join(cut, recorder.RIDES_DIR, left[0])) == (n1 + 200, 1)
