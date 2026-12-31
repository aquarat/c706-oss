/*
 * c7map: region pack tile renderer (see c7map.h, docs/design/maps.md).
 *
 * Written for this project. The approach (class styling resolved at build
 * time, even-odd area fill, linearised projection per tile) follows what
 * c606-oss mapview.c learned with Mapsforge data, but no code is copied.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include "c7map.h"

#include <string.h>

/* The context of the plain calls (c7map_render, c7map_polyline): one
 * caller at a time (the UI task). Other callers, such as the core-0 raster
 * worker, bring their own c7map_ctx_t. */
static C7MAP_BUF_ATTR c7map_ctx_t s_ctx;

const c7map_stats_t *c7map_last_stats(void) { return &s_ctx.stats; }

const c7map_stats_t *c7map_ctx_stats(const c7map_ctx_t *ctx) { return &ctx->stats; }

void c7map_ctx_init(c7map_ctx_t *ctx)
{
    memset(&ctx->stats, 0, sizeof ctx->stats);
    ctx->cancel = NULL;
}

static inline int cancelled(const c7map_ctx_t *ctx)
{
    return ctx->cancel != NULL && *ctx->cancel != 0;
}

/* ---- payload decoding ------------------------------------------------- */

static int rd_varint(const uint8_t **pp, const uint8_t *end, uint32_t *out)
{
    const uint8_t *p = *pp;
    uint32_t v = 0;
    int sh = 0;
    while (p < end) {
        uint8_t b = *p++;
        v |= (uint32_t)(b & 0x7F) << sh;
        if (!(b & 0x80)) {
            *pp = p;
            *out = v;
            return 0;
        }
        sh += 7;
        if (sh > 28) return -1;
    }
    return -1;
}

static inline int32_t unzz(uint32_t u) { return (int32_t)(u >> 1) ^ -(int32_t)(u & 1); }

typedef c7map_cursor_t cursor_t;

typedef struct {
    uint8_t cls, kind;
    uint32_t nfeat;
    const uint8_t *body, *bend;
} group_t;

/* Read the group header at the cursor without consuming it.
 * 0 = ok (*next = the following group), 1 = no more groups, -1 = malformed. */
static int peek_group(const cursor_t *c, group_t *g, const uint8_t **next)
{
    if (!c->left) return 1;
    const uint8_t *p = c->p;
    uint32_t nb;
    if (c->end - p < 2) return -1;
    g->cls = p[0];
    g->kind = p[1];
    p += 2;
    if (rd_varint(&p, c->end, &g->nfeat) || rd_varint(&p, c->end, &nb)) return -1;
    if ((uint32_t)(c->end - p) < nb) return -1;
    g->body = p;
    g->bend = p + nb;
    *next = g->bend;
    return 0;
}

/* ---- transforms -------------------------------------------------------- */

typedef c7map_xform_t xform_t;

static void xf_init(xform_t *t, int32_t ox8, int32_t oy8, int32_t scale_q16, int c, int s)
{
    t->c = c;
    t->s = s;
    t->scale = scale_q16;
    t->ox8 = ox8;
    t->oy8 = oy8;
}

/* scale * r >> 22 with a 32x32 -> 64 multiply when r fits in 32 bits (it does
 * for real tile coordinates); 64-bit multiplies are library calls on the S3. */
static inline int64_t xf_scale(int64_t r, int32_t scale)
{
    if (r >= INT32_MIN && r <= INT32_MAX) return ((int64_t)(int32_t)r * scale) >> 22;
    return (r * scale) >> 22;
}

/* Tile units -> screen Q8 (int64 so callers can clip before narrowing).
 * Same value as (c*scale*u - s*scale*v) >> 22: the rotation is applied first. */
static inline void xf_apply(const xform_t *t, int32_t u, int32_t v, int64_t *x, int64_t *y)
{
    int64_t ru = (int64_t)t->c * u - (int64_t)t->s * v;
    int64_t rv = (int64_t)t->s * u + (int64_t)t->c * v;
    *x = t->ox8 + xf_scale(ru, t->scale);
    *y = t->oy8 + xf_scale(rv, t->scale);
}

static inline int32_t clampq8(int64_t v)
{
    const int64_t lim = (int64_t)1 << 30;
    return (int32_t)(v < -lim ? -lim : v > lim ? lim : v);
}

/* ---- clipped polyline runs (Q8 coordinates) ----------------------------- */

typedef struct {
    c7_surface_t *s;
    int32_t *buf;                 /* the context's point buffer */
    int n;
    int64_t bx0, by0, bx1, by1;   /* clip box grown by the line width, Q8 */
    int64_t px, py;
    int have_prev, prev_in;
    uint16_t col;
    int32_t w8;
    uint32_t drawn;
} run_t;

static void run_init(run_t *r, c7map_ctx_t *ctx, c7_surface_t *s, uint16_t col, int32_t w8)
{
    int64_t g = (int64_t)w8 + 3 * C7_FX_ONE;
    r->s = s;
    r->buf = ctx->buf;
    r->n = 0;
    r->bx0 = ((int64_t)s->cx0 << 8) - g;
    r->by0 = ((int64_t)s->cy0 << 8) - g;
    r->bx1 = ((int64_t)s->cx1 << 8) + g;
    r->by1 = ((int64_t)s->cy1 << 8) + g;
    r->have_prev = 0;
    r->prev_in = 0;
    r->col = col;
    r->w8 = w8;
    r->drawn = 0;
}

static void run_flush(run_t *r)
{
    if (r->n >= 2) {
        if (r->w8 <= C7MAP_THIN_W8) {
            /* Hairlines: sub-pixel 1 px Wu polyline, several times cheaper
             * than the coverage rasteriser. */
#if C7MAP_HAIRLINE_SNAP
            for (int i = 0; i < 2 * r->n; i++) r->buf[i] = ((r->buf[i] + 128) >> 8) * 256;
#endif
            c7_hairline_fx(r->s, r->buf, r->n, r->col);
        } else {
            c7_polyline_fx(r->s, r->buf, r->n, r->col, r->w8, 0);
        }
        r->drawn++;
    }
    r->n = 0;
}

/* Append a point (inside the run box); points closer than 1/4 px to the
 * previous one are dropped unless `force`. */
static void run_push(run_t *r, int64_t x, int64_t y, int force)
{
    if (r->n > 0) {
        int64_t dx = x - r->buf[2 * r->n - 2], dy = y - r->buf[2 * r->n - 1];
        int64_t m = (dx < 0 ? -dx : dx) + (dy < 0 ? -dy : dy);
        if (m == 0 || (m < C7_FX_ONE / 4 && !force)) return;
    }
    if (r->n == C7MAP_MAXPTS) {
        int32_t lx = r->buf[2 * r->n - 2], ly = r->buf[2 * r->n - 1];
        run_flush(r);
        r->buf[0] = lx;
        r->buf[1] = ly;
        r->n = 1;
    }
    r->buf[2 * r->n] = (int32_t)x;
    r->buf[2 * r->n + 1] = (int32_t)y;
    r->n++;
}

static inline int run_inside(const run_t *r, int64_t x, int64_t y)
{
    return x >= r->bx0 && x < r->bx1 && y >= r->by0 && y < r->by1;
}

/* d * t / 2^30 for |t| <= 2^30, truncated toward zero, without overflow. */
static int64_t mul_q30(int64_t d, int64_t t)
{
    int neg = (d < 0) != (t < 0);
    uint64_t ud = (uint64_t)(d < 0 ? -d : d), ut = (uint64_t)(t < 0 ? -t : t);
    uint64_t v;
    if (ud < ((uint64_t)1 << 33)) {
        v = (ud * ut) >> 30;
    } else {
        v = (ud >> 30) * ut + (((ud & (((uint64_t)1 << 30) - 1)) * ut) >> 30);
    }
    return neg ? -(int64_t)v : (int64_t)v;
}

/* Liang-Barsky clip of a -> b to the run box; 0 if nothing is visible.
 * Integer only (no soft floating point on the S3): the parameters t are Q30
 * fractions, so the clipped end points are within one 1/256 px of exact for
 * segments up to 2^30 / 256 px long, and the run box lies 3 px outside the
 * clip in any case. */
static int run_clip(const run_t *r, int64_t ax, int64_t ay, int64_t bx, int64_t by,
                    int64_t *cx0, int64_t *cy0, int64_t *cx1, int64_t *cy1)
{
    const int64_t one = (int64_t)1 << 30;
    int64_t dx = bx - ax, dy = by - ay;
    int64_t t0 = 0, t1 = one;
    int64_t p[4] = { -dx, dx, -dy, dy };
    int64_t q[4] = { ax - r->bx0, r->bx1 - 1 - ax, ay - r->by0, r->by1 - 1 - ay };
    for (int i = 0; i < 4; i++) {
        int64_t pi = p[i], qi = q[i];
        if (pi == 0) {
            if (qi < 0) return 0;
            continue;
        }
        /* t = qi / pi in Q30, saturated outside [-1, 2] (only its order
         * relative to [0, 1] matters there). */
        int64_t ap = pi < 0 ? -pi : pi, aq = qi < 0 ? -qi : qi;
        int64_t t;
        if (aq > 2 * ap) {
            t = ((qi < 0) != (pi < 0)) ? -2 * one : 2 * one;
        } else {
            int sh = 0;
            while ((ap >> sh) >= ((int64_t)1 << 31)) sh++;
            t = ((qi >> sh) * one) / (pi >> sh);
        }
        if (pi < 0) {
            if (t > t1) return 0;
            if (t > t0) t0 = t;
        } else {
            if (t < t0) return 0;
            if (t < t1) t1 = t;
        }
    }
    *cx0 = t0 > 0 ? ax + mul_q30(dx, t0) : ax;
    *cy0 = t0 > 0 ? ay + mul_q30(dy, t0) : ay;
    *cx1 = t1 < one ? ax + mul_q30(dx, t1) : bx;
    *cy1 = t1 < one ? ay + mul_q30(dy, t1) : by;
    return 1;
}

static void run_point(run_t *r, int64_t x, int64_t y, int last)
{
    int cin = run_inside(r, x, y);
    if (!r->have_prev) {
        r->have_prev = 1;
        if (cin) run_push(r, x, y, 1);
    } else if (r->prev_in && cin) {
        run_push(r, x, y, last);
    } else {
        int64_t ax, ay, bx, by;
        if (run_clip(r, r->px, r->py, x, y, &ax, &ay, &bx, &by)) {
            if (!r->prev_in) {
                run_flush(r);
                run_push(r, ax, ay, 1);
            }
            run_push(r, bx, by, 1);
            if (!cin) run_flush(r);
        } else {
            run_flush(r);
        }
    }
    r->px = x;
    r->py = y;
    r->prev_in = cin;
}

static void run_end(run_t *r)
{
    run_flush(r);
    r->have_prev = 0;
}

/* ---- groups ------------------------------------------------------------ */

/* 0 = done, -1 = malformed, 1 = cancelled */
static int draw_lines(c7map_ctx_t *ctx, c7_surface_t *s, const group_t *g, const xform_t *xf,
                      uint16_t col, int32_t w8)
{
    const uint8_t *p = g->body;
    int32_t cx = 0, cy = 0;
    run_t r;
    run_init(&r, ctx, s, col, w8);
    for (uint32_t f = 0; f < g->nfeat; f++) {
        uint32_t n, ux, uy;
        if (cancelled(ctx)) {
            run_end(&r);
            return 1;
        }
        if (rd_varint(&p, g->bend, &n)) return -1;
        for (uint32_t i = 0; i < n; i++) {
            if (rd_varint(&p, g->bend, &ux) || rd_varint(&p, g->bend, &uy)) return -1;
            cx += unzz(ux);
            cy += unzz(uy);
            int64_t x, y;
            xf_apply(xf, cx, cy, &x, &y);
            run_point(&r, x, y, i + 1 == n);
        }
        ctx->stats.points += n;
        run_end(&r);
        ctx->stats.features++;
    }
    ctx->stats.lines_drawn += r.drawn;
    return 0;
}

static int draw_areas(c7map_ctx_t *ctx, c7_surface_t *s, const group_t *g, const xform_t *xf,
                      uint16_t col)
{
    int32_t *buf = ctx->buf;
    const uint8_t *p = g->body;
    int32_t cx = 0, cy = 0;
    const int64_t clx0 = (int64_t)s->cx0 << 8, cly0 = (int64_t)s->cy0 << 8;
    const int64_t clx1 = (int64_t)s->cx1 << 8, cly1 = (int64_t)s->cy1 << 8;
    for (uint32_t f = 0; f < g->nfeat; f++) {
        uint32_t nr;
        int n = 0, over = 0;
        int64_t x0 = INT64_MAX, y0 = INT64_MAX, x1 = INT64_MIN, y1 = INT64_MIN;
        if (cancelled(ctx)) return 1;
        if (rd_varint(&p, g->bend, &nr)) return -1;
        for (uint32_t ri = 0; ri < nr; ri++) {
            uint32_t np, ux, uy;
            int start = n;
            if (rd_varint(&p, g->bend, &np)) return -1;
            for (uint32_t i = 0; i < np; i++) {
                if (rd_varint(&p, g->bend, &ux) || rd_varint(&p, g->bend, &uy)) return -1;
                cx += unzz(ux);
                cy += unzz(uy);
                int64_t x, y;
                xf_apply(xf, cx, cy, &x, &y);
                if (x < x0) x0 = x;
                if (x > x1) x1 = x;
                if (y < y0) y0 = y;
                if (y > y1) y1 = y;
                if (n < C7MAP_MAXPTS) {
                    buf[2 * n] = clampq8(x);
                    buf[2 * n + 1] = clampq8(y);
                    n++;
                } else {
                    over = 1;
                }
            }
            ctx->stats.points += np;
            if (!np || over) continue;
            /* Rings after the first are holes: close each and return to the
             * outer ring's first point. The bridge edges come in coincident
             * pairs, which cancel under the even-odd rule. */
            if (ri == 0 && nr > 1) {
                if (n + 1 > C7MAP_MAXPTS) { over = 1; continue; }
                buf[2 * n] = buf[0];
                buf[2 * n + 1] = buf[1];
                n++;
            } else if (ri > 0) {
                if (n + 2 > C7MAP_MAXPTS) { over = 1; continue; }
                buf[2 * n] = buf[2 * start];
                buf[2 * n + 1] = buf[2 * start + 1];
                buf[2 * n + 2] = buf[0];
                buf[2 * n + 3] = buf[1];
                n += 2;
            }
        }
        ctx->stats.features++;
        if (over) {
            ctx->stats.errors++;
            continue;
        }
        if (n < 3 || x1 < clx0 || x0 >= clx1 || y1 < cly0 || y0 >= cly1) {
            ctx->stats.culled++;
            continue;
        }
        c7_fill_poly_fx(s, buf, n, col);
        ctx->stats.polys_drawn++;
    }
    return 0;
}

static inline uint16_t rd16(const uint8_t *p) { return (uint16_t)(p[0] | (p[1] << 8)); }

int c7map_render_ctx(c7map_ctx_t *ctx, c7_surface_t *s, const uint8_t *const *tiles,
                     const uint32_t *lens, const int32_t *origins8, int ntiles,
                     const uint8_t *style, int nstyle, int32_t scale_q16, int cos_q14,
                     int sin_q14)
{
    cursor_t *cur = ctx->cur;
    xform_t *xf = ctx->xf;
    int err = 0, stop = 0;

    memset(&ctx->stats, 0, sizeof ctx->stats);
    if (!s || ntiles < 0 || ntiles > C7MAP_MAXTILES || nstyle < 0 || nstyle > 256 ||
        (nstyle && !style) || (ntiles && (!tiles || !lens || !origins8)))
        return C7MAP_ERR_ARGS;
    if (s->cx0 >= s->cx1 || s->cy0 >= s->cy1) return 0;
    for (int t = 0; t < ntiles; t++) {
        const uint8_t *p = tiles[t];
        const uint8_t *end = p ? p + lens[t] : p;
        uint32_t ng = 0;
        cur[t].p = p;
        cur[t].left = 0;
        cur[t].end = end;
        xf_init(&xf[t], origins8[2 * t], origins8[2 * t + 1], scale_q16, cos_q14, sin_q14);
        if (!p || !lens[t]) continue;
        if (p[0] != 1) { err = 1; continue; }
        p++;
        if (rd_varint(&p, end, &ng)) { err = 1; continue; }
        cur[t].p = p;
        cur[t].left = ng;
    }
    for (int c = 0; c < nstyle && !stop; c++) {
        const uint8_t *st = style + C7MAP_STYLE_LEN * c;
        int32_t w8 = (int32_t)st[4] << 5;
        /* casing pass for a run of consecutive classes with casings */
        if (st[5] && (c == 0 || !style[C7MAP_STYLE_LEN * (c - 1) + 5])) {
            int e = c;
            while (e + 1 < nstyle && style[C7MAP_STYLE_LEN * (e + 1) + 5]) e++;
            for (int t = 0; t < ntiles && !stop; t++) {
                cursor_t k = cur[t];
                group_t g;
                const uint8_t *next;
                int rc;
                while ((rc = peek_group(&k, &g, &next)) == 0 && g.cls <= e) {
                    if (g.cls >= c && g.kind == C7MAP_KIND_LINE) {
                        const uint8_t *gs = style + C7MAP_STYLE_LEN * g.cls;
                        if (gs[4] && gs[5]) {
                            int d = draw_lines(ctx, s, &g, &xf[t], rd16(gs + 2),
                                               (int32_t)gs[5] << 5);
                            if (d < 0) err = 1;
                            if (d > 0) { stop = 1; break; }
                        }
                    }
                    k.p = next;
                    k.left--;
                }
                if (rc < 0) err = 1;
            }
        }
        for (int t = 0; t < ntiles && !stop; t++) {
            group_t g;
            const uint8_t *next;
            int rc;
            while ((rc = peek_group(&cur[t], &g, &next)) == 0 && g.cls <= c) {
                if (g.cls == c && w8) {
                    int d = 0;
                    ctx->stats.groups++;
                    if (g.kind == C7MAP_KIND_LINE) {
                        d = draw_lines(ctx, s, &g, &xf[t], rd16(st), w8);
                    } else if (g.kind == C7MAP_KIND_AREA) {
                        d = draw_areas(ctx, s, &g, &xf[t], rd16(st));
                    }
                    if (d < 0) err = 1;
                    if (d > 0) { stop = 1; break; }
                }
                cur[t].p = next;
                cur[t].left--;
            }
            if (rc < 0) {
                err = 1;
                cur[t].left = 0;
            }
        }
    }
    if (stop) return C7MAP_ERR_CANCEL;
    if (err) {
        ctx->stats.errors++;
        return C7MAP_ERR_DATA;
    }
    return (int)ctx->stats.features;
}

int c7map_render(c7_surface_t *s, const uint8_t *const *tiles, const uint32_t *lens,
                 const int32_t *origins8, int ntiles, const uint8_t *style, int nstyle,
                 int32_t scale_q16, int cos_q14, int sin_q14)
{
    return c7map_render_ctx(&s_ctx, s, tiles, lens, origins8, ntiles, style, nstyle, scale_q16,
                            cos_q14, sin_q14);
}

int c7map_polyline_ctx(c7map_ctx_t *ctx, c7_surface_t *s, const int32_t *pts, int n,
                       int32_t cx, int32_t cy, int32_t ox8, int32_t oy8, int32_t k_q24,
                       int cos_q14, int sin_q14, uint16_t colour, int32_t width8)
{
    run_t r;
    if (!s || !pts || n < 2 || width8 < 1) return 0;
    if (s->cx0 >= s->cx1 || s->cy0 >= s->cy1) return 0;
    run_init(&r, ctx, s, colour, width8);
    for (int i = 0; i < n; i++) {
        int64_t dx = (int64_t)pts[2 * i] - cx;
        int64_t dy = (int64_t)pts[2 * i + 1] - cy;
        int64_t rx = ((int64_t)cos_q14 * dx - (int64_t)sin_q14 * dy) >> 14;
        int64_t ry = ((int64_t)sin_q14 * dx + (int64_t)cos_q14 * dy) >> 14;
        /* rx < 2^31 and k_q24 < 2^25 for zooms <= 22: the product fits. */
        int64_t x = ox8 + ((rx * k_q24) >> 16);
        int64_t y = oy8 + ((ry * k_q24) >> 16);
        run_point(&r, x, y, i + 1 == n);
    }
    run_end(&r);
    return (int)r.drawn;
}

int c7map_polyline(c7_surface_t *s, const int32_t *pts, int n, int32_t cx, int32_t cy,
                   int32_t ox8, int32_t oy8, int32_t k_q24, int cos_q14, int sin_q14,
                   uint16_t colour, int32_t width8)
{
    return c7map_polyline_ctx(&s_ctx, s, pts, n, cx, cy, ox8, oy8, k_q24, cos_q14, sin_q14,
                              colour, width8);
}

/* ---- labels (docs/design/map-labels.md) -------------------------------- */

int c7map_labels(const uint8_t *tile, uint32_t len, int32_t ox8, int32_t oy8,
                 int32_t scale_q16, int cos_q14, int sin_q14, int zoom,
                 int32_t x0, int32_t y0, int32_t x1, int32_t y1, int tag,
                 int32_t *out, int maxn)
{
    const uint8_t *p, *end, *body = NULL, *bend = NULL;
    uint32_t ng, nlab = 0;
    xform_t xf;
    int n = 0;

    if (maxn < 0 || (maxn && !out)) return C7MAP_ERR_ARGS;
    if (!tile || !len) return 0;
    p = tile;
    end = tile + len;
    if (p[0] != 1) return C7MAP_ERR_DATA;
    p++;
    if (rd_varint(&p, end, &ng)) return C7MAP_ERR_DATA;
    /* the label group is the last one; skip the geometry groups by length */
    while (ng--) {
        uint32_t nf, nb;
        uint8_t cls, kind;
        if (end - p < 2) return C7MAP_ERR_DATA;
        cls = p[0];
        kind = p[1];
        p += 2;
        if (rd_varint(&p, end, &nf) || rd_varint(&p, end, &nb)) return C7MAP_ERR_DATA;
        if ((uint32_t)(end - p) < nb) return C7MAP_ERR_DATA;
        if (cls == C7MAP_LABEL_CLASS && kind == C7MAP_KIND_LABEL) {
            body = p;
            bend = p + nb;
            nlab = nf;
        }
        p += nb;
    }
    if (!body) return 0;
    if (body >= bend || body[0] != C7MAP_LABEL_VERSION) return 0;   /* unknown version: none */
    xf_init(&xf, ox8, oy8, scale_q16, cos_q14, sin_q14);
    p = body + 1;
    {
        int32_t cx = 0, cy = 0;
        while (nlab--) {
            uint32_t key, dx, dy, v = 0, sl;
            uint8_t cls, zf, prio;
            int64_t sx, sy;
            if (bend - p < 3) return C7MAP_ERR_DATA;
            cls = p[0];
            zf = p[1];
            prio = p[2];
            p += 3;
            if (zf & 0xE0) return n;           /* reserved flags: a newer layout, stop */
            if (rd_varint(&p, bend, &key) || rd_varint(&p, bend, &dx) ||
                rd_varint(&p, bend, &dy)) return C7MAP_ERR_DATA;
            cx += unzz(dx);
            cy += unzz(dy);
            if ((zf & 0x10) && rd_varint(&p, bend, &v)) return C7MAP_ERR_DATA;
            if (rd_varint(&p, bend, &sl) || (uint32_t)(bend - p) < sl) return C7MAP_ERR_DATA;
            {
                const uint8_t *s = p;
                p += sl;
                if ((zf & 15) + 6 > zoom) continue;
                xf_apply(&xf, cx, cy, &sx, &sy);
                sx = (sx + 128) >> 8;
                sy = (sy + 128) >> 8;
                if (sx < x0 || sx >= x1 || sy < y0 || sy >= y1) continue;
                if (n >= maxn) return n;
                out[0] = (int32_t)sx;
                out[1] = (int32_t)sy;
                out[2] = cls;
                out[3] = prio;
                out[4] = (int32_t)key;
                out[5] = (zf & 0x10) ? unzz(v) : C7MAP_NO_VALUE;
                out[6] = tag;
                out[7] = (int32_t)(s - tile);
                out[8] = (int32_t)sl;
                out += C7MAP_LREC;
                n++;
            }
        }
    }
    return n;
}
