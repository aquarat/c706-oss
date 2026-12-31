# SPDX-License-Identifier: GPL-3.0-or-later
"""c706.main.touch_recover_task: a stuck touch controller gets a panel reset,
LCD and touch init and a full redraw, rate-limited."""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from c706 import main  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 0

    def ticks_ms(self):
        return self.t


class Touch:
    def __init__(self):
        self.fault = False
        self.inits = 0

    def init(self, on_esd=None, log=None):
        self.inits += 1
        self.fault = False
        return True


class Display:
    def __init__(self):
        self.inits = 0

    def init(self):
        self.inits += 1


class Link:
    def __init__(self):
        self.resets = 0

    async def reset_panel(self):
        self.resets += 1


class App:
    def __init__(self):
        self.powered_off = False
        self.devices = Link()
        self.full_renders = 3
        self.invalidated = 0

    def invalidate_all(self):
        self.invalidated += 1


class Hal:
    def __init__(self):
        self.touch = Touch()
        self.display = Display()


def run(app, hal, clock, script):
    """Run the task; `script` is a list of (advance_ms, set_fault) applied
    once per check."""
    async def driver():
        task = asyncio.create_task(main.touch_recover_task(app, hal, clock))
        for adv, fault in script:
            clock.t += adv
            if fault:
                hal.touch.fault = True
            await asyncio.sleep(0.002)
        app.powered_off = True
        return await task
    return asyncio.run(driver())


def test_fault_resets_panel_and_redraws(monkeypatch):
    monkeypatch.setattr(main, "TOUCH_CHECK_MS", 1)
    app, hal, clock = App(), Hal(), Clock()
    n = run(app, hal, clock, [(1000, True), (1000, False)])
    assert n == 1
    assert app.devices.resets == 1 and hal.display.inits == 1 and hal.touch.inits == 1
    assert app.invalidated == 1 and app.full_renders == 0
    assert hal.touch.fault is False


def test_resets_are_rate_limited_and_capped(monkeypatch):
    monkeypatch.setattr(main, "TOUCH_CHECK_MS", 1)
    app, hal, clock = App(), Hal(), Clock()
    # a fault every second for 10 s: only the first gets a reset
    n = run(app, hal, clock, [(1000, True)] * 10)
    assert n == 1 and app.devices.resets == 1
    # a fault every gap: at most TOUCH_RESETS_MAX resets
    app, hal, clock = App(), Hal(), Clock()
    steps = [(main.TOUCH_RESET_GAP_MS, True)] * (main.TOUCH_RESETS_MAX + 3)
    n = run(app, hal, clock, steps)
    assert n == main.TOUCH_RESETS_MAX and app.devices.resets == main.TOUCH_RESETS_MAX


def test_no_touch_no_task():
    app, hal = App(), Hal()
    hal.touch = None
    assert asyncio.run(main.touch_recover_task(app, hal, Clock())) == 0
