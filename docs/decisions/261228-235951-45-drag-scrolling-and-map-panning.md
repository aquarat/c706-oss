# Drag scrolling in list menus and map panning

- Status: accepted
- Decided by: agent (drag scrolling session, owner request 2026-12-28)
- Date: 2026-12-29

## Context

The owner asked (2026-12-28) for menus that scroll by dragging on the display, "possibly
rendering the menu off screen and just copying + offset for speed", and for a map that pans by
dragging, with key navigation unchanged. Until now `c706.input.TouchTracker` reported a stroke
only on release (one SWIPE or nothing), menus stepped a screenful per swipe, and the map could
only follow the position. The touch lock (261228-110638-26) leaves only the map's zoom buttons
live while riding and moving with `touch_ride` "map".

## Decision

**Events.** `TouchTracker(drags=True)` (the app's) reports a stroke that leaves the 14 px tap
slop as `(EV_DRAG, DRAG_START | DRAG_MOVE | DRAG_END, drag)`. One `Drag` object per stroke holds
the touch-down point, the point where the drag was recognised (content follows the finger from
there, so it does not jump by the slop), the latest point, a smoothed velocity (0 if the finger
rested 100 ms before release) and, at the end, the swipe the stroke would have been. It owns its
three event tuples, and the queue keeps one pending DRAG_MOVE per stroke, so a drag allocates
nothing per sample. Taps and long taps are unchanged; a long tap that then moves is not a drag.
The app offers DRAG_START to the popup or top screen (`drag(ev)` returning True claims the
stroke); a DRAG_END nobody claimed, or that the claimer hands back, becomes the old
`(EV_SWIPE, dir, 0)`, so every screen without `drag()` sees exactly the old events. A stroke
that wakes a dark backlight does nothing else.

**List menus.** A vertical drag (initial movement more vertical than horizontal) on a list
longer than the window scrolls it with the finger, clamped to the list. On release the list
glides on by velocity x 0.25 s (at most two screenfuls) and comes to rest on a row boundary
(exponential glide, time constant 60 ms), so a label is never cut at the top at rest; the
selection moves into view if the drag took it out (as the old swipe paging did), so keys act on
rows that are shown. Rows are rendered into a ring of 12 rows in one off-screen surface shared by
all list menus (430 KB of PSRAM, allocated on first use; rows drawn in place if it cannot be
allocated) and blitted at the offset; a row is rendered again only when it changes or leaves the
ring. A drag frame flushes only the rows window. A tap selects as before (row under the finger at
the current offset); a stroke past the slop never activates a row; a tap while the list still
glides more than 8 px only stops it. Sideways strokes stay swipes (swipe right = back). Keys
during a glide first put the list on the nearest row, then act as before. Rest positions are the
old ones (`top * 56`), so the menu looks pixel-identical at rest.

**Map.** A drag on the map (not on the fields below it) pans it in screen space. At the start
`MapView.begin_pan()` composes the tile canvas (already 48 px larger than the view on every
side) with the route, track and arrow into a second off-screen surface of the canvas size
(456 KB with a full-height map); each drag frame copies it at the drag offset, fills what it
does not cover with the map background, and draws the zoom buttons, re-centre button, scale and
attribution over it: integer arithmetic only, no tile decoded, no allocation. The map is rendered
properly on release, and also when the finger rests 250 ms while background shows (the drag then
continues from a new snapshot). The pan is stored as an offset of the view centre from the
position in Z21 map units (`MapView.render(..., pan_x, pan_y)`); the release converts the screen
drag with the inverse of the map rotation, so it is right heading-up and north-up and survives
zoom changes (the zoom keeps the panned centre). A stroke released within 200 ms of touch-down
with swipe travel is still the page swipe (the pan is dropped), so swiping between pages on the
map page keeps working; slower strokes pan.

**Re-centre.** While the map is panned (and during a pan) a re-centre button (target symbol,
60 px, top left; below the zoom-mode hint while that shows) puts the position back in the view.
The map also re-centres by itself 20 s after the last pan while a ride is on (60 s with no ride),
and whenever the page is left. Keys have no pan function: key navigation is unchanged.

**Touch lock.** Panning counts as a map button: with `touch_ride` "map" (default) it stays live
while riding and moving, like + / -; with "off" it is locked too. Under the lock a quick flick on
the map pans instead of changing the page (swipes are locked, as before).

**UI loop.** The UI task polls touch every 33 ms from the start of each pass (it used to sleep
33 ms after the frame), with at least 8 ms of sleep, so a 25 ms drag frame still runs at 30 Hz,
and it renders at the poll rate while the top screen is `animating` (a glide).

No new gfx primitive was needed: `Surface.blit(src, x, y, sx, sy, w, h)` already copies a
sub-rectangle at an offset, clipped on both sides.

## Why

The owner's off-screen-copy idea is the cheapest frame there is: measured on the MicroPython unix
port with the real gfx and c7map modules (`tools/drag_bench.py`, 2026-12-29), a menu drag frame
is 26 us and allocates 0 bytes against 151 us for drawing the visible rows at the new offset;
a map pan frame is 133 us and 0 bytes against 1042 us for a raster of small-town Oakham (and
several times that in a city). Estimated on the S3: menu drag frame about 20-25 ms (blit about
7 ms, flush of 320x392 about 14 ms), map pan frame about 25-28 ms, against 105-127 ms (Oakham) and
300-370 ms (central Bristol) for a map redraw, so both follow the finger at the touch rate. A
ring of rows rather than the whole list keeps memory fixed for long lists. Keeping the pan in
map units makes zoom and rotation correct without special cases; a snapshot with overlays keeps
the drag frame free of float maths. The 200 ms flick rule keeps the page swipe on the map page,
the alternative (no page swipes on the map) would make the map page a dead end for touch users.
Allowing pans under the touch lock matches the zoom buttons, which the owner already has live;
the automatic re-centre covers a pan caused by rain.

## Consequences

- 886 KB more PSRAM at most (menu ring, pan snapshot), allocated on first use and kept.
- Screens get drags only if they define `drag(ev)`: every `ListMenu` (settings, page editor,
  sensors, routes, choice lists) scrolls by drag; the Status / About lists (`InfoList`, their own
  class) follow a drag a whole row at a time; other screens see no change.
- Untested on the C706: frame and flush times, how the AXS15231 reports a moving finger (sample
  rate, jitter at 30 Hz), whether 14 px slop and the 200 ms flick suit gloves and rain. The device
  `touch.read()` still allocates a small tuple per touched sample (outside the frame path).
- Tests: `tests/test_ui_drag.py` (recognition, menus, map pan both orientations, re-centre, lock),
  `tests/test_ui_drag_mpy.py` (no allocation in drag frames under the unix port).
