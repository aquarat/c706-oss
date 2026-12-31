/*
 * c7gfx: zone-coloured history graph (filled columns or a 2 px line).
 *
 * One sample per pixel column, newest at the right edge. Heights are kept in
 * Q8 so the top pixel of a column (and both ends of a line step) is blended
 * by its fractional coverage.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include "c7gfx_int.h"

#define NO_Y INT32_MIN

/* Column span [a, b) in Q8 "edge" coordinates (row r covers [r*256, r*256+256)),
 * drawn with partial coverage at both ends, rows limited to [ry0, ry1). */
static void col_span(c7_surface_t *s, int col, int32_t a, int32_t b, int ry0, int ry1,
                     uint16_t c, uint32_t fgx) {
    if (b <= a) {
        return;
    }
    int r = a >> 8;
    int rl = (b - 1) >> 8;
    if (r < ry0) {
        r = ry0;
        a = (int32_t)ry0 << 8;
    }
    if (rl >= ry1) {
        rl = ry1 - 1;
        b = (int32_t)ry1 << 8;
    }
    if (rl < r || b <= a) {
        return;
    }
    uint16_t *p = s->px + (size_t)r * s->w + col;
    if (r == rl) {
        c7__plot_a8(p, c, fgx, (uint32_t)C7_MIN(255, b - a));
        return;
    }
    /* First row: covered from a to the row's bottom edge. */
    c7__plot_a8(p, c, fgx, (uint32_t)C7_MIN(255, ((r + 1) << 8) - a));
    p += s->w;
    for (int k = r + 1; k < rl; k++, p += s->w) {
        *p = c;
    }
    c7__plot_a8(p, c, fgx, (uint32_t)C7_MIN(255, b - (rl << 8)));
}

void c7_graph(c7_surface_t *s, int x, int y, int w, int h,
              const int16_t *values, const uint8_t *zones, int n,
              const uint16_t *palette, int npal, int head,
              int vmin, int vmax, int mode) {
    if (w <= 0 || h <= 0 || n <= 0 || npal <= 0 || values == NULL || palette == NULL) {
        return;
    }
    /* Visible part of the graph rectangle. */
    int gx0, gy0;
    int gw = c7__clip_span(x, w, s->cx0, s->cx1, &gx0);
    int gh = c7__clip_span(y, h, s->cy0, s->cy1, &gy0);
    if (gw <= 0 || gh <= 0) {
        return;
    }
    int gx1 = gx0 + gw, gy1 = gy0 + gh;
    if (vmax <= vmin) {
        vmax = vmin + 1;
    }
    head %= n;
    if (head < 0) {
        head += n;
    }
    int cols = C7_MIN(w, n);
    int64_t range = (int64_t)vmax - vmin;
    int64_t scale = ((int64_t)h << 24) / range;      /* Q8 height per unit, Q16 */
    int32_t bottom = (int32_t)(y + h) * 256;           /* Q8 edge coordinate */
    int right = x + w - 1;                            /* column of the newest sample */

    /* k = age of the sample (0 = newest) at column right - k. Visible ages: */
    int kmin = right - (gx1 - 1);
    int kmax = right - gx0;
    if (kmin < 0) {
        kmin = 0;
    }
    if (kmax > cols - 1) {
        kmax = cols - 1;
    }
    if (kmax < kmin) {
        return;
    }

    if (mode == 0) {
        int idx = head - kmin;
        if (idx < 0) {
            idx += n;
        }
        for (int k = kmin; k <= kmax; k++) {
            int v = values[idx];
            int zi = zones ? zones[idx] : 0;
            if (--idx < 0) {
                idx = n - 1;
            }
            if (v == C7_NO_DATA) {
                continue;
            }
            if (v <= vmin) {
                continue;
            }
            if (v > vmax) {
                v = vmax;
            }
            int32_t hq = (int32_t)(((int64_t)(v - vmin) * scale) >> 16);
            if (hq <= 0) {
                continue;
            }
            uint16_t c = palette[zi < npal ? zi : npal - 1];
            col_span(s, right - k, bottom - hq, bottom, gy0, gy1, c, c7__expand(c));
        }
        return;
    }

    /* Line mode: each column draws its sample's step, joined to its neighbours
     * at the half-way heights, 2 px thick. Walk from the newest sample backwards,
     * keeping the newer neighbour's height. Samples one column outside the
     * visible range are read so joins at the clip edges match. */
    int k0 = kmin > 0 ? kmin - 1 : 0;
    int k1 = kmax < cols - 1 ? kmax + 1 : cols - 1;
    int idx = head - k0;
    if (idx < 0) {
        idx += n;
    }
    int32_t ynewer = NO_Y, ycur = NO_Y;
    int zcur = 0;
    /* Prime ycur with age k0. */
    {
        int v = values[idx];
        zcur = zones ? zones[idx] : 0;
        if (--idx < 0) {
            idx = n - 1;
        }
        if (v != C7_NO_DATA) {
            if (v < vmin) {
                v = vmin;
            }
            if (v > vmax) {
                v = vmax;
            }
            ycur = bottom - (int32_t)(((int64_t)(v - vmin) * scale) >> 16);
        }
    }
    for (int k = k0; k <= k1; k++) {
        int32_t yolder = NO_Y;
        int zolder = 0;
        if (k + 1 < cols) {
            int v = values[idx];
            zolder = zones ? zones[idx] : 0;
            if (--idx < 0) {
                idx = n - 1;
            }
            if (v != C7_NO_DATA) {
                if (v < vmin) {
                    v = vmin;
                }
                if (v > vmax) {
                    v = vmax;
                }
                yolder = bottom - (int32_t)(((int64_t)(v - vmin) * scale) >> 16);
            }
        }
        if (ycur != NO_Y && k >= kmin && k <= kmax) {
            int32_t lo = ycur, hi = ycur;
            if (ynewer != NO_Y) {
                int32_t m = (ycur + ynewer) >> 1;
                lo = C7_MIN(lo, m);
                hi = C7_MAX(hi, m);
            }
            if (yolder != NO_Y) {
                int32_t m = (ycur + yolder) >> 1;
                lo = C7_MIN(lo, m);
                hi = C7_MAX(hi, m);
            }
            uint16_t c = palette[zcur < npal ? zcur : npal - 1];
            col_span(s, right - k, lo - 256, hi + 256, gy0, gy1, c, c7__expand(c));
        }
        ynewer = ycur;
        ycur = yolder;
        zcur = zolder;
    }
}
