/*
 * gfx MicroPython binding: glue for other native modules (c7map, lcd).
 * See docs/design/architecture.md, "Glue between native modules".
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef C706_MOD_GFX_H
#define C706_MOD_GFX_H

#include "py/obj.h"
#include "core/c7gfx.h"

extern const mp_obj_type_t gfx_surface_type;
extern const mp_obj_type_t gfx_font_type;

/* The c7_surface_t of a gfx.Surface. Raises TypeError if obj is not a
 * gfx.Surface, ValueError if it has been deinitialised. */
c7_surface_t *c7_gfx_get_surface(mp_obj_t obj);

/* The parsed font of a gfx.Font. Raises TypeError if obj is not a gfx.Font. */
const c7_font_t *c7_gfx_get_font(mp_obj_t obj);

/* mod_c7map.c's raster worker (weak: absent when mod_c7map.c is left out).
 * Before memory a posted c7map job may use is freed: cancel such a job and
 * wait for it. c7map_release_pixels: a surface's pixels;
 * c7map_release_memory: any buffer (tile payloads). */
void c7map_release_pixels(const void *px) __attribute__((weak));
void c7map_release_memory(const void *p, size_t n) __attribute__((weak));

/* The same worker for other bounded C work (route search slices,
 * mod_c7route.c; weak as above). c7map_aux_run: run fn(arg) on the worker
 * and wait for it with the GIL released (called with the GIL held; inline
 * without a worker); 0, or -1 while another such call runs. fn must not
 * touch Python objects. c7map_aux_hold(1): map jobs posted from now on wait
 * until c7map_aux_hold(0) (or 500 ms without a call of c7map_aux_run). */
typedef void (*c7map_aux_fn_t)(void *arg);
int c7map_aux_run(c7map_aux_fn_t fn, void *arg) __attribute__((weak));
void c7map_aux_hold(int on) __attribute__((weak));
/* True while a c7map_aux_run(fn, arg) with this arg is posted or runs on the
 * worker: memory the piece of work reads is not freed before it is false. */
int c7map_aux_active(void *arg) __attribute__((weak));

#endif /* C706_MOD_GFX_H */
