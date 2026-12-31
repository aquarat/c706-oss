# An off-route episode: each notice once, and searches that back off

- Status: accepted
- Decided by: agent (review fixes, navigation), within decision 261230-134500-129
- Date: 2026-12-30

## Context

Decision 261230-134500-129 says "one Off route banner per off-route episode". As built, a
found re-route ended the episode: when the rider was not on the new route either, the next
tick started another one. A rider more than 40 m from every way of the pack (a park path
that is left out of it, a new road) got a search every 20 s, each with "Off route", "Route
updated" and both tones: 17 of each in 340 s (review finding nav-1, reproduced). Each search
is 3.4 to 3.8 s on the unit with UI gaps of 0.4 to 0.5 s. The same loop gave "Way back
found" every 20 s beside an imported route, and "No way back found" at every 300 m after
three failed searches.

## Decision

- **An episode** lasts from leaving the route until the rider is on a route again: the
  route, a new route, or the way back to an imported route (`Guide._on_route()`).
- **Within an episode each notice is given once, with its tone once:** "Off route", then
  "Route updated" or "Way back found", or "No way back found: straight line". Later searches
  of the episode replace the line on the map silently.
- **Back-off:** while routes found in the episode are not reached, the gap between searches
  doubles: 20, 40, 80, 160, then 320 s (`REROUTE_GAP_S`, `REROUTE_GAP_MAX_S`).
- **Movement lifts it:** 300 m (`RETRY_M`) from where the last route was searched, the next
  search comes after the plain 20 s.
- **Near the route shown** (inside the off-route limit) no search starts; the matcher picks
  the route up and the episode ends.
- Failed searches keep their own rule (three in a row 20 s apart, then one per 300 m).
- **No promise without a search** (finding nav-5): when the rider is told and nothing can be
  searched here (no routing pack holds the place, "Routing" is off, or a search is refused),
  the text is the distance, not "Finding a way back"; the straight line shows at once and
  "No way back found" is not said. One more look per 300 m, as after failed searches.
- An "Off route" banner still showing is taken down when the episode ends; "Route updated"
  and "Way back found" are left to their five seconds.

## Why

- Silence after the first pair of notices is what decision 129 meant; the map still shows
  the newest route.
- The search has to go on at some rate: it is the only way the unit learns that the rider is
  back near a road other than the one the shown route starts on. Doubling to about five
  minutes bounds the cost for a rider who stays in one place off the network (a park); the
  300 m rule keeps a rider who is crossing it up to date, at most one search per 300 m and
  per 20 s (at 20 km/h: every 54 s, against every 20 s before).
- No distance to the nearest road is known between searches (finding one needs the pack and
  the search block), so "near a road" is judged by the route the last search drew.

## Consequences

- A rider who leaves a re-route for another road, never having been on it, gets the next
  route on the map without a banner; its turn banners follow as usual.
- A long ride across ground the pack has no ways for runs one search per 300 m. If that
  shows in the ride file or the UI on the unit, raise `RETRY_M` or let it double too.
- Untested on the C706 (the owner is riding with the unit): host tests only.
