/*
 * c7gfx: .c7f font parsing, UTF-8 decoding and 4-bit alpha glyph blending.
 *
 * Glyph record (16 bytes, little-endian):
 *   u32 codepoint, u32 bitmap offset (from file start), u8 w, u8 h,
 *   i8 xoff, i8 yoff, u8 advance, u8 reserved[3]
 * The bitmap's top-left pixel is at (pen_x + xoff, baseline - yoff): xoff is
 * the left bearing, yoff the distance from the baseline up to the bitmap's
 * top row (FreeType's bitmap_left / bitmap_top). With header flag bit1
 * (C7_FONT_YOFF_TOP, for fonts taller than i8 allows) yoff is instead an
 * unsigned byte from the top of the line: bitmap top = y + yoff.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include "c7gfx_int.h"

#define HDR_SIZE 16
#define REC_SIZE 16

C7_INLINE uint16_t rd16(const uint8_t *p) {
    return (uint16_t)(p[0] | (p[1] << 8));
}

C7_INLINE uint32_t rd32(const uint8_t *p) {
    return (uint32_t)p[0] | ((uint32_t)p[1] << 8) | ((uint32_t)p[2] << 16) | ((uint32_t)p[3] << 24);
}

int c7_font_parse(c7_font_t *f, const uint8_t *data, size_t len) {
    memset(f, 0, sizeof(*f));
    if (data == NULL || len < HDR_SIZE) {
        return C7_FONT_ESHORT;
    }
    if (data[0] != 'C' || data[1] != '7' || data[2] != 'F' || data[3] != '1') {
        return C7_FONT_EMAGIC;
    }
    uint16_t height = rd16(data + 4), ascent = rd16(data + 6), descent = rd16(data + 8);
    uint16_t count = rd16(data + 10), flags = rd16(data + 12);
    if ((flags & C7_FONT_ALPHA4) == 0 || (flags & ~(C7_FONT_ALPHA4 | C7_FONT_YOFF_TOP)) != 0) {
        return C7_FONT_EFLAGS;
    }
    size_t table_end = HDR_SIZE + (size_t)count * REC_SIZE;
    if (table_end > len) {
        return C7_FONT_ESHORT;
    }
    const uint8_t *g = data + HDR_SIZE;
    uint32_t prev = 0;
    for (unsigned i = 0; i < count; i++, g += REC_SIZE) {
        uint32_t cp = rd32(g);
        if (i > 0 && cp <= prev) {
            return C7_FONT_EORDER;
        }
        prev = cp;
        uint32_t off = rd32(g + 4);
        size_t bytes = (size_t)((g[8] + 1) >> 1) * g[9];
        if (bytes && (off < table_end || off > len || bytes > len - off)) {
            return C7_FONT_ERANGE;
        }
    }
    f->data = data;
    f->len = len;
    f->height = height;
    f->ascent = ascent;
    f->descent = descent;
    f->count = count;
    f->flags = flags;
    f->glyphs = data + HDR_SIZE;
    return 0;
}

const uint8_t *c7_font_find(const c7_font_t *f, uint32_t cp) {
    if (f == NULL || f->count == 0) {
        return NULL;
    }
    const uint8_t *g = f->glyphs;
    /* Fast path: dense runs (ASCII, digits) index directly from the first code point. */
    uint32_t first = rd32(g);
    if (cp >= first && cp - first < f->count) {
        const uint8_t *r = g + (size_t)(cp - first) * REC_SIZE;
        if (rd32(r) == cp) {
            return r;
        }
    }
    int lo = 0, hi = (int)f->count - 1;
    while (lo <= hi) {
        int mid = (lo + hi) >> 1;
        const uint8_t *r = g + (size_t)mid * REC_SIZE;
        uint32_t v = rd32(r);
        if (v == cp) {
            return r;
        }
        if (v < cp) {
            lo = mid + 1;
        } else {
            hi = mid - 1;
        }
    }
    return NULL;
}

uint32_t c7_utf8_next(const uint8_t **pp, const uint8_t *end) {
    const uint8_t *p = *pp;
    uint32_t c = *p;
    if (c < 0x80) {
        *pp = p + 1;
        return c;
    }
    int n;
    uint32_t min;
    if ((c & 0xE0) == 0xC0) {
        n = 1;
        c &= 0x1F;
        min = 0x80;
    } else if ((c & 0xF0) == 0xE0) {
        n = 2;
        c &= 0x0F;
        min = 0x800;
    } else if ((c & 0xF8) == 0xF0) {
        n = 3;
        c &= 0x07;
        min = 0x10000;
    } else {
        *pp = p + 1;
        return 0xFFFD;
    }
    if (end - p <= n) {
        *pp = p + 1;
        return 0xFFFD;
    }
    for (int i = 1; i <= n; i++) {
        if ((p[i] & 0xC0) != 0x80) {
            *pp = p + 1;
            return 0xFFFD;
        }
        c = (c << 6) | (p[i] & 0x3F);
    }
    if (c < min || c > 0x10FFFF || (c >= 0xD800 && c <= 0xDFFF)) {
        *pp = p + 1;
        return 0xFFFD;
    }
    *pp = p + n + 1;
    return c;
}

/* Glyph for cp, or the font's '?' for a missing one (NULL if neither). */
C7_INLINE const uint8_t *glyph_or_q(const c7_font_t *f, uint32_t cp) {
    const uint8_t *g = c7_font_find(f, cp);
    return g ? g : c7_font_find(f, '?');
}

int c7_text_width(const c7_font_t *f, const char *str, size_t len) {
    const uint8_t *p = (const uint8_t *)str, *end = p + len;
    int w = 0;
    while (p < end) {
        const uint8_t *g = glyph_or_q(f, c7_utf8_next(&p, end));
        if (g) {
            w += g[12];
        }
    }
    return w;
}

/* 4-bit alpha to 5-bit blend weight: round(n * 32 / 15). */
static const uint8_t A4_TO_A5[16] = { 0, 2, 4, 6, 9, 11, 13, 15, 17, 19, 21, 23, 26, 28, 30, 32 };

C7_INLINE void plot4(uint16_t *d, uint32_t nib, uint16_t c, uint32_t fgx) {
    if (nib == 15) {
        *d = c;
    } else if (nib) {
        *d = c7__blend_x(*d, fgx, A4_TO_A5[nib]);
    }
}

static void draw_glyph(c7_surface_t *s, const c7_font_t *f, const uint8_t *g,
                       int gx, int gy, uint16_t c, uint32_t fgx) {
    int w = g[8], h = g[9];
    if (w == 0 || h == 0) {
        return;
    }
    int i0 = s->cx0 - gx, i1 = s->cx1 - gx, r0 = s->cy0 - gy, r1 = s->cy1 - gy;
    if (i0 < 0) {
        i0 = 0;
    }
    if (r0 < 0) {
        r0 = 0;
    }
    if (i1 > w) {
        i1 = w;
    }
    if (r1 > h) {
        r1 = h;
    }
    if (i0 >= i1 || r0 >= r1) {
        return;
    }
    int bpr = (w + 1) >> 1;
    const uint8_t *src = f->data + rd32(g + 4) + (size_t)r0 * bpr;
    uint16_t *dst = s->px + (size_t)(gy + r0) * s->w + gx;
    for (int r = r0; r < r1; r++, src += bpr, dst += s->w) {
        const uint8_t *sp = src + (i0 >> 1);
        uint16_t *dp = dst + i0;
        int i = i0;
        if (i & 1) {
            plot4(dp++, *sp++ & 15u, c, fgx);
            i++;
        }
        for (; i + 1 < i1; i += 2, dp += 2) {
            uint32_t b = *sp++;
            if (b == 0) {
                continue;
            }
            if (b == 0xFF) {
                dp[0] = c;
                dp[1] = c;
                continue;
            }
            plot4(dp, b >> 4, c, fgx);
            plot4(dp + 1, b & 15u, c, fgx);
        }
        if (i < i1) {
            plot4(dp, (uint32_t)*sp >> 4, c, fgx);
        }
    }
}

int c7_text(c7_surface_t *s, const c7_font_t *f, const char *str, size_t len, int x, int y, uint16_t c) {
    const uint8_t *p = (const uint8_t *)str, *end = p + len;
    int pen = x;
    int base = y + f->ascent;
    uint32_t fgx = c7__expand(c);
    int ytop = f->flags & C7_FONT_YOFF_TOP;
    /* Glyph rows lie within y - 127 .. y + ascent + 128 + 255 (or y .. y + 510
     * for top-relative offsets). */
    int visible = s->cx1 > s->cx0 && y - 127 < s->cy1 && y + f->ascent + 512 > s->cy0;
    while (p < end) {
        const uint8_t *g = glyph_or_q(f, c7_utf8_next(&p, end));
        if (!g) {
            continue;
        }
        if (visible) {
            int gx = pen + (int8_t)g[10];
            if (gx < s->cx1 && gx + g[8] > s->cx0) {
                int gy = ytop ? y + g[11] : base - (int8_t)g[11];
                draw_glyph(s, f, g, gx, gy, c, fgx);
            }
        }
        pen += g[12];
    }
    return pen - x;
}
