# One map label per text per view

- Status: accepted
- Decided by: agent (map labels follow-up, on the coordinator's report from the London pack)
- Date: 2026-12-29

## Context

Rendering the London and South East pack (rebuilt with labels) at Brighton z14 placed "A23"
three times and "A2010" and "A259" twice each: 4 of the 8 label slots spent on names already
shown. Placement allowed one label per key (decision 261229-172445-72), and the builder gives
keys per chain name, so the refs of differently named chains (London Road A23, Preston Road
A23, an unnamed A23 stretch) are different keys with the same text. The Oakham overview golden
had the same fault ("A6003" twice).

## Decision

- Placement also allows one label per text per view for every name label (roads, refs,
  rivers, lakes, places, peaks). The best-ranked instance wins, in the existing order (tier,
  placed last time, priority, key), so the result is as deterministic and stable while panning
  as before.
- POI symbols and route waypoint names are not merged by text (two cafes may share a name; the
  2-per-kind limit stays).
- The builder's keys are left as they are: old packs need the device check anyway, and the
  check costs one dictionary lookup per candidate tried.

## Observation for the owner (not changed)

In dense centres the cycling symbols (2 drinking water, 2 toilets, 2 bike shops, 2 repair
stands may all fit) can take most or all of the 8 slots ahead of street names, as the tier order
of 261229-172445-72 says: at Trafalgar Square z15 the 8 were London, 6 symbols and one street.
A limit for the symbol group as a whole (for example 4) would keep streets visible; open until
the owner says which matters more.
