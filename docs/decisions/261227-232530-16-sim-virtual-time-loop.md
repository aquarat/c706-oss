# The simulator runs the app on a virtual-time asyncio loop

- Status: accepted
- Decided by: agent (simulator builder)
- Date: 2026-12-27

## Context

The simulator must replay rides faster than real time (the browser offers 1x to 60x) and
run headless rides for tests and documentation as fast as possible, while the app sees one
consistent timeline: its `asyncio.sleep` timers, `c706.compat.ticks_ms()`, `hal.clock`, the
nRF RTC frames and the NMEA times must all agree. The rowing-computer simulator warped only
a `ClockAPI.now_ms()` it owned; here the app uses plain `asyncio` and `c706.compat`.

## Decision

One `sim.clock.SimClock` is the only time source. The simulator runs everything on
`VirtualTimeLoop`, an `asyncio.SelectorEventLoop` whose `time()` is the virtual clock and
whose selector divides its wait by the speed factor. In max-speed mode (headless default)
the selector, when nothing is ready, advances virtual time straight to the next timer
(discrete-event simulation). `c706.compat` is patched at app boot (`_mono_ns`, `utc_now`)
and restored at shutdown. Wall-clock spans that come from a human (key hold timing in the
browser) are converted with `real_to_virtual`.

## Why

No change to the app or to `c706.compat` is needed, `asyncio.sleep` in app code is
automatically scaled, and headless runs are deterministic and fast (600 s of ride with the
real app in 1.6 s). Ordering of events is the same at every speed.

## Consequences

- App code must take time only from `asyncio`, `c706.compat` or `hal.clock` (never
  `time.time()` / `time.monotonic()` directly); `compat.sleep_ms` blocks and must not be
  used in tasks.
- In max-speed mode app CPU time costs no virtual time, so the simulator says nothing
  about rendering speed on the device.
- Requested of the owners of `c706.compat`: keep `_mono_ns` and `utc_now` as the CPython
  time hooks (or provide an explicit `set_time_source`).
