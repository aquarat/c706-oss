# The route search runs in slices on the core-0 map worker; a search holds the worker and the map is drawn after

- Status: accepted
- Decided by: agent (routing build), within decisions 261230-003452-106 (the worker) and 261230-114000-115 (the search and its cap)
- Date: 2026-12-30

## Context

The route search core (`core/c7route.c`) needed its device binding. Decision 261230-114000-115
put the search on the core-0 worker that rasterises the map and left open how map jobs and
search slices share it. The triage of the first design also found the Python driver to be
more than half of the estimated device time, most of it building the route's points.

## Decision

- **Binding `c7route` (`mod_c7route.c`)**, on the device and in the unix port, with the host
  twin's API. A `Router` owns one block outside the GC heap (PSRAM): the cost table (8 KB,
  copied at `set_costs`) and the search block. `Router(mem_bytes > 1.5 MiB)` raises
  `ValueError`: the cap of decision 261230-114000-115 is enforced in C. `close()` and the
  finaliser free the block.
- **`Router.run(max_pops)` runs its slice on the map worker** (`c7map_aux_run` in
  `mod_c7map.c`) and waits for it with the GIL released; the worker wakes the waiting task
  when the slice is done. A slice ends at the pop budget or at the first tile that is not in
  the cache (about 80 labels on a city trip), so it is a few milliseconds.
- **One thing at a time on the worker. A search holds it:** from `begin()` until `run()`
  returns a final result (found, no route, the cap, an error), `close()` or 500 ms without a
  slice (a driver that died), a posted map job is not started; it starts when the hold ends,
  so the map is drawn after the search. A map job that already runs is finished first (the
  slice waits, at most one raster). A held map job that is cancelled ends at once, so
  `Surface.deinit()` and the soft reset never wait for a search. `c7map.aux_info()` counts
  slices and held jobs.
- **No payload object is used by a slice.** `tile_put()` copies the payload into the block's
  own cache (the gap-fitted, least-recently-used arena of c7route) before it returns, with
  the GIL held; the slice reads only the block. This is the guarantee the map's `Arena`
  needed a fix for (8cbf250), here by construction. While a slice runs, every method of that
  `Router` but `cancel()` raises `OSError(EBUSY)`. `NetPack.tile()` returns views of a
  bytearray of its own per read, valid for as long as the caller holds them.
- **The route's geometry and junctions are built in C** (`c7route_trace`): one call per run
  of path nodes in a tile appends the edges' points as world units and writes a record per
  node (elevation, the edge taken, the turn there, the other exits a bicycle could take, the
  exit nearest to straight and the one nearest to the exit taken, roundabout exits). Turn
  cues are made from these records in Python (`c706.routing.cues`). The Python reference
  (`tools/routepack/pyroute.py`) has the same function with the same integers.
- **Reads** go through an 8 KB staging buffer in internal DMA-capable RAM, as the map pack's.
- **The cost table is kept** between searches (0.4 s to make on the device).
- **Re-join searches run unweighted first** (weights 1.0, then 1.5): their heuristic aims at
  the end of the window, which bounds every target only unweighted; with weight 1.5 the
  target behind the rider won.

## Measured (C706, verified on hardware 2026-12-30)

`tools/route_bench.py`, app stopped, Greater London pack: King's Cross to the Cutty Sark
(12.7 km, 16,778 labels, 263 reads) 1.2 s to the route with its points, of it 0.15 s the C
search on the worker, 0.57 s tile reads (2.2 ms each), 0.26 s the geometry. A map job posted
in the middle of that search waited for it and was drawn after; a search started while a map
job ran took 0.3 s longer. The cap's failure (two weights) took 6.1 s on a trip across the
Thames east of Greenwich and gave the 1.6 MB back. Full table: routing.md, "On the C706".

## Consequences

- The map on the screen is up to one search late while a route is found (0.1-3 s for trips
  that fit; re-joins about 0.3 s).
- The worker's stack is unchanged (a slice uses under 200 bytes of it).
