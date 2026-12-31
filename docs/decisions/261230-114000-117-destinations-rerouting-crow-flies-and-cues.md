# Destinations from the phone or the map, re-routing, crow-flies fallback, turn cues from the pack

- Status: accepted (design; built 2026-12-30 with the changes recorded in 261230-134000-128, 261230-134500-129, 261230-135000-130 and 261230-135500-131)
- Decided by: owner (2026-12-30: the flow, the two switches, re-join for imported routes, crow-flies fallback, recents, map long tap, the preview's contents), agent (the states, thresholds, link operations, cue rules)
- Date: 2026-12-30

## Context

The owner's everyday use: share a location from Google Maps to the phone app, the app sends
it, the computer works out a route at once and shows a preview with Go / Cancel. Decision
261228-134256-32 made turn cues and off-course alerts wait for dynamic re-routing. The earlier
proposal 261227-231744-01 put the routing on the phone.

## Decision

- **The device routes; the phone only names the point.** New link operations, additive
  (`feat` `nav`): `nav.goto {lat, lon, name?, go?}`, `nav.status`, `nav.cancel`,
  `nav.recent`; events `nav` and `nav_arrived`. A destination is one small write. This
  replaces on-phone routing (261227-231744-01) for destinations.
- **Other sources:** a long tap on the map ("Route here"), recent destinations (the last 10),
  "Back to start".
- **Preview** with Go / Cancel: name, distance, estimated time, climb, the route on the map,
  an elevation profile, the largest road-type shares and the notes about avoided ways used.
  The profile comes from the routing pack's node elevations (within 0-14 % of a DEM profile
  on 13 London trips); with a DEM pack the saved route gets the importer's profile; a pack
  built without a DEM shows "No elevation data".
- **Go** saves the route as a `.c7r` through the existing importer, so the map line, matcher,
  distance to go, profile and climbs work unchanged.
- **Two switches, both on:** "Find routes on the device" (off: crow-flies) and "Re-route when
  off the route" (off: an imported route is followed as today).
- **Re-routing** starts when the matcher has been off the route for 8 s, 40 m or more away,
  at 2 m/s or more; at most one every 20 s; three failures in a row give "Off route" and a
  straight line. A destination's route is **recomputed**; an imported route is **re-joined**
  (targets every 150 m along the next 3 km, and 200 m back, each carrying the route still to
  ride in that window).
- **Crow-flies** (a straight line, bearing and distance) when routing is off, when no routing
  pack covers the trip (automatic), and offered when a search fails.
- **Turn cues** are made from the found route and the junction data in the pack (angles,
  names, roundabout exits) and stored in the `.c7r` `CUES` / `STRS` sections; imported routes
  get none. Not prototyped.
- **The phone** takes Google Maps and Apple Maps shares in the existing share extension,
  reads coordinates from the link, resolves short links with one request, and falls back to
  `CLGeocoder` on the shared text with a confirmation map.

## Consequences

- 261228-134256-32 stands until this is built; its cues and off-course alert are phase 3 of
  routing.md's plan.
- valhalla-mobile and routing tiles for the phone (261227-231744-01, companion-app.md
  section 8) are not needed for this flow.
