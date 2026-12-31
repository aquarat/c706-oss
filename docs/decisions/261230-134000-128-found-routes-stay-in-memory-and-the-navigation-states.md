# A found route is the active route in memory, not a saved `.c7r`; a request and the guidance are two states

- Status: accepted (resuming after a restart needs the rider's yes: 261230-161200-156)
- Decided by: agent (routing build), within decision 261230-114000-117 and the owner's answers (261230-125600-127)
- Date: 2026-12-30

## Context

Decision 261230-114000-117 designed the navigation states and said Go saves the found route
as `routes/dest.c7r` through the route importer, so the matcher, the map line, the profile and
the climbs work as for any route. On the device the importer's conversion takes seconds, wants
a DEM pack for the profile, and runs in the same thread a search needs; a re-route must be
followed at once.

## Decision

- **A found route is kept in memory** (`c706.route.computed.ComputedRoute`, a subclass of
  `nav.ActiveRoute`): the matcher is built from the route's points directly (`Matcher(xy=)`),
  the map line from the world points, the profile and climbs from the pack's node elevations
  (the summary's `node_profile`), the turn cues beside it. `Nav.set_computed()` makes it the
  app's active route; nothing is written to the routes folder and it is not in the routes
  list.
- **What is kept on storage is the destination** (`<root>/c706/routes/nav.json`: the recent
  destinations, the start position, and the destination being guided to). After a restart
  with guidance running the route is found again from the first fix and followed without a
  preview.
- **Two states side by side** (`c706.route.guide.Guide`): `pending` (a request: waiting for a
  fix, searching, a plan to preview, failed) and `guiding` (following a found route, or a
  straight line). A new request does not stop the guidance that runs; Go replaces it, Cancel
  drops the request only. `state` reports the request first.
- **A straight-line plan is previewed too.** Where the design sent "No routing data here"
  straight to crow-flies guidance with a banner, the rider now gets the same preview page
  (distance, the line on the map, the reason) with Go / Cancel: a destination from the phone
  never starts guidance by itself while riding (owner's answer 7).
- **A search is refused, with its reason on the screen,** while the Wi-Fi hotspot is on
  (owner's answer 3), while a route import converts (one heavy job at a time), and when less
  PSRAM is free than the search block plus 1 MiB.
- **Loading or unloading an imported route ends guidance to a destination**; a destination's
  Go unloads an imported route. One line is followed at a time.
- **Arrival time** (`route_eta`) for all three kinds of guidance: this ride's average moving
  speed once it is 1.5 m/s or more (what `Nav` did for imported routes), else the ride
  history's average, else 20 km/h (owner's answer 9). The preview's time uses the history's
  average or 20 km/h.
- **"Back to start"** is where the current ride started (its first fix), or where Go was
  first pressed without a ride; a new ride replaces it.

## Why

- No conversion, no temporary file and no second pass of the 16 KB import thread: Go is
  immediate and a re-route replaces the line in the same tick its search ends.
- The route is cheap to find again (0.3-2 s in a city), so the destination is the thing worth
  keeping; a saved `dest.c7r` would also be stale after the first re-route.

## Consequences

- A found route cannot be exported or listed; "save this route" would be a new feature.
- The profile of a found route is the node profile (0-14 % low against a DEM profile in the
  London trips), also where a DEM pack is installed.
- `ComputedRoute` holds the route's points twice (world units for the map and re-routes, the
  matcher's metric plane).
