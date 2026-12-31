/*
 * c7map: region pack tile renderer for the c706 firmware.
 *
 * Decodes tile payloads (format in docs/design/maps.md: groups of features
 * per style class, delta + zigzag varint coordinates in 4096-unit tile space)
 * and draws them through the sub-pixel c7gfx.h primitives (c7_polyline_fx,
 * c7_fill_poly_fx) with a screen transform (offset, scale, rotation).
 * Plain C99, no allocation, no MicroPython or ESP-IDF headers.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef C7MAP_H
#define C7MAP_H

#include <stdint.h>
#include <stddef.h>
#include "c7gfx.h"

#ifdef __cplusplus
extern "C" {
#endif

#define C7MAP_MAXTILES 32      /* tiles per c7map_render call */
#define C7MAP_MAXPTS 2048      /* points per area feature (all rings + bridges) */
#define C7MAP_STYLE_LEN 8      /* bytes per class in a style table */

/* Lines this wide or thinner (1/256 px) are drawn as 1 px sub-pixel Wu
 * hairlines (c7_hairline_fx) instead of with the coverage rasteriser (much
 * cheaper). */
#ifndef C7MAP_THIN_W8
#define C7MAP_THIN_W8 320
#endif

/* 1: snap hairline points to pixel centres first (the look before
 * 2026-12-27: crisper on axis-aligned streets, but lines jump by up to half
 * a pixel as the map pans or turns). */
#ifndef C7MAP_HAIRLINE_SNAP
#define C7MAP_HAIRLINE_SNAP 0
#endif

/* Where the static context (its 16 KB point buffer) lives; the firmware may
 * put it in PSRAM. */
#ifndef C7MAP_BUF_ATTR
#define C7MAP_BUF_ATTR
#endif

#define C7MAP_KIND_LINE 0
#define C7MAP_KIND_AREA 1

#define C7MAP_ERR_ARGS (-1)
#define C7MAP_ERR_DATA (-2)    /* a payload was truncated or malformed */
#define C7MAP_ERR_CANCEL (-3)  /* the context's cancel flag was set: stopped early */

/* Counters of a c7map_render call (for tuning and tests). */
typedef struct {
    uint32_t groups, features, points, lines_drawn, polys_drawn, culled, errors;
} c7map_stats_t;

typedef struct {
    const uint8_t *p, *end;
    uint32_t left;             /* groups not yet consumed */
} c7map_cursor_t;

typedef struct {
    int32_t c, s, scale;       /* rotation Q14, px per tile unit Q16 */
    int32_t ox8, oy8;
} c7map_xform_t;

/*
 * Working state of one renderer: the point buffer, the per-tile tables and
 * the counters. c7map_render and c7map_polyline use one static context, so
 * only one task may call them; another task (the firmware's core-0 raster
 * worker, docs/design/maps.md "Core-0 raster worker") renders with its own
 * context through the _ctx functions, at the same time, on another surface
 * or another part of one. About 17 KB.
 *
 * cancel: when not NULL and *cancel becomes nonzero, a render in progress
 * stops at the next feature and returns C7MAP_ERR_CANCEL (what it drew
 * stays drawn).
 */
typedef struct {
    int32_t buf[2 * C7MAP_MAXPTS];
    c7map_cursor_t cur[C7MAP_MAXTILES];
    c7map_xform_t xf[C7MAP_MAXTILES];
    c7map_stats_t stats;
    volatile const int *cancel;
} c7map_ctx_t;

void c7map_ctx_init(c7map_ctx_t *ctx);
const c7map_stats_t *c7map_ctx_stats(const c7map_ctx_t *ctx);

/*
 * Style table: nstyle records of C7MAP_STYLE_LEN bytes, indexed by class id,
 * little-endian: u16 colour (RGB565), u16 casing colour, u8 width in 1/8 px
 * (0 = do not draw the class), u8 casing width in 1/8 px (total width, 0 =
 * no casing; lines only), u8 flags (reserved, 0), u8 reserved (0).
 *
 * Classes are drawn in id order across all tiles of one call (class-major),
 * so features that meet at tile edges keep their order. Line classes with a
 * casing that are adjacent in id order form a run: the casings of the whole
 * run are drawn first, then the fills.
 */

/*
 * Draw ntiles payloads. tiles[i] / lens[i] are the payload bytes (NULL or
 * length 0 = nothing); origins8[2*i], origins8[2*i+1] are the screen position
 * of tile i's origin (tile unit 0,0) in 1/256 px (C7_FX). scale_q16: screen
 * px per tile unit in Q16 (4096 = a 4096-unit tile drawn 256 px wide).
 * cos_q14 / sin_q14: rotation (16384 = 1.0): screen = origin + R*scale*(u,v)
 * with R = [[c, -s], [s, c]] (y down, positive angle turns clockwise).
 * Honours the surface clip rectangle.
 * Returns the number of features decoded, or a negative C7MAP_ERR_*.
 */
int c7map_render(c7_surface_t *s, const uint8_t *const *tiles, const uint32_t *lens,
                 const int32_t *origins8, int ntiles, const uint8_t *style, int nstyle,
                 int32_t scale_q16, int cos_q14, int sin_q14);
int c7map_render_ctx(c7map_ctx_t *ctx, c7_surface_t *s, const uint8_t *const *tiles,
                     const uint32_t *lens, const int32_t *origins8, int ntiles,
                     const uint8_t *style, int nstyle, int32_t scale_q16, int cos_q14,
                     int sin_q14);

/*
 * Draw an overlay polyline given in integer world units (Z21 units in the
 * Python layer). pts: n points as x0,y0,x1,y1,...; (cx, cy): the world point
 * drawn at screen (ox8, oy8) (1/256 px); k_q24: screen px per world unit in
 * Q24; width8: line width in 1/256 px. Segments are clipped to the surface
 * clip rectangle (grown by the width) first, so far-away points cost nothing.
 * Returns the number of polyline pieces drawn.
 */
int c7map_polyline(c7_surface_t *s, const int32_t *pts, int n, int32_t cx, int32_t cy,
                   int32_t ox8, int32_t oy8, int32_t k_q24, int cos_q14, int sin_q14,
                   uint16_t colour, int32_t width8);
int c7map_polyline_ctx(c7map_ctx_t *ctx, c7_surface_t *s, const int32_t *pts, int n,
                       int32_t cx, int32_t cy, int32_t ox8, int32_t oy8, int32_t k_q24,
                       int cos_q14, int sin_q14, uint16_t colour, int32_t width8);

/*
 * Labels (docs/design/map-labels.md): the payload's label group (class
 * C7MAP_LABEL_CLASS, kind C7MAP_KIND_LABEL, the last group) read without
 * drawing anything. For every label whose lowest display zoom is <= zoom and
 * whose anchor lands inside [x0, x1) x [y0, y1) (px, after the same
 * transform as c7map_render with the tile origin ox8, oy8), writes one
 * record of C7MAP_LREC int32 to out: x, y (px), label class, prio, key,
 * value (C7MAP_NO_VALUE when none), tag, offset of the UTF-8 text from the
 * start of the payload, text length in bytes. Stops at maxn records.
 * Returns the records written (0 when the payload has no label group or a
 * label group version it does not know), or C7MAP_ERR_DATA when the payload
 * is malformed (records written before that are not counted).
 */
#define C7MAP_LABEL_CLASS 255
#define C7MAP_KIND_LABEL 2
#define C7MAP_LABEL_VERSION 1
#define C7MAP_LREC 9
#define C7MAP_NO_VALUE INT32_MIN
int c7map_labels(const uint8_t *tile, uint32_t len, int32_t ox8, int32_t oy8,
                 int32_t scale_q16, int cos_q14, int sin_q14, int zoom,
                 int32_t x0, int32_t y0, int32_t x1, int32_t y1, int tag,
                 int32_t *out, int maxn);

/* Counters of the last c7map_render call (the static context). */
const c7map_stats_t *c7map_last_stats(void);

#ifdef __cplusplus
}
#endif

#endif /* C7MAP_H */
