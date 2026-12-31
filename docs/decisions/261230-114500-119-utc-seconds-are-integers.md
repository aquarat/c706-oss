# UTC seconds are integers end to end

- Status: accepted
- Decided by: owner (GNSS time without a fraction of a second); agent (fix-ride-file session) for the rule
- Date: 2026-12-30

## Context

MicroPython's floats are single precision on the ESP32. A float holds today's date in 128 s
steps, so any UTC epoch that passes through a float is wrong by up to 64 s. `hal.clock.utc()`
was already documented to return an int (architecture.md), but the GNSS parser built the epoch
as `days * 86400 + <seconds of day as a float>` and handed that to the clock. On the unix port
(real float32) adjacent RMC seconds came out -64 and +63 s off; with a right RTC and a fix all
ride, FIT times were +22 s and -38 s off in two runs, and losing the fix shortly before Save
made the recorder see a clock step and rewrite the whole file (external review finding 21d,
`docs/reviews/261230-external-review-triage.md`). The C706's own event log shows the same:
"nrf: clock set from GNSS (was +128 s)" and "(was -128 s)".

## Decision

- **A UTC epoch is an `int` of whole seconds everywhere on the device**: the GNSS parser, the
  clock (`UtcClock`, whose setters convert what they are given), the `utc` and `route_eta`
  channels, ride and lap start and end times, FIT timestamps, the history, the link.
- **GNSS time carries no fraction of a second** (owner: accepted). `Gnss._time` returns the
  whole seconds of the RMC time; `095853.50` is `09:58:53`.
- **Arithmetic on an epoch stays in integers**: `int(now) + int(seconds)`, never
  `int(now + seconds_as_float)`.
- **Where sub-second time is needed, it is carried separately** as integer milliseconds (the
  recorder's timeline does this: `_tl_ms`, from `ticks_ms`), not as a fractional epoch.
- Checks of this rule run on the MicroPython unix port (`tests/mpy/test_utc_int_flow.py`),
  because CPython's doubles hide the fault.

## Why

One wrong type at one source put up to 64 s of error into the clock field, the nRF RTC set
from GNSS, ride file names and FIT times, and it turned a lost fix into a clock step, which is
the trigger of the whole-file rewrite at Save (finding 03). Half a second of GNSS time has no
user: records are written once a second on the recorder's own timeline.

## Consequences

- `tests/test_devices_gnss.py::test_rmc_time_sets_utc_clock_and_southern_western_hemisphere`
  now expects whole seconds.
- Also changed: `route/nav.py` built the arrival time as `int(now + left / v)` (a float32 sum).
- The clock correction at Save (`fit.retime`) becomes rare: it now needs a real step of the
  clock during the ride (a ride started before the first fix on a unit whose RTC is off).
  `tests/test_triage_recorder.py::test_ride_times_under_single_precision_floats` shows no
  correction for a ride that loses its fix before Save.
- Untested on the C706: check the clock field against a watch and the event log for
  "clock set from GNSS" lines after this change.
- On CPython `compat.utc_now()` still returns a float (`time.time()`); the simulator's clocks
  are separate and return ints.
