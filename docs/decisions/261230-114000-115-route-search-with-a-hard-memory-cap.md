# Route search: weighted A* in C in one block of memory; at the cap "Route too long"

- Status: accepted (the cap and its failure: owner; the rest: agent)
- Decided by: owner (2026-12-30, the hard cap), agent (routing design and prototype)
- Date: 2026-12-30

## Context

The owner, on long routes: "Feel free to impose a hard memory cap and fail loudly to the user
(route too long)." Long routes from scratch are not their use case; city trips are.

## Decision

- The search is `firmware/cmodules/c706gfx/core/c7route.c` (plain C99, no allocation), the
  same file for the firmware and the host library. It works in **one block of memory** handed
  over by the caller: tile cache, tile table, label table (16 bytes per labelled node), heap.
  The block's size is the cap. Default **1.5 MiB**, allocated in PSRAM for the search and
  freed after it.
- **At the cap the search stops** (`C7ROUTE_CAP`). The driver tries once more with a heavier
  heuristic weight, then raises `RouteError("too_long")`: no partial route is kept and the
  block is released. The UI says "Route too long" with Straight line (crow-flies) and Cancel.
- **The core reads no file.** It returns `NEED_TILE`; the Python driver
  (`c706.routing.router`) reads that one tile and hands it over. On the device the driver
  runs in a thread and the core in slices on the core-0 map worker (decision
  261230-003452-106), a waiting map job going first.
- **The heuristic is weighted 1.5** (then 2.5 on the retry). Unweighted, a 10-15 km trip
  across London needs 2.1-2.5 MB and none of the named trips fits 2 MiB; weighted 1.5 they
  need 0.3-0.9 MB and the routes cost 0.5-7 % more by the rider's settings (10 % at worst
  over 240 random trips).
- **No two-level graph and no phone-side planning** for long routes (owner).

## Measured (host, Greater London, 420 random trips, default settings)

Found in 1.5 MiB: 100 % up to 2 km, 96 % of 2-5 km, 95 % of 5-10 km, 93 % of 10-20 km,
95 % of 20-30 km, 86 % of 30-50 km. Median memory for a 10-15 km trip: 257 KB. A re-join
needs under 70 KB. Device time is an estimate (routing.md, "Device estimate"): 0.3-1.5 s up
to 15 km.

## Consequences

- What fails is trips round an obstacle, not long trips as such (routing.md, "What does not
  work well").
- The device binding (`mod_c7route.c`) and the worker slices are not written; nothing has run
  on a C706.
