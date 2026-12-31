/*
 * c7gfx: anti-aliased lines (Wu for 1 px, distance-based capsules for thick
 * lines and all polylines) and even-odd polygon fill.
 *
 * No allocation: work buffers are small, fixed and on the stack (about 1.6 KB
 * for polylines, 0.6 KB for polygons). Long or dense inputs are processed in
 * bands of rows and chunks of columns, so there is no size limit.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include "c7gfx_int.h"

#define COV_W   512     /* columns per coverage/toggle chunk */
#define BAND    16      /* rows per band */
#define SEGCAP  32      /* segments/edges cached per band */

/* ---------------------------------------------------------------------------
 * Wu line, 1 px, integer end points at pixel centres.
 */

static void wu_line(c7_surface_t *s, int x0, int y0, int x1, int y1, uint16_t c) {
    int steep = (y1 > y0 ? y1 - y0 : y0 - y1) > (x1 > x0 ? x1 - x0 : x0 - x1);
    int mlo, mhi, nlo, nhi;           /* major/minor clip ranges, inclusive */
    if (steep) {
        int t;
        t = x0; x0 = y0; y0 = t;
        t = x1; x1 = y1; y1 = t;
        mlo = s->cy0; mhi = s->cy1 - 1; nlo = s->cx0; nhi = s->cx1 - 1;
    } else {
        mlo = s->cx0; mhi = s->cx1 - 1; nlo = s->cy0; nhi = s->cy1 - 1;
    }
    if (mhi < mlo || nhi < nlo) {
        return;
    }
    if (x0 > x1) {
        int t;
        t = x0; x0 = x1; x1 = t;
        t = y0; y0 = y1; y1 = t;
    }
    int64_t dx = (int64_t)x1 - x0, dy = (int64_t)y1 - y0;
    int64_t a = x0, b = x1;
    if (a < mlo) {
        a = mlo;
    }
    if (b > mhi) {
        b = mhi;
    }
    if (dy != 0) {
        /* Restrict the major range to where the minor coordinate is within
         * one pixel of the clip range: m = x0 + (n - y0) * dx / dy. */
        int64_t ma = x0 + ((int64_t)(nlo - 1) - y0) * dx / dy;
        int64_t mb = x0 + ((int64_t)(nhi + 1) - y0) * dx / dy;
        if (ma > mb) {
            int64_t t = ma; ma = mb; mb = t;
        }
        ma -= 1;
        mb += 1;
        if (a < ma) {
            a = ma;
        }
        if (b > mb) {
            b = mb;
        }
    } else if (y0 < nlo - 1 || y0 > nhi + 1) {
        return;
    }
    if (b < a) {
        return;
    }
    /* Q16 gradient, |grad| <= 1.0; rounded division. */
    int32_t grad = dx ? (int32_t)(((dy * 65536) + (dy >= 0 ? dx / 2 : -dx / 2)) / dx) : 0;
    int32_t yq = (int32_t)(((int64_t)y0 * 65536) + (a - x0) * grad);
    uint32_t fgx = c7__expand(c);
    int stride = s->w;
    for (int m = (int)a; m <= (int)b; m++, yq += grad) {
        int ip = yq >> 16;
        uint32_t fr = ((uint32_t)yq >> 8) & 0xFF;
        if (steep) {
            /* minor = column */
            if (ip >= nlo && ip <= nhi) {
                c7__plot_a8(s->px + (size_t)m * stride + ip, c, fgx, 255 - fr);
            }
            if (fr && ip + 1 >= nlo && ip + 1 <= nhi) {
                c7__plot_a8(s->px + (size_t)m * stride + ip + 1, c, fgx, fr);
            }
        } else {
            if (ip >= nlo && ip <= nhi) {
                c7__plot_a8(s->px + (size_t)ip * stride + m, c, fgx, 255 - fr);
            }
            if (fr && ip + 1 >= nlo && ip + 1 <= nhi) {
                c7__plot_a8(s->px + (size_t)(ip + 1) * stride + m, c, fgx, fr);
            }
        }
    }
}

/* ---------------------------------------------------------------------------
 * Capsule polylines.
 */

typedef struct {
    int32_t x0, y0;           /* Q8 start, clipped to the margin box */
    int32_t ux, uy;           /* unit direction, Q16 */
    int32_t len;              /* Q16 */
    int32_t dxdy;             /* Q16 dx/dy, or INT32_MIN when near horizontal */
    int32_t xmin, xmax;       /* Q8 x extent of the clipped segment */
    int32_t ymin, ymax;       /* Q8 y extent of the clipped segment */
    int32_t ta, pa;           /* along / across (Q16) at pixel (cx, row) */
    int16_t row;              /* the row ta / pa refer to */
    int16_t r0, r1;           /* rows the capsule can touch */
    uint8_t narrow;           /* |dx| < 128 px: 32-bit span maths */
    uint8_t nostart;          /* start cap = the previous segment's end cap */
} seg_t;

typedef struct {
    const void *xy;
    int fx;                   /* 1: int32 Q8 points, 0: int16 px */
    int n;                    /* points */
    int nseg;
    int closed;
    int32_t hw;               /* half width, Q8 */
    int32_t rr;               /* coverage reach = hw + 0.5 px, Q8 */
    int32_t bx0, by0, bx1, by1;  /* margin box, Q8 */
    /* Cap rim: squared distances (Q8^2) in [rin2, rr2) need a square root. */
    uint32_t rr2;
    int32_t rin2;             /* (rr - 1 px)^2, or -1 when rr <= 1 px */
    uint32_t rinv;            /* 2^(32+rsh) / rr2, for the normalised table sqrt */
    int rsh;
} pl_ctx_t;

C7_INLINE void vtx(const void *xy, int fx, int i, int32_t *x, int32_t *y) {
    if (fx) {
        const int32_t *p = (const int32_t *)xy;
        *x = p[2 * i];
        *y = p[2 * i + 1];
    } else {
        const int16_t *p = (const int16_t *)xy;
        *x = (int32_t)p[2 * i] * 256;
        *y = (int32_t)p[2 * i + 1] * 256;
    }
}

/* Liang-Barsky clip of (x0,y0)-(x1,y1) to [bx0,bx1]x[by0,by1]; 0 if outside. */
static int clip_seg(int32_t *x0, int32_t *y0, int32_t *x1, int32_t *y1,
                    int32_t bx0, int32_t by0, int32_t bx1, int32_t by1) {
    if (*x0 >= bx0 && *x0 <= bx1 && *y0 >= by0 && *y0 <= by1 &&
        *x1 >= bx0 && *x1 <= bx1 && *y1 >= by0 && *y1 <= by1) {
        return 1;   /* both ends inside: the common case, no divisions */
    }
    int64_t dx = (int64_t)*x1 - *x0, dy = (int64_t)*y1 - *y0;
    int64_t t0 = 0, t1 = 65536;      /* Q16 */
    int64_t p[4] = { -dx, dx, -dy, dy };
    int64_t q[4] = { (int64_t)*x0 - bx0, (int64_t)bx1 - *x0, (int64_t)*y0 - by0, (int64_t)by1 - *y0 };
    for (int k = 0; k < 4; k++) {
        if (p[k] == 0) {
            if (q[k] < 0) {
                return 0;
            }
            continue;
        }
        int64_t t = (q[k] * 65536) / p[k];
        if (p[k] < 0) {
            if (t > t1) {
                return 0;
            }
            if (t > t0) {
                t0 = t;
            }
        } else {
            if (t < t0) {
                return 0;
            }
            if (t < t1) {
                t1 = t;
            }
        }
    }
    if (t0 == 0 && t1 == 65536) {
        return 1;
    }
    int64_t ox = *x0, oy = *y0;
    if (t1 < 65536) {
        *x1 = (int32_t)(ox + ((dx * t1) >> 16));
        *y1 = (int32_t)(oy + ((dy * t1) >> 16));
    }
    if (t0 > 0) {
        *x0 = (int32_t)(ox + ((dx * t0) >> 16));
        *y0 = (int32_t)(oy + ((dy * t0) >> 16));
    }
    return 1;
}

static void seg_setup(seg_t *g, int32_t x0, int32_t y0, int32_t x1, int32_t y1) {
    g->x0 = x0;
    g->y0 = y0;
    g->xmin = C7_MIN(x0, x1);
    g->xmax = C7_MAX(x0, x1);
    g->ymin = C7_MIN(y0, y1);
    g->ymax = C7_MAX(y0, y1);
    int64_t dx = (int64_t)x1 - x0, dy = (int64_t)y1 - y0;
    uint32_t l8 = c7__isqrt64((uint64_t)(dx * dx + dy * dy));   /* Q8 */
    if (l8 == 0) {
        /* A dot: any direction works, the caps do the rest. */
        g->ux = 65536;
        g->uy = 0;
        g->len = 0;
    } else if (l8 < (1u << 14)) {
        /* Segments under 64 px (nearly all): one 32-bit division for a Q30
         * reciprocal, exact to < 1 unit of Q16. 64-bit divisions are library
         * calls on the S3. */
        int64_t inv = (int64_t)((1u << 30) / l8);
        g->ux = (int32_t)((dx * inv) >> 14);
        g->uy = (int32_t)((dy * inv) >> 14);
        g->len = (int32_t)l8 << 8;
    } else {
        g->ux = (int32_t)((dx * 65536) / l8);
        g->uy = (int32_t)((dy * 65536) / l8);
        g->len = (int32_t)l8 << 8;
    }
    int64_t adx = dx < 0 ? -dx : dx, ady = dy < 0 ? -dy : dy;
    g->narrow = adx < 32768;
    if (ady == 0 || adx >= ady * 32767) {
        g->dxdy = INT32_MIN;
    } else if (adx < 32768 && ady <= INT32_MAX) {
        g->dxdy = (int32_t)(dx * 65536) / (int32_t)dy;
    } else {
        g->dxdy = (int32_t)((dx * 65536) / dy);
    }
}

/* Along / across coordinates (Q16) of pixel (cx, row) for segment g. */
static void seg_at(seg_t *g, int cx, int row) {
    int64_t px = (int64_t)cx * 256 - g->x0, py = (int64_t)row * 256 - g->y0;
    g->ta = (int32_t)((px * g->ux + py * g->uy) >> 8);
    g->pa = (int32_t)((px * g->uy - py * g->ux) >> 8);
    g->row = (int16_t)row;
}

/*
 * Collect segments starting at *k that touch rows [ylo, yhi] (Q8 centres) and
 * columns [xlo, xhi] (Q8), skipping those whose top lies at or above `above`
 * (Q8; INT32_MIN collects all), appending to out[*cnt..cap). ta / pa refer to
 * pixel (cx, row). Stops when the cache is full; returns 1 if it filled up.
 */
static int collect_segs(const pl_ctx_t *P, int *k, int32_t ylo, int32_t yhi,
                        int32_t xlo, int32_t xhi, int32_t above, int cx, int row,
                        seg_t *out, int *cnt, int cap) {
    /* Window grown by the reach (all in range: the window is on the surface). */
    int32_t wy0 = ylo - P->rr, wy1 = yhi + P->rr, wx0 = xlo - P->rr, wx1 = xhi + P->rr;
    int64_t top_limit = (int64_t)above + P->rr;
    while (*k < P->nseg) {
        int i = *k;
        int j = (i + 1 < P->n) ? i + 1 : 0;
        if (P->n == 1) {
            j = 0;
        }
        int32_t ax, ay, bx, by;
        vtx(P->xy, P->fx, i, &ax, &ay);
        vtx(P->xy, P->fx, j, &bx, &by);
        if ((ay > wy1 && by > wy1) || (ay < wy0 && by < wy0) ||
            (ax > wx1 && bx > wx1) || (ax < wx0 && bx < wx0) ||
            (int64_t)C7_MIN(ay, by) <= top_limit) {
            (*k)++;
            continue;
        }
        if (*cnt == cap) {
            return 1;
        }
        (*k)++;
        if (!clip_seg(&ax, &ay, &bx, &by, P->bx0, P->by0, P->bx1, P->by1)) {
            continue;
        }
        seg_t *g = &out[(*cnt)++];
        seg_setup(g, ax, ay, bx, by);
        /* At a joint the previous segment's end cap is the same disc as this
         * start cap, so only the first segment of an open line draws its own.
         * (If the previous segment was culled or clipped, the joint lies
         * outside the margin box, where nothing is visible.) */
        g->nostart = (uint8_t)(i > 0 || P->closed);
        seg_at(g, cx, row);
        g->r0 = (int16_t)((g->ymin - P->rr + 255) >> 8);
        g->r1 = (int16_t)((g->ymax + P->rr) >> 8);
    }
    return 0;
}

/* Columns of a row that hold coverage: a few spans (they may overlap; the
 * flush zeroes what it draws). When full they collapse into one. */
#define NSPAN 8
typedef struct {
    int n;
    int lo[NSPAN], hi[NSPAN];
} spans_t;

C7_INLINE void span_add(spans_t *sp, int lo, int hi) {
    for (int k = 0; k < sp->n; k++) {
        if (lo <= sp->hi[k] && hi >= sp->lo[k]) {
            sp->lo[k] = C7_MIN(sp->lo[k], lo);
            sp->hi[k] = C7_MAX(sp->hi[k], hi);
            return;
        }
    }
    if (sp->n == NSPAN) {
        for (int k = 1; k < NSPAN; k++) {
            lo = C7_MIN(lo, sp->lo[k]);
            hi = C7_MAX(hi, sp->hi[k]);
        }
        sp->lo[0] = C7_MIN(lo, sp->lo[0]);
        sp->hi[0] = C7_MAX(hi, sp->hi[0]);
        sp->n = 1;
        return;
    }
    sp->lo[sp->n] = lo;
    sp->hi[sp->n] = hi;
    sp->n++;
}

/* sqrt(i / 256) in Q16, i = 0..256. */
static const uint32_t SQRT_TAB[257] = {
    0, 4096, 5793, 7094, 8192, 9159, 10033, 10837,
    11585, 12288, 12953, 13585, 14189, 14768, 15326, 15864,
    16384, 16888, 17378, 17854, 18318, 18770, 19212, 19644,
    20066, 20480, 20886, 21283, 21674, 22058, 22435, 22806,
    23170, 23530, 23884, 24232, 24576, 24915, 25249, 25580,
    25905, 26227, 26545, 26859, 27170, 27477, 27780, 28081,
    28378, 28672, 28963, 29251, 29537, 29819, 30099, 30377,
    30652, 30924, 31194, 31462, 31727, 31991, 32252, 32511,
    32768, 33023, 33276, 33527, 33776, 34024, 34270, 34514,
    34756, 34996, 35235, 35472, 35708, 35942, 36175, 36406,
    36636, 36864, 37091, 37316, 37540, 37763, 37985, 38205,
    38424, 38642, 38858, 39073, 39287, 39500, 39712, 39923,
    40132, 40341, 40548, 40755, 40960, 41164, 41368, 41570,
    41771, 41972, 42171, 42369, 42567, 42763, 42959, 43154,
    43348, 43541, 43733, 43925, 44115, 44305, 44494, 44682,
    44869, 45056, 45242, 45427, 45611, 45795, 45977, 46160,
    46341, 46522, 46702, 46881, 47059, 47237, 47415, 47591,
    47767, 47942, 48117, 48291, 48465, 48637, 48809, 48981,
    49152, 49322, 49492, 49661, 49830, 49998, 50166, 50332,
    50499, 50665, 50830, 50995, 51159, 51323, 51486, 51649,
    51811, 51972, 52134, 52294, 52454, 52614, 52773, 52932,
    53090, 53248, 53405, 53562, 53719, 53874, 54030, 54185,
    54340, 54494, 54647, 54801, 54954, 55106, 55258, 55410,
    55561, 55712, 55862, 56012, 56162, 56311, 56459, 56608,
    56756, 56903, 57051, 57198, 57344, 57490, 57636, 57781,
    57926, 58071, 58215, 58359, 58503, 58646, 58789, 58931,
    59073, 59215, 59357, 59498, 59639, 59779, 59919, 60059,
    60199, 60338, 60477, 60615, 60753, 60891, 61029, 61166,
    61303, 61440, 61576, 61712, 61848, 61984, 62119, 62254,
    62388, 62523, 62657, 62790, 62924, 63057, 63190, 63323,
    63455, 63587, 63719, 63850, 63982, 64113, 64243, 64374,
    64504, 64634, 64763, 64893, 65022, 65151, 65279, 65408,
    65536,
};

/* Distance (Q8) for a squared distance d2 (Q8^2) in the cap rim, rin2 < d2 <
 * rr2: d2 is normalised by rr2 so a 257-entry table with linear
 * interpolation gives sqrt to well under 1/256 px; tiny ratios (only for
 * lines under about 1.5 px wide) use the exact integer root. */
C7_INLINE int32_t rim_dist(const pl_ctx_t *P, uint32_t d2) {
    uint32_t f = (uint32_t)(((uint64_t)d2 * P->rinv) >> (16 + P->rsh));   /* Q16 of d2/rr2 */
    if (f < 1024) {
        return (int32_t)c7__isqrt32(d2);
    }
    uint32_t i = f >> 8, fr = f & 255u;
    uint32_t s = SQRT_TAB[i] + (((SQRT_TAB[i + 1] - SQRT_TAB[i]) * fr) >> 8);
    return (int32_t)(((uint32_t)P->rr * s) >> 16);
}

/* Max-accumulate one segment's coverage on row y into cov (chunk starting at
 * column cx, width cw); records the touched columns in sp. 32-bit maths only. */
C7_INLINE void seg_row(const pl_ctx_t *P, const seg_t *g, int y, int cx, int cw,
                       uint8_t *cov, spans_t *sp) {
    int32_t rr = P->rr;
    int32_t yq = (int32_t)y * 256;
    int32_t ya = yq - rr, yb = yq + rr;
    if (ya < g->ymin) {
        ya = g->ymin;
    }
    if (yb > g->ymax) {
        yb = g->ymax;
    }
    if (ya > yb) {
        return;
    }
    int32_t xa, xb;
    if (g->dxdy == INT32_MIN) {
        xa = g->xmin;
        xb = g->xmax;
    } else {
        if (g->narrow) {
            /* |ya - y0| * |dxdy| <= |dx| * 65536 < 2^31 */
            xa = g->x0 + (((ya - g->y0) * g->dxdy) >> 16);
            xb = g->x0 + (((yb - g->y0) * g->dxdy) >> 16);
        } else {
            xa = g->x0 + (int32_t)(((int64_t)(ya - g->y0) * g->dxdy) >> 16);
            xb = g->x0 + (int32_t)(((int64_t)(yb - g->y0) * g->dxdy) >> 16);
        }
        if (xa > xb) {
            int32_t t = xa; xa = xb; xb = t;
        }
    }
    /* Pixel columns whose centres lie within rr of [xa, xb]. */
    int i0 = (xa - rr + 255) >> 8;
    int i1 = (xb + rr) >> 8;             /* inclusive */
    if (i0 < cx) {
        i0 = cx;
    }
    if (i1 > cx + cw - 1) {
        i1 = cx + cw - 1;
    }
    if (i1 < i0) {
        return;
    }
    /* Along (t) and across (p) coordinates of the first pixel, Q16, from the
     * segment's values at (cx, g->row): rows differ by < 2^15 / 65536 steps
     * and columns by < 512, so every product fits in 32 bits. */
    int32_t ux = g->ux, uy = g->uy, len = g->len;
    int32_t dr = y - g->row, di = i0 - cx;
    int32_t t = g->ta + dr * uy + di * ux;
    int32_t p = g->pa - dr * ux + di * uy;
    int32_t r16 = rr << 8;               /* coverage reach, Q16 */
    int32_t full16 = r16 - 65536;        /* |p| at or below: full coverage */
    uint32_t rr2 = P->rr2;
    int32_t rin2 = P->rin2;
    uint8_t *cp = cov + (i0 - cx);
    int first = -1, last = -1;
    for (int i = i0; i <= i1; i++, t += ux, p += uy, cp++) {
        int32_t ap = p < 0 ? -p : p;
        uint32_t a8;
        if ((uint32_t)t <= (uint32_t)len) {
            /* Body: coverage from the distance to the centre line. */
            if (ap >= r16) {
                continue;
            }
            a8 = ap <= full16 ? 255u : (uint32_t)(r16 - ap) >> 8;
        } else {
            /* Cap: distance to the end point. */
            if (t < 0 && g->nostart) {
                continue;
            }
            int32_t e = t < 0 ? -t : t - len;
            if (e >= r16 || ap >= r16) {
                continue;
            }
            uint32_t e8 = (uint32_t)e >> 8, p8 = (uint32_t)ap >> 8;
            uint32_t d2 = e8 * e8 + p8 * p8;
            if (d2 >= rr2) {
                continue;
            }
            if ((int32_t)d2 <= rin2) {
                a8 = 255u;
            } else {
                int32_t cv = rr - rim_dist(P, d2);
                if (cv <= 0) {
                    continue;
                }
                a8 = cv > 255 ? 255u : (uint32_t)cv;
            }
        }
        if (a8 > *cp) {
            /* A pixel that already had coverage is inside a recorded span. */
            if (!*cp) {
                if (first < 0) {
                    first = i;
                }
                last = i;
            }
            *cp = (uint8_t)a8;
        }
    }
    if (first >= 0) {
        span_add(sp, first, last + 1);
    }
}

/* Blend the coverage cov[0 .. n) onto row y from column x and zero it. */
C7_INLINE void cov_flush(c7_surface_t *s, int x, int y, uint8_t *cov, int n, uint16_t c,
                         uint32_t fgx) {
    uint16_t *p = s->px + (size_t)y * s->w + x;
    for (int i = 0; i < n; i++) {
        uint32_t a = cov[i];
        if (!a) {
            continue;
        }
        cov[i] = 0;
        if (a >= 252) {
            p[i] = c;
        } else if (a >= 4) {
            p[i] = c7__blend_x(p[i], fgx, c7__a5(a));
        }
    }
}

static void polyline_impl(c7_surface_t *s, const void *xy, int fx, int n, uint16_t c,
                          int32_t width, int closed) {
    if (n <= 0 || s->cx1 <= s->cx0 || s->cy1 <= s->cy0) {
        return;
    }
    if (width < 64) {
        width = 64;
    }
    if (width > 255 * 256) {
        width = 255 * 256;
    }
    pl_ctx_t P;
    P.xy = xy;
    P.fx = fx;
    P.n = n;
    P.nseg = n == 1 ? 1 : (closed && n > 2 ? n : n - 1);
    P.closed = closed && n > 2;
    P.hw = width / 2;
    P.rr = P.hw + 128;
    P.rr2 = (uint32_t)P.rr * (uint32_t)P.rr;
    P.rin2 = P.rr > 256 ? (P.rr - 256) * (P.rr - 256) : -1;
    {
        /* rinv = 2^(32 + rsh) / rr2 with 2^rsh <= rr2 / 2: rinv in (2^30, 2^32). */
        int lg = 0;
        while ((P.rr2 >> (lg + 1)) != 0) {
            lg++;
        }
        P.rsh = lg - 1;
        P.rinv = (uint32_t)(((uint64_t)1 << (32 + P.rsh)) / P.rr2);
    }
    int32_t margin = P.rr + 512;
    P.bx0 = ((int32_t)s->cx0 * 256) - margin;
    P.by0 = ((int32_t)s->cy0 * 256) - margin;
    P.bx1 = ((int32_t)(s->cx1 - 1) * 256) + margin;
    P.by1 = ((int32_t)(s->cy1 - 1) * 256) + margin;

    /* Bounding box of the points, to skip empty bands. */
    int32_t mnx = INT32_MAX, mny = INT32_MAX, mxx = INT32_MIN, mxy = INT32_MIN;
    for (int i = 0; i < n; i++) {
        int32_t x, y;
        vtx(xy, fx, i, &x, &y);
        mnx = C7_MIN(mnx, x);
        mxx = C7_MAX(mxx, x);
        mny = C7_MIN(mny, y);
        mxy = C7_MAX(mxy, y);
    }
    int64_t ry0 = ((int64_t)mny - P.rr + 255) >> 8, ry1 = ((int64_t)mxy + P.rr) >> 8;
    int64_t rx0 = ((int64_t)mnx - P.rr + 255) >> 8, rx1 = ((int64_t)mxx + P.rr) >> 8;
    int y0 = (int)C7_MAX(ry0, (int64_t)s->cy0), y1 = (int)C7_MIN(ry1 + 1, (int64_t)s->cy1);
    int x0 = (int)C7_MAX(rx0, (int64_t)s->cx0), x1 = (int)C7_MIN(rx1 + 1, (int64_t)s->cx1);
    if (y1 <= y0 || x1 <= x0) {
        return;
    }

    uint8_t cov[COV_W];
    seg_t segs[SEGCAP];
    uint32_t fgx = c7__expand(c);
    memset(cov, 0, sizeof(cov));
    for (int cx = x0; cx < x1; cx += COV_W) {
        int cw = C7_MIN(COV_W, x1 - cx);
        int32_t xlo = (int32_t)cx * 256, xhi = (int32_t)(cx + cw - 1) * 256;
        int cnt = 0;
        int valid = 0;              /* segs holds every segment of the previous band */
        int32_t prev_hi = 0;        /* last row of the previous band, Q8 */
        for (int by = y0; by < y1; by += BAND) {
            int bh = C7_MIN(BAND, y1 - by);
            int32_t ylo = (int32_t)by * 256, yhi = (int32_t)(by + bh - 1) * 256;
            int k = 0, full;
            if (valid) {
                /* Keep the segments that reach into this band (moving their
                 * row reference), then add those that start below the last one. */
                int m = 0;
                for (int g = 0; g < cnt; g++) {
                    if (segs[g].ymax + P.rr >= ylo) {
                        seg_t *sg = &segs[m++];
                        if (sg != &segs[g]) {
                            *sg = segs[g];
                        }
                        int32_t dr = by - sg->row;
                        sg->ta += dr * sg->uy;
                        sg->pa -= dr * sg->ux;
                        sg->row = (int16_t)by;
                    }
                }
                cnt = m;
                full = collect_segs(&P, &k, ylo, yhi, xlo, xhi, prev_hi, cx, by, segs, &cnt, SEGCAP);
            } else {
                cnt = 0;
                full = collect_segs(&P, &k, ylo, yhi, xlo, xhi, INT32_MIN, cx, by, segs, &cnt, SEGCAP);
            }
            valid = !full;
            prev_hi = yhi;
            if (!full && cnt == 0) {
                continue;
            }
            for (int y = by; y < by + bh; y++) {
                spans_t sp;
                sp.n = 0;
                if (!full) {
                    for (int g = 0; g < cnt; g++) {
                        if (y >= segs[g].r0 && y <= segs[g].r1) {
                            seg_row(&P, &segs[g], y, cx, cw, cov, &sp);
                        }
                    }
                } else {
                    /* Too many segments in this band: stream them row by row. */
                    int kk = 0;
                    int more = 1;
                    while (more) {
                        int m = 0;
                        more = collect_segs(&P, &kk, (int32_t)y * 256, (int32_t)y * 256,
                                            xlo, xhi, INT32_MIN, cx, y, segs, &m, SEGCAP);
                        for (int g = 0; g < m; g++) {
                            seg_row(&P, &segs[g], y, cx, cw, cov, &sp);
                        }
                    }
                }
                for (int q = 0; q < sp.n; q++) {
                    cov_flush(s, sp.lo[q], y, cov + (sp.lo[q] - cx), sp.hi[q] - sp.lo[q], c, fgx);
                }
            }
        }
    }
}

void c7_line_fx(c7_surface_t *s, int32_t x0, int32_t y0, int32_t x1, int32_t y1,
                uint16_t c, int32_t width) {
    int32_t xy[4] = { x0, y0, x1, y1 };
    polyline_impl(s, xy, 1, 2, c, width, 0);
}

void c7_polyline_fx(c7_surface_t *s, const int32_t *xy, int n, uint16_t c,
                    int32_t width, int closed) {
    polyline_impl(s, xy, 1, n, c, width, closed);
}

void c7_polyline(c7_surface_t *s, const int16_t *xy, int n, uint16_t c, int width, int closed) {
    if (width < 1) {
        width = 1;
    }
    polyline_impl(s, xy, 0, n, c, (int32_t)width << 8, closed);
}

/* ---------------------------------------------------------------------------
 * Sub-pixel 1 px hairlines (Wu): each segment covers the pixel columns (rows
 * for steep segments) whose centres lie in [start, end) along its major axis,
 * the last segment also its end column, so a polyline's straight runs draw
 * every column once and their joins are not blended twice.
 */

/* One hairline segment in Q8; `last` includes the end column. */
static void hair_seg(c7_surface_t *s, int32_t ax, int32_t ay, int32_t bx, int32_t by,
                     uint32_t fgx, uint16_t c, int last) {
    int32_t dx = bx - ax, dy = by - ay;
    int32_t adx = dx < 0 ? -dx : dx, ady = dy < 0 ? -dy : dy;
    int steep = ady > adx;
    int32_t ma, mb, na, dmaj, dmin;      /* major start/end, minor start, deltas (Q8) */
    int mlo, mhi, nlo, nhi;              /* clip, inclusive, in major / minor */
    if (steep) {
        ma = ay; mb = by; na = ax; dmaj = dy; dmin = dx;
        mlo = s->cy0; mhi = s->cy1 - 1; nlo = s->cx0; nhi = s->cx1 - 1;
    } else {
        ma = ax; mb = bx; na = ay; dmaj = dx; dmin = dy;
        mlo = s->cx0; mhi = s->cx1 - 1; nlo = s->cy0; nhi = s->cy1 - 1;
    }
    if (dmaj == 0) {
        return;   /* a dot or nothing: the neighbouring segments cover it */
    }
    /* Major pixel range [i0, i1] (centres i*256). */
    int i0, i1;
    if (dmaj > 0) {
        i0 = (ma + 255) >> 8;                      /* ceil(ma) */
        i1 = last ? (mb >> 8) : ((mb + 255) >> 8) - 1;
    } else {
        i1 = ma >> 8;                              /* floor(ma) */
        i0 = last ? (mb + 255) >> 8 : (mb >> 8) + 1;
    }
    if (i0 < mlo) {
        i0 = mlo;
    }
    if (i1 > mhi) {
        i1 = mhi;
    }
    if (i1 < i0) {
        return;
    }
    /* Minor coordinate per major pixel, Q16 (|grad| <= 1). */
    int32_t grad;
    if (adx < 32768 && ady < 32768) {
        grad = (int32_t)(dmin * 65536) / dmaj;
    } else {
        grad = (int32_t)(((int64_t)dmin * 65536) / dmaj);
    }
    /* Minor position at the first pixel: na + (i0*256 - ma) * grad, in Q16. */
    int32_t yq = na * 256 + (int32_t)(((int64_t)((int32_t)i0 * 256 - ma) * grad) >> 8);
    int stride = s->w;
    for (int m = i0; m <= i1; m++, yq += grad) {
        int ip = yq >> 16;
        uint32_t fr = ((uint32_t)yq >> 8) & 0xFF;
        if (steep) {
            uint16_t *row = s->px + (size_t)m * stride;
            if (ip >= nlo && ip <= nhi) {
                c7__plot_a8(row + ip, c, fgx, 255 - fr);
            }
            if (fr && ip + 1 >= nlo && ip + 1 <= nhi) {
                c7__plot_a8(row + ip + 1, c, fgx, fr);
            }
        } else {
            if (ip >= nlo && ip <= nhi) {
                c7__plot_a8(s->px + (size_t)ip * stride + m, c, fgx, 255 - fr);
            }
            if (fr && ip + 1 >= nlo && ip + 1 <= nhi) {
                c7__plot_a8(s->px + (size_t)(ip + 1) * stride + m, c, fgx, fr);
            }
        }
    }
}

void c7_hairline_fx(c7_surface_t *s, const int32_t *xy, int n, uint16_t c) {
    if (n < 2 || s->cx1 <= s->cx0 || s->cy1 <= s->cy0) {
        return;
    }
    uint32_t fgx = c7__expand(c);
    /* Segments are clipped to the clip rectangle grown by 2 px (in Q8). */
    int32_t bx0 = (int32_t)s->cx0 * 256 - 512, by0 = (int32_t)s->cy0 * 256 - 512;
    int32_t bx1 = (int32_t)(s->cx1 - 1) * 256 + 512, by1 = (int32_t)(s->cy1 - 1) * 256 + 512;
    for (int i = 0; i + 1 < n; i++) {
        int32_t ax = xy[2 * i], ay = xy[2 * i + 1], bx = xy[2 * i + 2], by = xy[2 * i + 3];
        int32_t ex = bx, ey = by;
        if (!clip_seg(&ax, &ay, &bx, &by, bx0, by0, bx1, by1)) {
            continue;
        }
        /* A clipped end is outside the clip anyway: treat it as the last. */
        hair_seg(s, ax, ay, bx, by, fgx, c, i + 2 == n || bx != ex || by != ey);
    }
}

void c7_line(c7_surface_t *s, int x0, int y0, int x1, int y1, uint16_t c, int width) {
    if (width > 1) {
        /* Coordinates beyond the Q8 range are clamped; nothing on a surface
         * of at most 32767 px can tell the difference. */
        int32_t v[4] = { x0, y0, x1, y1 };
        for (int i = 0; i < 4; i++) {
            if (v[i] > 4000000) {
                v[i] = 4000000;
            } else if (v[i] < -4000000) {
                v[i] = -4000000;
            }
            v[i] *= 256;
        }
        polyline_impl(s, v, 1, 2, c, (int32_t)C7_MIN(width, 255) << 8, 0);
        return;
    }
    if (y0 == y1) {
        int a = C7_MIN(x0, x1);
        c7_fill_rect(s, a, y0, (int)((int64_t)C7_MAX(x0, x1) - a + 1), 1, c);
        return;
    }
    if (x0 == x1) {
        int a = C7_MIN(y0, y1);
        c7_vline(s, x0, a, (int)((int64_t)C7_MAX(y0, y1) - a + 1), c);
        return;
    }
    wu_line(s, x0, y0, x1, y1, c);
}

/* ---------------------------------------------------------------------------
 * Even-odd polygon fill. Pixel (i, j) is inside when its centre is; rows are
 * sampled at pixel centres and crossings toggle bits in a per-row bit set,
 * so any number of crossings per row works without sorting.
 */

/* Rows [js, je) sampled by edge (ax,ay)-(bx,by) (Q8), ay < by. */
C7_INLINE void edge_rows(int32_t ay, int32_t by, int32_t *js, int32_t *je) {
    *js = (ay + 255) >> 8;
    *je = (by + 255) >> 8;
}

/* x (Q16 px) of the edge at row j (exact; 32-bit division when it fits). */
static int64_t edge_x_at(int32_t ax, int32_t ay, int32_t bx, int32_t by, int32_t j) {
    int64_t dy = (int64_t)by - ay;
    int64_t num = ((int64_t)j * 256 - ay) * ((int64_t)bx - ax) * 256;
    int64_t q;
    if (num >= -INT32_MAX && num <= INT32_MAX && dy <= INT32_MAX) {
        q = (int32_t)num / (int32_t)dy;
    } else {
        q = num / dy;
    }
    return (int64_t)ax * 256 + q;
}

static int32_t edge_slope(int32_t ax, int32_t ay, int32_t bx, int32_t by) {
    int64_t dx = (int64_t)bx - ax, dy = (int64_t)by - ay;
    if (dx > -32768 && dx < 32768 && dy <= INT32_MAX) {
        return (int32_t)(dx * 65536) / (int32_t)dy;
    }
    int64_t v = (dx * 65536) / dy;
    if (v > INT32_MAX) {
        v = INT32_MAX;
    } else if (v < -INT32_MAX) {
        v = -INT32_MAX;
    }
    return (int32_t)v;
}

/* Toggle bit for a crossing at Q16 x: pixels with centre >= x flip. */
C7_INLINE void toggle(uint32_t *bits, int64_t x16, int cx, int cw) {
    int64_t col = (x16 + 65535) >> 16;
    if (col >= cx + cw) {
        return;
    }
    int b = col <= cx ? 0 : (int)(col - cx);
    bits[b >> 5] ^= 1u << (b & 31);
}

static void flush_bits(c7_surface_t *s, uint32_t *bits, int nwords, int cx, int cw, int y, uint16_t c) {
    uint16_t *row = s->px + (size_t)y * s->w;
    int inside = 0, start = 0;
    for (int w = 0; w < nwords; w++) {
        uint32_t v = bits[w];
        if (!v) {
            continue;
        }
        bits[w] = 0;
        while (v) {
            int b;
#if defined(__GNUC__)
            b = __builtin_ctz(v);
#else
            b = 0;
            while (!((v >> b) & 1u)) {
                b++;
            }
#endif
            v &= v - 1;
            int col = cx + w * 32 + b;
            if (!inside) {
                start = col;
            } else {
                c7__span_fill(row + start, col - start, c);
            }
            inside ^= 1;
        }
    }
    if (inside) {
        /* Open to the right edge of the chunk. */
        c7__span_fill(row + start, cx + cw - start, c);
    }
}

/*
 * Rows are handled in bands of BAND: one bit set per row of the band (1 KB),
 * every edge crossing the band is set up once (exact x at its first row in the
 * band, then a Q16 slope per row) and toggles its rows directly. Toggles are
 * XORs, so edge order does not matter and there is no limit on crossings.
 */
static void poly_impl(c7_surface_t *s, const void *xy, int fx, int n, uint16_t c) {
    if (n < 3 || s->cx1 <= s->cx0 || s->cy1 <= s->cy0) {
        return;
    }
    int32_t mny = INT32_MAX, mxy = INT32_MIN, mnx = INT32_MAX, mxx = INT32_MIN;
    for (int i = 0; i < n; i++) {
        int32_t x, y;
        vtx(xy, fx, i, &x, &y);
        mnx = C7_MIN(mnx, x);
        mxx = C7_MAX(mxx, x);
        mny = C7_MIN(mny, y);
        mxy = C7_MAX(mxy, y);
    }
    int y0 = C7_MAX((mny + 255) >> 8, (int32_t)s->cy0);
    int y1 = C7_MIN((mxy + 255) >> 8, (int32_t)s->cy1);
    int x0 = s->cx0;
    int x1 = C7_MIN((mxx >> 8) + 1, (int32_t)s->cx1);
    if (((mnx + 255) >> 8) > x0) {
        x0 = (mnx + 255) >> 8;
    }
    if (y1 <= y0 || x1 <= x0) {
        return;
    }
    uint32_t bits[BAND * (COV_W / 32)];
    for (int cx = x0; cx < x1; cx += COV_W) {
        int cw = C7_MIN(COV_W, x1 - cx);
        int nwords = (cw + 31) >> 5;
        int32_t xright = (int32_t)(cx + cw - 1) * 256;
        /* flush_bits leaves the words it reads zeroed, so clear once per chunk. */
        memset(bits, 0, sizeof(uint32_t) * (size_t)(BAND * nwords));
        for (int by = y0; by < y1; by += BAND) {
            int be = C7_MIN(by + BAND, y1);
            int any = 0;
            for (int i = 0; i < n; i++) {
                int32_t ax, ay, bx, bym;
                vtx(xy, fx, i, &ax, &ay);
                vtx(xy, fx, i + 1 < n ? i + 1 : 0, &bx, &bym);
                if (ay == bym || (ax > xright && bx > xright)) {
                    continue;   /* horizontal, or every crossing right of the chunk */
                }
                if (ay > bym) {
                    int32_t t;
                    t = ax; ax = bx; bx = t;
                    t = ay; ay = bym; bym = t;
                }
                int32_t js, je;
                edge_rows(ay, bym, &js, &je);
                if (je <= by || js >= be || js >= je) {
                    continue;
                }
                int32_t j0 = C7_MAX(js, by), j1 = C7_MIN(je, be);
                int64_t x16 = edge_x_at(ax, ay, bx, bym, j0);
                int32_t slope = edge_slope(ax, ay, bx, bym);
                uint32_t *b = bits + (size_t)(j0 - by) * nwords;
                for (int32_t j = j0; j < j1; j++, b += nwords) {
                    toggle(b, x16, cx, cw);
                    x16 += slope;
                }
                any = 1;
            }
            if (!any) {
                continue;
            }
            for (int y = by; y < be; y++) {
                flush_bits(s, bits + (size_t)(y - by) * nwords, nwords, cx, cw, y, c);
            }
        }
    }
}

void c7_fill_poly(c7_surface_t *s, const int16_t *xy, int n, uint16_t c) {
    poly_impl(s, xy, 0, n, c);
}

void c7_fill_poly_fx(c7_surface_t *s, const int32_t *xy, int n, uint16_t c) {
    poly_impl(s, xy, 1, n, c);
}
