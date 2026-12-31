# Work, averages, calories, zone times and NP count the time between ticks, in whole seconds

- Status: accepted
- Decided by: agent (xfail clean-up session; the owner approved fixing the leftover review
  findings and may overrule this)
- Date: 2026-12-30

## Context

External review 261230, finding 20b. `Ride._accumulate` counted every tick as one second:
work (`work_j += watts`), the sums and counts behind average power, heart rate, cadence,
temperature and balance, calories, the HR and power zone times and normalised power. The
timer, moving time and distance already used the real time since the tick before. A stats
task that ran late (ticks 2 s apart for 40 s at 300 W) gave 7 kJ for 13 kJ and 30 s of zone
time for 50 s of timer. Decision 261230-034619-111 measured a median lateness of 5 ms, so
the error is small in normal running, but it grows with every stall (a slow storage write, a
route import's conversion step, garbage collection of a large heap) and it makes the zone
times and the timer disagree in the FIT session.

## Decision

- **A tick's samples stand for the whole seconds of running time since the tick before.**
  The ride keeps the running milliseconds (each tick's at most `TICK_CAP_MS`, 5 s, as for
  the other per-sample integrals) and gives each tick the seconds by which the rounded
  total moved: usually 1, 2 after a tick 2 s late, 0 after a tick that came early enough
  to need none.
- That weight multiplies every per-second sum and count: `work_j`, `pwr_sum` / `pwr_n` /
  `pwr_nz`, `hr_sum` / `hr_n`, `cad_sum` / `cad_n` / `cad_nz`, `temp_sum` / `temp_n`,
  `bal_sum` / `bal_n`, `mkcal`, `hr_zone_s`, `power_zone_s`; normalised power puts the
  sample into its 30 s ring once per second and weighs the fourth power by the seconds.
  Maxima and minima are unchanged.
- The counts stay whole seconds (no fractions), so averages, the FIT session and the
  recorder's saved state keep their types.

## Why

- Whole seconds, rounded on the running total, give exactly one second a tick under jitter
  (995 / 1005 ms) and the true time under steady lateness (1000 ticks 3 ms late count 1003
  s), with integer arithmetic only: no float sums on a device with single-precision floats,
  and no small integers grow past MicroPython's 31 bits (a sum of watt-seconds over a 24 h
  ride stays below 2^30).
- The cap is the one the ride already uses for speed × time: a tick 30 s late holds one old
  value, and counting it for 30 s would invent 25 s of effort the unit did not see. The
  timer still counts the 30 s.
- The rider's zone time and work then add up to the timer, which is what the session
  message in the FIT file and the summary screens show next to them.

## Consequences

- In normal running nothing changes (one second a tick). After a stall the totals and
  averages count the stalled seconds up to 5 per tick.
- Over 5 s without a tick, zone times and the timer differ by the excess, as distance from
  speed × time already did.
- Ride rebuilt from a FIT file by the recorder's repair still counts one record a second
  (the records are one a second).
- Tests: `tests/test_ride_time_weighted.py` and finding 20b's test in
  `tests/test_triage_ride.py`. Untested on the C706 (its tick lateness is decision
  261230-034619-111's measurement).
