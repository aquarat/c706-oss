# Sound settings: one master switch, per-category switches, a two-press quick switch

- Status: accepted (sensor sound debounce superseded by 261229-091551-58-one-sensor-loss-announcement.md)
- Decided by: agent (audio alerts session), within the owner's brief
- Date: 2026-12-29

## Context

The C706 has a speaker (ES8311 codec and an amplifier; pins in
[c706-audio.md](../research/c706-audio.md)). The owner: "My existing computers allow alerts
for navigation, start/pause/resume/end ride and radar alerts. They should all be configurable
with a master on/off for quick silencing. These alerts can be great solo riding but annoying in
a group ride." The owner also reported that intermittent sensors raise many notifications
(roadmap, "Calmer sensor notifications"). Until now every sound call (`App.sound`, the radar
bar, `app.alert(..., sound=...)`) went to a `hal.beep` hook no board had.

## Decision

- **Master switch** `sounds` (default on). Off silences every cue at once (what is playing
  stops, the queue empties). The one exception is opt-in: `sound_radar_keep` ("Radar when
  sounds off", default **off**) keeps the radar vehicle cues ("radar", "radar_fast"), not the
  radar clear chime.
- **No separate "group ride" mode.** The master switch is the group-ride switch; a second
  quiet mode would be a second state to remember and a choice to make at the moment of
  silencing. Riders who want radar in a group turn on `sound_radar_keep` once.
- **Quick switch:** the first item of the page menu is "Sounds  On/Off". From any ride page,
  B then C toggles it, closes the menu and shows a 2 s banner "Sounds off" / "Sounds on";
  turning on plays the short "sounds_on" cue. The remote button action list gets "Sounds on /
  off" (`controls.ACTIONS` id `sounds`), so an AXS button can do it in one press. No key hold
  is used: every hold on a ride page already has a meaning (A power-off, B backlight, C end
  ride, D / E chart scale), and chords are not reported by the nRF.
- **Volume** `sound_volume`: quiet, low, medium (default), high, applied in the codec (DAC
  attenuation -36, -26, -16, -6 dB; never above the vendor's own maximum of about -2.5 dB).
  Changing it plays a sample.
- **Categories** (Settings: Menu > Sound settings), each a setting, with these defaults:

  | setting | menu label | cues | default |
  |---|---|---|---|
  | `sound_nav` | Navigation | end of route (turn and off-course cues when routes have them) | on |
  | `sound_ride` | Start, pause, end | start, pause, resume, auto pause, auto resume, ride saved | on |
  | `sound_lap` | Laps | manual and distance laps | on |
  | `sound_climb` | Climbs | climb start, top (loaded route) | off |
  | `sound_radar` | Radar: vehicles | approaching, fast vehicle | on |
  | `sound_radar_clear` | Radar: clear | the last vehicle passed | on |
  | `sound_reminder` | Reminders | moving while paused / not started | on |
  | `sound_device` | Battery and storage | battery low / empty, storage full or not recording, GNSS lost | on |
  | `sound_sensor` | Sensors | sensor lost, sensor battery low | **off** |
  | `sound_keys` | Key clicks | every key press | **off** |

  No workout / zone or eat / drink categories: the firmware raises no such alerts yet; a
  category comes with the feature.
- **Sensor sounds** are debounced apart from their banners: a lost sensor sounds only after
  the loss has lasted 15 s, once per loss, at most every 10 min per sensor, and the cue itself
  at most every 5 min for all sensors together. They are off by default.
- Every cue also has a minimum gap of its own (`cues.CUES`), e.g. 1 min for battery and
  storage, so a repeating condition never chimes in a loop.

## Why

Solo-friendly but not noisy: the cues the owner named (navigation, ride state, radar) and the
ones that protect the ride (laps, reminders that the ride is not recording, battery, storage)
are on; climbs (frequent on hilly routes), sensor events (the owner's complaint) and key clicks
are off. Radar is not kept when silenced by default, because the rider who silences the unit in
a group expects silence, in a group the radar often reports the riders behind as vehicles, and
the radar bar still shows every vehicle. Putting the switch first in the menu makes it the
fastest thing to reach with the stock keys (two presses) and keeps its state visible in the row.

## Consequences

- The page menu's own items (map "Zoom mode", "Edit this page", the music controls) move down
  one row: B, C no longer enters map zoom mode (B, D, C does). Tests and ui.md follow.
- `App.sound(cue)` goes through `c706.sound.Sound` (gate, queue, the `audio` task) to
  `hal.audio`; the `hal.beep` hook is gone.
- New settings.json keys: `sounds`, `sound_volume`, `sound_radar_keep` and the ten category
  keys (validated like the other settings; only changed values are written).
- The radar bar's sounds still follow `radar_bar` (bar off: no radar sounds, decision
  261229-070000-46).
