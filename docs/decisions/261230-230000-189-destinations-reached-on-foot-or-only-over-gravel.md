# A destination the search cannot reach: the nearest road, then gravel eased; never a motorway

- Status: accepted
- Decided by: owner (motorways always forbidden; a place only reachable by motorway or
  gravel fails clearly or uses the gravel fallback with the preview saying so); agent
  (country packs session) for the rule
- Date: 2026-12-30

## Context

Rhodes Memorial, 4.6 km from Cape Town station, was "Route too long" in the device's
1.5 MiB (packs.md, "South Africa", point 5); the explanation given was that its road leaves
the M3, a motorway. The extract (2026-12-29) says otherwise:

- Rhodes Drive (M3) and its slips are `highway=motorway` / `motorway_link`, most with
  `motorroad=yes`: rightly not in the pack. One slip is signed for Rhodes Memorial.
- The memorial's own road (`highway=service`, "Rhodes Memorial", asphalt) leaves Princess
  Anne Avenue (`secondary`, M146, 60 km/h) by two service ways at the slip's foot, and
  climbs to the car park: a legal, paved way in, without the motorway.
- The landmark's point lies on the memorial's terrace, a pedestrian area 60 m above the
  car park, joined to it by steps and by paths that say nothing about bicycles (not stored),
  and to the mountain by compacted tracks. The point snapped to the terrace; with steps off
  the only way onto it was 3.6 km of gravel, which the default avoids until the whole city
  has been searched.

## Decision

- **Motorways stay out of every pack**, with their links (unchanged).
- **The nearest ridable way as a fallback.** `Router.dest_targets()` snaps the destination
  as before and, when that way costs more than 4 times its length (walked, or a setting's
  None), also finds the nearest way that does not, within 200 m. When the search to the
  first fails (out of memory or no way), it runs once more with both as targets, the second
  costing the walk between them at the walking factor. The route ends there and the preview
  says "Ends 60 m from the destination". A search that succeeds is not touched: the London
  trips are the same as before.
- **Gravel eased only when gravel is all there is.** When no such way is near and the
  nearest is avoided (gravel or off-road on None), a search that runs out of memory is made
  once more with gravel and off-road on Less; the preview counts the gravel against the
  rider's settings ("Uses 3.6 km of gravel"), as the strong avoid would have.
- Otherwise the failure stands, with its reason ("Route too long", "No way found").
- The pack check (`tools/packs/check.py`) searches the way the device does.

## Why

- A landmark's point is often where a bicycle cannot go (a terrace, a station concourse, a
  square); the nearest road is what a rider wants, and saying how far it ends is honest.
- Retrying only after a failure keeps every route that is found today as it is.

## Consequences

- Cape Town station to Rhodes Memorial: 13.0 km, 10 % bigger roads, "Ends 60 m from the
  destination" (was not found; 17.3 km with 3.6 km of gravel in 64 MiB). Three searches on
  the device for such a place (two weights, then the fallback): slow, but found.
- `RouteError` reasons and the screens are unchanged.
