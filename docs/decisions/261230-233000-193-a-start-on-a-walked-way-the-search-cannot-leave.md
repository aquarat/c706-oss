# A start on a walked way the search cannot leave: again from the nearest street

- Status: accepted
- Decided by: agent (country packs session)
- Date: 2026-12-30

## Context

Decision 261230-230000-189 gave the destination a fallback: when its nearest way is walked
or avoided and cannot be reached, the search goes again to the nearest way that can be
ridden. The Portugal pack's check showed the same at the start: Praça do Comércio in Lisbon
snaps to the outline of the pedestrian square, which the streets around it do not join (the
crossings are footways that say nothing about bicycles, not stored), so every trip from it
was "No way found".

## Decision

`Router.start(x, y)` snaps the start as before and, when that way costs more than 4 times
its length, keeps the nearest way that does not, within 200 m, in `Router.src_alt`. When the
search fails (no way, or out of memory) it goes again from there, together with the
destination's fallback; the route starts on that street and the preview says "Starts 70 m
away". A search that succeeds is not touched (the London trips are unchanged). The guide
and the pack check start this way.

## Consequences

- A rider standing in such a square gets a route from the street beside it instead of "No
  way found".
- Praça do Comércio to Belém Tower: 8.4 km, "Starts 70 m away", "260 m on foot".
