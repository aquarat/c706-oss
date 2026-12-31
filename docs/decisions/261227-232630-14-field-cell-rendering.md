# Field cell rendering: units in the caption row, tinted graphs, 4 Hz polling

- Status: accepted
- Decided by: agent (UI/app build session)
- Date: 2026-12-27

## Context

Fields must be legible at a glance on a 320x480 transflective panel, with an
optional zone-coloured history graph or a solid zone colour behind the value, and
the UI must not allocate per frame (architecture.md, "Code rules").

## Decision

- A cell has a caption row (caption left, unit right, 18 px bold) and a value box
  below it; the value uses the largest digit font (num120 .. num34) in which the
  widest expected text for its quantity and unit fits. A longer text (a ride past
  an hour) steps down for as long as it is longer. Values with letters use the
  text fonts.
- Graph style: one sample per column is the gfx contract, so each graphing cell
  resamples the shared 1 Hz History into its own ring of `width` columns for its
  window (30..600 s). It is drawn twice: a fill in the zone colours blended
  towards the background (62 % day, 55 % night), then a 2 px line in the full
  zone colours. The range auto-scales with floors per channel and shrinks slowly.
- Solid style: background = zone colour, text colour from telemetry.zones.ink.
- Fields are read every 250 ms (the sensor rate); frames run at up to 10 Hz for
  input and popups. A cell redraws only when its text, unit, zone or a graph
  column changed, and only redrawn cells are flushed.

## Why

Units beside the value would cost a digit size in half-width cells. A tinted fill
keeps black or white digits readable over any zone colour. Reading fields at
10 Hz would only repeat the same values and allocate the floats that sources
return.

## Consequences

Measured on the MicroPython unix port: frames between polls allocate 0 bytes,
a poll frame about 0.9 KB (formatted strings of changed values).
