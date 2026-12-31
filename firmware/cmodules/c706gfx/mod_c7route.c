/*
 * MicroPython binding of the route search (core/c7route.c). API in
 * docs/design/routing.md, "Native module c7route". The host twin is
 * sim/hostmods/c7route.py (ctypes over libc706gfx.so).
 *
 * A Router owns one block of memory outside the GC heap (PSRAM on the
 * device) that holds everything a search needs: its size is the hard cap of
 * a search, and it is at most C7ROUTE_MEM_MAX (1.5 MiB, decision
 * 261230-114000-115). The cost table handed to set_costs() is copied beside
 * it, and tile payloads handed to tile_put() are copied into the block's
 * cache before the call returns, so a search slice reads no Python object
 * and nothing a later read could overwrite.
 *
 * run() executes its slice on the core-0 worker that draws the map
 * (mod_c7map.c, c7map_aux_run; decision 261230-132500-126) and waits for it
 * with the GIL released; without a worker (the unix port) it runs in the
 * caller. While a slice runs every other method of that Router but cancel()
 * and close() raises OSError(EBUSY). close() and the finaliser give the block
 * back; they first wait until the worker has no slice of this Router (asked
 * of the worker, not of `busy`: at a soft reset the thread that would clear
 * `busy` is deleted; independent review 261230, findings c-1 and c-3).
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <string.h>

#include "py/obj.h"
#include "py/runtime.h"
#include "py/binary.h"
#include "py/mphal.h"
#include "py/mperrno.h"
#include "py/objstr.h"

#include "core/c7route.h"
#include "mod_gfx.h"
#include "c7gil.h"

#if defined(ESP_PLATFORM)
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "esp_heap_caps.h"
#define C7ROUTE_WORKER (1)
#else
#include <stdlib.h>
#define C7ROUTE_WORKER (0)
#endif

#define C7ROUTE_MEM_MAX (3u * 512u * 1024u)      /* the hard cap: 1.5 MiB */
#define CLOSE_WAIT_MS 2000                       /* for a slice to end; it is bounded */
#define TABLE_BYTES (C7ROUTE_COSTS * 2u)

typedef struct {
    mp_obj_base_t base;
    uint8_t *mem;              /* cost table (TABLE_BYTES), then the search block */
    c7route_ctx_t *ctx;
    uint32_t mem_bytes;
    volatile int cancel;
    volatile int busy;         /* a slice is posted or runs */
    uint32_t pops;
    int rc;
    uint8_t costs_set;
    uint8_t held;              /* this Router holds the worker for a search */
} c7route_obj_t;

const mp_obj_type_t c7route_router_type;

static void *ext_alloc(size_t n)
{
    #if defined(ESP_PLATFORM)
    void *p = heap_caps_malloc(n, MALLOC_CAP_SPIRAM | MALLOC_CAP_8BIT);
    if (p == NULL) {
        p = heap_caps_malloc(n, MALLOC_CAP_INTERNAL | MALLOC_CAP_8BIT);
    }
    return p;
    #else
    return malloc(n);
    #endif
}

static void ext_free(void *p)
{
    #if defined(ESP_PLATFORM)
    heap_caps_free(p);
    #else
    free(p);
    #endif
}

static void hold(c7route_obj_t *self, int on)
{
    if (self->held == (uint8_t)on) {
        return;
    }
    self->held = (uint8_t)on;
    if (c7map_aux_hold) {
        c7map_aux_hold(on);
    }
}

/* Router(mem_bytes, cache_bytes, max_tiles, heap_pct, zoom) */
static mp_obj_t router_make_new(const mp_obj_type_t *type, size_t n_args, size_t n_kw,
                                const mp_obj_t *args)
{
    mp_arg_check_num(n_args, n_kw, 5, 5, false);
    mp_int_t mem_bytes = mp_obj_get_int(args[0]);
    mp_int_t cache = mp_obj_get_int(args[1]);
    mp_int_t tiles = mp_obj_get_int(args[2]);
    mp_int_t heap_pct = mp_obj_get_int(args[3]);
    mp_int_t zoom = mp_obj_get_int(args[4]);
    if (mem_bytes <= 0 || (mp_uint_t)mem_bytes > C7ROUTE_MEM_MAX) {
        mp_raise_ValueError(MP_ERROR_TEXT("c7route: memory over the cap"));
    }
    if (cache < 0 || tiles < 0 || heap_pct < 0) {
        mp_raise_ValueError(MP_ERROR_TEXT("c7route: memory too small"));
    }
    mem_bytes &= ~(mp_int_t)3;
    uint8_t *p = ext_alloc(TABLE_BYTES + (size_t)mem_bytes);
    if (p == NULL) {
        mp_raise_msg_varg(&mp_type_MemoryError, MP_ERROR_TEXT("c7route: no %u bytes"),
                          (unsigned)mem_bytes);
    }
    c7route_ctx_t *ctx = c7route_init(p + TABLE_BYTES, (uint32_t)mem_bytes, (uint32_t)cache,
                                      (uint32_t)tiles, (uint32_t)heap_pct, (int)zoom);
    if (ctx == NULL) {
        ext_free(p);
        mp_raise_ValueError(MP_ERROR_TEXT("c7route: memory too small"));
    }
    c7route_obj_t *self = mp_obj_malloc_with_finaliser(c7route_obj_t, type);
    self->mem = p;
    self->ctx = ctx;
    self->mem_bytes = (uint32_t)mem_bytes;
    self->cancel = 0;
    self->busy = 0;
    self->costs_set = 0;
    self->held = 0;
    c7route_set_cancel(ctx, &self->cancel);
    return MP_OBJ_FROM_PTR(self);
}

/* the open, idle context of a Router (raises otherwise) */
static c7route_obj_t *router(mp_obj_t o)
{
    c7route_obj_t *self = MP_OBJ_TO_PTR(o);
    if (self->mem == NULL) {
        mp_raise_ValueError(MP_ERROR_TEXT("c7route: closed"));
    }
    if (self->busy) {
        mp_raise_OSError(MP_EBUSY);
    }
    return self;
}

static mp_obj_t router_close(mp_obj_t self_in)
{
    c7route_obj_t *self = MP_OBJ_TO_PTR(self_in);
    if (self->mem != NULL) {
        /* a slice on the worker reads the block: it ends first (bounded) */
        self->cancel = 1;
        int active = 0;
        #if C7ROUTE_WORKER
        if (c7map_aux_active) {
            TickType_t t0 = xTaskGetTickCount();
            while ((active = c7map_aux_active(self)) != 0 &&
                   (TickType_t)(xTaskGetTickCount() - t0) < pdMS_TO_TICKS(CLOSE_WAIT_MS)) {
                vTaskDelay(1);
            }
        }
        #endif
        hold(self, 0);
        if (!active) {
            ext_free(self->mem);
        }
        /* else: a wedged worker still reads the block. It stays allocated
         * (1.5 MiB until the next hard reset) rather than freed under it. */
        self->mem = NULL;
        self->ctx = NULL;
    }
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(router_close_obj, router_close);

static mp_obj_t router_closed(mp_obj_t self_in)
{
    c7route_obj_t *self = MP_OBJ_TO_PTR(self_in);
    return mp_obj_new_bool(self->mem == NULL);
}
static MP_DEFINE_CONST_FUN_OBJ_1(router_closed_obj, router_closed);

/* set_costs(table, signal_dm, barrier_dm, climb_dm): table array('H') of 4096 */
static mp_obj_t router_set_costs(size_t n_args, const mp_obj_t *args)
{
    c7route_obj_t *self = router(args[0]);
    mp_buffer_info_t bi;
    mp_get_buffer_raise(args[1], &bi, MP_BUFFER_READ);
    if (bi.len != TABLE_BYTES) {
        mp_raise_ValueError(MP_ERROR_TEXT("cost table length"));
    }
    memcpy(self->mem, bi.buf, TABLE_BYTES);
    c7route_set_costs(self->ctx, (const uint16_t *)self->mem, (uint32_t)mp_obj_get_int(args[2]),
                      (uint32_t)mp_obj_get_int(args[3]), (uint32_t)mp_obj_get_int(args[4]));
    self->costs_set = 1;
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(router_set_costs_obj, 5, 5, router_set_costs);

/* begin(hx, hy, h_q16, keep_cache=True) */
static mp_obj_t router_begin(size_t n_args, const mp_obj_t *args)
{
    c7route_obj_t *self = router(args[0]);
    int keep = n_args > 4 ? mp_obj_is_true(args[4]) : 1;
    self->cancel = 0;
    int rc = c7route_begin(self->ctx, (int32_t)mp_obj_get_int(args[1]),
                           (int32_t)mp_obj_get_int(args[2]),
                           (uint32_t)mp_obj_get_int_truncated(args[3]), keep);
    if (rc != 0) {
        mp_raise_ValueError(MP_ERROR_TEXT("c7route.begin"));
    }
    hold(self, 1);             /* the map is drawn after the search */
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(router_begin_obj, 4, 5, router_begin);

static mp_obj_t router_add_source(size_t n_args, const mp_obj_t *args)
{
    c7route_obj_t *self = router(args[0]);
    return mp_obj_new_int(c7route_add_source(self->ctx, mp_obj_get_int(args[1]),
                                             mp_obj_get_int(args[2]), mp_obj_get_int(args[3]),
                                             (uint32_t)mp_obj_get_int_truncated(args[4])));
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(router_add_source_obj, 5, 5, router_add_source);

static mp_obj_t router_add_target(size_t n_args, const mp_obj_t *args)
{
    c7route_obj_t *self = router(args[0]);
    return mp_obj_new_int(c7route_add_target(self->ctx, mp_obj_get_int(args[1]),
                                             mp_obj_get_int(args[2]), mp_obj_get_int(args[3]),
                                             (uint32_t)mp_obj_get_int_truncated(args[4])));
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(router_add_target_obj, 5, 5, router_add_target);

/* One slice; runs on the worker (or in the caller without one). Touches the
 * Router's block only. */
static void slice_fn(void *arg)
{
    c7route_obj_t *self = arg;
    self->rc = c7route_run(self->ctx, self->pops);
}

/* run(max_pops) -> MORE | DONE | NEED_TILE | NO_ROUTE | CAP | ERR_* */
static mp_obj_t router_run(mp_obj_t self_in, mp_obj_t pops_in)
{
    c7route_obj_t *self = router(self_in);
    mp_int_t pops = mp_obj_get_int(pops_in);
    if (pops <= 0 || !self->costs_set) {
        mp_raise_ValueError(MP_ERROR_TEXT("c7route.run"));
    }
    self->pops = (uint32_t)pops;
    self->busy = 1;
    if (c7map_aux_run) {
        nlr_buf_t nlr;
        int r = -1;
        if (nlr_push(&nlr) == 0) {
            r = c7map_aux_run(slice_fn, self);
            nlr_pop();
        } else {
            self->busy = 0;
            nlr_jump(nlr.ret_val);     /* no worker memory */
        }
        if (r != 0) {
            self->busy = 0;
            mp_raise_OSError(MP_EBUSY);
        }
    } else {
        C7_GIL_EXIT();
        slice_fn(self);
        C7_GIL_ENTER();
    }
    self->busy = 0;
    int rc = self->rc;
    if (rc != C7ROUTE_MORE && rc != C7ROUTE_NEED_TILE) {
        hold(self, 0);             /* the search ended: the map may draw */
    }
    return mp_obj_new_int(rc);
}
static MP_DEFINE_CONST_FUN_OBJ_2(router_run_obj, router_run);

/* cancel(): the running or next slice returns ERR_CANCEL */
static mp_obj_t router_cancel(mp_obj_t self_in)
{
    c7route_obj_t *self = MP_OBJ_TO_PTR(self_in);
    self->cancel = 1;
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_1(router_cancel_obj, router_cancel);

static mp_obj_t router_need(mp_obj_t self_in)
{
    c7route_obj_t *self = router(self_in);
    int tx, ty;
    c7route_need(self->ctx, &tx, &ty);
    mp_obj_t v[2] = { mp_obj_new_int(tx), mp_obj_new_int(ty) };
    return mp_obj_new_tuple(2, v);
}
static MP_DEFINE_CONST_FUN_OBJ_1(router_need_obj, router_need);

/* tile_put(tx, ty, payload) -> 0 | ERR_DATA | CAP (the payload is copied) */
static mp_obj_t router_tile_put(size_t n_args, const mp_obj_t *args)
{
    c7route_obj_t *self = router(args[0]);
    mp_buffer_info_t bi;
    mp_get_buffer_raise(args[3], &bi, MP_BUFFER_READ);
    return mp_obj_new_int(c7route_tile_put(self->ctx, mp_obj_get_int(args[1]),
                                           mp_obj_get_int(args[2]), bi.buf, (uint32_t)bi.len));
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(router_tile_put_obj, 4, 4, router_tile_put);

static mp_obj_t router_tile_cached(mp_obj_t self_in, mp_obj_t tx, mp_obj_t ty)
{
    c7route_obj_t *self = router(self_in);
    return mp_obj_new_bool(c7route_tile_cached(self->ctx, mp_obj_get_int(tx),
                                               mp_obj_get_int(ty)));
}
static MP_DEFINE_CONST_FUN_OBJ_3(router_tile_cached_obj, router_tile_cached);

static mp_obj_t router_cost(mp_obj_t self_in)
{
    c7route_obj_t *self = router(self_in);
    return mp_obj_new_int_from_uint(c7route_cost(self->ctx));
}
static MP_DEFINE_CONST_FUN_OBJ_1(router_cost_obj, router_cost);

/* path(out) -> nodes written (4 ints each) or minus the number needed */
static mp_obj_t router_path(mp_obj_t self_in, mp_obj_t out_in)
{
    c7route_obj_t *self = router(self_in);
    mp_buffer_info_t bi;
    mp_get_buffer_raise(out_in, &bi, MP_BUFFER_WRITE);
    if (bi.typecode != 'i') {
        mp_raise_ValueError(MP_ERROR_TEXT("out: array('i')"));
    }
    return mp_obj_new_int(c7route_path(self->ctx, bi.buf, (int)(bi.len / (4 * sizeof(int32_t)))));
}
static MP_DEFINE_CONST_FUN_OBJ_2(router_path_obj, router_path);

static mp_obj_t router_settled(mp_obj_t self_in)
{
    c7route_obj_t *self = router(self_in);
    c7route_stats_t st;
    c7route_get_stats(self->ctx, &st);
    return mp_obj_new_int_from_uint(st.settled);
}
static MP_DEFINE_CONST_FUN_OBJ_1(router_settled_obj, router_settled);

/* progress() -> 0..100, how much of the way to the aim point is covered */
static mp_obj_t router_progress(mp_obj_t self_in)
{
    c7route_obj_t *self = router(self_in);
    return mp_obj_new_int(c7route_progress(self->ctx));
}
static MP_DEFINE_CONST_FUN_OBJ_1(router_progress_obj, router_progress);

/* stats() -> dict of the search's counters */
static mp_obj_t router_stats(mp_obj_t self_in)
{
    c7route_obj_t *self = router(self_in);
    c7route_stats_t st;
    c7route_get_stats(self->ctx, &st);
    static const qstr names[12] = {
        MP_QSTR_settled, MP_QSTR_labelled, MP_QSTR_pushes, MP_QSTR_heap_peak,
        MP_QSTR_tiles_put, MP_QSTR_bytes_put, MP_QSTR_tiles_seen, MP_QSTR_cache_peak,
        MP_QSTR_evictions, MP_QSTR_label_cap, MP_QSTR_heap_cap, MP_QSTR_tile_cap,
    };
    const uint32_t *v = (const uint32_t *)&st;
    mp_obj_t d = mp_obj_new_dict(12);
    for (int i = 0; i < 12; i++) {
        mp_obj_dict_store(d, MP_OBJ_NEW_QSTR(names[i]), mp_obj_new_int_from_uint(v[i]));
    }
    return d;
}
static MP_DEFINE_CONST_FUN_OBJ_1(router_stats_obj, router_stats);

static const mp_rom_map_elem_t router_locals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___del__), MP_ROM_PTR(&router_close_obj) },
    { MP_ROM_QSTR(MP_QSTR_close), MP_ROM_PTR(&router_close_obj) },
    { MP_ROM_QSTR(MP_QSTR_closed), MP_ROM_PTR(&router_closed_obj) },
    { MP_ROM_QSTR(MP_QSTR_set_costs), MP_ROM_PTR(&router_set_costs_obj) },
    { MP_ROM_QSTR(MP_QSTR_begin), MP_ROM_PTR(&router_begin_obj) },
    { MP_ROM_QSTR(MP_QSTR_add_source), MP_ROM_PTR(&router_add_source_obj) },
    { MP_ROM_QSTR(MP_QSTR_add_target), MP_ROM_PTR(&router_add_target_obj) },
    { MP_ROM_QSTR(MP_QSTR_run), MP_ROM_PTR(&router_run_obj) },
    { MP_ROM_QSTR(MP_QSTR_cancel), MP_ROM_PTR(&router_cancel_obj) },
    { MP_ROM_QSTR(MP_QSTR_need), MP_ROM_PTR(&router_need_obj) },
    { MP_ROM_QSTR(MP_QSTR_tile_put), MP_ROM_PTR(&router_tile_put_obj) },
    { MP_ROM_QSTR(MP_QSTR_tile_cached), MP_ROM_PTR(&router_tile_cached_obj) },
    { MP_ROM_QSTR(MP_QSTR_cost), MP_ROM_PTR(&router_cost_obj) },
    { MP_ROM_QSTR(MP_QSTR_path), MP_ROM_PTR(&router_path_obj) },
    { MP_ROM_QSTR(MP_QSTR_settled), MP_ROM_PTR(&router_settled_obj) },
    { MP_ROM_QSTR(MP_QSTR_progress), MP_ROM_PTR(&router_progress_obj) },
    { MP_ROM_QSTR(MP_QSTR_stats), MP_ROM_PTR(&router_stats_obj) },
};
static MP_DEFINE_CONST_DICT(router_locals_dict, router_locals_table);

MP_DEFINE_CONST_OBJ_TYPE(
    c7route_router_type,
    MP_QSTR_Router,
    MP_TYPE_FLAG_NONE,
    make_new, router_make_new,
    locals_dict, &router_locals_dict
    );

/* ---- helpers on one tile's payloads ---- */

static const uint16_t *table_arg(mp_obj_t o)
{
    if (o == mp_const_none) {
        return NULL;
    }
    mp_buffer_info_t bi;
    mp_get_buffer_raise(o, &bi, MP_BUFFER_READ);
    if (bi.len != TABLE_BYTES) {
        mp_raise_ValueError(MP_ERROR_TEXT("cost table length"));
    }
    return bi.buf;
}

static int32_t *ints_arg(mp_obj_t o, size_t *n)
{
    mp_buffer_info_t bi;
    mp_get_buffer_raise(o, &bi, MP_BUFFER_WRITE);
    if (bi.typecode != 'i') {
        mp_raise_ValueError(MP_ERROR_TEXT("array('i') wanted"));
    }
    *n = bi.len / sizeof(int32_t);
    return bi.buf;
}

static mp_obj_t c7route_norm_fn(mp_obj_t dx, mp_obj_t dy)
{
    return mp_obj_new_int_from_uint(c7route_norm(mp_obj_get_int(dx), mp_obj_get_int(dy)));
}
static MP_DEFINE_CONST_FUN_OBJ_2(c7route_norm_obj, c7route_norm_fn);

static mp_obj_t c7route_bearing_fn(mp_obj_t dx, mp_obj_t dy)
{
    return mp_obj_new_int(c7route_bearing(mp_obj_get_int(dx), mp_obj_get_int(dy)));
}
static MP_DEFINE_CONST_FUN_OBJ_2(c7route_bearing_obj, c7route_bearing_fn);

static mp_obj_t c7route_tile_check_fn(mp_obj_t g)
{
    mp_buffer_info_t bi;
    mp_get_buffer_raise(g, &bi, MP_BUFFER_READ);
    return mp_obj_new_int(c7route_tile_check(bi.buf, (uint32_t)bi.len));
}
static MP_DEFINE_CONST_FUN_OBJ_1(c7route_tile_check_obj, c7route_tile_check_fn);

/* shape(graph, shape, edge, tile_units, out) -> (points, name index) */
static mp_obj_t c7route_shape_fn(size_t n_args, const mp_obj_t *args)
{
    mp_buffer_info_t g, s;
    mp_get_buffer_raise(args[0], &g, MP_BUFFER_READ);
    mp_get_buffer_raise(args[1], &s, MP_BUFFER_READ);
    size_t n;
    int32_t *out = ints_arg(args[4], &n);
    int name = 0;
    int rc = c7route_shape(g.buf, (uint32_t)g.len, s.buf, (uint32_t)s.len,
                           mp_obj_get_int(args[2]), mp_obj_get_int(args[3]), out, (int)(n / 2),
                           &name);
    mp_obj_t v[2] = { mp_obj_new_int(rc), mp_obj_new_int(name) };
    return mp_obj_new_tuple(2, v);
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(c7route_shape_obj, 5, 5, c7route_shape_fn);

/* snap(graph, shape, px, py, tile_units, table=None, skip=0)
 * -> (edge, fraction / 65536, squared distance, x, y) or None */
static mp_obj_t c7route_snap_fn(size_t n_args, const mp_obj_t *args)
{
    mp_buffer_info_t g, s;
    mp_get_buffer_raise(args[0], &g, MP_BUFFER_READ);
    mp_get_buffer_raise(args[1], &s, MP_BUFFER_READ);
    const uint16_t *table = n_args > 5 ? table_arg(args[5]) : NULL;
    uint32_t skip = n_args > 6 ? (uint32_t)mp_obj_get_int(args[6]) : 0;
    int32_t out[5];
    int rc = c7route_snap(g.buf, (uint32_t)g.len, s.buf, (uint32_t)s.len,
                          mp_obj_get_int(args[2]), mp_obj_get_int(args[3]),
                          mp_obj_get_int(args[4]), table, skip, out);
    if (rc < 0) {
        mp_raise_ValueError(MP_ERROR_TEXT("c7route.snap"));
    }
    if (rc == 0) {
        return mp_const_none;
    }
    mp_obj_t v[5];
    for (int i = 0; i < 5; i++) {
        v[i] = mp_obj_new_int(out[i]);
    }
    return mp_obj_new_tuple(5, v);
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(c7route_snap_obj, 5, 7, c7route_snap_fn);

/* trace(graph, shape, path, npath, i0, ox, oy, unit_shift, tile_units, table,
 *       reach, pts, npts, recs) -> (nodes written, points now in pts) */
static mp_obj_t c7route_trace_fn(size_t n_args, const mp_obj_t *args)
{
    mp_buffer_info_t g, s;
    mp_get_buffer_raise(args[0], &g, MP_BUFFER_READ);
    mp_get_buffer_raise(args[1], &s, MP_BUFFER_READ);
    size_t npa, np, nr;
    int32_t *path = ints_arg(args[2], &npa);
    mp_int_t npath = mp_obj_get_int(args[3]);
    if (npath < 0 || (size_t)npath * 4 > npa) {
        mp_raise_ValueError(MP_ERROR_TEXT("path length"));
    }
    const uint16_t *table = table_arg(args[9]);
    int32_t *pts = ints_arg(args[11], &np);
    int npts = mp_obj_get_int(args[12]);
    int32_t *recs = ints_arg(args[13], &nr);
    int rc = c7route_trace(g.buf, (uint32_t)g.len, s.buf, (uint32_t)s.len, path, (int)npath,
                           mp_obj_get_int(args[4]), mp_obj_get_int(args[5]),
                           mp_obj_get_int(args[6]), mp_obj_get_int(args[7]),
                           mp_obj_get_int(args[8]), table, mp_obj_get_int(args[10]), pts,
                           (int)(np / 2), &npts, recs, (int)(nr / C7ROUTE_TREC));
    mp_obj_t v[2] = { mp_obj_new_int(rc), mp_obj_new_int(npts) };
    return mp_obj_new_tuple(2, v);
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(c7route_trace_obj, 14, 14, c7route_trace_fn);

/* name(shape, index) -> str ('' for index 0) */
static mp_obj_t c7route_name_fn(mp_obj_t shape, mp_obj_t index_in)
{
    mp_int_t index = mp_obj_get_int(index_in);
    if (index <= 0) {
        return MP_OBJ_NEW_QSTR(MP_QSTR_);
    }
    mp_buffer_info_t s;
    mp_get_buffer_raise(shape, &s, MP_BUFFER_READ);
    uint32_t off = 0, len = 0;
    if (c7route_name(s.buf, (uint32_t)s.len, (int)index, &off, &len) != 0) {
        mp_raise_ValueError(MP_ERROR_TEXT("c7route.name"));
    }
    return mp_obj_new_str((const char *)s.buf + off, len);
}
static MP_DEFINE_CONST_FUN_OBJ_2(c7route_name_obj, c7route_name_fn);

static const mp_rom_map_elem_t c7route_globals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_c7route) },
    { MP_ROM_QSTR(MP_QSTR_Router), MP_ROM_PTR(&c7route_router_type) },
    { MP_ROM_QSTR(MP_QSTR_norm), MP_ROM_PTR(&c7route_norm_obj) },
    { MP_ROM_QSTR(MP_QSTR_bearing), MP_ROM_PTR(&c7route_bearing_obj) },
    { MP_ROM_QSTR(MP_QSTR_tile_check), MP_ROM_PTR(&c7route_tile_check_obj) },
    { MP_ROM_QSTR(MP_QSTR_shape), MP_ROM_PTR(&c7route_shape_obj) },
    { MP_ROM_QSTR(MP_QSTR_snap), MP_ROM_PTR(&c7route_snap_obj) },
    { MP_ROM_QSTR(MP_QSTR_trace), MP_ROM_PTR(&c7route_trace_obj) },
    { MP_ROM_QSTR(MP_QSTR_name), MP_ROM_PTR(&c7route_name_obj) },
    { MP_ROM_QSTR(MP_QSTR_MORE), MP_ROM_INT(C7ROUTE_MORE) },
    { MP_ROM_QSTR(MP_QSTR_DONE), MP_ROM_INT(C7ROUTE_DONE) },
    { MP_ROM_QSTR(MP_QSTR_NEED_TILE), MP_ROM_INT(C7ROUTE_NEED_TILE) },
    { MP_ROM_QSTR(MP_QSTR_NO_ROUTE), MP_ROM_INT(C7ROUTE_NO_ROUTE) },
    { MP_ROM_QSTR(MP_QSTR_CAP), MP_ROM_INT(C7ROUTE_CAP) },
    { MP_ROM_QSTR(MP_QSTR_ERR_ARGS), MP_ROM_INT(C7ROUTE_ERR_ARGS) },
    { MP_ROM_QSTR(MP_QSTR_ERR_DATA), MP_ROM_INT(C7ROUTE_ERR_DATA) },
    { MP_ROM_QSTR(MP_QSTR_ERR_CANCEL), MP_ROM_INT(C7ROUTE_ERR_CANCEL) },
    { MP_ROM_QSTR(MP_QSTR_COSTS), MP_ROM_INT(C7ROUTE_COSTS) },
    { MP_ROM_QSTR(MP_QSTR_FACTOR_ONE), MP_ROM_INT(C7ROUTE_FACTOR_ONE) },
    { MP_ROM_QSTR(MP_QSTR_MAXTARGETS), MP_ROM_INT(C7ROUTE_MAXTARGETS) },
    { MP_ROM_QSTR(MP_QSTR_TREC), MP_ROM_INT(C7ROUTE_TREC) },
    { MP_ROM_QSTR(MP_QSTR_NO_ANGLE), MP_ROM_INT(C7ROUTE_NO_ANGLE) },
    { MP_ROM_QSTR(MP_QSTR_MEM_MAX), MP_ROM_INT(C7ROUTE_MEM_MAX) },
    { MP_ROM_QSTR(MP_QSTR_ASYNC), MP_ROM_INT(C7ROUTE_WORKER) },
};
static MP_DEFINE_CONST_DICT(c7route_globals, c7route_globals_table);

const mp_obj_module_t c7route_user_cmodule = {
    .base = { &mp_type_module },
    .globals = (mp_obj_dict_t *)&c7route_globals,
};

MP_REGISTER_MODULE(MP_QSTR_c7route, c7route_user_cmodule);
