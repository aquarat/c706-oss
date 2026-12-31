# SPDX-License-Identifier: GPL-3.0-or-later
"""The self-test and the captures in the desktop simulator (sim/), with an
emulated owner who answers "yes", touches the targets and presses the keys,
so the whole bring-up flow can be rehearsed before the C706 arrives."""

import asyncio
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


def _paths():
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    import sim
    sim.setup_paths()


class AutoAnswers:
    """answers= for the prompter: everything `a` unless listed in `special`."""

    def __init__(self, a="yes", special=None):
        self.a = a
        self.special = special or {}

    def __contains__(self, k):
        return True

    def __getitem__(self, k):
        return self.special.get(k, self.a)


async def owner(s, lines):
    """Touch the five targets in the touch step, click A..E and hold C in the keys step."""
    from c706.diag import steps
    done = set()
    while True:
        text = "\n".join(lines[-40:])
        if "touch start" in text and "touch" not in done:
            done.add("touch")
            await asyncio.sleep(0.5)
            for (x, y) in steps.TARGETS:
                s.touch.press(x, y)
                await asyncio.sleep(0.2)
                s.touch.release()
                await asyncio.sleep(0.1)
        if "keys start" in text and "keys" not in done:
            done.add("keys")
            await asyncio.sleep(0.5)
            for i in range(5):
                await s.nrf.click(i, 0.1)
                await asyncio.sleep(0.1)
            await s.nrf.click(2, 1.5)
        await asyncio.sleep(0.1)


def run(workdir, what="selftest", seconds=30, echo=print, sim_kw=None, **opts):
    """Run the self-test (what="selftest") or a capture (what=<kind>) in the
    simulator; returns the report / capture result."""
    _paths()
    from sim.testing import flat_tape, run_virtual
    from sim.world import Simulator
    out = {}

    async def body(clock):
        s = Simulator(flat_tape(1800), clock, workdir=workdir, app="demo", **(sim_kw or {}))
        s.nrf.start()
        s.gnss.start()
        lines = []

        def log(msg):
            lines.append(msg)
            if not msg.startswith("C706DIAG-REPORT"):
                echo(msg)

        import c706.diag as D
        task = asyncio.ensure_future(owner(s, lines))
        try:
            if what == "selftest":
                opts.setdefault("answers", AutoAnswers())
                opts.setdefault("host_utc", int(clock.utc()))
                opts.setdefault("emmc_test_mb", 2)
                out["result"] = await D.selftest(s.hal, log=log, **opts)
            else:
                out["result"] = await D.acapture(s.hal, what, seconds, log=log, **opts)
        finally:
            task.cancel()
            await s.shutdown()

    run_virtual(body)
    return out["result"]
