# North indicator on the map; a tap on it switches Heading up / North up

- Status: accepted
- Decided by: agent (map UX session), on the owner's feedback after a 7-hour ride
- Date: 2026-12-29

## Context

The owner rode with the map heading up and wrote: "The map was in track up mode, but lacked a
North indicator, so I couldn't tell which direction the position indicator was pointing in
terms of cardinal directions", and "If not already possible the map should support track up
and north up." Both orientations existed, but only in the page menu (B > Map orientation),
saved per map page as `"orient"` in pages.json.

Other units, from memory (the comparison notes in `docs/research/compare-*.md` do not cover north
indicators; not checked against current firmware): Garmin Edge maps in
track up show a small north arrow in a map corner; phone map apps (Apple Maps, Google Maps)
show a compass that turns with the map, whose tap returns to north up, and hide it while north
up.

## Decision

- **What:** a disc 40 px across with an upright bold "N" (ui18b) in the middle and a red
  pointer (the palette's `bad` colour, outlined in the popup edge colour) from the disc
  towards north: tip 27 px from the centre (7 px beyond the rim), base 12 px out and 12 px
  wide. The disc uses the zoom buttons' colours (popup background and edge), so it reads in
  day, night and every colour-vision palette.
- **Where:** the map's bottom-right corner, its centre 8 + 27 px in from the map's bottom
  edge and 20 + 8 + 27 px from the right screen edge. That keeps the disc and the pointer at
  any angle 8 px clear of a radar strip on the right (20 px) and far from one on the left,
  clear of the scale bar (bottom left), the zoom buttons (top right), the re-centre button
  and the zoom-mode hint (top left) and the heading-up arrow (centred, 65 % down). The space
  was the attribution's (decision 261229-150617-64). Banners are transient overlays at the
  top or bottom of the content and are drawn over it, as over everything else; the page
  redraws under them when they close.
- **When:** whenever map tiles are drawn, in both orientations. Heading up, the pointer turns
  with the map; north up (or heading up without a heading yet) it points straight up. It is
  shown north up too because it is also the control that switches back to heading up, and
  "which way is north" is cheap to keep visible; unlike the phone apps there is no reset
  gesture to hide it behind. Not shown over "Waiting for GNSS" or "No map data", where its
  place also does not take taps.
- **Angle:** the pointer follows the rotation the map was actually drawn with
  (`MapView.rot`: the heading rounded to the 3-degree canvas step, 0 north up), not the raw
  heading, so it always matches the map under it; north on the screen is `(360 - rot) % 360`
  degrees clockwise from up.
- **Tap:** a 60 x 60 px box centred on the disc (inside the map on every layout) switches Heading up / North up, shows a 2 s banner "North up" or "Heading
  up", and saves `"orient"` to the page through `pages_doc` / `pages_changed`, the same path
  as the menu item (which stays). Like the zoom buttons it stays live under the touch lock
  with `touch_ride` "map" and is locked with "off".
- **Redraw cost:** the indicator is drawn with the zoom buttons, after a map render and on
  each pan frame, inside the map rectangle that is flushed anyway: no dirty rectangle of its
  own, no redraw of its own. The map turns again only when the heading moved 5 degrees (the
  existing rule), so the pointer does too; between those it is not touched. Its three points
  are worked out again only when the rotation changed, into a preallocated array, so pan
  frames still allocate nothing (`tests/test_ui_drag_mpy.py`).

## Why

A pointer that turns with the map answers the owner's question at a glance on the map
itself; tapping the same symbol is the quickest way to the other orientation and is what
phone maps taught most riders. Matching `MapView.rot` instead of the heading avoids a pointer
that disagrees with the map by up to 5 degrees between map redraws. A disc in a corner that
already held an overlay takes no new map area.

## Consequences

- Goldens with a map show the indicator (the same files as the attribution change).
- `MapView` exposes `rot` after a render.
- Tests: `tests/test_ui_map_north.py` (angle maths against a real render, placement on every
  map layout with and without the HR / power bars, tap, banner and persistence, touch lock,
  redraw only with the map, pan frames from cached points).
