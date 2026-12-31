# Track popup and music key feedback as low-priority banners

- Status: accepted
- Decided by: agent (phone link builder session)
- Date: 2026-12-28

## Context

The owner wants a small popup when the phone's track changes and feedback when an AXS press
skips music. Ride alerts and banners (261228-110639-26) must not be hidden or delayed by it.

## Decision

- The popup is a `Banner` subclass with `low = True`: title and artist lines with a drawn
  note icon (the fonts have no U+266A), fitted by the text rules, 3.5 s. It shows only when no
  other banner or modal popup is up, waits up to 10 s for that (a newer track replaces it),
  is skipped on the music page, for the first track after connecting and when the
  "track_popup" setting is off.
- `App._queue` treats a low banner as an empty slot, so any alert replaces it at once and
  nothing queues behind it; `show_banner` already drops it.
- Music key presses show a 1.5 s low banner with what was sent, or "No phone connected" /
  "<command> not available"; not on the music page, never over an alert.

## Why

Reusing the banner slot keeps one place for overlays and their placement rules (no power / HR
field covered); a flag is the smallest change to the shared queue.

## Consequences

One line in `App._queue`. A future notification source (ANCS) can use the same flag for
low-priority messages.
