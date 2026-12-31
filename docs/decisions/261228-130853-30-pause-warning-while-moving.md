# A manual pause never resumes by itself; the rider is warned when moving

- Status: accepted
- Decided by: owner (manual pause must not auto-resume, warn like the Karoo); agent build
  session (thresholds, behaviour)
- Date: 2026-12-28
- Answers owner question 5 left open in 261228-110639-26; replaces the "Moving, not
  recording" rule of that record for the paused case.

## Context

A ride paused by hand stays paused (c606-oss behaviour, kept). Riders forget, ride on and
lose part of the ride. Decision 26 showed a 5 s "Moving, not recording" banner every minute
above 8 km/h after 20 s, the same for "not started" and "paused".

## Decision

- Paused by hand (not auto-paused): when the fastest speed source (fused speed, speed sensor
  or GNSS, so a sensor reading 0 does not hide GNSS movement) stays above **6 km/h for 10 s**,
  a persistent banner "Ride paused" / "Press C to resume". The key label is the key of the
  `start_pause` action (`controls.KEY_ACTIONS`).
- It closes when the ride resumes or ends, when the rider has been at or below 6 km/h for 5 s
  (a stop), or by B / a tap. Closed by the rider, it comes back after 2 min if still moving
  and paused. A dip shorter than 5 s does not restart the 10 s count. Not while a popup (End
  ride) is open.
- Not started: the same mechanism, "Moving, ride not started" / "Press C to start", above
  8 km/h for 20 s (decision 26's rule), back 5 min after the rider closed it.
- Settings (Ride > Alerts and safety): `pause_warning` "Moving while paused", `moving_prompt`
  "Moving, ride not started", both on by default.
- Sound hook: the banner calls `App.sound("reminder")` -> `hal.beep("reminder")`; nothing
  sounds until the codec is brought up.

## Why

6 km/h is above walking and pushing pace (3-5 km/h), so walking the bike through a station or
a cafe while paused stays quiet; 10 s rides out GNSS speed spikes at a standstill and rolling
a few metres, and is about 17 m of riding before the warning. Persistent because a 5 s banner
is easy to miss while riding; the quiet interval keeps a deliberate unrecorded spell from
nagging. Before the start, a false alarm (carrying the unit, GNSS warm-up, a car) is more
likely and nothing is lost that a press would not catch, so the slower rule stays.

## Consequences

`c706/ui/alerts.py` (`Reminder`), tests `tests/test_ride_pause_warning.py` and the moving
tests in `tests/test_ui_ux.py`; goldens `pause_warning`, `moving_not_started` (replaces
`moving_not_recording`).
