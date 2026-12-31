/*
 * c7gfx: surfaces, clipping, fills, rectangles, blits and anti-aliased round
 * shapes (circles, rings, rounded rectangles).
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include "c7gfx_int.h"

uint32_t c7__isqrt64(uint64_t v) {
    if (v <= 0xFFFFFFFFu) {
        return c7__isqrt32((uint32_t)v);
    }
    uint64_t r = 0, bit = (uint64_t)1 << 62;
    while (bit > v) {
        bit >>= 2;
    }
    while (bit) {
        if (v >= r + bit) {
            v -= r + bit;
            r = (r >> 1) + bit;
        } else {
            r >>= 1;
        }
        bit >>= 2;
    }
    return (uint32_t)r;
}

void c7_surface_init(c7_surface_t *s, uint16_t *px, int w, int h) {
    s->px = px;
    s->w = (int16_t)(w < 0 ? 0 : w);
    s->h = (int16_t)(h < 0 ? 0 : h);
    c7_clear_clip(s);
}

void c7_clear_clip(c7_surface_t *s) {
    s->cx0 = 0;
    s->cy0 = 0;
    s->cx1 = s->w;
    s->cy1 = s->h;
}

void c7_set_clip(c7_surface_t *s, int x, int y, int w, int h) {
    int a, b;
    int n = c7__clip_span(x, w, 0, s->w, &a);
    s->cx0 = (int16_t)a;
    s->cx1 = (int16_t)(a + n);
    n = c7__clip_span(y, h, 0, s->h, &b);
    s->cy0 = (int16_t)b;
    s->cy1 = (int16_t)(b + n);
}

void c7_fill_rect(c7_surface_t *s, int x, int y, int w, int h, uint16_t c) {
    int x0, y0;
    int nw = c7__clip_span(x, w, s->cx0, s->cx1, &x0);
    int nh = c7__clip_span(y, h, s->cy0, s->cy1, &y0);
    if (nw <= 0 || nh <= 0) {
        return;
    }
    uint16_t *p = s->px + (size_t)y0 * s->w + x0;
    if (nw == s->w) {
        /* Whole rows: one contiguous span. */
        c7__span_fill(p, nw * nh, c);
        return;
    }
    while (nh--) {
        c7__span_fill(p, nw, c);
        p += s->w;
    }
}

void c7_fill(c7_surface_t *s, uint16_t c) {
    c7_fill_rect(s, s->cx0, s->cy0, s->cx1 - s->cx0, s->cy1 - s->cy0, c);
}

void c7_blend_rect(c7_surface_t *s, int x, int y, int w, int h, uint16_t c, uint8_t alpha) {
    uint32_t a = c7__a5(alpha);
    if (a == 0) {
        return;
    }
    if (a >= 32) {
        c7_fill_rect(s, x, y, w, h, c);
        return;
    }
    int x0, y0;
    int nw = c7__clip_span(x, w, s->cx0, s->cx1, &x0);
    int nh = c7__clip_span(y, h, s->cy0, s->cy1, &y0);
    if (nw <= 0 || nh <= 0) {
        return;
    }
    uint32_t fgx = c7__expand(c);
    uint16_t *p = s->px + (size_t)y0 * s->w + x0;
    while (nh--) {
        c7__span_blend(p, nw, fgx, a);
        p += s->w;
    }
}

void c7_hline(c7_surface_t *s, int x, int y, int w, uint16_t c) {
    c7_fill_rect(s, x, y, w, 1, c);
}

void c7_vline(c7_surface_t *s, int x, int y, int h, uint16_t c) {
    if (x < s->cx0 || x >= s->cx1) {
        return;
    }
    int y0;
    int nh = c7__clip_span(y, h, s->cy0, s->cy1, &y0);
    uint16_t *p = s->px + (size_t)y0 * s->w + x;
    while (nh-- > 0) {
        *p = c;
        p += s->w;
    }
}

void c7_rect(c7_surface_t *s, int x, int y, int w, int h, uint16_t c, int t) {
    if (w <= 0 || h <= 0) {
        return;
    }
    if (t < 1) {
        t = 1;
    }
    if (2 * t >= w || 2 * t >= h) {
        c7_fill_rect(s, x, y, w, h, c);
        return;
    }
    c7_fill_rect(s, x, y, w, t, c);
    c7_fill_rect(s, x, y + h - t, w, t, c);
    c7_fill_rect(s, x, y + t, t, h - 2 * t, c);
    c7_fill_rect(s, x + w - t, y + t, t, h - 2 * t, c);
}

void c7_pixel(c7_surface_t *s, int x, int y, uint16_t c) {
    if (x >= s->cx0 && x < s->cx1 && y >= s->cy0 && y < s->cy1) {
        s->px[(size_t)y * s->w + x] = c;
    }
}

void c7_blend_pixel(c7_surface_t *s, int x, int y, uint16_t c, uint8_t alpha) {
    if (x >= s->cx0 && x < s->cx1 && y >= s->cy0 && y < s->cy1) {
        c7__plot_a8(&s->px[(size_t)y * s->w + x], c, c7__expand(c), alpha);
    }
}

void c7_blit(c7_surface_t *dst, const c7_surface_t *src, int x, int y, int sx, int sy, int w, int h) {
    if (sx < 0) {
        x -= sx;
        if (w >= 0) {
            w += sx;
        }
        sx = 0;
    }
    if (sy < 0) {
        y -= sy;
        if (h >= 0) {
            h += sy;
        }
        sy = 0;
    }
    if (sx >= src->w || sy >= src->h) {
        return;
    }
    if (w < 0 || w > src->w - sx) {
        w = src->w - sx;
    }
    if (h < 0 || h > src->h - sy) {
        h = src->h - sy;
    }
    int dx0, dy0;
    int nw = c7__clip_span(x, w, dst->cx0, dst->cx1, &dx0);
    int nh = c7__clip_span(y, h, dst->cy0, dst->cy1, &dy0);
    if (nw <= 0 || nh <= 0) {
        return;
    }
    sx += dx0 - x;
    sy += dy0 - y;
    const uint16_t *sp = src->px + (size_t)sy * src->w + sx;
    uint16_t *dp = dst->px + (size_t)dy0 * dst->w + dx0;
    size_t bytes = (size_t)nw * 2;
    if (dst->px == src->px && dy0 > sy) {
        /* Same buffer, moving down: copy bottom-up so rows are not overwritten first. */
        sp += (size_t)(nh - 1) * src->w;
        dp += (size_t)(nh - 1) * dst->w;
        while (nh--) {
            memmove(dp, sp, bytes);
            sp -= src->w;
            dp -= dst->w;
        }
        return;
    }
    while (nh--) {
        memmove(dp, sp, bytes);
        sp += src->w;
        dp += dst->w;
    }
}

/* ---- Row coverage buffer flush (polylines) ---- */

void c7__cov_row_flush(c7_surface_t *s, int x, int y, uint8_t *cov, int n, uint16_t c) {
    uint16_t *p = s->px + (size_t)y * s->w + x;
    uint32_t fgx = c7__expand(c);
    int i = 0;
    while (i < n) {
        uint32_t a = cov[i];
        if (a == 0) {
            /* Skip empty coverage a word at a time once aligned. */
            i++;
#if C7_HAVE_U32A
            while (i < n && ((uintptr_t)(cov + i) & 3u)) {
                if (cov[i]) {
                    break;
                }
                i++;
            }
            while (i + 4 <= n && !((uintptr_t)(cov + i) & 3u) && *(const c7_u32a_t *)(const void *)(cov + i) == 0) {
                i += 4;
            }
#endif
            continue;
        }
        if (a >= 252) {
            /* Run of full coverage. */
            int j = i + 1;
            while (j < n && cov[j] >= 252) {
                j++;
            }
            c7__span_fill(p + i, j - i, c);
            memset(cov + i, 0, (size_t)(j - i));
            i = j;
            continue;
        }
        if (a >= 4) {
            p[i] = c7__blend_x(p[i], fgx, c7__a5(a));
        }
        cov[i] = 0;
        i++;
    }
}

/* ---- Anti-aliased round shapes ---- */

/* |dx| limit (integer pixels) of the disc d <= rr (Q8) on a row at |dy| (px):
 * largest k >= 0 with k^2 + dy^2 <= (rr/256)^2, or -1 if none. */
static int disc_extent(int32_t rr, int dy) {
    if (rr < 0) {
        return -1;
    }
    int64_t r2 = (int64_t)rr * rr;              /* Q16 */
    int64_t d2 = ((int64_t)dy * dy) << 16;
    if (d2 > r2) {
        return -1;
    }
    return (int)(c7__isqrt64((uint64_t)(r2 - d2)) >> 8);
}

/* Coverage (0..255) of pixel at integer offset (dx, dy) from the shape core,
 * for disc radius r (Q8), minus inner disc radius ri (Q8; < -128 for none). */
C7_INLINE uint32_t shape_cov(int dx, int dy, int32_t r, int32_t ri) {
    uint32_t d2 = (uint32_t)(dx * dx + dy * dy);
    int32_t d;                                    /* Q8 */
    if (d2 < 65536u) {
        d = (int32_t)c7__isqrt32(d2 << 16);
    } else {
        d = (int32_t)c7__isqrt64((uint64_t)d2 << 16);
    }
    int32_t co = r + 128 - d;
    co = co < 0 ? 0 : (co > 256 ? 256 : co);
    int32_t ci = ri + 128 - d;
    ci = ci < 0 ? 0 : (ci > 256 ? 256 : ci);
    int32_t v = co - ci;
    return v >= 255 ? 255u : (uint32_t)(v < 0 ? 0 : v);
}

void c7__round_shape(c7_surface_t *s, int cxl, int cyt, int cxr, int cyb,
                     int32_t r, int32_t t, uint16_t c) {
    if (r <= 0 || cxr < cxl || cyb < cyt) {
        return;
    }
    int32_t ri = (t > 0 && t < r) ? r - t : -1024;  /* inner radius, Q8 */
    int reach = (r + 128 + 255) >> 8;              /* rows/cols beyond the core */
    int y0 = cyt - reach, y1 = cyb + reach + 1;
    if (y0 < s->cy0) {
        y0 = s->cy0;
    }
    if (y1 > s->cy1) {
        y1 = s->cy1;
    }
    uint32_t fgx = c7__expand(c);
    for (int y = y0; y < y1; y++) {
        int dy = y < cyt ? cyt - y : (y > cyb ? y - cyb : 0);
        /* Regions in |dx| (distance beyond the core in x): */
        int xo = disc_extent(r + 128, dy);         /* any outer coverage */
        if (xo < 0) {
            continue;
        }
        int xf = disc_extent(r - 128, dy);         /* full outer coverage up to here */
        int xi0 = -1, xif = -1;                    /* inner: zero up to xif, partial to xi0 */
        if (ri > -1024) {
            xif = disc_extent(ri - 128, dy);
            xi0 = disc_extent(ri + 128, dy);
        }
        uint16_t *row = s->px + (size_t)y * s->w;
        /* Core columns [cxl, cxr]: all at dx = 0, so one coverage value. */
        {
            uint32_t cv = shape_cov(0, dy, r, ri);
            int a;
            int n = c7__clip_span(cxl, cxr - cxl + 1, s->cx0, s->cx1, &a);
            if (cv >= 252) {
                c7__span_fill(row + a, n, c);
            } else if (cv >= 4) {
                c7__span_blend(row + a, n, fgx, c7__a5(cv));
            }
        }
        /* Left and right flanks: k = 1 .. xo pixels beyond the core. */
        for (int side = 0; side < 2; side++) {
            int k = 1;
            while (k <= xo) {
                int px = side ? cxr + k : cxl - k;
                /* Classify k. */
                if (k <= xif) {
                    /* Inside the inner disc: empty; jump to its edge. */
                    k = xif + 1;
                    continue;
                }
                if (k > xi0 && k <= xf) {
                    /* Fully covered run k .. xf. */
                    int kend = xf;
                    int a, n;
                    if (side) {
                        n = c7__clip_span(cxr + k, kend - k + 1, s->cx0, s->cx1, &a);
                    } else {
                        n = c7__clip_span(cxl - kend, kend - k + 1, s->cx0, s->cx1, &a);
                    }
                    c7__span_fill(row + a, n, c);
                    k = kend + 1;
                    continue;
                }
                if (px >= s->cx0 && px < s->cx1) {
                    uint32_t cv = shape_cov(k, dy, r, ri);
                    c7__plot_a8(row + px, c, fgx, cv);
                }
                k++;
            }
        }
    }
}

void c7_circle(c7_surface_t *s, int x, int y, int r, uint16_t c, int fill) {
    if (r < 0) {
        return;
    }
    if (r == 0) {
        c7_pixel(s, x, y, c);
        return;
    }
    /* Outline: 1 px ring just inside radius r, so it matches the filled disc's edge. */
    c7__round_shape(s, x, y, x, y, (int32_t)r << 8, fill ? 0 : 256, c);
}

void c7_ring(c7_surface_t *s, int x, int y, int r, int t, uint16_t c) {
    if (r <= 0 || t <= 0) {
        return;
    }
    c7__round_shape(s, x, y, x, y, (int32_t)r << 8, t >= r ? 0 : (int32_t)t << 8, c);
}

static void round_rect(c7_surface_t *s, int x, int y, int w, int h, int r, uint16_t c, int t) {
    if (w <= 0 || h <= 0) {
        return;
    }
    int m = (C7_MIN(w, h) - 1) / 2;
    if (r > m) {
        r = m;
    }
    if (r < 0) {
        r = 0;
    }
    if (t > 0 && (2 * t >= w || 2 * t >= h)) {
        t = 0;
    }
    if (r == 0) {
        if (t > 0) {
            c7_rect(s, x, y, w, h, c, t);
        } else {
            c7_fill_rect(s, x, y, w, h, c);
        }
        return;
    }
    /* Core rectangle of corner centres; the outer edge lies on the pixel
     * boundary, half a pixel beyond the outermost pixel centres. */
    int cxl = x + r, cxr = x + w - 1 - r, cyt = y + r, cyb = y + h - 1 - r;
    int32_t rq = ((int32_t)r << 8) + 128;
    if (t > 0 && t <= r) {
        /* Outline no thicker than the radius: one ring around the core. */
        c7__round_shape(s, cxl, cyt, cxr, cyb, rq, (int32_t)t << 8, c);
        return;
    }
    /* Filled, or an outline thicker than the radius (square inner corners):
     * the top and bottom r rows come from the filled shape, the rest are fills. */
    c7_surface_t sub = *s;
    int a, n;
    n = c7__clip_span(y, r, s->cy0, s->cy1, &a);
    if (n > 0) {
        sub.cy0 = (int16_t)a;
        sub.cy1 = (int16_t)(a + n);
        c7__round_shape(&sub, cxl, cyt, cxr, cyb, rq, 0, c);
    }
    n = c7__clip_span(y + h - r, r, s->cy0, s->cy1, &a);
    if (n > 0) {
        sub.cy0 = (int16_t)a;
        sub.cy1 = (int16_t)(a + n);
        c7__round_shape(&sub, cxl, cyt, cxr, cyb, rq, 0, c);
    }
    if (t <= 0) {
        c7_fill_rect(s, x, y + r, w, h - 2 * r, c);
        return;
    }
    c7_fill_rect(s, x, y + r, w, t - r, c);
    c7_fill_rect(s, x, y + h - t, w, t - r, c);
    c7_fill_rect(s, x, y + t, t, h - 2 * t, c);
    c7_fill_rect(s, x + w - t, y + t, t, h - 2 * t, c);
}

void c7_fill_round_rect(c7_surface_t *s, int x, int y, int w, int h, int r, uint16_t c) {
    round_rect(s, x, y, w, h, r, c, 0);
}

void c7_round_rect(c7_surface_t *s, int x, int y, int w, int h, int r, uint16_t c, int t) {
    round_rect(s, x, y, w, h, r, c, t < 1 ? 1 : t);
}
