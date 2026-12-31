# Climb detection rules and categories

- Status: accepted
- Decided by: agent (routes and climbs builder)
- Date: 2026-12-28

## Decision

On the smoothed route profile (20 m steps for routes up to 80 km):

- A climb is at least 500 m long with an average grade of at least 3 % and a score (length in
  m x average grade in %) of at least 1500: Garmin ClimbPro's published minimum. The setting
  "Climbs shown" shows all (1500+), medium and large (3500+) or large only (8000+), Garmin's
  three levels; all are stored in CLMB.
- A candidate runs from a low point to the highest point before the road drops more than
  max(10 m, min(40 m, 15 % of the gain so far)) below it or stays below it for 1 km: short
  dips and flat stretches are merged into the climb.
- Its start moves forward to the first point from which the average to the top is 3 % or
  more, then past any 200 m that rises less than 1.5 %; the cut-off approach is searched for a
  climb of its own. The top moves back while its last 100 m is flatter than 1 %.
- Max grade: the steepest 200 m (100 m exaggerated DEM noise to 15-17 % on 10 % climbs).
- Category from the score (Strava-like): Cat 4 from 8000, Cat 3 16000, Cat 2 32000, Cat 1
  64000, HC 80000; stored as CLMB u8 0 (none) to 5 (HC).
- Without a route, the live climb starts when the altitude is 8 m above the lowest point of
  the last 1 km at 3 % or more over at least 150 m, and ends on a drop of max(8, min(30, 15 %
  of the gain)) m or 500 m without a new high.

## Why

Riders know ClimbPro's thresholds; merging dips and cutting gentle approaches matches what
recorded mountain rides show (a 10 km climb is found from the recorded and from the DEM
profile with the same length, gain within 3 %).

## Consequences

A gentle drag before the top is kept in the climb (as ClimbPro does) when the whole still
averages 3 %; the climb list then shows one long climb rather than a short steep one.
