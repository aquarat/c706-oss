# SPDX-License-Identifier: GPL-3.0-or-later
"""Helpers for tests that drive the emulators on virtual time."""

import asyncio

import sim
from sim import clock as clockmod
from sim import streams, synth
from sim.tape import Tape, TapePlayer

UTC0 = synth.DEFAULT_START_UTC


def run_virtual(fn, utc0=UTC0, speed=None):
    """Run `await fn(clock)` on a virtual-time loop (max speed unless speed is given)."""
    sim.setup_paths()
    clock = clockmod.SimClock(speed=speed or 1.0, utc0=utc0, max_speed=speed is None)
    with asyncio.Runner(loop_factory=lambda: clockmod.new_loop(clock)) as r:
        return r.run(fn(clock))


def flat_tape(seconds=600, **fields):
    """A tape standing still or riding straight north at constant values."""
    base = {"lat": 43.7, "lon": 7.42, "alt": 100.0, "speed": 8.0, "hr": 140,
            "power": 200, "cadence": 90, "temp": 21.5}
    base.update(fields)
    recs = []
    for t in range(seconds + 1):
        r = dict(base)
        r["t"] = float(t)
        if r.get("lat") is not None and r.get("speed"):
            r["lat"] = base["lat"] + t * base["speed"] / 111195.0
        recs.append(r)
    return Tape({"v": 1, "kind": "c706-tape", "name": "flat", "start_utc": UTC0}, recs)


class Collector:
    """Reads a Wire continuously into a buffer (the app side of a UART)."""

    def __init__(self, wire):
        self.wire = wire
        self.data = bytearray()
        self.task = asyncio.get_running_loop().create_task(self._run())

    async def _run(self):
        while True:
            chunk = await self.wire.read(512)
            self.data += chunk

    def take(self):
        d = bytes(self.data)
        self.data = bytearray()
        return d


def make_player(tape, clock, **kw):
    return TapePlayer(tape, clock, **kw)


def wire(clock, baud=115200):
    return streams.Wire(clock, baud)
