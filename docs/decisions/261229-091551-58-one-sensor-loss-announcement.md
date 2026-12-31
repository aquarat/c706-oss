# One sensor-loss announcement: banner and sound from the same decision

- Status: accepted
- Decided by: agent (integration of the ride-fixes and audio-alerts branches)
- Date: 2026-12-29

## Context

Two branches debounced sensor losses separately. ride-fixes made the "lost" banner wait until a
loss has lasted 10 s and limited it to once per sensor in 5 min (owner's ride, 2026-12-29:
intermittent sensors raised many banners). audio-alerts, in
[261229-084205-54](261229-084205-54-sound-settings-and-quick-switch.md), debounced the
`sensor_lost` sound apart from its banner: after 15 s, once per loss, at most every 10 min per
sensor. Merged as they were, the rider would see a banner at 10 s and hear its sound 5 s later,
or see a banner with no sound because the sound's own 10 min limit had not run out.

## Decision

`c706.ui.alerts.Alerts.check_sensors` is the one place that decides a sensor loss is
announced: the sensor was connected, has been lost (or searching) for `SENSOR_GRACE_S` (10 s),
and that sensor has not been announced within `SENSOR_RATE_MS` (5 min). The announcement is
the banner (setting `alert_sensors`) with the `sensor_lost` cue passed through `app.alert`, so
both come in the same frame; with banners off and sensor sounds on, the cue alone. The sound
settings still gate the cue as before (master switch, the Sensors category, off by default,
and the cue's own 5 min gap for all sensors together). "Connected" follows only a shown lost
banner and has no sound.

This supersedes the sensor-sound debounce of 261229-084205-54 (15 s, 10 min per sensor); the
rest of that record stands.

## Why

One rule is easier to reason about on the bike: a sound always means the banner that came with
it. The ride-fixes values come from the owner's ride report; 10 s already hides the short
dropouts that the 15 s sound delay was meant to hide.

## Consequences

`SENSOR_SOUND_S` and `SENSOR_SOUND_REPEAT_MS` are gone. Tests in `tests/test_sound.py` check
that the banner and the cue come together, that a sensor dropping in and out raises neither,
and that the cue follows the same decision when banners are off.
