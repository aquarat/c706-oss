/*
 * gfx: MicroPython binding of the c7gfx drawing core.
 *
 * API: docs/design/architecture.md ("Native module gfx") and docs/design/gfx.md.
 * The host twin is sim/hostmods/gfx.py; keep the two in step.
 *
 * Surface pixels: on the ESP32 they come from PSRAM outside the GC heap
 * (heap_caps_aligned_alloc, 64-byte aligned for DMA), freed by deinit() or the
 * finaliser, so a 300 KB framebuffer never fragments the Python heap. Without
 * PSRAM (or on other ports) they come from the GC heap.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <string.h>

#include "py/obj.h"
#include "py/runtime.h"
#include "py/binary.h"

#include "mod_gfx.h"
#include "c7gil.h"

#if defined(ESP_PLATFORM)
#include "esp_heap_caps.h"
#define GFX_HEAP_CAPS (1)
#else
#define GFX_HEAP_CAPS (0)
#endif

#define GFX_LIM (1 << 20)     /* coordinates are clamped to +-2^20 */

typedef struct {
    mp_obj_base_t base;
    c7_surface_t s;
    uint8_t ext;              /* 1: pixels from heap_caps (not GC) */
} gfx_surface_obj_t;

typedef struct {
    mp_obj_base_t base;
    c7_font_t f;
    mp_obj_t data;            /* keeps the font bytes alive (frozen bytes stay in flash) */
} gfx_font_obj_t;

/* ---- argument helpers ---- */

static int gi(mp_obj_t o) {
    mp_int_t v = mp_obj_get_int(o);
    if (v < -GFX_LIM) {
        v = -GFX_LIM;
    } else if (v > GFX_LIM) {
        v = GFX_LIM;
    }
    return (int)v;
}

static uint16_t gcol(mp_obj_t o) {
    return (uint16_t)(mp_obj_get_int_truncated(o) & 0xFFFF);
}

static int gu8(mp_obj_t o) {
    mp_int_t v = mp_obj_get_int(o);
    return v < 0 ? 0 : (v > 255 ? 255 : (int)v);
}

static int is_byte_tc(int tc) {
    return tc == 'B' || tc == 'b' || tc == BYTEARRAY_TYPECODE;
}

/* A read-only view of 16-bit words: array('h'/'H') or an even-length byte buffer. */
static const void *get_words(mp_obj_t o, size_t *n, const char *what) {
    mp_buffer_info_t bi;
    mp_get_buffer_raise(o, &bi, MP_BUFFER_READ);
    int tc = bi.typecode & 0x7F;
    if (tc == 'h' || tc == 'H') {
        /* ok */
    } else if (is_byte_tc(tc)) {
        if (bi.len & 1) {
            mp_raise_msg_varg(&mp_type_ValueError, MP_ERROR_TEXT("%s: odd byte length"), what);
        }
    } else {
        mp_raise_msg_varg(&mp_type_TypeError, MP_ERROR_TEXT("%s: expected array('h'), array('H') or bytes"), what);
    }
    if ((uintptr_t)bi.buf & 1) {
        mp_raise_msg_varg(&mp_type_ValueError, MP_ERROR_TEXT("%s: buffer not 2-byte aligned"), what);
    }
    *n = bi.len / 2;
    return bi.buf;
}

/* Work big enough to release the GIL for (c7gil.h). */
static int big_area(int w, int h) {
    return w > 0 && h > 0 && (long)w * h >= C7_GIL_MIN_PX;
}

static gfx_surface_obj_t *surf(mp_obj_t o) {
    if (!mp_obj_is_type(o, &gfx_surface_type)) {
        mp_raise_TypeError(MP_ERROR_TEXT("expected a gfx.Surface"));
    }
    gfx_surface_obj_t *self = MP_OBJ_TO_PTR(o);
    if (self->s.px == NULL) {
        mp_raise_ValueError(MP_ERROR_TEXT("Surface is deinitialised"));
    }
    return self;
}

c7_surface_t *c7_gfx_get_surface(mp_obj_t obj) {
    return &surf(obj)->s;
}

const c7_font_t *c7_gfx_get_font(mp_obj_t obj) {
    if (!mp_obj_is_type(obj, &gfx_font_type)) {
        mp_raise_TypeError(MP_ERROR_TEXT("expected a gfx.Font"));
    }
    gfx_font_obj_t *self = MP_OBJ_TO_PTR(obj);
    return &self->f;
}

/* ---- gfx.rgb ---- */

static mp_obj_t gfx_rgb(mp_obj_t r, mp_obj_t g, mp_obj_t b) {
    return MP_OBJ_NEW_SMALL_INT(c7_rgb((uint8_t)mp_obj_get_int_truncated(r),
        (uint8_t)mp_obj_get_int_truncated(g), (uint8_t)mp_obj_get_int_truncated(b)));
}
static MP_DEFINE_CONST_FUN_OBJ_3(gfx_rgb_obj, gfx_rgb);

/* ---- Surface ---- */

static void surface_free(gfx_surface_obj_t *self) {
    if (self->s.px != NULL) {
        if (c7map_release_pixels) {
            c7map_release_pixels(self->s.px);   /* a raster job drawing here stops first */
        }
        #if GFX_HEAP_CAPS
        if (self->ext) {
            heap_caps_free(self->s.px);
        }
        #endif
        /* GC-heap pixels are reclaimed by the collector once unreferenced. */
        self->s.px = NULL;
    }
}

static mp_obj_t surface_make_new(const mp_obj_type_t *type, size_t n_args, size_t n_kw, const mp_obj_t *args) {
    mp_arg_check_num(n_args, n_kw, 2, 2, false);
    mp_int_t w = mp_obj_get_int(args[0]), h = mp_obj_get_int(args[1]);
    if (w <= 0 || h <= 0 || w > 32767 || h > 32767) {
        mp_raise_ValueError(MP_ERROR_TEXT("bad surface size"));
    }
    size_t bytes = (size_t)w * (size_t)h * 2;
    gfx_surface_obj_t *self = mp_obj_malloc_with_finaliser(gfx_surface_obj_t, type);
    self->ext = 0;
    self->s.px = NULL;
    uint16_t *px = NULL;
    #if GFX_HEAP_CAPS
    px = heap_caps_aligned_alloc(64, bytes, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (px != NULL) {
        self->ext = 1;
    }
    #endif
    if (px == NULL) {
        px = m_malloc(bytes);
    }
    memset(px, 0, bytes);
    c7_surface_init(&self->s, px, (int)w, (int)h);
    return MP_OBJ_FROM_PTR(self);
}

static mp_obj_t surface_del(mp_obj_t self_in) {
    surface_free(MP_OBJ_TO_PTR(self_in));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(surface_del_obj, surface_del);

static void surface_attr(mp_obj_t self_in, qstr attr, mp_obj_t *dest) {
    if (dest[0] == MP_OBJ_NULL) {
        gfx_surface_obj_t *self = MP_OBJ_TO_PTR(self_in);
        if (attr == MP_QSTR_width) {
            dest[0] = MP_OBJ_NEW_SMALL_INT(self->s.w);
            return;
        }
        if (attr == MP_QSTR_height) {
            dest[0] = MP_OBJ_NEW_SMALL_INT(self->s.h);
            return;
        }
        /* Continue with the methods in locals_dict. */
        dest[1] = MP_OBJ_SENTINEL;
    }
}

static mp_int_t surface_get_buffer(mp_obj_t self_in, mp_buffer_info_t *bi, mp_uint_t flags) {
    (void)flags;
    gfx_surface_obj_t *self = MP_OBJ_TO_PTR(self_in);
    if (self->s.px == NULL) {
        return 1;
    }
    bi->buf = self->s.px;
    bi->len = (size_t)self->s.w * self->s.h * 2;
    bi->typecode = 'B';
    return 0;
}

static mp_obj_t surface_buffer(mp_obj_t self_in) {
    gfx_surface_obj_t *self = surf(self_in);
    return mp_obj_new_memoryview('B', (size_t)self->s.w * self->s.h * 2, self->s.px);
}
static MP_DEFINE_CONST_FUN_OBJ_1(surface_buffer_obj, surface_buffer);

static mp_obj_t surface_fill(mp_obj_t self_in, mp_obj_t c) {
    c7_surface_t *s = &surf(self_in)->s;
    uint16_t col = gcol(c);
    C7_NOGIL_IF(s->w * s->h >= C7_GIL_MIN_PX, c7_fill(s, col));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_2(surface_fill_obj, surface_fill);

static mp_obj_t surface_fill_rect(size_t n_args, const mp_obj_t *args) {
    (void)n_args;
    c7_surface_t *s = &surf(args[0])->s;
    int x = gi(args[1]), y = gi(args[2]), w = gi(args[3]), h = gi(args[4]);
    uint16_t col = gcol(args[5]);
    C7_NOGIL_IF(big_area(w, h), c7_fill_rect(s, x, y, w, h, col));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(surface_fill_rect_obj, 6, 6, surface_fill_rect);

static mp_obj_t surface_blend_rect(size_t n_args, const mp_obj_t *args) {
    (void)n_args;
    c7_surface_t *s = &surf(args[0])->s;
    int x = gi(args[1]), y = gi(args[2]), w = gi(args[3]), h = gi(args[4]);
    uint16_t col = gcol(args[5]);
    uint8_t a = (uint8_t)gu8(args[6]);
    C7_NOGIL_IF(big_area(w, h), c7_blend_rect(s, x, y, w, h, col, a));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(surface_blend_rect_obj, 7, 7, surface_blend_rect);

static mp_obj_t surface_rect(size_t n_args, const mp_obj_t *pos, mp_map_t *kw) {
    static const mp_arg_t allowed[] = {
        { MP_QSTR_x, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_y, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_w, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_h, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_c, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_t, MP_ARG_OBJ, {.u_obj = MP_OBJ_NEW_SMALL_INT(1)} },
    };
    mp_arg_val_t v[MP_ARRAY_SIZE(allowed)];
    c7_surface_t *s = &surf(pos[0])->s;
    mp_arg_parse_all(n_args - 1, pos + 1, kw, MP_ARRAY_SIZE(allowed), allowed, v);
    c7_rect(s, gi(v[0].u_obj), gi(v[1].u_obj), gi(v[2].u_obj), gi(v[3].u_obj),
        gcol(v[4].u_obj), gi(v[5].u_obj));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_KW(surface_rect_obj, 6, surface_rect);

static mp_obj_t surface_hline(size_t n_args, const mp_obj_t *args) {
    (void)n_args;
    c7_hline(&surf(args[0])->s, gi(args[1]), gi(args[2]), gi(args[3]), gcol(args[4]));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(surface_hline_obj, 5, 5, surface_hline);

static mp_obj_t surface_vline(size_t n_args, const mp_obj_t *args) {
    (void)n_args;
    c7_vline(&surf(args[0])->s, gi(args[1]), gi(args[2]), gi(args[3]), gcol(args[4]));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(surface_vline_obj, 5, 5, surface_vline);

static mp_obj_t surface_line(size_t n_args, const mp_obj_t *pos, mp_map_t *kw) {
    static const mp_arg_t allowed[] = {
        { MP_QSTR_x0, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_y0, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_x1, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_y1, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_c, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_width, MP_ARG_OBJ, {.u_obj = MP_OBJ_NEW_SMALL_INT(1)} },
    };
    mp_arg_val_t v[MP_ARRAY_SIZE(allowed)];
    c7_surface_t *s = &surf(pos[0])->s;
    mp_arg_parse_all(n_args - 1, pos + 1, kw, MP_ARRAY_SIZE(allowed), allowed, v);
    c7_line(s, gi(v[0].u_obj), gi(v[1].u_obj), gi(v[2].u_obj), gi(v[3].u_obj),
        gcol(v[4].u_obj), gu8(v[5].u_obj));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_KW(surface_line_obj, 6, surface_line);

static mp_obj_t surface_polyline(size_t n_args, const mp_obj_t *pos, mp_map_t *kw) {
    static const mp_arg_t allowed[] = {
        { MP_QSTR_xy, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_c, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_width, MP_ARG_OBJ, {.u_obj = MP_OBJ_NEW_SMALL_INT(1)} },
        { MP_QSTR_closed, MP_ARG_OBJ, {.u_obj = mp_const_false} },
    };
    mp_arg_val_t v[MP_ARRAY_SIZE(allowed)];
    c7_surface_t *s = &surf(pos[0])->s;
    mp_arg_parse_all(n_args - 1, pos + 1, kw, MP_ARRAY_SIZE(allowed), allowed, v);
    size_t n;
    const int16_t *xy = get_words(v[0].u_obj, &n, "xy");
    if (n & 1) {
        mp_raise_ValueError(MP_ERROR_TEXT("xy: odd number of values"));
    }
    uint16_t col = gcol(v[1].u_obj);
    int wd = gu8(v[2].u_obj);
    int closed = mp_obj_is_true(v[3].u_obj);
    C7_NOGIL_IF(n >= 128, c7_polyline(s, xy, (int)(n / 2), col, wd, closed));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_KW(surface_polyline_obj, 3, surface_polyline);

static mp_obj_t surface_fill_poly(mp_obj_t self_in, mp_obj_t xy_in, mp_obj_t c) {
    c7_surface_t *s = &surf(self_in)->s;
    size_t n;
    const int16_t *xy = get_words(xy_in, &n, "xy");
    if (n & 1) {
        mp_raise_ValueError(MP_ERROR_TEXT("xy: odd number of values"));
    }
    uint16_t col = gcol(c);
    C7_NOGIL_IF(n >= 64, c7_fill_poly(s, xy, (int)(n / 2), col));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_3(surface_fill_poly_obj, surface_fill_poly);

static mp_obj_t surface_circle(size_t n_args, const mp_obj_t *pos, mp_map_t *kw) {
    static const mp_arg_t allowed[] = {
        { MP_QSTR_x, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_y, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_r, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_c, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_fill, MP_ARG_OBJ, {.u_obj = mp_const_false} },
    };
    mp_arg_val_t v[MP_ARRAY_SIZE(allowed)];
    c7_surface_t *s = &surf(pos[0])->s;
    mp_arg_parse_all(n_args - 1, pos + 1, kw, MP_ARRAY_SIZE(allowed), allowed, v);
    c7_circle(s, gi(v[0].u_obj), gi(v[1].u_obj), gi(v[2].u_obj), gcol(v[3].u_obj),
        mp_obj_is_true(v[4].u_obj));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_KW(surface_circle_obj, 5, surface_circle);

static mp_obj_t surface_blit(size_t n_args, const mp_obj_t *pos, mp_map_t *kw) {
    static const mp_arg_t allowed[] = {
        { MP_QSTR_src, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_x, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_y, MP_ARG_REQUIRED | MP_ARG_OBJ, {.u_obj = MP_OBJ_NULL} },
        { MP_QSTR_sx, MP_ARG_OBJ, {.u_obj = MP_OBJ_NEW_SMALL_INT(0)} },
        { MP_QSTR_sy, MP_ARG_OBJ, {.u_obj = MP_OBJ_NEW_SMALL_INT(0)} },
        { MP_QSTR_w, MP_ARG_OBJ, {.u_obj = MP_OBJ_NEW_SMALL_INT(-1)} },
        { MP_QSTR_h, MP_ARG_OBJ, {.u_obj = MP_OBJ_NEW_SMALL_INT(-1)} },
    };
    mp_arg_val_t v[MP_ARRAY_SIZE(allowed)];
    c7_surface_t *s = &surf(pos[0])->s;
    mp_arg_parse_all(n_args - 1, pos + 1, kw, MP_ARRAY_SIZE(allowed), allowed, v);
    c7_surface_t *src = c7_gfx_get_surface(v[0].u_obj);
    int x = gi(v[1].u_obj), y = gi(v[2].u_obj), sx = gi(v[3].u_obj), sy = gi(v[4].u_obj);
    int w = gi(v[5].u_obj), h = gi(v[6].u_obj);
    int big = big_area(w < 0 ? src->w : w, h < 0 ? src->h : h);
    C7_NOGIL_IF(big, c7_blit(s, src, x, y, sx, sy, w, h));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_KW(surface_blit_obj, 4, surface_blit);

static mp_obj_t surface_text(size_t n_args, const mp_obj_t *args) {
    (void)n_args;
    c7_surface_t *s = &surf(args[0])->s;
    const c7_font_t *f = c7_gfx_get_font(args[1]);
    size_t len;
    const char *str = mp_obj_str_get_data(args[2], &len);
    int adv = c7_text(s, f, str, len, gi(args[3]), gi(args[4]), gcol(args[5]));
    return MP_OBJ_NEW_SMALL_INT(adv);
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(surface_text_obj, 6, 6, surface_text);

static mp_obj_t surface_graph(size_t n_args, const mp_obj_t *args) {
    (void)n_args;
    c7_surface_t *s = &surf(args[0])->s;
    size_t n, npal;
    const int16_t *vals = get_words(args[5], &n, "values");
    const uint8_t *zones = NULL;
    if (args[6] != mp_const_none) {
        mp_buffer_info_t bi;
        mp_get_buffer_raise(args[6], &bi, MP_BUFFER_READ);
        if (!is_byte_tc(bi.typecode & 0x7F)) {
            mp_raise_TypeError(MP_ERROR_TEXT("zones: expected bytes, bytearray or array('B')"));
        }
        if (bi.len < n) {
            mp_raise_ValueError(MP_ERROR_TEXT("zones: shorter than values"));
        }
        zones = bi.buf;
    }
    const uint16_t *pal = get_words(args[7], &npal, "palette");
    int x = gi(args[1]), y = gi(args[2]), w = gi(args[3]), h = gi(args[4]);
    int a8 = gi(args[8]), a9 = gi(args[9]), a10 = gi(args[10]), a11 = gi(args[11]);
    C7_NOGIL_IF(big_area(w, h), c7_graph(s, x, y, w, h, vals, zones, (int)n,
        pal, (int)npal, a8, a9, a10, a11));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(surface_graph_obj, 12, 12, surface_graph);

static mp_obj_t surface_set_clip(size_t n_args, const mp_obj_t *args) {
    (void)n_args;
    c7_set_clip(&surf(args[0])->s, gi(args[1]), gi(args[2]), gi(args[3]), gi(args[4]));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(surface_set_clip_obj, 5, 5, surface_set_clip);

static mp_obj_t surface_clear_clip(mp_obj_t self_in) {
    c7_clear_clip(&surf(self_in)->s);
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(surface_clear_clip_obj, surface_clear_clip);

/* Additions beyond architecture.md (also in sim/hostmods/gfx.py). */

static mp_obj_t surface_pixel(size_t n_args, const mp_obj_t *args) {
    c7_surface_t *s = &surf(args[0])->s;
    int x = gi(args[1]), y = gi(args[2]);
    if (n_args < 4 || args[3] == mp_const_none) {
        if (x < 0 || y < 0 || x >= s->w || y >= s->h) {
            mp_raise_msg(&mp_type_IndexError, MP_ERROR_TEXT("pixel outside the surface"));
        }
        return MP_OBJ_NEW_SMALL_INT(s->px[(size_t)y * s->w + x]);
    }
    c7_pixel(s, x, y, gcol(args[3]));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(surface_pixel_obj, 3, 4, surface_pixel);

static mp_obj_t surface_fill_round_rect(size_t n_args, const mp_obj_t *args) {
    (void)n_args;
    c7_fill_round_rect(&surf(args[0])->s, gi(args[1]), gi(args[2]), gi(args[3]), gi(args[4]),
        gi(args[5]), gcol(args[6]));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(surface_fill_round_rect_obj, 7, 7, surface_fill_round_rect);

static mp_obj_t surface_round_rect(size_t n_args, const mp_obj_t *args) {
    c7_round_rect(&surf(args[0])->s, gi(args[1]), gi(args[2]), gi(args[3]), gi(args[4]),
        gi(args[5]), gcol(args[6]), n_args > 7 ? gi(args[7]) : 1);
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(surface_round_rect_obj, 7, 8, surface_round_rect);

static mp_obj_t surface_ring(size_t n_args, const mp_obj_t *args) {
    (void)n_args;
    c7_ring(&surf(args[0])->s, gi(args[1]), gi(args[2]), gi(args[3]), gi(args[4]), gcol(args[5]));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(surface_ring_obj, 6, 6, surface_ring);

static mp_obj_t surface_deinit(mp_obj_t self_in) {
    if (!mp_obj_is_type(self_in, &gfx_surface_type)) {
        mp_raise_TypeError(MP_ERROR_TEXT("expected a gfx.Surface"));
    }
    surface_free(MP_OBJ_TO_PTR(self_in));
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(surface_deinit_obj, surface_deinit);

static const mp_rom_map_elem_t surface_locals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___del__), MP_ROM_PTR(&surface_del_obj) },
    { MP_ROM_QSTR(MP_QSTR_deinit), MP_ROM_PTR(&surface_deinit_obj) },
    { MP_ROM_QSTR(MP_QSTR_buffer), MP_ROM_PTR(&surface_buffer_obj) },
    { MP_ROM_QSTR(MP_QSTR_fill), MP_ROM_PTR(&surface_fill_obj) },
    { MP_ROM_QSTR(MP_QSTR_fill_rect), MP_ROM_PTR(&surface_fill_rect_obj) },
    { MP_ROM_QSTR(MP_QSTR_blend_rect), MP_ROM_PTR(&surface_blend_rect_obj) },
    { MP_ROM_QSTR(MP_QSTR_rect), MP_ROM_PTR(&surface_rect_obj) },
    { MP_ROM_QSTR(MP_QSTR_hline), MP_ROM_PTR(&surface_hline_obj) },
    { MP_ROM_QSTR(MP_QSTR_vline), MP_ROM_PTR(&surface_vline_obj) },
    { MP_ROM_QSTR(MP_QSTR_line), MP_ROM_PTR(&surface_line_obj) },
    { MP_ROM_QSTR(MP_QSTR_polyline), MP_ROM_PTR(&surface_polyline_obj) },
    { MP_ROM_QSTR(MP_QSTR_fill_poly), MP_ROM_PTR(&surface_fill_poly_obj) },
    { MP_ROM_QSTR(MP_QSTR_circle), MP_ROM_PTR(&surface_circle_obj) },
    { MP_ROM_QSTR(MP_QSTR_blit), MP_ROM_PTR(&surface_blit_obj) },
    { MP_ROM_QSTR(MP_QSTR_text), MP_ROM_PTR(&surface_text_obj) },
    { MP_ROM_QSTR(MP_QSTR_graph), MP_ROM_PTR(&surface_graph_obj) },
    { MP_ROM_QSTR(MP_QSTR_set_clip), MP_ROM_PTR(&surface_set_clip_obj) },
    { MP_ROM_QSTR(MP_QSTR_clear_clip), MP_ROM_PTR(&surface_clear_clip_obj) },
    { MP_ROM_QSTR(MP_QSTR_pixel), MP_ROM_PTR(&surface_pixel_obj) },
    { MP_ROM_QSTR(MP_QSTR_fill_round_rect), MP_ROM_PTR(&surface_fill_round_rect_obj) },
    { MP_ROM_QSTR(MP_QSTR_round_rect), MP_ROM_PTR(&surface_round_rect_obj) },
    { MP_ROM_QSTR(MP_QSTR_ring), MP_ROM_PTR(&surface_ring_obj) },
};
static MP_DEFINE_CONST_DICT(surface_locals_dict, surface_locals_table);

MP_DEFINE_CONST_OBJ_TYPE(
    gfx_surface_type,
    MP_QSTR_Surface,
    MP_TYPE_FLAG_NONE,
    make_new, surface_make_new,
    attr, surface_attr,
    buffer, surface_get_buffer,
    locals_dict, &surface_locals_dict
    );

/* ---- Font ---- */

static mp_obj_t font_make_new(const mp_obj_type_t *type, size_t n_args, size_t n_kw, const mp_obj_t *args) {
    mp_arg_check_num(n_args, n_kw, 1, 1, false);
    mp_obj_t data = args[0];
    mp_buffer_info_t bi;
    mp_get_buffer_raise(data, &bi, MP_BUFFER_READ);
    if (!mp_obj_is_type(data, &mp_type_bytes)) {
        /* Mutable buffers could change or move: keep a private copy. bytes
         * (including frozen bytes in flash) are used in place. */
        data = mp_obj_new_bytes(bi.buf, bi.len);
        mp_get_buffer_raise(data, &bi, MP_BUFFER_READ);
    }
    gfx_font_obj_t *self = mp_obj_malloc(gfx_font_obj_t, type);
    self->data = data;
    int rc = c7_font_parse(&self->f, bi.buf, bi.len);
    if (rc != 0) {
        mp_raise_msg_varg(&mp_type_ValueError, MP_ERROR_TEXT("invalid font data (%d)"), rc);
    }
    return MP_OBJ_FROM_PTR(self);
}

static void font_attr(mp_obj_t self_in, qstr attr, mp_obj_t *dest) {
    if (dest[0] == MP_OBJ_NULL) {
        gfx_font_obj_t *self = MP_OBJ_TO_PTR(self_in);
        if (attr == MP_QSTR_height) {
            dest[0] = MP_OBJ_NEW_SMALL_INT(self->f.height);
            return;
        }
        if (attr == MP_QSTR_ascent) {
            dest[0] = MP_OBJ_NEW_SMALL_INT(self->f.ascent);
            return;
        }
        if (attr == MP_QSTR_descent) {
            dest[0] = MP_OBJ_NEW_SMALL_INT(self->f.descent);
            return;
        }
        dest[1] = MP_OBJ_SENTINEL;
    }
}

static mp_obj_t font_measure(mp_obj_t self_in, mp_obj_t s_in) {
    const c7_font_t *f = c7_gfx_get_font(self_in);
    size_t len;
    const char *str = mp_obj_str_get_data(s_in, &len);
    return MP_OBJ_NEW_SMALL_INT(c7_text_width(f, str, len));
}
static MP_DEFINE_CONST_FUN_OBJ_2(font_measure_obj, font_measure);

static const mp_rom_map_elem_t font_locals_table[] = {
    { MP_ROM_QSTR(MP_QSTR_measure), MP_ROM_PTR(&font_measure_obj) },
};
static MP_DEFINE_CONST_DICT(font_locals_dict, font_locals_table);

MP_DEFINE_CONST_OBJ_TYPE(
    gfx_font_type,
    MP_QSTR_Font,
    MP_TYPE_FLAG_NONE,
    make_new, font_make_new,
    attr, font_attr,
    locals_dict, &font_locals_dict
    );

/* ---- module ---- */

static const mp_rom_map_elem_t gfx_module_globals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_gfx) },
    { MP_ROM_QSTR(MP_QSTR_rgb), MP_ROM_PTR(&gfx_rgb_obj) },
    { MP_ROM_QSTR(MP_QSTR_Surface), MP_ROM_PTR(&gfx_surface_type) },
    { MP_ROM_QSTR(MP_QSTR_Font), MP_ROM_PTR(&gfx_font_type) },
    { MP_ROM_QSTR(MP_QSTR_NO_DATA), MP_ROM_INT(C7_NO_DATA) },
};
static MP_DEFINE_CONST_DICT(gfx_module_globals, gfx_module_globals_table);

const mp_obj_module_t gfx_user_cmodule = {
    .base = { &mp_type_module },
    .globals = (mp_obj_dict_t *)&gfx_module_globals,
};

MP_REGISTER_MODULE(MP_QSTR_gfx, gfx_user_cmodule);
