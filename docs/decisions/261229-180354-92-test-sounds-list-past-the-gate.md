# Test sounds: every cue in a list, played past the settings gate

- Status: accepted
- Decided by: agent (sound test session), within the owner's brief
- Date: 2026-12-29

## Context

The owner: "expand 'Test sound' menu item into a sub-menu that allows the user to test all
sounds (to assess if any of them need to change)". Sound settings had one "Test sound" row that
asked for the 1 kHz `test` cue through `App.sound()`, and the settings gate (decision
261229-084205-54) let that one cue through with sounds off. Every other cue can only be heard
when its event happens on a ride, and only if the master switch, its category and its minimum
gap allow it. Climbs, sensors and key clicks are off by default, so they were never heard at all.

## Decision

- **Sound settings > "Test sounds"** (replacing "Test sound") opens a list
  (`c706.ui.sound_test`): Volume (the same `sound_volume` choice), "Play all", then one row
  per cue under five headings (Ride, Navigation, Radar, Alerts, Other). A row shows the cue's
  plain name, one line saying when it plays, a play mark, and "Off" when its category is
  switched off. The `test` cue is a row ("Test tone"), so the old single test is still there.
- **Rows come from `cues.CUES`**: `c706.sound.names.list_rows()` puts every cue in the table
  under the heading of its category. A cue missing from `names.NAMES` still gets a row, named
  by its key, and a category in no group goes under "Other", so a new cue cannot be left out.
  A test requires a `NAMES` line for every cue. The names live apart from `sound.cues` so
  their strings are loaded only while the list is open.
- **Test plays bypass the gate, not the device**: `Sound.test(name)` skips the master switch,
  the category and the minimum gap. It changes no setting and does not touch the gaps of real
  cues (`last`). It still goes through the queue and the device: one cue at a time, at the
  current volume. A real cue of higher priority (radar) cuts it short, and a real cue that is
  already playing finishes first. A new test play replaces a waiting one and cuts a playing
  one short, whatever the priorities, so tapping down the list always plays the latest row.
  Leaving the list stops its test play. `App.sound()` and the gate are unchanged. With sounds
  off, a note at the top of the list says "Sounds are off: These play anyway for testing".
- **Changing the volume in the list** plays the last cue heard again (the "Sounds on" chime
  before any), past the gate, so the owner can compare levels on the same sound.
- **Play all** plays every cue in list order with 0.7 s between them. The playing row is
  selected and scrolled into view, so its name shows. Any key, tap or drag stops it and does
  nothing else. The menu timeout does not close the list while Play all runs.

## Why

The owner wants to judge every sound, including ones that are off or rare. Turning categories
on to hear them would change the rider's settings and leave them changed. Bypassing only the
gate keeps the device rules that matter while riding: radar still cuts in, and two cues never
overlap. A test play that ignores the gaps leaves the next real lap or battery cue on time.

## Consequences

- `Sound.queue` entries gain a fifth field (`test`). At most one test play waits, so the queue
  can hold `QUEUE_MAX + 1`. New `history` outcomes: `test` (a test play queued) and `unknown`.
- The gate's own exception for the `test` cue with sounds off stays, for any caller of
  `App.sound("test")`.
- `tests/test_ui_mpy.py` runs MicroPython with the 8 MB heap of the other MicroPython gates.
  With 2 MB, modules compiled from source after the 1200 s ride found no free 5 KB block once
  `c706.sound` grew by 2.5 KB. On the device those modules are frozen in flash.
