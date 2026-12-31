# Backlight: dim after 15 s (never off by default), night level from sunset

- Status: accepted
- Decided by: agent (battery review fix round)
- Date: 2026-12-28

## Context

The backlight is the largest single load (battery review H1: an estimated 30-70 mA at 70 %), it
never timed out, and the boot level ignored the user's setting. Nobody knows yet whether the
C706 panel is readable unlit (review O2), and there is no known ambient light sensor (O3).

## Decision

- `hal.start()` (device and simulator) keeps a level the app set before the panel was up; the
  HAL default (716) only applies when the app set none.
- After `backlight_timeout` seconds (default 15; 0 = always on) without a key, touch, remote
  button or alert, the backlight drops to `backlight_dim` percent (default 15), never to 0, so
  the data stays readable on a panel that may not be transflective. It applies whether or not a
  ride is recording; any input restores the level at once and still acts.
- Wake sources: input, a new banner or popup, ride start / pause / resume / stop / lap, and
  `app.power.wake()` for later callers (turn cues). The rider's own B-hold "off" stays off until
  a key or touch; alerts do not override it.
- Between sunset and sunrise (telemetry.sun at the last GNSS position this power-on, profile time
  zone) the level is `backlight_night` (default 30 %), never above the day level. Without a
  position it counts as day (brighter is the safe side). The theme is not changed.

## Why

Dimming keeps most of the saving (PWM current is roughly linear) without betting on a
transflective panel. Separate timers keep alerts from delaying the auto power-off.

## Consequences

- Owner questions: is 15 % readable by day (O2)? Is a 15 s timeout wanted by day, and should it
  apply only while recording?
- Night detection needs a GNSS fix after each power-on; a stored last position would help.
