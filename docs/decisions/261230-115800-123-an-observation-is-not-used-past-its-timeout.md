# An observation is not used past its timeout

- Status: accepted
- Decided by: agent (external review fixes, sensors and alerts; the owner approved fixing the confirmed findings)
- Date: 2026-12-30

## Context

The telemetry store drops a value when its channel's timeout has passed (3 s for radar and
position channels, 10 s for route values; `docs/design/telemetry.md`). External review 261230
found two places that kept an observation outside the store and went on using it after that
time (`docs/reviews/261230-external-review-triage.md`):

- **Radar (05a).** Each radar page carries four of the eight targets. The decoder kept all
  eight and built the list from both halves, with no age on either. After a gap in reception
  a page for one half published the other half's old vehicles again: an expired fast vehicle
  came back and its warning tone repeated.
- **Position (07b, 07c).** `App.position_e7()` returned the driver's last integer position
  for ever; a void RMC never clears it. The route matcher took one fix repeated as the two
  fixes that confirm a match, so "End of route" could be given from a single fix, and
  "Distance to go" and the arrival time were put every second from the old position for as
  long as the outage lasted.

## Decision

One rule: **a consumer that keeps an observation outside the telemetry store applies the
store's timeout for that kind of observation itself, and an observation is counted once.**

- Radar decoder: the four targets of a page not heard for 3 s (`RADAR_HALF_MS`, the radar
  channels' timeout) are dropped before the target list is built. `radar_range` and
  `radar_speed` are cleared when the list is empty (05b).
- `App.position_e7()` returns `(None, None)` unless the `lat` channel is fresh, so the map,
  the track and the route see no position 3 s after the last valid fix.
- `Nav.tick()` feeds the matcher, judges arrival and puts the route channels only on a tick
  with a fix newer than the one it used before (by the `lat` channel's put time). Without
  one it keeps the match and the climb state and puts nothing; the route channels then run
  into their own 10 s timeout.

## Why

- The store's timeouts are already the project's statement of how long each kind of value
  is worth showing; a second copy with no age contradicts it without anyone having decided
  so.
- Expiring is safer than repeating in both cases: a vehicle that is still there is reported
  again by the next page of its half (4 to 8 pages a second), and a rider who is still on
  the route gets the fields back with the next fix. The other way round gives a false fast
  warning and a distance that is confidently wrong.
- Dead reckoning the route distance from wheel distance during an outage was the
  alternative for 07c. It needs a design (which distance, how it is corrected when the fix
  returns, what the matcher does with it) and belongs with the routing work on branch
  `routing-design`.

## Consequences

- With a route loaded, "Distance to go", "Ascent to go", the arrival time and the climb's
  distance to the top show no value from 10 s after the last fix (a tunnel, a parked
  receiver) until the next fix.
- The ridden track and the map stop following a position 3 s after the last fix; the map
  already said "Waiting for GNSS" at that point.
- If a radar sends the second page (targets 5 to 8) only when it has that many vehicles,
  those targets now leave the list 3 s after their last page instead of staying until the
  next one. The byte layout is still unverified against a real radar (decision
  261229-070000-46).
- New code that reads a driver's own copy of a value (`gnss.lat_e7`, a decoder's fields)
  checks its age or goes through the store.
