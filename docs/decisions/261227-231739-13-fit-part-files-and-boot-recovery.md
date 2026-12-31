# Rides are recorded into .fit.part files, finished at stop or repaired at boot

- Status: accepted
- Decided by: agent (telemetry builder session)
- Date: 2026-12-27

## Context

A ride must survive a crash, a watchdog reset or the battery running flat. c606-oss writes the
`.fit` in place, `fsync`s every 10 records and leaves a file with a zero data size and no CRC
when it is cut off; such a file is rejected by most FIT readers until someone repairs it.

## Decision

- The recorder writes `<root>/c706/rides/YYYYMMDD-HHMMSS.fit.part` (local time). Messages are
  buffered in RAM and appended with an fsync every 10 recorded seconds and at every timer, lap
  or stop event, so the file on the eMMC is always "header + whole messages" up to the last sync.
- At stop it writes session and activity, the CRC and the patched header, then renames the file
  to `.fit`. Only finished files carry the `.fit` name.
- At boot `record.recorder.recover(root)` finishes every `.fit.part`: it keeps all complete
  messages (a torn last message is dropped), rebuilds the open lap and the session from the
  records, appends timer stop, lap, session and activity, and renames to `.fit`. A part file
  without records is deleted.

## Why

A suffix makes "unfinished" visible with one directory listing, keeps half-written files away
from upload tools and USB copies, and needs no marker file or NVS state. Repairing from the
records gives a file that Strava and Garmin Connect accept with correct distance and time.

## Consequences

- Up to 10 s of a ride can be lost on power loss (configurable `sync_s`).
- Recovered sessions lack calories from heart rate or speed and time in zone (only what the
  records hold); they are marked by nothing but their missing zone arrays.
- The boot path must call `recover()` before a new ride can start (main.py, owned elsewhere).
