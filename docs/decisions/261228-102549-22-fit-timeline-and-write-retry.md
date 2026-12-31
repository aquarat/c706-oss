# FIT timestamps follow a ride timeline; failed writes are retried from RAM

- Status: accepted
- Decided by: agent (replay and fault-injection session)
- Date: 2026-12-28

## Context

Replaying the owner's rides and synthetic faults through the app (docs/design/replay.md)
found two recorder behaviours that would spoil real rides:

- When the clock stepped back during a ride (the nRF RTC ahead until the GNSS time
  arrived), every later record got the same timestamp until the clock caught up, so a
  30-minute test ride read as 5 minutes. A step forward left a gap that reads as a pause,
  and a ride started before any time source was dated 2000-01-01 and then jumped 26 years.
- One failed write (eMMC full, an I/O error) aborted the file: the rest of the ride was not
  recorded, and nothing told the rider.

## Decision

- Record timestamps come from a timeline that starts at the clock's UTC at the start of the
  ride (the 2000-01-01 stand-in when there is none) and advances with the tick counter. It
  follows the clock while they agree within 2.5 s and ignores a larger step, so timestamps
  never repeat, go back or leap. At the end of the ride, if the clock and the timeline still
  disagree, the finished file is shifted onto the clock (`fit.retime`: every date_time field,
  CRC rewritten) and named after the corrected start time. On MicroPython a float UTC (128 s
  steps in single precision) only starts the timeline and is never used to correct it.
- A failed append leaves the messages in the RAM buffer and moves the file position back to
  the end of the last good write; the next sync (10 s) retries. The file is given up only
  past 64 KB of unwritten messages (about 30 minutes), as before. `Recorder.error`,
  `write_errors` and `lost` are there for the UI.

## Why

The FIT file is what Strava and the owner see; timestamps are its time axis. Shifting at the
end (one read and rewrite of the file) is cheap next to a ride and keeps the absolute time
right when the GNSS time arrives late. Keeping messages in RAM costs nothing while writes
succeed.

## Consequences

- A file recovered after a power cut is not retimed (its timeline is what the device knew).
- The UI does not yet show `Recorder.lost` / `error` (requested from the UI owner).
- Tests: tests/test_replay_fixes.py, tests/test_replay_e2e.py.
