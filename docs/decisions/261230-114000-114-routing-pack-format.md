# Routing packs: `.c7n`, zoom-16 tiles of fixed-width records, built from OSM beside the map packs

- Status: accepted (steps, ferries and attr bit 15 changed by 261230-125500-125-steps-and-ferries-only-when-allowed.md; the open points answered in 261230-125600-127-owner-answers-to-the-routing-questions.md)
- Decided by: agent (routing design and prototype), within the owner's requirements of 2026-12-30
- Date: 2026-12-30

## Context

The owner wants routing on the C706 itself: a destination from the phone, a route found on the
device, live re-routing. The device has about 3.4 MB of PSRAM free with the map open and
6.5 GB of eMMC. `.c7r` is the route file and `.c7g` the ride graph cache, so the routing pack
needs another name.

## Decision

- One routing pack per region, `<id>.c7n`, next to the map pack, built on a server by
  `tools/routepack/build.py` from the same OSM extract (and the region's DEM pack for node
  elevations). Format in `docs/design/routing.md`.
- **Tiles at zoom 16**, the map's tile grid. Greater London measured at zoom 14 / 15 / 16:
  a search reads 900-1,780 / 692-1,165 / 609-946 KB for the same three trips, and only zoom 16
  never had to read a tile twice in a 1.5 MiB block. Memory is the scarce thing; zoom 16 costs
  14 % more pack.
- **Two payloads per tile:** a graph payload of fixed-width records (node 8 bytes, edge record
  8 bytes, cross-tile entry 12 bytes) that the search uses in place, without decoding, and a
  shape payload (street names, edge geometry as varint deltas) read only for snapping and for
  the found route.
- **Every way segment is two records**, one at each end with its own direction bits. A
  cross-tile edge points at an entry that carries the target's position and elevation, so a
  tile is read only when one of its nodes is expanded.
- **Per edge, 16 bits of attributes:** class (4 bits), traffic level (2), cycle infrastructure
  on the road (2), surface (2), tow path, signed cycle route, forward, backward, roundabout,
  "surface assumed". The low 12 bits index the cost table, so preferences are applied at
  search time and need no rebuild (owner, 2026-12-30).
- **Left out of the pack:** motorways, ways closed to cycling, steps, and footways and paths
  that say nothing about bicycles (kept as walked edges only when tagged `bicycle=dismount`,
  or pedestrian streets). Keeping every footway makes London 24.1 MB instead of 17.6 MB and
  the same trips need 15-100 % more memory.
- **Pieces that cannot be both reached and left** (strongly connected pieces under 200 nodes
  and 5 km) are dropped at build time, so a destination never snaps into a gated estate.
- Node elevations (2 bytes) from the DEM pack at build time.

## Measured

Greater London 17.6 MB in 25 s; Canary Islands 13.0 MB in 24 s; the whole United Kingdom
416 MB (8.3 million nodes, 828,589 tiles) in 479 s in one process with 5.1 GB of RAM
(host, 2026-12-30).

## Consequences

- ODbL share-alike applies to a published pack; the builder is in the repository and the
  metadata carries the notice.
- The catalogue needs a `"net"` object per region (like `"dem"`); not built.
- Steps and ferries are open (routing.md, open question 1): without the steps into the
  Thames foot tunnels, 4 % of short random trips in London fail at the memory cap.
