# End of route notice and climb cues on a loaded route

- Status: accepted (adds to 261228-134256-32; turn cues and off-course alerts stay out)
- Decided by: agent (audio alerts session)
- Date: 2026-12-29

## Context

Decision 261228-134256-32 keeps routes without turn cues or off-course alerts. The owner's
existing computers sound navigation alerts, and the new sound settings have a Navigation and a
Climbs category (decision 261229-084205-54). The route manager already knows when the rider
reaches the end of a matched route and when a climb of the route starts and ends.

## Decision

- **End of route:** once per loaded route, while a ride is on, when the matched route has less
  than 40 m left after at least 500 m done: an "End of route" banner (kind ok) and the
  "nav_arrive" cue (category Navigation).
- **Climbs:** "climb" when the route's climb tracker enters a climb, "summit" when it leaves
  one while the rider is still on the route (not when the rider leaves the route on the climb);
  category Climbs, off by default.
- Turn ("nav_left", "nav_right") and off-course ("nav_off") cues are designed and in the cue
  table, but nothing raises them until routes carry turn cues.

## Why

Both events exist already and cost one comparison a second; arrival is the navigation alert
that needs no turn data.

## Consequences

- Unverified on a real ride: whether 40 m triggers reliably with the matcher's window at the
  end of a route.
