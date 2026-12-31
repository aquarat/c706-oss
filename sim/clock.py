# SPDX-License-Identifier: GPL-3.0-or-later
"""Virtual time for the simulator.

One `SimClock` is the only time source in a simulator process: the asyncio
loop's `time()`, the app's `c706.compat.ticks_ms()` / `utc_now()`, the HAL
clock, the emulators and the tape player all read it, so the app sees one
consistent timeline at any speed.

Modes:
- scaled (default): virtual time = wall time x speed (speed 1 = real time,
  up to 60x and beyond). The loop's selector divides its wait by the speed.
- max speed (headless): virtual time only moves when every task is waiting;
  the selector then jumps straight to the next timer. Deterministic, and as
  fast as the app's own CPU use allows.

`new_loop(clock)` builds the event loop; run coroutines with
`asyncio.Runner(loop_factory=lambda: new_loop(clock))`.
"""

import asyncio
import selectors
import time

TICKS_MAX = (1 << 30) - 1


class SimClock:
    def __init__(self, speed=1.0, utc0=None, max_speed=False):
        self._r0 = time.monotonic()
        self._v0 = 0.0
        self.speed = float(speed)
        self.max_speed = bool(max_speed)
        # UTC at virtual time 0
        self.utc0 = float(utc0) if utc0 is not None else time.time()

    # ---- reading ----------------------------------------------------------

    def monotonic(self):
        """Virtual seconds since the simulator started."""
        if self.max_speed:
            return self._v0
        return self._v0 + (time.monotonic() - self._r0) * self.speed

    def monotonic_ns(self):
        return int(self.monotonic() * 1e9)

    def ticks_ms(self):
        return int(self.monotonic() * 1000) & TICKS_MAX

    def utc(self):
        return self.utc0 + self.monotonic()

    # ---- control ----------------------------------------------------------

    def _rebase(self):
        v = self.monotonic()
        self._r0 = time.monotonic()
        self._v0 = v

    def set_speed(self, speed):
        speed = float(speed)
        if speed <= 0:
            raise ValueError("speed must be > 0")
        self._rebase()
        self.speed = speed

    def set_max_speed(self, on):
        self._rebase()
        self.max_speed = bool(on)

    def advance(self, dt):
        """Jump virtual time forward (max-speed mode only)."""
        if dt > 0:
            self._v0 += dt

    def real_to_virtual(self, seconds):
        """A wall-clock span expressed in virtual seconds (key hold timing)."""
        if self.max_speed:
            return seconds
        return seconds * self.speed


class VirtualTimeSelector(selectors.DefaultSelector):
    """Selector whose timeouts are in virtual seconds."""

    def __init__(self, clock):
        super().__init__()
        self._clock = clock

    def select(self, timeout=None):
        c = self._clock
        if c.max_speed:
            ev = super().select(0)
            if ev or timeout == 0:
                return ev
            if timeout is None:
                # nothing scheduled: wait for I/O for a moment of real time
                return super().select(0.05)
            c.advance(timeout)
            return []
        if timeout is not None and timeout > 0:
            timeout = timeout / c.speed
        return super().select(timeout)


class VirtualTimeLoop(asyncio.SelectorEventLoop):
    def __init__(self, clock):
        super().__init__(VirtualTimeSelector(clock))
        self.sim_clock = clock

    def time(self):
        return self.sim_clock.monotonic()


def new_loop(clock):
    return VirtualTimeLoop(clock)


def patch_compat(clock, undo=None):
    """Make c706.compat read the virtual clock.

    Modules that did `from c706.compat import ticks_ms` keep the function
    object; that function reads compat's `_mono_ns` at call time, so patching
    `_mono_ns` covers both import styles. `utc_now` is replaced, which covers
    callers that look it up at call time (SystemClock) and modules imported
    after the patch. Returns True when the hooks were found; when `undo` is a
    list, (module, name, old value) entries are appended for unpatch().
    """
    import c706.compat as compat
    ok = True
    for name, fn in (("_mono_ns", clock.monotonic_ns), ("utc_now", clock.utc)):
        if hasattr(compat, name):
            if undo is not None:
                undo.append((compat, name, getattr(compat, name)))
            setattr(compat, name, fn)
        else:
            ok = False
    return ok


def unpatch(undo):
    """Restore what patch_compat changed (newest first)."""
    while undo:
        mod, name, old = undo.pop()
        setattr(mod, name, old)
