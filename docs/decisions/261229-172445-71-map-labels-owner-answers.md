# Map labels: the owner's answers to the design study

- Status: accepted
- Decided by: owner (answers to 261229-150144-70, 2026-12-29); recorded by an agent
- Date: 2026-12-29

## Context

Decision 261229-150144-70 proposed map labels (a separate label pass drawn into the tile
canvas, anchors placed at build time) and asked seven questions
(`docs/design/map-labels.md`, "Open questions for the owner"). This record supersedes it
with the owner's answers; the implementation details the agent chose are in
261229-172445-72 (labels) and 261229-172445-73 (waypoints and user POIs).

## Decision (the owner's answers)

a. **Labels go under the route line**: the route (and track) are drawn on top, so labels are
   drawn into the tile canvas and keep clear of the route where they can.
b. **POIs in three groups:**
   1. cycling-specific: cafes, pubs, toilets, drinking water points, bike shops;
   2. general: roads (street names), waterways, hills / peaks;
   3. user POIs: created by the rider in the companion app (and managed there), or arriving
      with routes from platforms such as Strava (GPX waypoints, FIT course points; friends add
      cafe stops this way). For v1 on the device: draw the waypoints that come with a route,
      and define the on-device storage format and an upload hook as far as is cheap;
      app-side management later.
c. **Abbreviate road names** (Road -> Rd, Street -> St, Lane -> Ln, Avenue -> Ave, ...).
d. **Local names** (OSM `name`), not `name:en`.
e. **Density follows the zoom, with a hard cap of 8** street and POI labels on one map page;
   when more fit, the lowest-priority ones are dropped (the highest-priority 8 are kept, never
   more are drawn). The exact algorithm is the agent's choice; it should be deterministic and
   stable while panning (labels should not flicker in and out as the map moves a few pixels).
f. **A larger map pack (about 9 % or more) is fine**: rendering efficiency and usability
   matter, not pack size (no pack-wide string table needed).
g. **No separate "fewer labels at speed"**: the cap covers it.

## Consequences

- The study's staged plan stands, adapted: decision 261229-172445-72 says what was built.
- 261229-150144-70's status becomes "superseded by 261229-172445-71-map-labels-owner-answers.md".
