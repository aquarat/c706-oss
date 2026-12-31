# Route progress: monotone window with heading filter and confirmed rejoin

- Status: accepted
- Decided by: agent (routes and climbs builder)
- Date: 2026-12-28

## Decision

`c706.route.matcher.Matcher` (docs/design/routes.md, "Progress"):

- route points in a local metric plane; a 200 m grid of the segments through each square
  (dict of arrays) for searches anywhere;
- on the route, only segments from 40 m behind to 300 m (more after missed fixes) ahead of the
  last position are searched; nearest within 25-60 m (twice the GNSS accuracy) wins, and among
  segments within 5 m of the nearest the earliest; when moving faster than 2.5 m/s, segments
  more than 75 degrees off the GNSS course are skipped;
- five missed fixes in a row: off the route (progress frozen, no alert);
- off the route or before the first match: grid search near the fix, heading filtered, the first
  candidate at or ahead of the last position minus 200 m (else the nearest in distance along),
  confirmed by two consecutive fixes.

## Why

The window makes out-and-back routes, loops and figures of eight unambiguous; the heading
filter separates the two directions of the same road when joining mid-route; the grid keeps
the rejoin search cheap. Measured: 35 segment checks and 26 µs per fix on CPython, 110 µs on
the MicroPython unix port (estimated 3-4 ms on the ESP32-S3) for a 12,000-point route; the
index takes 48 ms to build there (about 1.5 s estimated on the device, once per route load).
