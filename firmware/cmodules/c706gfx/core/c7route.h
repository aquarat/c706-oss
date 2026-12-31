/*
 * c7route: shortest-path search over routing pack tiles for the c706
 * firmware (docs/design/routing.md).
 *
 * A* over the tile graph payloads of a .c7n pack, with everything it needs
 * in one block of memory the caller hands over: a tile cache (payloads, the
 * least recently used dropped first), a table of the tiles seen, the label table (open addressing,
 * 12 bytes per slot) and the open heap (8 bytes per entry). Nothing is
 * allocated, and the block's size is the hard cap: a search that needs more
 * stops with C7ROUTE_CAP. The core reads no file: when it needs a tile that
 * is not in the cache it returns C7ROUTE_NEED_TILE, the caller reads that
 * tile and hands it in with c7route_tile_put(), and calls c7route_run()
 * again. Plain C99, no MicroPython or ESP-IDF headers.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef C7ROUTE_H
#define C7ROUTE_H

#include <stdint.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

#define C7ROUTE_MORE 0          /* the pop budget of this call is used up */
#define C7ROUTE_DONE 1          /* a route was found: c7route_path() */
#define C7ROUTE_NEED_TILE 2     /* c7route_need() names the tile to put */
#define C7ROUTE_NO_ROUTE (-1)   /* nothing left to search: not reachable */
#define C7ROUTE_CAP (-2)        /* out of labels, heap, tile slots or cache */
#define C7ROUTE_ERR_ARGS (-3)
#define C7ROUTE_ERR_DATA (-4)   /* a tile payload is malformed */
#define C7ROUTE_ERR_CANCEL (-5) /* the cancel flag was set */

#define C7ROUTE_COSTS 4096      /* entries of the cost factor table */
#define C7ROUTE_FACTOR_ONE 64   /* factor table unit: 64 = cost equals length */
#define C7ROUTE_MAXTARGETS 64

#define C7ROUTE_TILE_HEAD 8
#define C7ROUTE_NODE_LEN 8
#define C7ROUTE_EDGE_LEN 8
#define C7ROUTE_EXT_LEN 12
#define C7ROUTE_A_FWD 0x1000
#define C7ROUTE_A_BACK 0x2000
#define C7ROUTE_A_ROUNDABOUT 0x4000
#define C7ROUTE_A_LIMITED 0x8000 /* joined to the network only by steps or a ferry */
#define C7ROUTE_NO_ELEV (-32768)

typedef struct {
    uint32_t settled;        /* labels closed */
    uint32_t labelled;       /* labels in the table */
    uint32_t pushes;         /* heap pushes */
    uint32_t heap_peak;      /* most entries in the heap */
    uint32_t tiles_put;      /* tiles handed in (reads, repeats included) */
    uint32_t bytes_put;
    uint32_t tiles_seen;     /* different tiles named by the search */
    uint32_t cache_peak;     /* most bytes of payload held */
    uint32_t evictions;
    uint32_t label_cap;      /* labels the table takes */
    uint32_t heap_cap;
    uint32_t tile_cap;
} c7route_stats_t;

typedef struct c7route_ctx c7route_ctx_t;

/*
 * Lay a context out in mem (mem_bytes, 4-byte aligned). cache_bytes of it
 * hold tile payloads, max_tiles is the number of different tiles one
 * search may name, heap_pct the heap's entries as a percentage of the label
 * slots; the rest is split between label slots and the heap. tile_zoom is
 * the pack's. Returns the context (inside mem) or NULL when mem is too
 * small.
 */
c7route_ctx_t *c7route_init(void *mem, uint32_t mem_bytes, uint32_t cache_bytes,
                            uint32_t max_tiles, uint32_t heap_pct, int tile_zoom);

/* When not NULL and *cancel becomes nonzero, c7route_run returns
 * C7ROUTE_ERR_CANCEL at its next pop. */
void c7route_set_cancel(c7route_ctx_t *c, volatile int *cancel);

/*
 * Costs. factor: C7ROUTE_COSTS u16 entries indexed by the low 12 bits of an
 * edge's attr word; an edge costs length_dm * factor / 64, 0 = never used.
 * The table is read during the search and must stay valid. signal_dm and
 * barrier_dm are added at nodes with those flags, climb_dm per metre
 * climbed (0: elevation ignored).
 */
void c7route_set_costs(c7route_ctx_t *c, const uint16_t *factor, uint32_t signal_dm,
                       uint32_t barrier_dm, uint32_t climb_dm);

/*
 * Start a search. (hx, hy) is the point the heuristic aims at in Z21 world
 * units, h_q16 the cost per world unit * 65536 that is never more than the
 * true cost (dm per unit at the search's highest latitude times the lowest
 * factor in the table / 64). keep_cache keeps the tiles of the last search.
 */
int c7route_begin(c7route_ctx_t *c, int32_t hx, int32_t hy, uint32_t h_q16, int keep_cache);

/* A node the search starts from with cost g0 (dm), and a node at which it
 * may end with `cost` still to pay. The route found minimises the sum.
 * The source's tile must have been put (its position is read). */
int c7route_add_source(c7route_ctx_t *c, int tx, int ty, int node, uint32_t g0);
int c7route_add_target(c7route_ctx_t *c, int tx, int ty, int node, uint32_t cost);

/* Close at most max_pops labels. Returns one of the codes above. */
int c7route_run(c7route_ctx_t *c, uint32_t max_pops);

/* The tile C7ROUTE_NEED_TILE asks for. */
void c7route_need(const c7route_ctx_t *c, int *tx, int *ty);

/* Hand a tile's graph payload in (copied into the cache, which may drop the
 * tiles used longest ago). 0, C7ROUTE_ERR_DATA or C7ROUTE_CAP (larger than the cache,
 * or the tile table is full). */
int c7route_tile_put(c7route_ctx_t *c, int tx, int ty, const uint8_t *graph, uint32_t len);

/* 1 when the tile is in the cache. */
int c7route_tile_cached(const c7route_ctx_t *c, int tx, int ty);

/* After C7ROUTE_DONE: the route's cost (dm), and its nodes from the source
 * on as (tx, ty, node, k) quadruples, k the ordinal of the edge taken from
 * that node among its edges (-1 at the last node). Returns the number of
 * nodes, or minus the number needed when max_nodes is too small. */
uint32_t c7route_cost(const c7route_ctx_t *c);
int c7route_path(const c7route_ctx_t *c, int32_t *out, int max_nodes);

void c7route_get_stats(const c7route_ctx_t *c, c7route_stats_t *out);

/* How far the search has come, 0..100: the share of the first label's
 * distance to the aim point that the nearest closed label has covered. */
int c7route_progress(const c7route_ctx_t *c);

/* Lower bound of the Euclidean length of (dx, dy), within 2 % of it. */
uint32_t c7route_norm(int32_t dx, int32_t dy);

/* --- helpers on one tile's payloads (no context) --------------------------- */

/* 0 when the graph payload is well formed. */
int c7route_tile_check(const uint8_t *graph, uint32_t len);

/*
 * The polyline of edge `edge` (index into the tile's edge array) from its
 * node to its target, end points included, as tile-local (x, y) pairs in
 * out (max_pts points). tile_units: tile width in local units. *name gets
 * the shape's name index (0: none). Returns the number of points, or a
 * negative error (C7ROUTE_ERR_DATA; minus 100 minus the points needed when
 * out is too small).
 */
int c7route_shape(const uint8_t *graph, uint32_t glen, const uint8_t *shape, uint32_t slen,
                  int edge, int32_t tile_units, int32_t *out, int max_pts, int *name);

/*
 * The edge of the tile nearest to (px, py) (tile-local units; may lie
 * outside the tile). factor (may be NULL): edges with factor 0 are skipped.
 * skip_attr: edges with any of these attr bits are skipped too (the
 * caller passes C7ROUTE_A_LIMITED while steps and ferries are not allowed).
 * out: edge index, the fraction along it in 1/65536 from its node, the
 * squared distance in local units (saturated at 2^31-1), the nearest
 * point's x and y. Returns 1 when an edge was found, 0 when the tile has
 * none, C7ROUTE_ERR_DATA.
 */
int c7route_snap(const uint8_t *graph, uint32_t glen, const uint8_t *shape, uint32_t slen,
                 int32_t px, int32_t py, int32_t tile_units, const uint16_t *factor,
                 uint32_t skip_attr, int32_t *out);

/* --- the found route's geometry and junctions -------------------------------- */

#define C7ROUTE_TREC 10             /* ints per node record of c7route_trace */
#define C7ROUTE_NO_ANGLE 0x7FFF
#define C7ROUTE_CLS_SERVICE 7
#define C7ROUTE_CLS_PUSH 13         /* classes 13..15: walked, carried, ferry */

/* Compass bearing in whole degrees (0..359; 0 north, 90 east) of the vector
 * (dx, dy) in world units (x east, y south), within 0.3 degrees; 0 for the
 * null vector. */
int c7route_bearing(int32_t dx, int32_t dy);

/*
 * Walk the nodes path[i0 ..] of a c7route_path() result that lie in the
 * tile whose payloads are given, and for each node i write the record
 * recs[C7ROUTE_TREC * i ..] (recs takes max_recs >= npath records; the
 * record of node i - 1 is read, so the nodes are traced in order) and
 * append the points of the edge taken from it (its first point, the node
 * itself, left out) to pts as world (x, y) pairs. On entry pts holds *npts points, the last of them the position of
 * node i0 (the caller puts the piece of the snapped first edge there);
 * *npts is updated.
 *
 * (ox, oy): the tile's origin in world units; unit_shift: world units per
 * local unit as a shift; tile_units: the tile's width in local units;
 * factor: the cost table (edges with factor 0 are not exits; may be NULL);
 * reach: the length in world units over which a direction is taken (15 m).
 *
 * Record: 0 the node's elevation (m, C7ROUTE_NO_ELEV), 1 the attr word of
 * the edge taken (-1 at the route's last node, where 2..9 are 0), 2 its
 * length in dm, 3 its name index in the tile (0: none), 4 the index in pts
 * of the node's point, 5 the turn there in degrees (-180..180, right
 * positive; C7ROUTE_NO_ANGLE without a way in), 6 the number of other
 * exits a bicycle could take (ridden, not a driveway unless the route is on
 * one, not the way back), 7 the angle from straight ahead of the other exit
 * nearest to straight (signed as 5; C7ROUTE_NO_ANGLE: none), 8 the angle
 * from the exit taken to the other exit nearest to it (signed; positive:
 * that exit lies to the right of the one taken), 9 the exits here that
 * leave a roundabout (the one taken included when it does).
 *
 * Returns the nodes written (it stops at the first node of another tile,
 * at the route's last node, or when pts has no room for the next edge: 0
 * then means "grow pts"), or C7ROUTE_ERR_DATA / C7ROUTE_ERR_ARGS.
 */
int c7route_trace(const uint8_t *graph, uint32_t glen, const uint8_t *shape, uint32_t slen,
                  const int32_t *path, int npath, int i0, int32_t ox, int32_t oy,
                  int unit_shift, int32_t tile_units, const uint16_t *factor, int32_t reach,
                  int32_t *pts, int max_pts, int *npts, int32_t *recs, int max_recs);

/* Name `index` (from 1) of a tile's shape payload: *off and *len give its
 * UTF-8 bytes inside the payload. 0, or C7ROUTE_ERR_DATA / C7ROUTE_ERR_ARGS. */
int c7route_name(const uint8_t *shape, uint32_t slen, int index, uint32_t *off, uint32_t *len);

#ifdef __cplusplus
}
#endif

#endif
