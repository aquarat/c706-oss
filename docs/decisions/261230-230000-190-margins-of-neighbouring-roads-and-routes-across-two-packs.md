# A margin of the neighbours' roads in each routing pack; a trip over two packs fails clearly

- Status: accepted
- Decided by: agent (country packs session); the owner's brief: routes across borders to
  work at least to the pack's edge, cross-border routing beyond one pack not required but
  failing clearly, "consider a small overlap margin"
- Date: 2026-12-30

## Context

Each country's routing pack came from its Geofabrik extract, which stops at the border, so a
trip from Strasbourg to Kehl (3 km, across the Rhine) had roads at one end only in either
pack. `pack_for` takes the packs whose box holds both ends, smallest first, and moves on
when one has no road at an end (review finding nav-9); with no road at an end in any of
them the rider read "No road near that point", and with no box holding both "No routing
data here".

## Decision

- **A margin.** `tools/routepack/margin.py plan` takes Geofabrik's boundary polygons and,
  for each country, finds the strip 12 km beyond its outline that lies in each EU
  neighbour; one osmium run per neighbour cuts that strip's box out of the neighbour's
  extract for every country around it. The builder (`--margin`) keeps of those the ways
  whose first point lies within one zoom-12 cell (about 6 km at 50 degrees) of a cell with
  the country's own roads, leaves out the ways the country's extract already has, and
  takes them by the country's rules. The margin is roads only; the map pack is not
  changed.
- **Only EU neighbours.** Switzerland, Norway, the Balkan countries outside the EU, Ukraine,
  Belarus, Russia, Andorra, Monaco, San Marino and Liechtenstein have no extract here: no
  margin on those borders. Northern Ireland is in the Ireland extract already.
- **Lesotho and Eswatini are merged whole into South Africa's extract** (`osmium merge`), not
  a margin: they lie inside its box and have no entry of their own.
- **Two packs, one trip: a reason of its own.** When one pack has a road at the start and
  another at the end and none has both, the search fails with "Ends in different packs"
  ("A route cannot run from one routing pack into another."; `two_packs`, "no road" on the
  link); when no box holds both ends but each end is in a box, the straight line says
  "Ends in different packs" instead of "No routing data here". There is still no search
  over two packs.

## Why

- Most border trips are short and stay near the border: a margin of 6-12 km makes them
  ordinary trips in either pack, without a format change or a multi-pack search.
- Cutting by the strip's box keeps the files the builder reads small; the builder's own cell
  test makes the margin follow the roads, not the boxes.

## Consequences

- Packs grow by their margins (routing.md, "Margins"); a road near a border is in two packs,
  routed by the rules of the pack's country.
- The map pack of one country does not draw the margin's roads: a route into the neighbour
  is drawn over the neighbour's pack when it is installed, over the background otherwise.
