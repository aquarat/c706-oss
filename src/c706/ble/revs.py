# SPDX-License-Identifier: GPL-3.0-or-later
"""Cumulative revolution counters with event times (CSC and CPS wheel / crank).

A sensor sends a cumulative revolution count and the time of the last
revolution event, both wrapping counters. `RevCounter.update()` turns two
successive readings into a rate (revolutions per second) and the number of
new revolutions, modulo the counter widths:

  CSC wheel   uint32 revs, uint16 time in 1/1024 s
  CSC crank   uint16 revs, uint16 time in 1/1024 s
  CPS wheel   uint32 revs, uint16 time in 1/2048 s
  CPS crank   uint16 revs, uint16 time in 1/1024 s

Between events the last rate is held; after STALE_MS without a new event the
rate drops to 0 (the wheel or crank stands still). A gap longer than the
event-time wrap (64 s at 1/1024 s, 32 s at 1/2048 s), e.g. after a
reconnect, makes the next reading a new start instead of a bogus delta.
"""

from c706.compat import const, ticks_diff

STALE_MS = const(3000)
MAX_JUMP = const(1000)       # more new revolutions than this in one step: restart


class RevCounter:
    def __init__(self, rev_bits=16, time_hz=1024, max_rate_hz=None):
        self.rev_mask = (1 << rev_bits) - 1
        self.time_hz = time_hz
        self.wrap_ms = 65536 * 1000 // time_hz
        self.max_rate = max_rate_hz
        self.revs = None
        self.time = None
        self.rate = None          # rev/s, None before the second event
        self.last_rx = None       # ms of the last reading
        self.last_event = None    # ms when the count last changed
        self.total = 0            # revolutions counted since start

    def reset(self):
        self.revs = None
        self.time = None
        self.rate = None
        self.last_rx = None
        self.last_event = None

    def update(self, revs, time, now):
        """One reading. Returns (rate or None, new revolutions)."""
        if self.revs is None or (self.last_rx is not None and ticks_diff(now, self.last_rx) > self.wrap_ms - 2000):
            held = self.rate if self.revs is not None else None
            self.revs = revs
            self.time = time
            self.last_rx = now
            self.last_event = now
            self.rate = 0.0 if held is not None else None
            return self.rate, 0
        self.last_rx = now
        dr = (revs - self.revs) & self.rev_mask
        dt = (time - self.time) & 0xFFFF
        if dr > MAX_JUMP:
            self.revs = revs
            self.time = time
            self.last_event = now
            return self.rate, 0
        if dr == 0 or dt == 0:
            # no new event (or a count without a time step): hold, then stop
            if ticks_diff(now, self.last_event) > STALE_MS:
                self.rate = 0.0
            return self.rate, 0
        if ticks_diff(now, self.last_event) > self.wrap_ms - 2000:
            # the last event is older than the event-time wrap (a wheel
            # creeping at walking pace, readings still coming): dt has
            # wrapped and would give a huge rate; count the revolutions,
            # start again from this event
            self.revs = revs
            self.time = time
            self.last_event = now
            self.total += dr
            self.rate = 0.0
            return self.rate, dr
        rate = dr * self.time_hz / dt
        self.revs = revs
        self.time = time
        self.last_event = now
        self.total += dr
        if self.max_rate is not None and rate > self.max_rate:
            return self.rate, dr
        self.rate = rate
        return rate, dr

    def tick(self, now):
        """No reading for a while: the rate decays to 0 after STALE_MS."""
        if self.rate and self.last_event is not None and ticks_diff(now, self.last_event) > STALE_MS:
            self.rate = 0.0
            return True
        return False
