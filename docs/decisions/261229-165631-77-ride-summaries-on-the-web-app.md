# The web app's ride list carries each ride's summary figures and the totals

- Status: accepted
- Decided by: agent (ride history session)
- Date: 2026-12-29

## Context

The hotspot's web app already lists rides with download and delete (`GET /api/rides`, the
link protocol's rows: id, start, elapsed time, distance, size, synced). With the ride history
(decision 261229-165631-75) the device has more per ride.

## Decision

- `GET /api/rides` adds to each row, when the ride has a summary: `moving`, `timer`, `ascent`,
  `speed_avg`, `power_avg`, `np`, `hr_avg`, `kcal`, `laps`, `route`, `partial`; and to the
  answer `totals` (`[{key: week|month|year|all, rides, dist, moving, ascent}]`) and `units`.
  Rides still without a summary are worked out first for up to 5 s, yielding between steps.
- The Rides tab shows the totals above the list and, per ride, distance, moving time, ascent,
  average power (or HR), size, the synced tag and the route.
- The link protocol's `ride.list` rows stay as they are; the phone app gets the figures in a
  later protocol change.

## Why

The figures cost one record lookup per row, the download links were already there, and the
page grows by about 0.7 KB (0.2 KB gzip).

## Consequences

- The ride list answer is about 120 bytes longer per ride.
- The page is 16.8 KB, 6.4 KB gzip (wifi-admin.md).
