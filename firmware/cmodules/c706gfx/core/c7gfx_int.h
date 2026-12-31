/*
 * c7gfx internal helpers shared by the core's .c files (not part of the
 * public contract; c7map.c may include it but should prefer c7gfx.h).
 *
 * Fixed point conventions used across the core:
 *   - Q8 coordinates (1/256 px) for sub-pixel geometry. A pixel's centre is at
 *     its integer coordinate, so pixel (i, j) has its centre at (i << 8, j << 8)
 *     and an integer API point (x, y) maps to (x << 8, y << 8).
 *   - Q16 for distances and parameters accumulated along a scanline.
 *   - Coverage/alpha 0..255; blending uses 5-bit weights (0..32).
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef C7GFX_INT_H
#define C7GFX_INT_H

#include <stdint.h>
#include <string.h>
#include "c7gfx.h"

#if defined(__GNUC__)
#define C7_INLINE static inline __attribute__((always_inline))
/* Only used on 4-byte aligned addresses (c7__span_fill aligns first). */
typedef uint32_t __attribute__((__may_alias__)) c7_u32a_t;
#define C7_HAVE_U32A 1
#else
#define C7_INLINE static inline
#define C7_HAVE_U32A 0
#endif

#define C7_MIN(a, b) ((a) < (b) ? (a) : (b))
#define C7_MAX(a, b) ((a) > (b) ? (a) : (b))

#define C7_RB_G_MASK 0x07E0F81Fu

/* Spread an RGB565 colour so that green sits in bits 21..26, with gaps. */
C7_INLINE uint32_t c7__expand(uint16_t c) {
    return ((uint32_t)c | ((uint32_t)c << 16)) & C7_RB_G_MASK;
}

/* Blend fg (already expanded) over bg with weight a in 0..32. Exact per field:
 * bg + floor((fg - bg) * a / 32). */
C7_INLINE uint16_t c7__blend_x(uint16_t bg, uint32_t fgx, uint32_t a) {
    uint32_t b = c7__expand(bg);
    b += ((fgx - b) * a) >> 5;
    b &= C7_RB_G_MASK;
    return (uint16_t)(b | (b >> 16));
}

/* 0..255 alpha to a 0..32 blend weight (255 -> 32, 0 -> 0). */
C7_INLINE uint32_t c7__a5(uint32_t a8) {
    return (a8 + 4) >> 3;
}

/* Integer square roots (floor). */
C7_INLINE uint32_t c7__isqrt32(uint32_t v) {
    uint32_t r = 0, bit = 1u << 30;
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
    return r;
}

uint32_t c7__isqrt64(uint64_t v);

/* Fill n pixels at p with c, using 32-bit stores where possible. */
C7_INLINE void c7__span_fill(uint16_t *p, int n, uint16_t c) {
    if (n <= 0) {
        return;
    }
#if C7_HAVE_U32A
    if ((uintptr_t)p & 2u) {
        *p++ = c;
        n--;
    }
    {
        uint32_t c2 = (uint32_t)c | ((uint32_t)c << 16);
        c7_u32a_t *q = (c7_u32a_t *)(void *)p;
        int m = n >> 1;
        while (m >= 4) {
            q[0] = c2;
            q[1] = c2;
            q[2] = c2;
            q[3] = c2;
            q += 4;
            m -= 4;
        }
        while (m--) {
            *q++ = c2;
        }
        p = (uint16_t *)(void *)q;
        if (n & 1) {
            *p = c;
        }
    }
#else
    while (n--) {
        *p++ = c;
    }
#endif
}

/* Blend n pixels at p towards fgx (expanded) with weight a (1..31). */
C7_INLINE void c7__span_blend(uint16_t *p, int n, uint32_t fgx, uint32_t a) {
    /* Precompute fg*a; per pixel b*(32-a) + fg*a fits in 32 bits (max 63*32). */
    uint32_t fa = fgx * a;
    uint32_t ia = 32 - a;
    while (n-- > 0) {
        uint32_t b = c7__expand(*p);
        b = ((b * ia + fa) >> 5) & C7_RB_G_MASK;
        *p++ = (uint16_t)(b | (b >> 16));
    }
}

/* Blend one pixel (no clip test) with 0..255 alpha. */
C7_INLINE void c7__plot_a8(uint16_t *p, uint16_t c, uint32_t fgx, uint32_t a8) {
    if (a8 >= 252) {
        *p = c;
    } else if (a8 >= 4) {
        *p = c7__blend_x(*p, fgx, c7__a5(a8));
    }
}

/* Clip [x, x + w) to [lo, hi); returns the clipped length (<= 0 when empty). */
C7_INLINE int c7__clip_span(int x, int w, int lo, int hi, int *out_x) {
    int64_t a = x, b = (int64_t)x + w;
    if (a < lo) {
        a = lo;
    }
    if (b > hi) {
        b = hi;
    }
    *out_x = (int)a;
    return b > a ? (int)(b - a) : 0;
}

/*
 * Draw the row coverage buffer cov[0 .. n) (alpha 0..255) onto row y starting
 * at x (already clipped), then zero the buffer. Used by polylines.
 */
void c7__cov_row_flush(c7_surface_t *s, int x, int y, uint8_t *cov, int n, uint16_t c);

/*
 * Anti-aliased "round shape" rows: the set of points within radius r of the
 * axis-aligned rectangle of centres [cxl, cxr] x [cyt, cyb] (integer pixel
 * centres), optionally minus the points within radius r - t (a ring of
 * thickness t). r and t in Q8; t <= 0 means filled.
 */
void c7__round_shape(c7_surface_t *s, int cxl, int cyt, int cxr, int cyb,
                     int32_t r_q8, int32_t t_q8, uint16_t c);

#endif /* C7GFX_INT_H */
