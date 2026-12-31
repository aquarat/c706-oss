/*
 * c7route: shortest-path search over routing pack tiles. See c7route.h and
 * docs/design/routing.md ("Search").
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <string.h>
#include "c7route.h"

#define NONE 0xFFFFFFFFu
#define NODE_BITS 15
#define NODE_MASK 0x7FFFu
#define POS_MASK 0x7FFFu
#define FLAG_BIT 0x8000u
#define TARGET_EXT 0x8000u
#define SHAPE_REV 0x8000u
#define MAX_DEGREE 31

/* label.par: bits 0-21 the parent's slot, 22-26 the edge ordinal at the
 * parent, 27 closed, 28 a source (no parent) */
#define PAR_SLOT 0x003FFFFFu
#define PAR_K_SHIFT 22
#define PAR_CLOSED 0x08000000u
#define PAR_SOURCE 0x10000000u
#define MAX_SLOTS 0x00400000u

typedef struct {
    uint32_t key;              /* tile seq << 15 | node; NONE = empty */
    uint32_t g;                /* cost from the sources, dm */
    uint32_t par;
} label_t;

typedef struct {
    uint32_t f;
    uint32_t slot;
} heap_t;

typedef struct {
    uint32_t xy;               /* tx | ty << 16 */
    uint32_t off;              /* payload offset in the cache, NONE = not held */
    uint32_t len;
    uint32_t use;              /* stamp of the last use (least recent goes first) */
} tile_t;

struct c7route_ctx {
    uint32_t magic;
    /* layout */
    tile_t *tiles;
    uint16_t *thash;           /* tile seq + 1 by hashed xy, 0 = empty */
    uint16_t *order;           /* cached tile seqs by cache offset */
    uint8_t *cache;
    heap_t *heap;
    label_t *labels;
    uint32_t tile_cap, thash_n, cache_bytes, heap_cap, slots, label_cap;
    int tile_zoom, tile_shift, unit_shift;
    /* tiles */
    uint32_t ntiles, order_n, cache_used, tick;
    /* search */
    const uint16_t *factor;
    uint32_t signal_dm, barrier_dm, climb_dm;
    int32_t hx, hy;
    uint32_t h_q16;
    uint32_t nheap, nlabels;
    uint32_t tkey[C7ROUTE_MAXTARGETS], tcost[C7ROUTE_MAXTARGETS];
    int ntargets;
    uint32_t best, best_slot;
    uint32_t need;
    uint32_t h_first, h_near;  /* f - g of the first label closed and the smallest since */
    volatile int *cancel;
    c7route_stats_t st;
};

#define MAGIC 0x43375254u

static inline uint16_t rd16(const uint8_t *p)
{
    return (uint16_t)(p[0] | (p[1] << 8));
}

uint32_t c7route_norm(int32_t dx, int32_t dy)
{
    uint64_t a = (uint64_t)(dx < 0 ? -(int64_t)dx : dx);
    uint64_t b = (uint64_t)(dy < 0 ? -(int64_t)dy : dy);
    uint64_t t, n;
    if (a < b) {
        t = a;
        a = b;
        b = t;
    }
    /* the largest of the projections on 0, 22.5 and 45 degrees: never more
     * than the length, at most 1.9 % less */
    n = a;
    t = (a * 15136u + b * 6269u) >> 14;
    if (t > n) {
        n = t;
    }
    t = ((a + b) * 11585u) >> 14;
    if (t > n) {
        n = t;
    }
    return n > 0xFFFFFFFFu ? 0xFFFFFFFFu : (uint32_t)n;
}

static uint32_t heuristic(const c7route_ctx_t *c, int32_t x, int32_t y)
{
    uint64_t h = ((uint64_t)c7route_norm(x - c->hx, y - c->hy) * c->h_q16) >> 16;
    return h > 0x7FFFFFFFu ? 0x7FFFFFFFu : (uint32_t)h;
}

static void tiles_reset(c7route_ctx_t *c);

/* --- layout ---------------------------------------------------------------- */

c7route_ctx_t *c7route_init(void *mem, uint32_t mem_bytes, uint32_t cache_bytes,
                            uint32_t max_tiles, uint32_t heap_pct, int tile_zoom)
{
    c7route_ctx_t *c = (c7route_ctx_t *)mem;
    uint8_t *p = (uint8_t *)mem;
    uint32_t pos, rest, slots, per;

    if (mem == NULL || ((uintptr_t)mem & 3) != 0 || tile_zoom < 10 || tile_zoom > 16 ||
        max_tiles < 4 || max_tiles > 60000 || heap_pct < 5 || heap_pct > 200) {
        return NULL;
    }
    cache_bytes &= ~3u;
    pos = (uint32_t)((sizeof(c7route_ctx_t) + 7u) & ~7u);
    if (mem_bytes < pos) {
        return NULL;
    }
    memset(c, 0, sizeof(*c));
    c->tile_cap = max_tiles;
    c->thash_n = max_tiles * 2u;
    c->tiles = (tile_t *)(p + pos);
    pos += max_tiles * (uint32_t)sizeof(tile_t);
    c->thash = (uint16_t *)(p + pos);
    pos += (c->thash_n * 2u + 3u) & ~3u;
    c->order = (uint16_t *)(p + pos);
    pos += (max_tiles * 2u + 3u) & ~3u;
    c->cache = p + pos;
    c->cache_bytes = cache_bytes;
    /* in 64 bits: a cache size near 2^32 wrapped the 32-bit sum, passed this
     * test and tile_put() then copied past the block (independent review
     * 261230, finding c-5) */
    if (cache_bytes < 1024 || (uint64_t)pos + cache_bytes >= mem_bytes) {
        return NULL;
    }
    pos += cache_bytes;
    rest = mem_bytes - pos;
    /* slots * 12 + slots * heap_pct / 100 * 8 <= rest */
    per = 1200u + 8u * heap_pct;
    slots = (uint32_t)(((uint64_t)rest * 100u) / per);
    if (slots > MAX_SLOTS) {
        slots = MAX_SLOTS;
    }
    if (slots < 64) {
        return NULL;
    }
    c->heap_cap = (uint32_t)(((uint64_t)slots * heap_pct) / 100u);
    c->heap = (heap_t *)(p + pos);
    pos += c->heap_cap * (uint32_t)sizeof(heap_t);
    c->labels = (label_t *)(p + pos);
    c->slots = slots;
    c->label_cap = slots - slots / 4u;
    tiles_reset(c);
    c->tile_zoom = tile_zoom;
    c->tile_shift = 29 - tile_zoom;
    c->unit_shift = tile_zoom < 14 ? 14 - tile_zoom : 0;
    c->best = NONE;
    c->best_slot = NONE;
    c->need = NONE;
    c->magic = MAGIC;
    c->st.label_cap = c->label_cap;
    c->st.heap_cap = c->heap_cap;
    c->st.tile_cap = c->tile_cap;
    return c;
}

void c7route_set_cancel(c7route_ctx_t *c, volatile int *cancel)
{
    c->cancel = cancel;
}

void c7route_set_costs(c7route_ctx_t *c, const uint16_t *factor, uint32_t signal_dm,
                       uint32_t barrier_dm, uint32_t climb_dm)
{
    c->factor = factor;
    c->signal_dm = signal_dm;
    c->barrier_dm = barrier_dm;
    c->climb_dm = climb_dm;
}

/* --- tiles ----------------------------------------------------------------- */

static uint32_t thash_slot(const c7route_ctx_t *c, uint32_t xy)
{
    return (uint32_t)(((uint64_t)(xy * 2654435761u) * c->thash_n) >> 32);
}

/* seq of tile (tx, ty), added when `add`; NONE when absent or the table is full */
static uint32_t tile_seq(c7route_ctx_t *c, int tx, int ty, int add)
{
    uint32_t xy = ((uint32_t)tx & 0xFFFFu) | (((uint32_t)ty & 0xFFFFu) << 16);
    uint32_t i = thash_slot(c, xy);
    for (;;) {
        uint32_t s = c->thash[i];
        if (s == 0) {
            break;
        }
        if (c->tiles[s - 1].xy == xy) {
            return s - 1;
        }
        if (++i == c->thash_n) {
            i = 0;
        }
    }
    if (!add || c->ntiles >= c->tile_cap) {
        return NONE;
    }
    c->tiles[c->ntiles].xy = xy;
    c->tiles[c->ntiles].off = NONE;
    c->tiles[c->ntiles].len = 0;
    c->tiles[c->ntiles].use = 0;
    c->thash[i] = (uint16_t)(c->ntiles + 1);
    c->st.tiles_seen = c->ntiles + 1;
    return c->ntiles++;
}

static void tiles_reset(c7route_ctx_t *c)
{
    memset(c->thash, 0, c->thash_n * 2u);
    c->ntiles = 0;
    c->order_n = 0;
    c->cache_used = 0;
}

/* Drop the cached tile that was used longest ago. */
static void evict_lru(c7route_ctx_t *c)
{
    uint32_t i, at = 0, use = NONE;
    tile_t *t;
    for (i = 0; i < c->order_n; i++) {
        if (c->tiles[c->order[i]].use <= use) {
            use = c->tiles[c->order[i]].use;
            at = i;
        }
    }
    t = &c->tiles[c->order[at]];
    c->cache_used -= (t->len + 3u) & ~3u;
    t->off = NONE;
    c->order_n--;
    for (i = at; i < c->order_n; i++) {
        c->order[i] = c->order[i + 1u];
    }
    c->st.evictions++;
}

int c7route_tile_check(const uint8_t *g, uint32_t len)
{
    uint32_t nn, ne, nx, i, need, prev;
    const uint8_t *p;
    if (g == NULL || len < C7ROUTE_TILE_HEAD || g[0] != 1) {
        return C7ROUTE_ERR_DATA;
    }
    nn = rd16(g + 2);
    ne = rd16(g + 4);
    nx = rd16(g + 6);
    need = C7ROUTE_TILE_HEAD + (nn + 1u) * C7ROUTE_NODE_LEN + ne * C7ROUTE_EDGE_LEN +
           nx * C7ROUTE_EXT_LEN;
    if (nn > 0x7FFFu || nx > 0x7FFFu || need > len) {
        return C7ROUTE_ERR_DATA;
    }
    p = g + C7ROUTE_TILE_HEAD;
    prev = 0;
    for (i = 0; i <= nn; i++, p += C7ROUTE_NODE_LEN) {
        uint32_t fe = rd16(p + 4);
        if (fe < prev || fe > ne || fe - prev > MAX_DEGREE) {
            return C7ROUTE_ERR_DATA;
        }
        prev = fe;
    }
    if (prev != ne) {
        return C7ROUTE_ERR_DATA;
    }
    for (i = 0; i < ne; i++, p += C7ROUTE_EDGE_LEN) {
        uint32_t t = rd16(p);
        if (t & TARGET_EXT) {
            if ((t & 0x7FFFu) >= nx) {
                return C7ROUTE_ERR_DATA;
            }
        } else if (t >= nn) {
            return C7ROUTE_ERR_DATA;
        }
    }
    for (i = 0; i < nx; i++, p += C7ROUTE_EXT_LEN) {
        if (rd16(p + 2) > 0x7FFFu) {
            return C7ROUTE_ERR_DATA;
        }
    }
    return 0;
}

int c7route_tile_put(c7route_ctx_t *c, int tx, int ty, const uint8_t *graph, uint32_t len)
{
    uint32_t seq, need = (len + 3u) & ~3u;
    tile_t *t;
    int rc = c7route_tile_check(graph, len);
    if (rc != 0) {
        return rc;
    }
    if (need > c->cache_bytes) {
        return C7ROUTE_CAP;
    }
    seq = tile_seq(c, tx, ty, 1);
    if (seq == NONE) {
        return C7ROUTE_CAP;
    }
    t = &c->tiles[seq];
    if (t->off != NONE) {
        return 0;
    }
    /* first gap between the cached payloads (kept in offset order) that
     * takes it; none: drop the least recently used tile and look again */
    for (;;) {
        uint32_t i, end = 0, at = NONE;
        for (i = 0; i < c->order_n; i++) {
            const tile_t *o = &c->tiles[c->order[i]];
            if (o->off - end >= need) {
                at = i;
                break;
            }
            end = o->off + ((o->len + 3u) & ~3u);
        }
        if (at == NONE && c->cache_bytes - end >= need) {
            at = c->order_n;
        }
        if (at != NONE) {
            for (i = c->order_n; i > at; i--) {
                c->order[i] = c->order[i - 1u];
            }
            c->order[at] = (uint16_t)seq;
            c->order_n++;
            memcpy(c->cache + end, graph, len);
            t->off = end;
            t->len = len;
            t->use = ++c->tick;
            c->cache_used += need;
            break;
        }
        evict_lru(c);
    }
    if (c->cache_used > c->st.cache_peak) {
        c->st.cache_peak = c->cache_used;
    }
    c->st.tiles_put++;
    c->st.bytes_put += len;
    return 0;
}

int c7route_tile_cached(const c7route_ctx_t *c, int tx, int ty)
{
    uint32_t seq = tile_seq((c7route_ctx_t *)c, tx, ty, 0);
    return seq != NONE && c->tiles[seq].off != NONE;
}

void c7route_need(const c7route_ctx_t *c, int *tx, int *ty)
{
    uint32_t xy = c->need == NONE ? 0 : c->tiles[c->need].xy;
    *tx = (int)(xy & 0xFFFFu);
    *ty = (int)(xy >> 16);
}

/* --- labels and heap -------------------------------------------------------- */

/* slot of key; *isnew = 1 when it was added. NONE when the table is full. */
static uint32_t label_get(c7route_ctx_t *c, uint32_t key, int *isnew)
{
    uint32_t i = (uint32_t)(((uint64_t)(key * 2654435761u) * c->slots) >> 32);
    label_t *l = c->labels;
    for (;;) {
        if (l[i].key == key) {
            *isnew = 0;
            return i;
        }
        if (l[i].key == NONE) {
            break;
        }
        if (++i == c->slots) {
            i = 0;
        }
    }
    if (c->nlabels >= c->label_cap) {
        return NONE;
    }
    l[i].key = key;
    c->nlabels++;
    c->st.labelled = c->nlabels;
    *isnew = 1;
    return i;
}

static int heap_push(c7route_ctx_t *c, uint32_t f, uint32_t slot)
{
    heap_t *h = c->heap;
    uint32_t i = c->nheap;
    if (i >= c->heap_cap) {
        return 0;
    }
    c->nheap++;
    while (i > 0) {
        uint32_t p = (i - 1u) >> 1;
        if (h[p].f <= f) {
            break;
        }
        h[i] = h[p];
        i = p;
    }
    h[i].f = f;
    h[i].slot = slot;
    c->st.pushes++;
    if (c->nheap > c->st.heap_peak) {
        c->st.heap_peak = c->nheap;
    }
    return 1;
}

static void heap_pop(c7route_ctx_t *c)
{
    heap_t *h = c->heap;
    uint32_t n = --c->nheap, i = 0;
    heap_t last = h[n];
    for (;;) {
        uint32_t k = 2u * i + 1u;
        if (k >= n) {
            break;
        }
        if (k + 1u < n && h[k + 1u].f < h[k].f) {
            k++;
        }
        if (h[k].f >= last.f) {
            break;
        }
        h[i] = h[k];
        i = k;
    }
    h[i] = last;
}

/* --- search ----------------------------------------------------------------- */

int c7route_begin(c7route_ctx_t *c, int32_t hx, int32_t hy, uint32_t h_q16, int keep_cache)
{
    uint32_t i;
    if (c == NULL || c->magic != MAGIC || c->factor == NULL) {
        return C7ROUTE_ERR_ARGS;
    }
    if (!keep_cache || c->ntiles > c->tile_cap / 2u) {
        tiles_reset(c);
    }
    for (i = 0; i < c->slots; i++) {
        c->labels[i].key = NONE;
    }
    c->nlabels = 0;
    c->nheap = 0;
    c->ntargets = 0;
    c->best = NONE;
    c->best_slot = NONE;
    c->need = NONE;
    c->h_first = NONE;
    c->h_near = NONE;
    c->hx = hx;
    c->hy = hy;
    c->h_q16 = h_q16;
    {
        c7route_stats_t z;
        memset(&z, 0, sizeof(z));
        z.label_cap = c->label_cap;
        z.heap_cap = c->heap_cap;
        z.tile_cap = c->tile_cap;
        z.tiles_seen = c->ntiles;
        z.cache_peak = c->cache_used;
        c->st = z;
    }
    return 0;
}

static void node_world(const c7route_ctx_t *c, uint32_t xy, const uint8_t *nrec, int32_t *x,
                       int32_t *y)
{
    *x = (int32_t)(((xy & 0xFFFFu) << c->tile_shift) +
                   ((uint32_t)(rd16(nrec) & POS_MASK) << c->unit_shift));
    *y = (int32_t)(((xy >> 16) << c->tile_shift) +
                   ((uint32_t)(rd16(nrec + 2) & POS_MASK) << c->unit_shift));
}

int c7route_add_source(c7route_ctx_t *c, int tx, int ty, int node, uint32_t g0)
{
    uint32_t seq, slot;
    int isnew;
    int32_t x, y;
    const uint8_t *g;
    tile_t *t;
    if (c == NULL || c->magic != MAGIC) {
        return C7ROUTE_ERR_ARGS;
    }
    seq = tile_seq(c, tx, ty, 0);
    if (seq == NONE || c->tiles[seq].off == NONE) {
        return C7ROUTE_ERR_ARGS;
    }
    t = &c->tiles[seq];
    g = c->cache + t->off;
    if (node < 0 || node >= (int)rd16(g + 2)) {
        return C7ROUTE_ERR_ARGS;
    }
    slot = label_get(c, (seq << NODE_BITS) | (uint32_t)node, &isnew);
    if (slot == NONE) {
        return C7ROUTE_CAP;
    }
    if (!isnew && c->labels[slot].g <= g0) {
        return 0;
    }
    c->labels[slot].g = g0;
    c->labels[slot].par = PAR_SOURCE;
    node_world(c, t->xy, g + C7ROUTE_TILE_HEAD + (uint32_t)node * C7ROUTE_NODE_LEN, &x, &y);
    if (!heap_push(c, g0 + heuristic(c, x, y), slot)) {
        return C7ROUTE_CAP;
    }
    return 0;
}

int c7route_add_target(c7route_ctx_t *c, int tx, int ty, int node, uint32_t cost)
{
    uint32_t seq;
    if (c == NULL || c->magic != MAGIC || node < 0 || node > (int)NODE_MASK ||
        c->ntargets >= C7ROUTE_MAXTARGETS) {
        return C7ROUTE_ERR_ARGS;
    }
    seq = tile_seq(c, tx, ty, 1);
    if (seq == NONE) {
        return C7ROUTE_CAP;
    }
    c->tkey[c->ntargets] = (seq << NODE_BITS) | (uint32_t)node;
    c->tcost[c->ntargets] = cost;
    c->ntargets++;
    return 0;
}

int c7route_run(c7route_ctx_t *c, uint32_t max_pops)
{
    uint32_t pops = 0;
    if (c == NULL || c->magic != MAGIC || c->factor == NULL) {
        return C7ROUTE_ERR_ARGS;
    }
    while (pops < max_pops) {
        heap_t top;
        label_t *lab;
        tile_t *t;
        const uint8_t *g, *nrec, *erec, *xbase;
        uint32_t seq, node, nn, ne, e0, e1, k, g0;
        int i;
        int16_t elev0;

        if (c->cancel != NULL && *c->cancel) {
            return C7ROUTE_ERR_CANCEL;
        }
        if (c->nheap == 0) {
            return c->best_slot != NONE ? C7ROUTE_DONE : C7ROUTE_NO_ROUTE;
        }
        top = c->heap[0];
        if (c->best_slot != NONE && top.f >= c->best) {
            return C7ROUTE_DONE;
        }
        lab = &c->labels[top.slot];
        if (lab->par & PAR_CLOSED) {
            heap_pop(c);
            continue;
        }
        seq = lab->key >> NODE_BITS;
        node = lab->key & NODE_MASK;
        t = &c->tiles[seq];
        if (t->off == NONE) {
            c->need = seq;
            return C7ROUTE_NEED_TILE;
        }
        t->use = ++c->tick;
        heap_pop(c);
        lab->par |= PAR_CLOSED;
        c->st.settled++;
        pops++;
        g0 = lab->g;
        if (top.f - g0 < c->h_near) {
            c->h_near = top.f - g0;
            if (c->h_first == NONE) {
                c->h_first = c->h_near;
            }
        }
        for (i = 0; i < c->ntargets; i++) {
            if (c->tkey[i] == lab->key) {
                uint32_t cand = g0 + c->tcost[i];
                if (cand >= g0 && cand < c->best) {
                    c->best = cand;
                    c->best_slot = top.slot;
                }
            }
        }
        g = c->cache + t->off;
        nn = rd16(g + 2);
        ne = rd16(g + 4);
        if (node >= nn) {
            return C7ROUTE_ERR_DATA;
        }
        nrec = g + C7ROUTE_TILE_HEAD + node * C7ROUTE_NODE_LEN;
        e0 = rd16(nrec + 4);
        e1 = rd16(nrec + C7ROUTE_NODE_LEN + 4);
        elev0 = (int16_t)rd16(nrec + 6);
        erec = g + C7ROUTE_TILE_HEAD + (nn + 1u) * C7ROUTE_NODE_LEN;
        xbase = erec + ne * C7ROUTE_EDGE_LEN;
        erec += e0 * C7ROUTE_EDGE_LEN;
        for (k = 0; k < e1 - e0; k++, erec += C7ROUTE_EDGE_LEN) {
            uint32_t attr = rd16(erec + 4), f, cost, tg, key2, slot2, g2, pxy;
            const uint8_t *prec;
            uint16_t px, py;
            int16_t elev1;
            int32_t wx, wy;
            int isnew;

            if (!(attr & C7ROUTE_A_FWD)) {
                continue;
            }
            f = c->factor[attr & (C7ROUTE_COSTS - 1)];
            if (f == 0) {
                continue;
            }
            cost = ((uint32_t)rd16(erec + 2) * f) >> 6;
            if (cost == 0) {
                cost = 1;
            }
            tg = rd16(erec);
            if (tg & TARGET_EXT) {
                uint32_t s2;
                prec = xbase + (tg & 0x7FFFu) * C7ROUTE_EXT_LEN;
                s2 = tile_seq(c, (int)(t->xy & 0xFFFFu) + (int8_t)prec[0],
                              (int)(t->xy >> 16) + (int8_t)prec[1], 1);
                if (s2 == NONE) {
                    return C7ROUTE_CAP;
                }
                key2 = (s2 << NODE_BITS) | rd16(prec + 2);
                pxy = c->tiles[s2].xy;
                px = rd16(prec + 4);
                py = rd16(prec + 6);
                elev1 = (int16_t)rd16(prec + 8);
            } else {
                prec = g + C7ROUTE_TILE_HEAD + tg * C7ROUTE_NODE_LEN;
                key2 = (seq << NODE_BITS) | tg;
                pxy = t->xy;
                px = rd16(prec);
                py = rd16(prec + 2);
                elev1 = (int16_t)rd16(prec + 6);
            }
            if (px & FLAG_BIT) {
                cost += c->signal_dm;
            }
            if (py & FLAG_BIT) {
                cost += c->barrier_dm;
            }
            if (c->climb_dm != 0 && elev1 > elev0 && elev0 != C7ROUTE_NO_ELEV) {
                cost += (uint32_t)(elev1 - elev0) * c->climb_dm;
            }
            g2 = g0 + cost;
            if (g2 < g0) {
                continue;
            }
            slot2 = label_get(c, key2, &isnew);
            if (slot2 == NONE) {
                return C7ROUTE_CAP;
            }
            if (!isnew && ((c->labels[slot2].par & PAR_CLOSED) || c->labels[slot2].g <= g2)) {
                continue;
            }
            c->labels[slot2].g = g2;
            c->labels[slot2].par = top.slot | (k << PAR_K_SHIFT);
            wx = (int32_t)(((pxy & 0xFFFFu) << c->tile_shift) +
                           ((uint32_t)(px & POS_MASK) << c->unit_shift));
            wy = (int32_t)(((pxy >> 16) << c->tile_shift) +
                           ((uint32_t)(py & POS_MASK) << c->unit_shift));
            if (!heap_push(c, g2 + heuristic(c, wx, wy), slot2)) {
                return C7ROUTE_CAP;
            }
        }
    }
    return C7ROUTE_MORE;
}

uint32_t c7route_cost(const c7route_ctx_t *c)
{
    return c->best;
}

int c7route_path(const c7route_ctx_t *c, int32_t *out, int max_nodes)
{
    uint32_t slot = c->best_slot;
    int n = 0, i, k = -1;
    if (slot == NONE) {
        return 0;
    }
    for (;;) {
        n++;
        if (c->labels[slot].par & PAR_SOURCE) {
            break;
        }
        slot = c->labels[slot].par & PAR_SLOT;
        if (n > (int)c->nlabels) {
            return C7ROUTE_ERR_DATA;
        }
    }
    if (n > max_nodes || out == NULL) {
        return -n;
    }
    slot = c->best_slot;
    for (i = n - 1; i >= 0; i--) {
        const label_t *l = &c->labels[slot];
        uint32_t xy = c->tiles[l->key >> NODE_BITS].xy;
        out[4 * i] = (int32_t)(xy & 0xFFFFu);
        out[4 * i + 1] = (int32_t)(xy >> 16);
        out[4 * i + 2] = (int32_t)(l->key & NODE_MASK);
        out[4 * i + 3] = k;
        k = (int)((l->par >> PAR_K_SHIFT) & 31u);
        slot = l->par & PAR_SLOT;
    }
    return n;
}

void c7route_get_stats(const c7route_ctx_t *c, c7route_stats_t *out)
{
    *out = c->st;
}

int c7route_progress(const c7route_ctx_t *c)
{
    if (c->h_first == NONE || c->h_first == 0) {
        return c->best_slot != NONE ? 100 : 0;
    }
    return (int)(100u - (uint32_t)(((uint64_t)c->h_near * 100u) / c->h_first));
}

/* --- shapes ----------------------------------------------------------------- */

typedef struct {
    const uint8_t *p, *end;
    int bad;
} rd_t;

static uint32_t varint(rd_t *r)
{
    uint32_t v = 0;
    int sh = 0;
    for (;;) {
        uint8_t b;
        if (r->p >= r->end || sh > 28) {
            r->bad = 1;
            return 0;
        }
        b = *r->p++;
        v |= (uint32_t)(b & 0x7Fu) << sh;
        if (!(b & 0x80u)) {
            return v;
        }
        sh += 7;
    }
}

static int32_t unzz(uint32_t v)
{
    return (v & 1u) ? -(int32_t)(v >> 1) - 1 : (int32_t)(v >> 1);
}

/* A point's coordinate: `a` plus the next delta of r. A tile's points lie
 * within some tiles of it (ext nodes: 127 tiles of 16384 units at most), so
 * a sum beyond COORD_MAX is a damaged payload: r->bad is set and `a` given
 * back. The plain int32 sum overflowed on such a payload (independent review
 * 261230, finding c-7); the bound also keeps the world coordinates made
 * from the result (origin + value << unit_shift) inside 32 bits. */
#define COORD_MAX (1 << 24)

static int32_t coord_step(rd_t *r, int32_t a)
{
    int64_t v = (int64_t)a + unzz(varint(r));
    if (v < -COORD_MAX || v > COORD_MAX) {
        r->bad = 1;
        return a;
    }
    return (int32_t)v;
}

/* position r at the body of shape `sid`; returns its byte length or -1 */
static int32_t shape_seek(rd_t *r, uint32_t sid)
{
    uint32_t n, i, len;
    n = varint(r);
    for (i = 0; i < n && !r->bad; i++) {
        len = varint(r);
        if (r->bad || len > (uint32_t)(r->end - r->p)) {
            return -1;
        }
        r->p += len;
    }
    n = varint(r);
    if (r->bad || sid >= n) {
        return -1;
    }
    for (i = 0;; i++) {
        len = varint(r);
        if (r->bad || len > (uint32_t)(r->end - r->p)) {
            return -1;
        }
        if (i == sid) {
            return (int32_t)len;
        }
        r->p += len;
    }
}

/* the two end points of an edge in tile-local units */
static int edge_ends(const uint8_t *g, uint32_t nn, uint32_t ne, uint32_t node,
                     const uint8_t *erec, int32_t tile_units, int32_t *ends)
{
    const uint8_t *nrec = g + C7ROUTE_TILE_HEAD + node * C7ROUTE_NODE_LEN;
    uint32_t tg = rd16(erec);
    ends[0] = rd16(nrec) & POS_MASK;
    ends[1] = rd16(nrec + 2) & POS_MASK;
    if (tg & TARGET_EXT) {
        const uint8_t *x = g + C7ROUTE_TILE_HEAD + (nn + 1u) * C7ROUTE_NODE_LEN +
                           ne * C7ROUTE_EDGE_LEN + (tg & 0x7FFFu) * C7ROUTE_EXT_LEN;
        ends[2] = (int32_t)(rd16(x + 4) & POS_MASK) + (int8_t)x[0] * tile_units;
        ends[3] = (int32_t)(rd16(x + 6) & POS_MASK) + (int8_t)x[1] * tile_units;
    } else {
        const uint8_t *t = g + C7ROUTE_TILE_HEAD + tg * C7ROUTE_NODE_LEN;
        ends[2] = rd16(t) & POS_MASK;
        ends[3] = rd16(t + 2) & POS_MASK;
    }
    return 0;
}

/* node owning edge index e (binary search on first_edge) */
static uint32_t edge_node(const uint8_t *g, uint32_t nn, uint32_t e)
{
    uint32_t lo = 0, hi = nn;
    const uint8_t *nodes = g + C7ROUTE_TILE_HEAD;
    while (lo + 1u < hi) {
        uint32_t mid = (lo + hi) >> 1;
        if (rd16(nodes + mid * C7ROUTE_NODE_LEN + 4) <= e) {
            lo = mid;
        } else {
            hi = mid;
        }
    }
    /* nodes without edges share a first_edge: take the last one at or below e */
    while (lo + 1u < nn && rd16(nodes + (lo + 1u) * C7ROUTE_NODE_LEN + 4) <= e) {
        lo++;
    }
    return lo;
}

int c7route_shape(const uint8_t *graph, uint32_t glen, const uint8_t *shape, uint32_t slen,
                  int edge, int32_t tile_units, int32_t *out, int max_pts, int *name)
{
    uint32_t nn, ne, sref, npts, i;
    const uint8_t *erec;
    int32_t ends[4], cx, cy, len;
    rd_t r;
    int rev, total;

    if (c7route_tile_check(graph, glen) != 0 || shape == NULL) {
        return C7ROUTE_ERR_DATA;
    }
    nn = rd16(graph + 2);
    ne = rd16(graph + 4);
    if (edge < 0 || (uint32_t)edge >= ne) {
        return C7ROUTE_ERR_ARGS;
    }
    erec = graph + C7ROUTE_TILE_HEAD + (nn + 1u) * C7ROUTE_NODE_LEN +
           (uint32_t)edge * C7ROUTE_EDGE_LEN;
    edge_ends(graph, nn, ne, edge_node(graph, nn, (uint32_t)edge), erec, tile_units, ends);
    sref = rd16(erec + 6);
    rev = (sref & SHAPE_REV) != 0;
    r.p = shape;
    r.end = shape + slen;
    r.bad = 0;
    len = shape_seek(&r, sref & 0x7FFFu);
    if (len < 0) {
        return C7ROUTE_ERR_DATA;
    }
    r.end = r.p + len;
    i = varint(&r);
    if (name != NULL) {
        *name = (int)i;
    }
    npts = varint(&r);
    if (r.bad || npts > 100000u) {
        return C7ROUTE_ERR_DATA;
    }
    total = (int)npts + 2;
    if (total > max_pts || out == NULL) {
        return -100 - total;
    }
    out[0] = ends[0];
    out[1] = ends[1];
    out[2 * (total - 1)] = ends[2];
    out[2 * (total - 1) + 1] = ends[3];
    /* stored from this edge's node, or (rev) from its target */
    cx = rev ? ends[2] : ends[0];
    cy = rev ? ends[3] : ends[1];
    for (i = 0; i < npts; i++) {
        int at;
        cx = coord_step(&r, cx);
        cy = coord_step(&r, cy);
        if (r.bad) {
            return C7ROUTE_ERR_DATA;
        }
        at = rev ? (int)(npts - i) : (int)(i + 1u);
        out[2 * at] = cx;
        out[2 * at + 1] = cy;
    }
    return total;
}

int c7route_snap(const uint8_t *graph, uint32_t glen, const uint8_t *shape, uint32_t slen,
                 int32_t px, int32_t py, int32_t tile_units, const uint16_t *factor,
                 uint32_t skip_attr, int32_t *out)
{
    uint32_t nn, ne, node, e, n, i, len, nshapes;
    const uint8_t *nodes, *edges;
    rd_t r;
    int64_t best = -1;
    int found = 0;

    if (c7route_tile_check(graph, glen) != 0 || shape == NULL || out == NULL) {
        return C7ROUTE_ERR_DATA;
    }
    nn = rd16(graph + 2);
    ne = rd16(graph + 4);
    nodes = graph + C7ROUTE_TILE_HEAD;
    edges = nodes + (nn + 1u) * C7ROUTE_NODE_LEN;
    /* shapes are stored in the order of the edges that own them (those
     * without SHAPE_REV), so one pass over both suffices */
    r.p = shape;
    r.end = shape + slen;
    r.bad = 0;
    n = varint(&r);
    for (i = 0; i < n && !r.bad; i++) {
        len = varint(&r);
        if (r.bad || len > (uint32_t)(r.end - r.p)) {
            return C7ROUTE_ERR_DATA;
        }
        r.p += len;
    }
    nshapes = varint(&r);
    if (r.bad) {
        return C7ROUTE_ERR_DATA;
    }
    node = 0;
    for (e = 0; e < ne; e++) {
        const uint8_t *erec = edges + e * C7ROUTE_EDGE_LEN;
        uint32_t sref = rd16(erec + 6), npts, attr = rd16(erec + 4);
        int32_t ends[4], ax, ay, bx, by;
        int64_t along = 0, total = 0, at = 0, d2best = -1;
        int32_t qx = 0, qy = 0;
        rd_t s;
        int skip;

        while (node + 1u < nn && rd16(nodes + (node + 1u) * C7ROUTE_NODE_LEN + 4) <= e) {
            node++;
        }
        if (sref & SHAPE_REV) {
            continue;
        }
        if ((sref & 0x7FFFu) >= nshapes) {
            return C7ROUTE_ERR_DATA;
        }
        len = varint(&r);
        if (r.bad || len > (uint32_t)(r.end - r.p)) {
            return C7ROUTE_ERR_DATA;
        }
        s.p = r.p;
        s.end = r.p + len;
        s.bad = 0;
        r.p += len;
        skip = (attr & skip_attr) != 0 ||
               (factor != NULL && factor[attr & (C7ROUTE_COSTS - 1)] == 0);
        if (skip) {
            continue;
        }
        edge_ends(graph, nn, ne, node, erec, tile_units, ends);
        (void)varint(&s);
        npts = varint(&s);
        if (s.bad) {
            return C7ROUTE_ERR_DATA;
        }
        ax = ends[0];
        ay = ends[1];
        for (i = 0; i <= npts; i++) {
            int64_t dx, dy, wx, wy, seg2, t_num, d2, seglen;
            int32_t cx, cy;
            if (i < npts) {
                bx = coord_step(&s, ax);
                by = coord_step(&s, ay);
                if (s.bad) {
                    return C7ROUTE_ERR_DATA;
                }
            } else {
                bx = ends[2];
                by = ends[3];
            }
            dx = (int64_t)bx - ax;
            dy = (int64_t)by - ay;
            wx = (int64_t)px - ax;
            wy = (int64_t)py - ay;
            seg2 = dx * dx + dy * dy;
            seglen = (int64_t)c7route_norm((int32_t)dx, (int32_t)dy);
            t_num = wx * dx + wy * dy;
            if (seg2 == 0 || t_num <= 0) {
                cx = ax;
                cy = ay;
                t_num = 0;
            } else if (t_num >= seg2) {
                cx = bx;
                cy = by;
                t_num = seg2;
            } else {
                cx = ax + (int32_t)(dx * t_num / seg2);
                cy = ay + (int32_t)(dy * t_num / seg2);
            }
            d2 = ((int64_t)px - cx) * ((int64_t)px - cx) + ((int64_t)py - cy) * ((int64_t)py - cy);
            if (d2best < 0 || d2 < d2best) {
                d2best = d2;
                at = total + (seg2 ? seglen * t_num / seg2 : 0);
                qx = cx;
                qy = cy;
            }
            total += seglen;
            ax = bx;
            ay = by;
        }
        along = total > 0 ? at * 65536 / total : 0;
        if (best < 0 || d2best < best) {
            best = d2best;
            out[0] = (int32_t)e;
            out[1] = (int32_t)along;
            out[2] = d2best > 0x7FFFFFFF ? 0x7FFFFFFF : (int32_t)d2best;
            out[3] = qx;
            out[4] = qy;
            found = 1;
        }
    }
    return found;
}

/* --- the found route's geometry and junctions -------------------------------- */

int c7route_bearing(int32_t dx, int32_t dy)
{
    /* atan(z) = 45 z + 15.642 z (1 - z) degrees for z in 0..1 (0.22 degrees
     * at worst), z in Q12; the octant gives the rest. North is -y. */
    int64_t ax = dx < 0 ? -(int64_t)dx : dx, ay = dy < 0 ? -(int64_t)dy : dy;
    int64_t lo = ax < ay ? ax : ay, hi = ax < ay ? ay : ax;
    int32_t z, a;
    if (hi == 0) {
        return 0;
    }
    z = (int32_t)((lo << 12) / hi);
    /* degrees * 256 */
    a = (int32_t)((45 * 256 * (int64_t)z + ((4004 * (int64_t)z * (4096 - z)) >> 12)) >> 12);
    a = (a + 128) >> 8;                    /* angle from the nearer axis, 0..45 */
    if (ax >= ay) {
        a = 90 - a;                        /* from the y axis */
    }
    /* a: angle from north or south towards east or west */
    if (dy <= 0) {
        a = dx >= 0 ? a : 360 - a;         /* north half */
    } else {
        a = dx >= 0 ? 180 - a : 180 + a;   /* south half */
    }
    return a >= 360 ? a - 360 : a;
}

static int turn_deg(int from, int to)
{
    int d = to - from;
    while (d > 180) {
        d -= 360;
    }
    while (d <= -180) {
        d += 360;
    }
    return d;
}

/* Bearing over the first `reach` units of a polyline of n world points
 * (step +2 forwards from p, -2 backwards): from its first point to the
 * point `reach` along it, or to its end when it is shorter. -1: no length. */
static int reach_bearing(const int32_t *p, int n, int step, int32_t reach)
{
    int64_t acc = 0;
    int32_t x0 = p[0], y0 = p[1], x = x0, y = y0;
    int i;
    for (i = 1; i < n; i++) {
        int32_t nx = p[i * step], ny = p[i * step + 1];
        int64_t seg = c7route_norm(nx - x, ny - y);
        if (seg > 0 && acc + seg >= reach) {
            int64_t t = reach - acc;
            x += (int32_t)(((int64_t)(nx - x) * t) / seg);
            y += (int32_t)(((int64_t)(ny - y) * t) / seg);
            acc = reach;
            break;
        }
        acc += seg;
        x = nx;
        y = ny;
    }
    if (x == x0 && y == y0) {
        return -1;
    }
    return c7route_bearing(x - x0, y - y0);
}

#define SHAPE_IDX_STEP 16
#define SHAPE_IDX_N 160

typedef struct {
    const uint8_t *shapes;         /* first shape's length varint */
    const uint8_t *end;
    uint32_t nshapes;
    uint32_t off[SHAPE_IDX_N];     /* offset of every SHAPE_IDX_STEP-th shape */
    uint32_t have;                 /* index entries filled */
} shape_idx_t;

static int shape_idx_init(shape_idx_t *x, const uint8_t *shape, uint32_t slen)
{
    rd_t r;
    uint32_t n, i, len;
    r.p = shape;
    r.end = shape + slen;
    r.bad = 0;
    n = varint(&r);
    for (i = 0; i < n && !r.bad; i++) {
        len = varint(&r);
        if (r.bad || len > (uint32_t)(r.end - r.p)) {
            return C7ROUTE_ERR_DATA;
        }
        r.p += len;
    }
    x->nshapes = varint(&r);
    if (r.bad) {
        return C7ROUTE_ERR_DATA;
    }
    x->shapes = r.p;
    x->end = shape + slen;
    x->off[0] = 0;
    x->have = 1;
    return 0;
}

/* r at the body of shape sid (after its length); the body's length or -1 */
static int32_t shape_at(shape_idx_t *x, uint32_t sid, rd_t *r)
{
    uint32_t slot, i, len;
    if (sid >= x->nshapes) {
        return -1;
    }
    slot = sid / SHAPE_IDX_STEP;
    if (slot >= SHAPE_IDX_N) {
        slot = SHAPE_IDX_N - 1;
    }
    r->end = x->end;
    r->bad = 0;
    /* fill the index up to the slot wanted */
    while (x->have <= slot) {
        r->p = x->shapes + x->off[x->have - 1];
        for (i = 0; i < SHAPE_IDX_STEP; i++) {
            len = varint(r);
            if (r->bad || len > (uint32_t)(r->end - r->p)) {
                return -1;
            }
            r->p += len;
        }
        x->off[x->have] = (uint32_t)(r->p - x->shapes);
        x->have++;
    }
    r->p = x->shapes + x->off[slot];
    for (i = slot * SHAPE_IDX_STEP;; i++) {
        len = varint(r);
        if (r->bad || len > (uint32_t)(r->end - r->p)) {
            return -1;
        }
        if (i == sid) {
            return (int32_t)len;
        }
        r->p += len;
    }
}

/* The polyline of edge e from its node, as world points in out (at most
 * max_pts; more are an error: -100 - needed). Returns the points. */
static int edge_world(const uint8_t *g, uint32_t nn, uint32_t ne, uint32_t node, uint32_t e,
                      shape_idx_t *x, int32_t ox, int32_t oy, int us, int32_t tile_units,
                      int32_t *out, int max_pts, int *name)
{
    const uint8_t *erec = g + C7ROUTE_TILE_HEAD + (nn + 1u) * C7ROUTE_NODE_LEN +
                          e * C7ROUTE_EDGE_LEN;
    uint32_t sref = rd16(erec + 6), npts, i;
    int32_t ends[4], cx, cy, len;
    int rev = (sref & SHAPE_REV) != 0, total;
    rd_t r;
    edge_ends(g, nn, ne, node, erec, tile_units, ends);
    len = shape_at(x, sref & 0x7FFFu, &r);
    if (len < 0) {
        return C7ROUTE_ERR_DATA;
    }
    r.end = r.p + len;
    i = varint(&r);
    if (name != NULL) {
        *name = (int)i;
    }
    npts = varint(&r);
    if (r.bad || npts > 100000u) {
        return C7ROUTE_ERR_DATA;
    }
    total = (int)npts + 2;
    if (total > max_pts) {
        return -100 - total;
    }
    out[0] = ox + (int32_t)((uint32_t)ends[0] << us);
    out[1] = oy + (int32_t)((uint32_t)ends[1] << us);
    out[2 * (total - 1)] = ox + ends[2] * (1 << us);
    out[2 * (total - 1) + 1] = oy + ends[3] * (1 << us);
    cx = rev ? ends[2] : ends[0];
    cy = rev ? ends[3] : ends[1];
    for (i = 0; i < npts; i++) {
        int at;
        cx = coord_step(&r, cx);
        cy = coord_step(&r, cy);
        if (r.bad) {
            return C7ROUTE_ERR_DATA;
        }
        at = rev ? (int)(npts - i) : (int)(i + 1u);
        out[2 * at] = ox + cx * (1 << us);
        out[2 * at + 1] = oy + cy * (1 << us);
    }
    return total;
}

#define TRACE_SCRATCH 64       /* points of another exit read for its direction */

int c7route_trace(const uint8_t *graph, uint32_t glen, const uint8_t *shape, uint32_t slen,
                  const int32_t *path, int npath, int i0, int32_t ox, int32_t oy,
                  int unit_shift, int32_t tile_units, const uint16_t *factor, int32_t reach,
                  int32_t *pts, int max_pts, int *npts, int32_t *recs, int max_recs)
{
    shape_idx_t idx;
    uint32_t nn, ne;
    const uint8_t *nodes, *edges, *xbase;
    int32_t tx, ty, scratch[2 * TRACE_SCRATCH];
    int i, done = 0, np;

    if (path == NULL || pts == NULL || recs == NULL || npts == NULL || i0 < 0 || i0 >= npath ||
        unit_shift < 0 || unit_shift > 8 || reach <= 0) {
        return C7ROUTE_ERR_ARGS;
    }
    if (c7route_tile_check(graph, glen) != 0 || shape == NULL ||
        shape_idx_init(&idx, shape, slen) != 0) {
        return C7ROUTE_ERR_DATA;
    }
    np = *npts;
    if (np < 1 || np > max_pts || max_recs < npath) {
        return C7ROUTE_ERR_ARGS;
    }
    nn = rd16(graph + 2);
    ne = rd16(graph + 4);
    nodes = graph + C7ROUTE_TILE_HEAD;
    edges = nodes + (nn + 1u) * C7ROUTE_NODE_LEN;
    xbase = edges + ne * C7ROUTE_EDGE_LEN;
    tx = path[4 * i0];
    ty = path[4 * i0 + 1];
    for (i = i0; i < npath; i++) {
        const int32_t *q = path + 4 * i;
        const uint8_t *nrec, *erec;
        uint32_t node, e0, e1, e, j, attr, cls;
        int32_t *rec = recs + C7ROUTE_TREC * i;
        int k, n, name = 0, b_in, b_out, other = 0, leave = 0;
        int best_dev = C7ROUTE_NO_ANGLE, best_side = C7ROUTE_NO_ANGLE;
        int on_drive;

        if (q[0] != tx || q[1] != ty) {
            break;
        }
        node = (uint32_t)q[2];
        k = q[3];
        if (node >= nn) {
            return C7ROUTE_ERR_DATA;
        }
        nrec = nodes + node * C7ROUTE_NODE_LEN;
        e0 = rd16(nrec + 4);
        e1 = rd16(nrec + C7ROUTE_NODE_LEN + 4);
        rec[0] = (int16_t)rd16(nrec + 6);
        rec[4] = np - 1;
        if (k < 0) {
            rec[1] = -1;
            rec[2] = rec[3] = rec[6] = rec[9] = 0;
            rec[5] = rec[7] = rec[8] = C7ROUTE_NO_ANGLE;
            done++;
            break;
        }
        e = e0 + (uint32_t)k;
        if (e >= e1) {
            return C7ROUTE_ERR_DATA;
        }
        erec = edges + e * C7ROUTE_EDGE_LEN;
        attr = rd16(erec + 4);
        cls = attr & 15u;
        /* the edge taken, straight into pts after the node's own point */
        n = edge_world(graph, nn, ne, node, e, &idx, ox, oy, unit_shift, tile_units,
                       pts + 2 * (np - 1), max_pts - (np - 1), &name);
        if (n == C7ROUTE_ERR_DATA) {
            return n;
        }
        if (n < 0) {
            break;                         /* no room: the caller grows pts */
        }
        b_in = np >= 2 ? reach_bearing(pts + 2 * (np - 1), np, -2, reach) : -1;
        if (b_in >= 0) {
            b_in = b_in >= 180 ? b_in - 180 : b_in + 180;    /* the way in, as travelled */
        }
        b_out = reach_bearing(pts + 2 * (np - 1), n, 2, reach);
        /* on a driveway (going onto one, or coming off one) other
         * driveways count as exits */
        on_drive = cls == C7ROUTE_CLS_SERVICE ||
                   (i > 0 && (rec[1 - C7ROUTE_TREC] & 15) == C7ROUTE_CLS_SERVICE);
        if (!(attr & C7ROUTE_A_ROUNDABOUT) && cls < C7ROUTE_CLS_PUSH) {
            leave++;
        }
        for (j = e0; j < e1; j++) {
            const uint8_t *orec = edges + j * C7ROUTE_EDGE_LEN;
            uint32_t oattr = rd16(orec + 4), ocls = oattr & 15u, tg = rd16(orec);
            int m, b, d;
            if (j == e || !(oattr & C7ROUTE_A_FWD) || ocls >= C7ROUTE_CLS_PUSH) {
                continue;
            }
            if (factor != NULL && factor[oattr & (C7ROUTE_COSTS - 1)] == 0) {
                continue;
            }
            if (i > 0) {
                /* the way back: the edge to the node the route came from */
                const int32_t *pq = q - 4;
                if (tg & TARGET_EXT) {
                    const uint8_t *x = xbase + (tg & 0x7FFFu) * C7ROUTE_EXT_LEN;
                    if (tx + (int8_t)x[0] == pq[0] && ty + (int8_t)x[1] == pq[1] &&
                        (int32_t)rd16(x + 2) == pq[2]) {
                        continue;
                    }
                } else if (pq[0] == tx && pq[1] == ty && (int32_t)tg == pq[2]) {
                    continue;
                }
            }
            if (ocls == C7ROUTE_CLS_SERVICE && !on_drive) {
                continue;
            }
            if (!(oattr & C7ROUTE_A_ROUNDABOUT)) {
                leave++;
            }
            other++;
            m = edge_world(graph, nn, ne, node, j, &idx, ox, oy, unit_shift, tile_units,
                           scratch, TRACE_SCRATCH, NULL);
            if (m == C7ROUTE_ERR_DATA) {
                return m;
            }
            if (m < 0) {
                /* a long shape: its two ends give the direction */
                int32_t ends[4];
                edge_ends(graph, nn, ne, node, orec, tile_units, ends);
                scratch[0] = ox + ends[0] * (1 << unit_shift);
                scratch[1] = oy + ends[1] * (1 << unit_shift);
                scratch[2] = ox + ends[2] * (1 << unit_shift);
                scratch[3] = oy + ends[3] * (1 << unit_shift);
                m = 2;
            }
            b = reach_bearing(scratch, m, 2, reach);
            if (b < 0) {
                continue;
            }
            if (b_in >= 0) {
                d = turn_deg(b_in, b);
                if (best_dev == C7ROUTE_NO_ANGLE || (d < 0 ? -d : d) <
                    (best_dev < 0 ? -best_dev : best_dev)) {
                    best_dev = d;
                }
            }
            if (b_out >= 0) {
                d = turn_deg(b_out, b);
                if (best_side == C7ROUTE_NO_ANGLE || (d < 0 ? -d : d) <
                    (best_side < 0 ? -best_side : best_side)) {
                    best_side = d;
                }
            }
        }
        rec[1] = (int32_t)attr;
        rec[2] = rd16(erec + 2);
        rec[3] = name;
        rec[5] = (b_in >= 0 && b_out >= 0) ? turn_deg(b_in, b_out) : C7ROUTE_NO_ANGLE;
        rec[6] = other;
        rec[7] = best_dev;
        rec[8] = best_side;
        rec[9] = leave;
        np += n - 1;
        done++;
    }
    *npts = np;
    return done;
}

int c7route_name(const uint8_t *shape, uint32_t slen, int index, uint32_t *off, uint32_t *len)
{
    rd_t r;
    uint32_t n, i, ln;
    if (shape == NULL || off == NULL || len == NULL || index < 1) {
        return C7ROUTE_ERR_ARGS;
    }
    r.p = shape;
    r.end = shape + slen;
    r.bad = 0;
    n = varint(&r);
    if (r.bad || (uint32_t)index > n) {
        return C7ROUTE_ERR_ARGS;
    }
    for (i = 1;; i++) {
        ln = varint(&r);
        if (r.bad || ln > (uint32_t)(r.end - r.p)) {
            return C7ROUTE_ERR_DATA;
        }
        if (i == (uint32_t)index) {
            *off = (uint32_t)(r.p - shape);
            *len = ln;
            return 0;
        }
        r.p += ln;
    }
}
