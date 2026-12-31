# Navigation measured in the running app; the preview's map on the worker; the search thread left as it is

- Status: accepted
- Decided by: agent (routing build), within decisions 261230-132500-126, 261230-134000-128 and 261230-135500-131
- Date: 2026-12-30

## Context

The navigation core and its screens were run in the real app on a C706 (`tools/nav_app_bench.py`,
build a85d2b4, the Greater London routing pack, sensors and the phone connected, no ride
started). Figures are in docs/design/routing.md, "In the running app".

## Decision

- **The preview's map is drawn on the core-0 worker**, not on the UI task as decision
  261230-135500-131 said: drawn on the UI task it stopped the UI loop for 1.2 s for a route
  across London. The preview has a `MapView` with a canvas of its own (two canvases of
  324 x 170 px while it is open, freed by `MapView.release()` when it closes); the route's
  line is shown on the map's background until the tiles are there (1.6 s).
- **A screen is closed between frames:** the preview is popped by the guide's listener, never
  from its own `tick()` (a pop inside `App.frame()` left the frame reading the page's layout
  from the popped screen).
- **The followed route takes the preview's elevation profile** (not smoothed twice) and its
  map line is filled a block at a time (`overlay.Path.extend_world`).
- **The search stays in a plain Python thread** (`main._in_thread`) at the UI task's
  priority. Measured: a search takes about three times as long as with nothing else running
  (12.7 km: 4.4 s against 1.6 s) and the UI loop has gaps of up to 0.25-0.5 s while one runs
  (0.11-0.13 s at rest). Accepted for now: a search is started by the rider, lasts seconds
  and the screen says "Finding route".
- **The search's memory guard stays** at the block plus 1 MiB of free PSRAM: the least seen
  during a search was 1.76 MB free.

## Why

The two stops of a second or more were on the UI task and cheap to remove. What is left is
Python in the search thread holding the interpreter (the summary's profile smoothing 0.5 s,
the route object 0.5 s for 12.7 km); removing that means moving it to C or lowering the
thread's priority, neither of which is small.

## Consequences

- "Route too long" takes 10 s in the app (both weights).
- The Python heap grows by about 2 MB of PSRAM over the first searches of a session and
  keeps it.
- Next steps if the gaps are felt on the road: the profile smoothing in C; the search thread
  below the UI task's priority; several tiles per eMMC read.
