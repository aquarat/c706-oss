# Route following without turn cues or off-course alerts; climbs and DEM elevation instead

- Status: accepted (cues and the off-course alert planned with re-routing: 261230-114000-117-destinations-rerouting-crow-flies-and-cues.md)
- Decided by: owner (2026-12-28; recorded by the routes and climbs agent)
- Date: 2026-12-28

## Context

The owner's answers of 2026-12-28 (261228-130352-29-owner-answers-pause-colour-routes-strava.md):
turn cues and off-course guidance are useful only with intelligent or dynamic re-routing, which
this owner does not need now; climb visualisation during a climb and along a route is wanted,
with DEM downloads for it, because routes are imported from Google Maps through the (future)
phone app and arrive without elevation.

## Decision

- Near-term route work: GPX / FIT files copied to `c706/routes` (and later `route.put` over the
  device link) converted on the device to `.c7r`, the route line on the map, progress along the
  route, distance and ascent to go, ETA, the route elevation profile, climbs (detection, a climb
  field, a climb list, an optional automatic switch to the climb page) and the live climb
  without a route.
- Not built now: turn cues (the `CUES` / `STRS` sections are not written; FIT course points
  are not read), next-turn banners, off-course alerts and rejoin arrows. Leaving the route only
  freezes the progress; the profile marker turns grey. The `dist_next` and `off_route`
  sources stay in the registry but are never fed.
- Elevation for routes without any comes from DEM packs downloaded with the map packs
  (261228-134257-32-copernicus-dem-3-arcsec-packs.md).

## Consequences

- `docs/design/routes.md` describes what exists; `docs/research/gap-analysis.md` B10's
  off-course alert and S4 move to "later" (the coordinator updates the gap analysis and the
  roadmap).
- The `.c7r` stays compatible with cues: a later version adds the sections without breaking
  files written now.
