# Auto-pause resumes above 2.0 km/h; nothing counts while auto-paused

- Status: accepted
- Decided by: owner (answered 2026-12-28; implemented by an agent build session)
- Date: 2026-12-28

## Context

The auto-pause band came from c606-oss `ride.c`: pause after 3 s below 1.5 km/h, resume
above 3.0 km/h. A rider pushing the bike at 1.5-3 km/h stayed paused, and distance is only
counted while the timer runs. A replay of a long ride with hours of walking pace
(docs/design/replay.md) recorded far less distance than Strava, and a ride with walking
sections lost about a tenth of its moving time.
Options were: resume lower, or count wheel distance while auto-paused.

## Decision

- Resume above 2.0 km/h (`profile.auto_resume_kmh` default; pause below 1.5 km/h for 3 s
  unchanged). The ride never resumes below the pause speed, whatever the two settings say.
- Nothing accumulates while auto-paused, distance included (as Garmin does): no "count
  distance while paused" mode.
- Profile file version 2: a version 1 `profile.json` that still holds the old default 3.0
  (every key is written) is moved to 2.0 when loaded; a chosen value is kept.
- Ride > "Resume above" in the menu (0.5-10 km/h), next to "Pause below".

## Why

The owner's choice. 2.0 km/h sits just above the 2 km/h floor below which GNSS steps count as
standing still (`ride.GPS_MIN_SPEED`), so slow pushing counts and standing does not.

## Consequences

Replay numbers in docs/design/replay.md ("Results") were re-run with the new default.
Code: `c706/telemetry/profile.py`, `c706/telemetry/ride.py` (`_auto_pause`), tests
`tests/test_ride_pause_auto.py`.
