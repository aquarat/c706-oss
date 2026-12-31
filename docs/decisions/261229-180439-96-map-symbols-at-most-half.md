# Map POI symbols take at most half the label slots

- Status: accepted
- Decided by: owner ("Cap them at 4 I think", 2026-12-29), on the question in 261229-175517-95;
  details by an agent
- Date: 2026-12-29

## Context

Decision 261229-175517-95 noted that in dense centres the cycling POI symbols (2 per kind,
four kinds ranked above major road names) could take most or all of the 8 label slots: at
Trafalgar Square z15 the 8 were London, 6 symbols and one street. The owner answered "Cap them
at 4 I think", and asked for it to stay simple and predictable.

## Decision

- POI symbols from the pack (cafes, pubs, toilets, drinking water, bike shops, repair stands)
  take at most half the cap: 4 of 8, 2 of 4 with "Fewer". The 2-per-kind limit stays.
- When fewer names are in view the remaining slots stay empty: at most 4 symbols, full stop.
- Not counted (and not limited per kind): route waypoint names (tier 0, beside the waypoint
  disc drawn over the route) and the rider's own POIs (tier 1). The rider chose those points;
  hiding a friend's cafe stop to make room for a street name would be the wrong way round.
- Order, determinism and stability are unchanged: candidates are tried in (tier, placed last
  time, priority, key) order and a symbol over the limit is skipped like one over the per-kind
  limit.

## Consequences

- Trafalgar Square z15: London, 2 drinking water, 2 toilets, Victoria Embankment, Shaftesbury
  Ave, Strand (bike shops drop out: water and toilets rank first).
- Where names are scarce some slots stay empty (Heathrow z15: 5 of 8 placed). Sampling the
  London pack found such views rare (10 of 4,000 z15 tiles with 5 or more POIs and at most 3
  names) and no view left without labels, so no change is proposed.
