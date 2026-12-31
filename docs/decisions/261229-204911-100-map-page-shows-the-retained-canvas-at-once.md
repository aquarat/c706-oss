# The map page shows its retained canvas at once when the rider comes back

- Status: accepted
- Decided by: agent (map page latency session, owner request 2026-12-29)
- Date: 2026-12-29

## Context

The owner, after testing on the C706: "swiping works well generally, but I note when swiping
between a non map page and the map page there's a delay - perhaps the map page should be kept
'live' while in the carousel so that it responds faster?" The owner's agent proposed (a) keeping
the map's canvas alive and showing it at once on return, (b) starting the render at the
DRAG_START of a swipe towards the map, (c) re-rendering the retained canvas in idle time every
~30 s while the map is an adjacent page. The owner then said the improvement may be dropped if
keeping the map live has a significant cost (memory, battery, complexity, correctness).

Measured first (`tools/map_switch_bench.py`, MicroPython unix port with the built-in gfx and
c7map, the real App with a fake display, a labelled London pack at Trafalgar Square, z15,
heading up, the default map page with two fields: map 320 x 351, canvas 416 x 447). The device
factor comes from the same view: a full labelled 320 x 452 render takes 3.85 ms here and 367 ms
on the C706 (maps.md, "Performance"), about x95; the flush adds 0.1 us per pixel plus 1.5 ms
(17 ms for the full screen a page switch sends).

- **Nothing is dropped when the page is left.** Pages live as long as the pages document, the
  MapView is shared on `app.map_view`, its canvas (PSRAM), tile cache (`Arena`), styles and
  labeller stay. Coming back without having moved is already a canvas blit: 0.37 ms here, about
  50 ms on the device with the flush.
- **The delay is a full canvas render in the swipe frame**, whenever the canvas no longer covers
  the view: after riding more than the 48 px margin (about 140 m at z15 in the UK), after any
  change of the 3-degree rotation step heading up (the page's own redraws wait for 5 degrees, so
  even a 3-degree wobble at return redrew everything), or with other labels (route loaded). Here
  5.2-6.0 ms of a 5.6-6.0 ms frame, about 0.55-0.6 s on the device: tiles about 92 %, the label
  pass 0.3-0.4 ms (about 7 %), the rest of the frame (status bar, fields, dirty rectangles) 0.35 ms.
- **The first visit after boot** is 18 ms here (about 1.7 s on the device plus cold eMMC reads):
  the map render with cold tiles and the first label pass 8.8 ms (labels 3.2 ms), the rest module
  imports, MapView set-up (1.1 ms) and the pack (0.35 ms, 14 KB of heap for London). Unchanged
  by this decision.

## Decision

**(a), built.** On `enter()` (a page switch, or a menu closing over the map) the first render
passes `rot_tol=5, stale_ok=True` to `MapView.render`:

- A heading within 5 degrees of the canvas's rotation keeps that rotation: the canvas covers, no
  tile is decoded, nothing else follows (the page's own rule redraws for 5 degrees anyway).
- When the canvas does not cover (moved beyond the margin, turned more, other labels) but has
  the same zoom, theme, view size and packs and lies less than a view away, the canvas is shown
  shifted for the position, with its own rotation, background where it has no pixels. Route,
  track, waypoints and arrow are drawn for that geometry (the arrow with the heading less the
  shown rotation), the north indicator follows `MapView.rot`, labels are the canvas's. `.stale`
  is set; the page marks the map dirty and `animating`, so the next UI pass (33 ms later)
  renders the current map, unless a finger is down (then it waits, so a swipe onward is not cut
  by the render). A stale map is not panned: a flick on it is the page swipe.
- Anything else (other zoom or theme, moved more than a view, north-up after heading-up) renders
  as before.

**(b), not built.** The UI task polls touch between frames; while a render runs nothing samples
the panel (the raster releases the GIL only for the NimBLE thread). A render started at
DRAG_START (0.3-0.6 s) would hold the stroke at the 15 px it had then: a flick released during
it ends with less than `SWIPE_MIN` (45 px) and is no swipe, and the first visit (1.7 s) passes
`SWIPE_MAX_MS` (900 ms). The page would not change. Data pages do not move with the finger, so
the overlap would save only the end of the gesture (about 50-150 ms).

**(c), not built.** A background render on another page has the same hazard (taps and swipes
during it are lost or shortened) and costs a 0.3-0.6 s burst at 240 MHz every 30 s while riding
(1-2 % CPU duty). It would help mainly while moving, when touch is locked by default, and the
canvas leaves its margin within about 20 s at 25 km/h, so a 30 s refresh would usually be out
of date again by the time the rider looks.

## Why

The owner's complaint is the wait after the swipe. (a) answers it with no new memory (the same
canvas, no extra surface), no background work and no change to touch handling: the page and its
fields come up in about 50 ms in every case where a canvas exists; the current map follows as
soon as it can be drawn. The cost is one frame of an out-of-date map (shifted, possibly turned
up to the last rotation, edge strips in the background colour) and a fresh map about 60 ms later
than before (the extra pass and flush). The rotation tolerance also removes the full redraw a
small heading wobble caused at every return. (b) and (c) risk swipes and taps for a small or
uncertain gain, which is the disadvantage the owner allowed us to stop at.

## Consequences

- Measured (unix port, London pack, Trafalgar z15; device estimate x95 plus flush): back after
  riding 400 m, first frame 6.04 ms -> 0.37 ms (about 0.59 s -> 50 ms), current map in the
  next pass 5.9 ms; after a 3-degree wobble 5.87 ms -> 0.36 ms (about 0.58 s -> 50 ms, nothing
  follows); after a 40-degree turn 5.58 ms -> 0.37 ms first frame; not moved 0.37 ms as before;
  first visit 18 ms as before.
- `MapView.render(..., rot_tol=, stale_ok=)`, `MapView.stale`; `MapPage.stale`; no change to
  the page's own redraw rules, pan frames or the radar strip's uncover.
- Not done, open for the owner: the first visit after boot (about 1.7 s estimated) could be
  prepared at start-up or in idle time, at the cost of opening the packs (heap) and a render
  before the map is ever shown.
- Untested on the C706: the frame and render times above are estimates from the unix port
  scaled by the one device measurement.
- Tests: `tests/test_ui_map_return.py` (tolerance, stale frame without decoding, far moves and
  other zooms render, the current map follows and equals a fresh render with route, labels,
  north indicator and radar strip, heading up and north up, waits under a finger).
