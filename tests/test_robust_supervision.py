# SPDX-License-Identifier: GPL-3.0-or-later
"""Task supervision, watchdog feeding, quiet GC and background ride recovery
in c706.main (robustness round, docs/reviews/261228-performance-review.md
H1, H4, M1; decision 261228-104225-28)."""

import asyncio
import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(HERE), "src"))

from c706 import main as M  # noqa: E402
from c706.diag import crashlog  # noqa: E402


class Events:
    def __init__(self):
        self.q = []

    def __len__(self):
        return len(self.q)


class MiniApp:
    """The attributes of App that the supervision code uses."""

    def __init__(self):
        self.frames = 0
        self.full_renders = 0
        self.powered_off = False
        self.events = Events()
        self.popup = object()
        self.banner = object()
        self.stack = [1, 2]
        self.page_i = 3
        self.invalidated = 0
        self.notes = []
        self.profile = None
        self.root = None

    def close_menus(self):
        self.stack = []

    def set_page(self, i):
        self.page_i = i

    def invalidate_all(self):
        self.invalidated += 1

    def notify(self, title, text="", timeout_ms=6000):
        self.notes.append((title, text))


@pytest.fixture
def log():
    cl = crashlog.open_log(None, flash=False)
    yield cl
    crashlog.close()


def test_supervisor_restarts_with_backoff_and_logs(log, monkeypatch):
    calls = []
    sleeps = []
    real_sleep = asyncio.sleep

    async def fast_sleep(s):
        sleeps.append(s)
        await real_sleep(0)

    monkeypatch.setattr(asyncio, "sleep", fast_sleep)

    async def flaky():
        calls.append(1)
        if len(calls) < 4:
            raise ValueError("boom %d" % len(calls))
        return "done"

    sup = M.Supervisor(log=None)
    restarts = []
    r = asyncio.run(sup.run("nrf", flaky, restarts.append))
    assert r == "done"
    assert sup.restarts["nrf"] == 3 and "boom 3" in sup.errors["nrf"]
    assert sleeps[:3] == [0.1, 0.2, 0.5]           # back-off steps
    assert restarts == [1, 2, 3]
    recs = log.records()
    assert [x["kind"] for x in recs] == ["task", "task", "task"]
    assert "task nrf died" in recs[0]["msg"] and "ValueError" in recs[0]["tb"]


def test_supervisor_memory_error_collects(monkeypatch):
    import gc
    n = []
    monkeypatch.setattr(gc, "collect", lambda: n.append(1))

    async def go():
        k = []

        async def f():
            k.append(1)
            if len(k) == 1:
                raise MemoryError()
            return 1

        sup = M.Supervisor(log=None)
        M.BACKOFF_MS = (1,)
        return await sup.run("ui", f)

    old = M.BACKOFF_MS
    try:
        assert asyncio.run(go()) == 1
    finally:
        M.BACKOFF_MS = old
    assert n == [1]


def test_supervisor_passes_cancel_through():
    async def go():
        sup = M.Supervisor(log=None)

        async def forever():
            await asyncio.sleep(10)

        t = asyncio.ensure_future(sup.run("x", forever))
        await asyncio.sleep(0)
        t.cancel()
        with pytest.raises(asyncio.CancelledError):
            await t
        return sup

    assert asyncio.run(go()).restarts["x"] == 0


def test_ui_restart_escalates():
    app = MiniApp()
    M.ui_restart(app, 1)
    assert app.invalidated == 1 and app.popup is not None and app.stack
    M.ui_restart(app, 2)
    assert app.popup is None and app.banner is None and app.stack == [] and app.page_i == 3
    M.ui_restart(app, 4)
    assert app.page_i == 0 and app.invalidated == 3


def test_watchdog_feeds_only_on_progress():
    class Wdt:
        n = 0

        def feed(self):
            self.n += 1

    app = MiniApp()
    sup = M.Supervisor(log=None)
    w = Wdt()
    dog = M.Watchdog(app, sup, w)
    assert dog.check()                 # first look counts as progress
    assert not dog.check()             # no frame since
    app.frames += 1
    assert dog.check()
    sup.backing_off["ui"] = True       # the UI waits in a supervised back-off
    assert dog.check()
    sup.backing_off["ui"] = False
    assert not dog.check()
    assert w.n == 3 and dog.withheld == 2


def test_gc_task_collects_after_a_frame_when_quiet(monkeypatch):
    import gc
    from c706.compat import ManualClock
    runs = []
    monkeypatch.setattr(gc, "collect", lambda: runs.append(1))
    clk = ManualClock(ticks=0)
    app = MiniApp()

    async def go():
        t = asyncio.ensure_future(M.gc_task(app, clk, period_ms=1000))
        for i in range(60):
            clk.advance(100)
            if i % 3 == 0:
                app.frames += 1
            if 20 <= i < 40:
                app.events.q = [1]          # input pending: never collect
            else:
                app.events.q = []
            await asyncio.sleep(M.GC_POLL_MS / 1000 * 1.2)
        app.powered_off = True
        await t

    asyncio.run(go())
    # 6 s of frames, collections at most every 1 s and not while input waits
    assert 2 <= len(runs) <= 5
    assert app.gc_runs == len(runs)


def test_recover_task_waits_for_the_first_frame_and_uses_the_snapshot(monkeypatch, tmp_path):
    from c706.record import recorder
    d = tmp_path / recorder.RIDES_DIR
    d.mkdir(parents=True)
    (d / "a.fit.part").write_bytes(b"x")
    (d / "b.fit").write_bytes(b"x")
    parts = M.pending_parts(str(tmp_path))
    assert parts == [os.path.join(str(d), "a.fit.part")] or parts == [str(d) + "/a.fit.part"]
    seen = []

    def fake_steps(paths, profile):
        for p in paths:
            seen.append((p, app.full_renders))
            yield p, p[:-5]

    monkeypatch.setattr(recorder, "repair_steps", fake_steps)
    monkeypatch.setattr(M, "RECOVER_DELAY_MS", 10)
    app = MiniApp()

    async def go():
        t = asyncio.ensure_future(M.recover_task(app, parts))
        await asyncio.sleep(0.05)
        assert not seen                       # no frame yet: nothing done
        (d / "new.fit.part").write_bytes(b"x")  # a ride started meanwhile
        app.full_renders = 1
        return await t

    done = asyncio.run(go())
    assert seen == [(parts[0], 1)]            # the new ride's .part is not touched
    assert done and app.notes and app.notes[0][0] == "Ride recovered"


def _fake_parts(tmp_path, names):
    from c706.record import recorder
    d = tmp_path / recorder.RIDES_DIR
    d.mkdir(parents=True)
    for n in names:
        (d / n).write_bytes(b"x")
    return sorted(M.pending_parts(str(tmp_path)))


@pytest.mark.parametrize("threaded", [False, True])
def test_recover_task_steps_one_file_at_a_time(monkeypatch, tmp_path, threaded):
    """Each file is one step of recorder.repair_steps(); the loop runs
    between steps (threaded: also during them) and failures are skipped."""
    from c706.record import recorder
    parts = _fake_parts(tmp_path, ["a.fit.part", "b.fit.part", "c.fit.part"])
    ticks = []
    order = []

    def fake_steps(paths, profile):
        for p in paths:
            order.append(("step", len(ticks)))
            yield p, (None if p.endswith("b.fit.part") else p[:-5])

    monkeypatch.setattr(recorder, "repair_steps", fake_steps)
    monkeypatch.setattr(M, "RECOVER_DELAY_MS", 0)
    app = MiniApp()
    app.full_renders = 1

    async def ticker():
        while True:
            ticks.append(1)
            await asyncio.sleep(0)

    async def go():
        tk = asyncio.ensure_future(ticker())
        done = await M.recover_task(app, parts, threaded=threaded)
        tk.cancel()
        return done

    done = asyncio.run(go())
    assert done == [parts[0][:-5], parts[2][:-5]]
    assert app.recovered == done
    seen_ticks = [t for _, t in order]
    assert seen_ticks == sorted(seen_ticks) and seen_ticks[-1] > seen_ticks[0]
    # the file that could not be repaired is still there: the rider is told
    # (external review 25h), and it is tried again at the next start
    assert app.notes == [("Ride recovered", "2 rides"),
                         ("Ride not recovered", "b.fit: kept on the device")]
    assert app.recover_failed == [parts[1]] and os.path.exists(parts[1])


def test_recover_task_does_not_report_an_empty_file_as_failed(monkeypatch, tmp_path):
    """A .part without a record is removed by the repair: no ride, no failure."""
    from c706.record import recorder
    parts = _fake_parts(tmp_path, ["a.fit.part"])

    def fake_steps(paths, profile):
        for p in paths:
            os.remove(p)
            yield p, None

    monkeypatch.setattr(recorder, "repair_steps", fake_steps)
    monkeypatch.setattr(M, "RECOVER_DELAY_MS", 0)
    app = MiniApp()
    app.full_renders = 1
    assert asyncio.run(M.recover_task(app, parts)) == []
    assert app.notes == [] and app.recover_failed == []


def test_repair_thread_step_marks_storage_busy(monkeypatch, tmp_path):
    """While a repair step runs in its thread hal.storage_busy is True, and the
    thread clears it itself, so an unmount that blocks the loop can wait for it
    (external review 11a)."""
    from c706.hal import base
    from c706.record import recorder
    parts = _fake_parts(tmp_path, ["a.fit.part", "b.fit.part"])
    hal = base.NullHAL()
    seen = []

    def fake_steps(paths, profile):
        for p in paths:
            seen.append(hal.storage_busy)
            if p.endswith("b.fit.part"):
                raise KeyError("a checkpoint of another shape")
            yield p, p[:-5]

    monkeypatch.setattr(recorder, "repair_steps", fake_steps)
    monkeypatch.setattr(M, "RECOVER_DELAY_MS", 0)
    app = MiniApp()
    app.hal = hal
    app.full_renders = 1
    with pytest.raises(KeyError):
        asyncio.run(M.recover_task(app, parts, threaded=True))
    assert seen == [True, True] and hal.storage_busy is False
    assert hal.storage_idle(sleep_ms=lambda ms: None) is True
    hal.storage_busy = True
    waited = []
    assert hal.storage_idle(200, waited.append) is False and sum(waited) == 200


def test_one_part_that_raises_does_not_block_the_next(tmp_path, monkeypatch):
    """recorder.repair_steps catches every exception but MemoryError per file
    (reliability review R15)."""
    from c706.record import recorder
    parts = _fake_parts(tmp_path, ["a.fit.part", "b.fit.part"])

    def repair(p, final, profile):
        if p.endswith("a.fit.part"):
            raise TypeError("a checkpoint of another shape")
        return p[:-5]

    monkeypatch.setattr(recorder, "repair", repair)
    assert list(recorder.repair_steps(parts)) == [(parts[0], None), (parts[1], parts[1][:-5])]


def test_unreadable_part_is_kept_and_reported_once(tmp_path, monkeypatch):
    """A .part whose header is damaged but that is not empty is kept as
    .fit.bad and announced; an empty one is removed (reliability review R15,
    external review 25h)."""
    from c706.record import recorder
    d = tmp_path / recorder.RIDES_DIR
    d.mkdir(parents=True)
    (d / "20260621-080000.fit.part").write_bytes(b"\xff" * 20000)
    (d / "20260621-090000.fit.part").write_bytes(b"\xff" * 300)
    parts = sorted(M.pending_parts(str(tmp_path)))
    monkeypatch.setattr(M, "RECOVER_DELAY_MS", 0)
    app = MiniApp()
    app.full_renders = 1
    assert asyncio.run(M.recover_task(app, parts)) == []
    assert sorted(os.listdir(str(d))) == ["20260621-080000.fit.bad"]
    assert app.notes == [("Ride not recovered", "20260621-080000.fit: kept on the device")]
    assert app.recover_failed == [parts[0]]
    # the next start: nothing to repair, nothing announced, the file still there
    assert M.sweep_rides(str(tmp_path)) == 0 and M.pending_parts(str(tmp_path)) == []
    assert sorted(os.listdir(str(d))) == ["20260621-080000.fit.bad"]


def test_part_whose_repair_fails_is_kept_and_reported(tmp_path, monkeypatch):
    from c706.record import fit, recorder
    import test_record_save_result as SR
    clk, tel, r, rec = SR._ride(str(tmp_path))
    r.start()
    for i in range(27):
        SR._tick(clk, tel, r, i)
    rec.close()                                          # the power went mid-ride
    parts = M.pending_parts(str(tmp_path))
    assert len(parts) == 1

    def broken(*a, **kw):
        raise OSError(5, "EIO")

    monkeypatch.setattr(fit, "scan", broken)             # the repair from the checkpoint
    monkeypatch.setattr(fit, "Salvage", broken)          # and the full repair after it
    monkeypatch.setattr(M, "RECOVER_DELAY_MS", 0)
    app = MiniApp()
    app.full_renders = 1
    assert asyncio.run(M.recover_task(app, parts)) == []
    assert app.notes and app.notes[0][0] == "Ride not recovered"
    assert os.path.exists(parts[0])
    assert not [n for n in os.listdir(os.path.dirname(parts[0])) if n.endswith(".tmp")]
    monkeypatch.undo()
    monkeypatch.setattr(M, "RECOVER_DELAY_MS", 0)
    app2 = MiniApp()                                     # the next start: it works
    app2.full_renders = 1
    done = asyncio.run(M.recover_task(app2, M.pending_parts(str(tmp_path))))
    assert len(done) == 1 and app2.notes == [("Ride recovered", os.path.basename(done[0]))]
    assert fit.check(done[0])[0] == 27 and app2.recover_failed == []


def test_recover_task_stops_on_power_off(monkeypatch, tmp_path):
    from c706.record import recorder
    parts = _fake_parts(tmp_path, ["a.fit.part", "b.fit.part"])
    seen = []

    def fake_steps(paths, profile):
        for p in paths:
            seen.append(p)
            app.powered_off = True          # power off during the first repair
            yield p, p[:-5]

    monkeypatch.setattr(recorder, "repair_steps", fake_steps)
    monkeypatch.setattr(M, "RECOVER_DELAY_MS", 0)
    app = MiniApp()
    app.full_renders = 1
    done = asyncio.run(M.recover_task(app, parts))
    assert seen == [parts[0]] and done == [parts[0][:-5]]


def test_repair_steps_survives_memory_error(monkeypatch, tmp_path):
    from c706.record import recorder
    parts = _fake_parts(tmp_path, ["a.fit.part", "b.fit.part", "c.fit.part"])

    def fake_steps(paths, profile):
        for p in paths:
            if p.endswith("b.fit.part"):
                raise MemoryError("arena")
            yield p, p[:-5]

    monkeypatch.setattr(recorder, "repair_steps", fake_steps)
    steps = list(M.repair_steps(parts, None))
    assert steps == [(parts[0], parts[0][:-5]), (parts[1], None), (parts[2], parts[2][:-5])]
    assert M.repair_parts(parts, None) == [parts[0][:-5], parts[2][:-5]]


def test_repair_parts_on_real_files(tmp_path):
    """The real recorder.repair_steps() under main.repair_steps(): an
    unreadable .part is reported as None and does not stop the others."""
    parts = _fake_parts(tmp_path, ["bad.fit.part"])
    steps = list(M.repair_steps(parts + [parts[0] + ".missing"], None))
    assert [p for p, _ in steps] == [parts[0], parts[0] + ".missing"]
    assert steps[1][1] is None


def test_in_thread_runs_and_returns():
    async def go():
        return await M._in_thread(lambda a, b: a + b, 2, 3)

    assert asyncio.run(go()) == 5


def test_mark_ok_needs_a_ready_display(monkeypatch):
    from c706.hal import device
    marked = []
    monkeypatch.setattr(device, "mark_ok", lambda: marked.append(1))

    class Disp:
        ready = False

    class Hal:
        display = Disp()

    app = MiniApp()
    app.full_renders = 1

    async def go():
        t = asyncio.ensure_future(M._mark_ok_when_up(app, Hal))
        await asyncio.sleep(0.12)
        assert not marked                     # rendered, but the panel never came up
        Hal.display.ready = True
        return await asyncio.wait_for(t, 1)

    assert asyncio.run(go()) is True and marked == [1]


def test_start_hal_failure_is_recorded_and_display_retried(log, monkeypatch):
    monkeypatch.setattr(M, "DISPLAY_RETRY_S", (0.01, 0.01))

    class Disp:
        ready = False
        inits = 0

        def init(self):
            self.inits += 1
            if self.inits < 2:
                raise OSError("lcd bus: ESP_ERR_NOT_SUPPORTED")
            self.ready = True

    class Hal:
        display = Disp()
        nrf_ok = False

        async def start(self, link):
            raise OSError("lcd bus: ESP_ERR_NOT_SUPPORTED")

    app = MiniApp()
    app.devices = object()

    async def go():
        ok = await M._start_hal(app, Hal(), None)
        await asyncio.sleep(0.1)
        return ok

    assert asyncio.run(go()) is False
    assert "NOT_SUPPORTED" in app.start_error
    assert Hal.display.ready and Hal.display.inits == 2
    msgs = [r["msg"] for r in log.records()]
    assert any("hal start failed" in m for m in msgs)
    assert any("nrf silent" in m for m in msgs)


def test_app_survives_a_failing_frame(tmp_path, monkeypatch):
    import test_ui_helpers as H
    if not H.HAVE_GFX:
        pytest.skip("host gfx library not built")
    from c706 import input as I
    from c706.app import App
    from c706.compat import SystemClock
    monkeypatch.setattr(M, "BACKOFF_MS", (10,))
    hal = H.FakeHal(str(tmp_path))
    hal.clock = SystemClock()

    async def go():
        app = App(hal)
        app._t_start -= 10000              # past the power-on hold window
        real = app.frame
        n = [0]

        def bad_frame(now=None):
            n[0] += 1
            if n[0] in (3, 4):
                raise RuntimeError("frame %d" % n[0])
            return real(now)

        app.frame = bad_frame
        t = asyncio.ensure_future(M.main(hal, app, devices=False))
        await asyncio.sleep(0.6)
        assert not t.done()
        app.on_key(I.KEY_A, I.RAW_LONG)
        await asyncio.sleep(0.15)
        app.on_key(I.KEY_A, I.RAW_CLICK)
        await asyncio.wait_for(t, 2.0)
        return app, n[0]

    app, frames = asyncio.run(go())
    assert app.supervisor.restarts["ui"] == 2
    assert frames > 6 and app.powered_off and hal.off
