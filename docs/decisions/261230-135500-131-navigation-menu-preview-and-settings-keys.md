# Navigation UI: Menu > Navigation, a preview screen, the banner's tap, flat `nav_*` settings

- Status: accepted (its last consequence, the preview's map drawn on the UI core, is superseded by 261230-150500-132-navigation-in-the-running-app-measured.md)
- Decided by: agent (routing build), within decisions 261230-114000-117 and 261230-125600-127 (owner's answers 1, 2, 3, 7)
- Date: 2026-12-30

## Context

The design (routing.md "UI") put the switches and preferences under Menu > Routes > Routing,
stored them as `route_find`, `route_reroute` and a `route_prefs` object, and offered the
preview during a ride by a banner with "press C".

## Decision

- **Menu > Navigation** is its own item of the main menu, after Routes: the pending request
  (opens the preview), "To <name>" and "Stop navigation" while guiding, Recent destinations,
  Back to start, the switches **Routing** and **Re-routing** (the owner's words), the six
  preferences (Bigger roads, Small roads, Paths and tow paths, Cycle lanes, Gravel,
  Off-road), **Allow steps and ferries**, Reset road preferences, the routing packs with
  their size and the OpenStreetMap notice.
- **A preference is a choice list** (None / Less / More, the menu's existing radio list) with
  a line under it saying what falls under the preference, not a segmented control: no new
  widget, the same keys and touch as every other choice.
- **Settings are flat keys** in settings.json: `nav_routing`, `nav_reroute` (bool), `nav_big`,
  `nav_small`, `nav_paths`, `nav_cycle`, `nav_gravel`, `nav_offroad` (0 None, 1 Less, 2 More),
  `nav_steps` (bool). `config.Settings` validates flat values only; a nested object would
  need its own validation.
- **The preview is a screen** (`ui/nav_ui.PreviewScreen`) on the menu stack, drawn once per
  change: title, distance / time / climb, the map fitted to the route north up with the start
  (green) and the destination (red), the profile, the two largest road-type shares and the
  notes (or the third share), A Cancel / C Go. The same screen shows "Waiting for GPS",
  "Finding route" with its progress, and a failure with its reason and "C Straight line".
- **While riding, or with a menu open, a banner comes first** ("Route ready" / "<name>: tap
  to view", 20 s): a tap on it opens the preview, also with the touch lock on (owner's answer
  7: "tapping it opens the preview"); otherwise Menu > Navigation > Route ready. Stopped and
  on a page, a destination from the phone opens the preview at once.
- **Map long tap:** a long press on the map (not on a zoom button, not on a field) asks
  "Route here?" (A Cancel, C Route here), then opens the preview for "Map point". No pin is
  drawn. With the touch lock on while riding the long tap is ignored like other touches.
- **The way back and the straight line are drawn hollow** (the route's colour as an outline)
  as a second line on the map page (`MapView.extra`, `app.detour`), where the design said
  dashed: the line code has no dashes, and hollow reads as "not the route" at any zoom.

## Why

Navigation settings are used often enough while planning a ride to be one level down, and
"Routes" is the list of imported files. The banner's tap is the owner's rule; a key would
have collided with C (start / pause) on a ride page.

## Consequences

- One exception to the touch lock: a tap on a banner that offers an action.
- The preview draws its map on the UI core (one synchronous render, as a page's first map
  draw); figures in routing.md "On the C706".
