/*
 * c7gfx: portable drawing core for the c706 firmware.
 *
 * Contract shared by the MicroPython binding (mod_gfx.c), the host library
 * used by the simulator (libc706gfx.so via ctypes) and the map tile renderer
 * (c7map.h). Plain C99, no MicroPython or ESP-IDF headers, no allocation:
 * callers own every buffer.
 *
 * Pixels are RGB565 in native (little-endian) uint16 order, row-major,
 * stride = width. See docs/design/architecture.md, "Native module gfx".
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef C7GFX_H
#define C7GFX_H

#include <stdint.h>
#include <stddef.h>

#ifdef __cplusplus
extern "C" {
#endif

#define C7_NO_DATA (-32768)

typedef struct {
    uint16_t *px;      /* width * height pixels */
    int16_t w, h;
    /* clip rectangle, inclusive-exclusive: x0 <= x < x1, y0 <= y < y1 */
    int16_t cx0, cy0, cx1, cy1;
} c7_surface_t;

/* A parsed .c7f font; points into caller-owned file data (must outlive it). */
typedef struct {
    const uint8_t *data;
    size_t len;
    uint16_t height, ascent, descent, count, flags;
    const uint8_t *glyphs;   /* count * 16-byte records */
} c7_font_t;

static inline uint16_t c7_rgb(uint8_t r, uint8_t g, uint8_t b) {
    return (uint16_t)(((r & 0xF8) << 8) | ((g & 0xFC) << 3) | (b >> 3));
}

/* Surface setup: px must hold w*h pixels. Clip is reset to the full surface. */
void c7_surface_init(c7_surface_t *s, uint16_t *px, int w, int h);
void c7_set_clip(c7_surface_t *s, int x, int y, int w, int h);
void c7_clear_clip(c7_surface_t *s);

/* Primitives; every one honours the clip rectangle. */
void c7_fill(c7_surface_t *s, uint16_t c);
void c7_fill_rect(c7_surface_t *s, int x, int y, int w, int h, uint16_t c);
void c7_blend_rect(c7_surface_t *s, int x, int y, int w, int h, uint16_t c, uint8_t alpha);
void c7_rect(c7_surface_t *s, int x, int y, int w, int h, uint16_t c, int t);
void c7_hline(c7_surface_t *s, int x, int y, int w, uint16_t c);
void c7_vline(c7_surface_t *s, int x, int y, int h, uint16_t c);
/* Anti-aliased line; width in pixels (1 = Wu line, >1 = thick AA). */
void c7_line(c7_surface_t *s, int x0, int y0, int x1, int y1, uint16_t c, int width);
/* xy: n points as x0,y0,x1,y1,...; closed joins last to first. */
void c7_polyline(c7_surface_t *s, const int16_t *xy, int n, uint16_t c, int width, int closed);
/* Even-odd scanline fill of a polygon (n points). */
void c7_fill_poly(c7_surface_t *s, const int16_t *xy, int n, uint16_t c);
void c7_circle(c7_surface_t *s, int x, int y, int r, uint16_t c, int fill);
/* Copy a rectangle of src (sx, sy, w, h; w or h < 0 = to the edge) to dst at x, y. */
void c7_blit(c7_surface_t *dst, const c7_surface_t *src, int x, int y, int sx, int sy, int w, int h);

/* Fonts. c7_font_parse returns 0 on success, negative on a bad file. */
int c7_font_parse(c7_font_t *f, const uint8_t *data, size_t len);
/* Advance width of a UTF-8 string. */
int c7_text_width(const c7_font_t *f, const char *s, size_t len);
/* Draw UTF-8 text with its top-left at x, y (baseline = y + ascent); returns advance width. */
int c7_text(c7_surface_t *s, const c7_font_t *f, const char *str, size_t len, int x, int y, uint16_t c);

/*
 * Zone-coloured history graph in the rectangle x, y, w, h.
 * values: ring of n int16 samples (n >= w; C7_NO_DATA = gap), zones: ring of n
 * zone indices, palette: npal colours (zone index clamped to npal-1),
 * head: index of the newest sample; the newest sample is drawn at the right
 * edge, one sample per pixel column, older to the left.
 * mode 0: filled columns from the bottom; 1: 2 px line only.
 */
void c7_graph(c7_surface_t *s, int x, int y, int w, int h,
              const int16_t *values, const uint8_t *zones, int n,
              const uint16_t *palette, int npal, int head,
              int vmin, int vmax, int mode);

/* ---- Additions (graphics agent, 2026-12-27); existing signatures above are unchanged. ---- */

/* Single pixels (clipped). alpha 0..255. */
void c7_pixel(c7_surface_t *s, int x, int y, uint16_t c);
void c7_blend_pixel(c7_surface_t *s, int x, int y, uint16_t c, uint8_t alpha);

/* Anti-aliased rounded rectangle, filled or as an outline of thickness t >= 1.
 * r is clamped to half the smaller side; r = 0 gives a plain rectangle. */
void c7_fill_round_rect(c7_surface_t *s, int x, int y, int w, int h, int r, uint16_t c);
void c7_round_rect(c7_surface_t *s, int x, int y, int w, int h, int r, uint16_t c, int t);
/* Anti-aliased ring: outer radius r, thickness t (t >= r gives a filled disc). */
void c7_ring(c7_surface_t *s, int x, int y, int r, int t, uint16_t c);

/*
 * Sub-pixel variants for the map renderer. Coordinates and widths are Q8
 * fixed point (1/256 px, C7_FX_ONE = 1 px); an integer point (x, y) is the
 * centre of pixel (x, y), so (x << 8, y << 8) is the same point.
 * Lines are capsules (round caps); a polyline is the union of its segments'
 * capsules (round joins, no double-blended seams).
 */
#define C7_FX_SHIFT 8
#define C7_FX_ONE (1 << C7_FX_SHIFT)
void c7_line_fx(c7_surface_t *s, int32_t x0, int32_t y0, int32_t x1, int32_t y1,
                uint16_t c, int32_t width);
void c7_polyline_fx(c7_surface_t *s, const int32_t *xy, int n, uint16_t c,
                    int32_t width, int closed);
void c7_fill_poly_fx(c7_surface_t *s, const int32_t *xy, int n, uint16_t c);
/*
 * 1 px anti-aliased polyline through n Q8 points (Wu's algorithm at sub-pixel
 * positions; graphics agent, 2026-12-27). Along each segment's major axis it
 * covers the pixels whose centres lie in [start, end), the last segment also
 * its end, so straight runs draw every pixel column once. Several times
 * cheaper than c7_polyline_fx; for map lines up to about 1.25 px.
 */
void c7_hairline_fx(c7_surface_t *s, const int32_t *xy, int n, uint16_t c);

/*
 * UTF-8: decode one code point at *p (p < end) and advance *p. Malformed,
 * overlong, surrogate or truncated sequences yield 0xFFFD and consume one byte.
 */
uint32_t c7_utf8_next(const uint8_t **p, const uint8_t *end);
/* Font glyph record (16 bytes, see the .c7f format) for cp, or NULL. */
const uint8_t *c7_font_find(const c7_font_t *f, uint32_t cp);

/* c7_font_parse error codes. */
#define C7_FONT_ESHORT   (-1)   /* shorter than the header or the glyph table */
#define C7_FONT_EMAGIC   (-2)   /* not "C7F1" */
#define C7_FONT_EFLAGS   (-3)   /* unsupported flags (bit0, 4-bit alpha, is required) */
#define C7_FONT_EORDER   (-4)   /* glyph records not sorted by code point / duplicates */
#define C7_FONT_ERANGE   (-5)   /* a glyph bitmap lies outside the data */

/* .c7f header flags. bit1 is an extension (graphics agent, 2026-12-27): the
 * record's yoff is an unsigned byte measured down from the top of the line
 * (bitmap top = y + yoff) instead of i8 up from the baseline; used by fonts
 * whose glyphs rise more than 127 px above the baseline. */
#define C7_FONT_ALPHA4    0x0001
#define C7_FONT_YOFF_TOP  0x0002

#ifdef __cplusplus
}
#endif

#endif /* C7GFX_H */
