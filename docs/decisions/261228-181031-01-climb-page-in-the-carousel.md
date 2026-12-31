# The climb page is a default page; automatic switching is an option; D / E holds set the scale

- Status: accepted
- Decided by: owner (2026-12-28: the climb screen as a page in the carousel, auto-switching a
  setting, "perhaps the volume keys can control the scale"); details by agent (main session)
- Date: 2026-12-28

## Context

Decision 261228-134256-32 built the climb and route profile fields and a setting,
`climb_auto` (off), that switches to the first page with a climb field when a climb of the
route starts. No default page had a climb field, so the setting did nothing until the rider
built such a page. The owner wants the climb screen to be an ordinary page the rider can page
to at any time, automatic switching as a setting, and the side keys to change its scale.

The C706 has no volume keys: it has five keys, A to E (docs/hardware/c706.md). D and E are the
two side keys that page next / previous, where a phone has its volume keys. Their hold is free
on ride pages.

## Decision

- **Default pages:** a fourth page after the map, layout 2, the `climb` field above the
  `route_profile` field. Existing devices keep their pages.json (none are deployed).
- **Automatic switching** stays the `climb_auto` setting, off by default, renamed "Switch to
  climb page" in Menu > Routes. It switches to the first page with a climb field, so the new
  default page is the one it shows.
- **Scale:** on a data page with a climb or route profile chart, a D hold zooms in and an E
  hold zooms out (as D / E do in the map's zoom mode). One step on the hold, then one every
  450 ms while held. Clicks still change the page. The steps are the fixed scales (climb 500 m,
  1, 2, 5, 10 km ahead; profile 5 to 100 km, starting a tenth behind the rider) plus the
  automatic one (the rest of the climb or the whole route), sorted by the length they show at
  that moment. "Scale 2 km" shows for 2 s after each step. The page menu has the same as a
  choice ("Climb scale", "Profile scale"), for touch and for a rider who does not know about
  the hold.
- The scale is stored per field as `scale` in pages.json (architecture.md), written when the
  page is left, and only when it changed.

## Why

- A hold on the paging keys needs no mode, so the scale changes without leaving the page or
  opening a menu. The map's zoom mode needs a menu visit, because a map zooms far more often.
- Putting the automatic scale in length order means the next step out from a 1.7 km rest of
  climb is 2 km, not a jump back to the shortest window.

## Consequences

- Six default pages instead of five; goldens with the page dots changed, and the default page
  goldens were renamed in page order (`day_page4_climb`, `day_page5_graphs`,
  `day_page6_altitude`).
- While writing the save path, a bug was found and fixed: the map page stored its zoom and
  orientation on a stale page dict after the first save, so only the first change after the pages were built
  reached pages.json (`test_map_zoom_kept_after_two_visits`).
