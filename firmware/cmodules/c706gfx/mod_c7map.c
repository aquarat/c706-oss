/*
 * MicroPython binding of the map tile renderer (core/c7map.c).
 * API in docs/design/maps.md, "Native module c7map". The host twin is
 * sim/hostmods/c7map.py (ctypes over libc706gfx.so).
 *
 * The core-0 raster worker (post / busy / result / cancel / wait; decision
 * 261230-003452-106, docs/design/maps.md "Core-0 raster worker") is at the end.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <string.h>

#include "py/obj.h"
#include "py/runtime.h"
#include "py/binary.h"
#include "py/mphal.h"
#include "py/mperrno.h"

#include "core/c7map.h"
#include "mod_gfx.h"
#include "c7gil.h"

#if defined(ESP_PLATFORM)
#include "freertos/FreeRTOS.h"
#include "freertos/task.h"
#include "freertos/semphr.h"
#include "esp_heap_caps.h"
#include "esp_timer.h"
#define C7MAP_WORKER (1)
#else
#include <stdlib.h>
#define C7MAP_WORKER (0)
#endif

static const uint8_t *style_buf(mp_obj_t o, int *nstyle)
{
    mp_buffer_info_t bi;
    mp_get_buffer_raise(o, &bi, MP_BUFFER_READ);
    if (bi.len % C7MAP_STYLE_LEN) mp_raise_ValueError(MP_ERROR_TEXT("style length"));
    *nstyle = (int)(bi.len / C7MAP_STYLE_LEN);
    return bi.buf;
}

static mp_obj_t check(int rc)
{
    if (rc == C7MAP_ERR_ARGS) mp_raise_ValueError(MP_ERROR_TEXT("c7map arguments"));
    return mp_obj_new_int(rc);
}

/* render(surface, tile, style, ox8, oy8, scale_q16, cos_q14=16384, sin_q14=0) */
static mp_obj_t c7map_render_one(size_t n_args, const mp_obj_t *args)
{
    c7_surface_t *s = c7_gfx_get_surface(args[0]);
    int nstyle;
    const uint8_t *st = style_buf(args[2], &nstyle);
    const uint8_t *tiles[1] = { NULL };
    uint32_t lens[1] = { 0 };
    int32_t org[2] = { mp_obj_get_int(args[3]), mp_obj_get_int(args[4]) };
    if (args[1] != mp_const_none) {
        mp_buffer_info_t bi;
        mp_get_buffer_raise(args[1], &bi, MP_BUFFER_READ);
        tiles[0] = bi.buf;
        lens[0] = (uint32_t)bi.len;
    }
    int c = n_args > 6 ? mp_obj_get_int(args[6]) : 16384;
    int sn = n_args > 7 ? mp_obj_get_int(args[7]) : 0;
    int scale = mp_obj_get_int(args[5]);
    int rc;
    C7_GIL_EXIT();
    rc = c7map_render(s, tiles, lens, org, 1, st, nstyle, scale, c, sn);
    C7_GIL_ENTER();
    return check(rc);
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(c7map_render_one_obj, 6, 8, c7map_render_one);

/* render_tiles(surface, tiles, origins, style, scale_q16, cos_q14, sin_q14)
 * tiles: list/tuple of bytes-like or None; origins: array('i') x8,y8 per tile */
static mp_obj_t c7map_render_tiles(size_t n_args, const mp_obj_t *args)
{
    static const uint8_t *tiles[C7MAP_MAXTILES];
    static uint32_t lens[C7MAP_MAXTILES];
    c7_surface_t *s = c7_gfx_get_surface(args[0]);
    size_t nt;
    mp_obj_t *items;
    mp_obj_get_array(args[1], &nt, &items);
    if (nt > C7MAP_MAXTILES) mp_raise_ValueError(MP_ERROR_TEXT("too many tiles"));
    mp_buffer_info_t ob;
    mp_get_buffer_raise(args[2], &ob, MP_BUFFER_READ);
    if (ob.typecode != 'i' || ob.len < nt * 2 * sizeof(int32_t))
        mp_raise_ValueError(MP_ERROR_TEXT("origins: array('i'), 2 per tile"));
    for (size_t i = 0; i < nt; i++) {
        tiles[i] = NULL;
        lens[i] = 0;
        if (items[i] != mp_const_none) {
            mp_buffer_info_t bi;
            mp_get_buffer_raise(items[i], &bi, MP_BUFFER_READ);
            tiles[i] = bi.buf;
            lens[i] = (uint32_t)bi.len;
        }
    }
    int nstyle;
    const uint8_t *st = style_buf(args[3], &nstyle);
    int scale = mp_obj_get_int(args[4]);
    int c = mp_obj_get_int(args[5]);
    int sn = mp_obj_get_int(args[6]);
    int rc;
    /* the raster (up to ~400 ms on a city view) runs without the GIL; the
     * static tiles / lens tables and core/c7map.c's static context are only
     * used by the UI task (the worker has its own) */
    C7_GIL_EXIT();
    rc = c7map_render(s, tiles, lens, ob.buf, (int)nt, st, nstyle, scale, c, sn);
    C7_GIL_ENTER();
    return check(rc);
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(c7map_render_tiles_obj, 7, 7, c7map_render_tiles);

/* polyline(surface, pts, start, count, cx, cy, ox8, oy8, k_q24, cos_q14, sin_q14,
 *          colour, width8); pts: array('i') of x,y world units */
static mp_obj_t c7map_polyline_fn(size_t n_args, const mp_obj_t *args)
{
    c7_surface_t *s = c7_gfx_get_surface(args[0]);
    mp_buffer_info_t pb;
    mp_get_buffer_raise(args[1], &pb, MP_BUFFER_READ);
    if (pb.typecode != 'i') mp_raise_ValueError(MP_ERROR_TEXT("pts: array('i')"));
    mp_int_t start = mp_obj_get_int(args[2]);
    mp_int_t count = mp_obj_get_int(args[3]);
    mp_int_t npts = (mp_int_t)(pb.len / (2 * sizeof(int32_t)));
    if (start < 0 || count < 0 || start + count > npts)
        mp_raise_ValueError(MP_ERROR_TEXT("point range"));
    const int32_t *p = (const int32_t *)pb.buf + 2 * start;
    int32_t a[8];
    for (int i = 0; i < 7; i++) {
        a[i] = mp_obj_get_int(args[4 + i]);
    }
    uint16_t col = (uint16_t)mp_obj_get_int(args[11]);
    int w8 = mp_obj_get_int(args[12]);
    int rc;
    C7_NOGIL_IF(count >= 64, rc = c7map_polyline(s, p, (int)count, a[0], a[1], a[2], a[3],
                                                 a[4], a[5], a[6], col, w8));
    return mp_obj_new_int(rc);
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(c7map_polyline_obj, 13, 13, c7map_polyline_fn);

/* labels(tiles, origins, scale_q16, cos_q14, sin_q14, zoom, x0, y0, x1, y1, out, n)
 * -> new n. Appends LREC ints per label found to out (array('i')) from record
 * n on; the tag of a record is the index of its tile in tiles. A malformed
 * payload adds nothing. */
static mp_obj_t c7map_labels_fn(size_t n_args, const mp_obj_t *args)
{
    size_t nt;
    mp_obj_t *items;
    mp_obj_get_array(args[0], &nt, &items);
    if (nt > C7MAP_MAXTILES) mp_raise_ValueError(MP_ERROR_TEXT("too many tiles"));
    mp_buffer_info_t ob;
    mp_get_buffer_raise(args[1], &ob, MP_BUFFER_READ);
    if (ob.typecode != 'i' || ob.len < nt * 2 * sizeof(int32_t))
        mp_raise_ValueError(MP_ERROR_TEXT("origins: array('i'), 2 per tile"));
    const int32_t *org = ob.buf;
    int32_t a[8];
    for (int i = 0; i < 8; i++) {
        a[i] = mp_obj_get_int(args[2 + i]);
    }
    mp_buffer_info_t cb;
    mp_get_buffer_raise(args[10], &cb, MP_BUFFER_WRITE);
    if (cb.typecode != 'i') mp_raise_ValueError(MP_ERROR_TEXT("out: array('i')"));
    mp_int_t cap = (mp_int_t)(cb.len / (C7MAP_LREC * sizeof(int32_t)));
    mp_int_t n = mp_obj_get_int(args[11]);
    if (n < 0 || n > cap) mp_raise_ValueError(MP_ERROR_TEXT("record count"));
    for (size_t i = 0; i < nt && n < cap; i++) {
        if (items[i] == mp_const_none) continue;
        mp_buffer_info_t bi;
        mp_get_buffer_raise(items[i], &bi, MP_BUFFER_READ);
        int rc = c7map_labels(bi.buf, (uint32_t)bi.len, org[2 * i], org[2 * i + 1], a[0],
                              a[1], a[2], a[3], a[4], a[5], a[6], a[7], (int)i,
                              (int32_t *)cb.buf + C7MAP_LREC * n, (int)(cap - n));
        if (rc > 0) n += rc;
    }
    return mp_obj_new_int(n);
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(c7map_labels_obj, 12, 12, c7map_labels_fn);

/* stats() -> (groups, features, points, lines_drawn, polys_drawn, culled, errors) */
static mp_obj_t c7map_stats_fn(void)
{
    const c7map_stats_t *t = c7map_last_stats();
    mp_obj_t v[7] = {
        mp_obj_new_int_from_uint(t->groups), mp_obj_new_int_from_uint(t->features),
        mp_obj_new_int_from_uint(t->points), mp_obj_new_int_from_uint(t->lines_drawn),
        mp_obj_new_int_from_uint(t->polys_drawn), mp_obj_new_int_from_uint(t->culled),
        mp_obj_new_int_from_uint(t->errors),
    };
    return mp_obj_new_tuple(7, v);
}
static MP_DEFINE_CONST_FUN_OBJ_0(c7map_stats_obj, c7map_stats_fn);

/* ---- core-0 raster worker ---------------------------------------------- */
/*
 * One job at a time: post() copies everything the raster needs out of the
 * Python objects (the surface's c7_surface_t with its clip, tile pointers and
 * lengths, origins, the style table) into the job record, keeps the surface
 * and the tile objects referenced from a root pointer (so the collector
 * neither frees them nor lets their memory be reused while the worker reads
 * it; it never moves objects), and wakes a FreeRTOS task pinned to core 0.
 * The task touches no Python object and takes no GIL. busy() / result()
 * poll it from Python; result() drops the references.
 *
 * Without FreeRTOS (the unix port) post() renders at once: busy() is never
 * true and result() hands back the count.
 *
 * Memory the job reads or writes must stay valid until it is collected:
 * - the surface: Surface.deinit() and its finaliser call
 *   c7map_release_pixels() first, which cancels and waits for a job on
 *   those pixels;
 * - tile payloads in a c7rt.Buffer: deinit() and its finaliser call
 *   c7map_release_memory() likewise; the Python caller must not overwrite
 *   them (MapView fetches the next batch only once the worker is idle);
 * - soft reset: c7map_worker_quiesce() from the board's soft-reset hook
 *   (mpconfigboard.h MICROPY_BOARD_END_SOFT_RESET, patch 0003) cancels and
 *   waits before the heap is swept; c7map_worker_threads_ended() (patch
 *   0004) does the same for a route search slice once the Python threads
 *   are deleted.
 *
 * Waits that only guard against a wedged worker are bounded in milliseconds
 * (STOP_WAIT_MS), not in ticks: a tick is 10 ms.
 */
#define STOP_WAIT_MS 2000

#define JOB_IDLE    0
#define JOB_RUNNING 1
#define JOB_DONE    2

#define WORKER_CORE 0
#define WORKER_PRIO 5
#define WORKER_STACK 6144     /* bytes, internal RAM; job_info() reports what is left */

typedef struct {
    c7_surface_t surf;
    const uint8_t *tiles[C7MAP_MAXTILES];
    uint32_t lens[C7MAP_MAXTILES];
    int32_t org[2 * C7MAP_MAXTILES];
    uint8_t style[256 * C7MAP_STYLE_LEN];
    int ntiles, nstyle, fill;
    int32_t scale;
    int c, s;
    uint16_t fill_col;
} c7map_job_t;

static c7map_job_t *s_job;
static c7map_ctx_t *s_wctx;
static volatile int s_state = JOB_IDLE;
static volatile int s_cancel;
static int s_rc;
static uint32_t s_us;
static int s_core = -1;
static c7map_stats_t s_jstats;

MP_REGISTER_ROOT_POINTER(mp_obj_t c7map_job_refs);

static uint32_t now_us(void)
{
    #if C7MAP_WORKER
    return (uint32_t)esp_timer_get_time();
    #else
    return (uint32_t)mp_hal_ticks_us();
    #endif
}

/* The job itself; runs on the worker (or inline without one). */
static void run_job(void)
{
    c7map_job_t *j = s_job;
    uint32_t t0 = now_us();
    int rc;
    if (s_cancel) {
        rc = C7MAP_ERR_CANCEL;
    } else {
        if (j->fill) {
            c7_surface_t *sf = &j->surf;
            c7_fill_rect(sf, sf->cx0, sf->cy0, sf->cx1 - sf->cx0, sf->cy1 - sf->cy0, j->fill_col);
        }
        rc = c7map_render_ctx(s_wctx, &j->surf, j->tiles, j->lens, j->org, j->ntiles,
                              j->style, j->nstyle, j->scale, j->c, j->s);
    }
    s_jstats = s_wctx->stats;
    s_rc = rc;
    s_us = now_us() - t0;
    #if C7MAP_WORKER
    s_core = xPortGetCoreID();
    #else
    s_core = -1;
    #endif
    __atomic_store_n(&s_state, JOB_DONE, __ATOMIC_RELEASE);
}

/*
 * Route search slices on the same worker (mod_c7route.c, decision
 * 261230-132500-126): c7map_aux_run() hands the worker one bounded piece of
 * C work and waits for it with the GIL released. The worker wakes the
 * waiting thread through a semaphore, never through its task handle: a soft
 * reset deletes that thread while it waits (independent review 261230,
 * finding c-1). The worker does one thing
 * at a time. A waiting slice goes before a waiting map job, and while a
 * search holds the worker (c7map_aux_hold(1) .. (0), or AUX_HOLD_MS without
 * a slice: a driver that died) a posted map job is not started: the map is
 * drawn after the search. A held map job that is cancelled ends at once.
 */
#define AUX_IDLE   0
#define AUX_POSTED 1
#define AUX_DONE   2
#define AUX_HOLD_MS 500

static volatile int s_aux_state = AUX_IDLE;
#if C7MAP_WORKER
static c7map_aux_fn_t s_aux_fn;
static void *s_aux_arg;
#endif
static volatile int s_hold;
static volatile uint32_t s_hold_ms;
static uint32_t s_aux_runs;        /* slices run (job_info) */
static uint32_t s_held_jobs;       /* map jobs that waited for a search */

static int hold_active(void)
{
    return s_hold && (uint32_t)(mp_hal_ticks_ms() - s_hold_ms) < AUX_HOLD_MS;
}

#if C7MAP_WORKER
static TaskHandle_t s_task;
static SemaphoreHandle_t s_aux_sem;    /* given when a slice is done */

/* Wait while cond holds, at most ms milliseconds (a tick at a time). */
#define WAIT_WHILE_MS(cond, ms) do { \
        TickType_t t0_ = xTaskGetTickCount(); \
        while ((cond) && (TickType_t)(xTaskGetTickCount() - t0_) < pdMS_TO_TICKS(ms)) { \
            vTaskDelay(1); \
        } \
} while (0)

static void worker_task(void *arg)
{
    (void)arg;
    int held = 0;
    for (;;) {
        ulTaskNotifyTake(pdTRUE, held ? pdMS_TO_TICKS(10) : portMAX_DELAY);
        if (__atomic_load_n(&s_aux_state, __ATOMIC_ACQUIRE) == AUX_POSTED) {
            s_aux_fn(s_aux_arg);
            s_aux_runs++;
            s_hold_ms = (uint32_t)mp_hal_ticks_ms();
            __atomic_store_n(&s_aux_state, AUX_DONE, __ATOMIC_RELEASE);
            xSemaphoreGive(s_aux_sem);     /* whoever waits; nobody is fine too */
        }
        if (__atomic_load_n(&s_state, __ATOMIC_ACQUIRE) == JOB_RUNNING) {
            if (hold_active() && !s_cancel) {
                if (!held) {
                    s_held_jobs++;
                }
                held = 1;          /* look again in 10 ms */
            } else {
                held = 0;
                run_job();
            }
        } else {
            held = 0;
        }
    }
}
#endif

static int job_busy(void)
{
    return __atomic_load_n(&s_state, __ATOMIC_ACQUIRE) == JOB_RUNNING;
}

/* Wait (GIL released) until no job runs; timeout_ms < 0: no limit. */
static int job_wait(int timeout_ms)
{
    if (!job_busy()) return 1;
    uint32_t t0 = mp_hal_ticks_ms();
    C7_GIL_EXIT();
    while (job_busy()) {
        if (timeout_ms >= 0 && (int)(mp_hal_ticks_ms() - t0) >= timeout_ms) break;
        #if C7MAP_WORKER
        vTaskDelay(1);
        #endif
    }
    C7_GIL_ENTER();
    return !job_busy();
}

/* Cancel a running job and wait for it (outside Python: no GIL handling,
 * used from finalisers, deinit and the soft-reset hook). */
static void job_stop_raw(void)
{
    if (!job_busy()) return;
    s_cancel = 1;
    #if C7MAP_WORKER
    /* a cancelled job returns within one feature (well under 10 ms); the
     * bound only guards against a wedged worker */
    WAIT_WHILE_MS(job_busy(), STOP_WAIT_MS);
    #endif
}

void c7map_release_pixels(const void *px)
{
    if (px != NULL && job_busy() && (const void *)s_job->surf.px == px) {
        job_stop_raw();
    }
}

void c7map_release_memory(const void *p, size_t n)
{
    if (p == NULL || !job_busy()) return;
    const uint8_t *a = p, *b = a + n;
    for (int i = 0; i < s_job->ntiles; i++) {
        const uint8_t *t = s_job->tiles[i];
        if (t != NULL && t < b && t + s_job->lens[i] > a) {
            job_stop_raw();
            return;
        }
    }
}

#if C7MAP_WORKER
static int aux_posted(void)
{
    return __atomic_load_n(&s_aux_state, __ATOMIC_ACQUIRE) == AUX_POSTED;
}
#endif

/* A route search slice at a soft reset: let the one that runs end (it is
 * bounded) and forget it. */
static void aux_quiesce(void)
{
    s_hold = 0;
    #if C7MAP_WORKER
    WAIT_WHILE_MS(aux_posted(), STOP_WAIT_MS);
    #endif
    __atomic_store_n(&s_aux_state, AUX_IDLE, __ATOMIC_RELEASE);
}

/* Soft reset, first thing (patch 0003): the map job. The search thread is
 * still alive here and gets the GIL again while BLE is shut down, so it can
 * post another slice after this; c7map_worker_threads_ended() deals with
 * that one. */
void c7map_worker_quiesce(void)
{
    job_stop_raw();
    __atomic_store_n(&s_state, JOB_IDLE, __ATOMIC_RELEASE);
    MP_STATE_VM(c7map_job_refs) = MP_OBJ_NULL;
    aux_quiesce();
}

/* Soft reset, after mp_thread_deinit() (patch 0004): every other Python
 * thread is deleted, the search thread among them, perhaps while it waited
 * for a slice. That slice still runs on the worker and reads its Router's
 * block: it ends before the heap is swept (the Router's finaliser frees the
 * block), and the worker is free for the next start. Without this the state
 * stayed "done" for ever and every later search answered EBUSY (finding
 * c-1). */
void c7map_worker_threads_ended(void)
{
    aux_quiesce();
}

/* True while a slice with this argument is posted or runs on the worker. */
int c7map_aux_active(void *arg)
{
    #if C7MAP_WORKER
    return aux_posted() && s_aux_arg == arg;
    #else
    (void)arg;
    return 0;
    #endif
}

/* The job record and the worker's context (about 20 KB) go to PSRAM:
 * internal RAM is short (about 70 KB free with the app stopped) and the hot
 * part, the point buffer, stays in the data cache. */
static void *ext_alloc(size_t n)
{
    #if C7MAP_WORKER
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
    #if C7MAP_WORKER
    heap_caps_free(p);          /* NULL is allowed */
    #else
    free(p);
    #endif
}

static void worker_init(void)
{
    if (s_job == NULL) {
        /* Both blocks or neither: s_job and s_wctx are published only once
         * both exist and the context is initialised. They used to be stored
         * before the check, so one refused allocation left a job record
         * without a context (run_job then read s_wctx == NULL on the next
         * post) or a context that the retry allocated again and leaked
         * (external review 261230 finding 12a). */
        c7map_job_t *job = ext_alloc(sizeof(c7map_job_t));
        c7map_ctx_t *ctx = ext_alloc(sizeof(c7map_ctx_t));
        if (job == NULL || ctx == NULL) {
            ext_free(job);
            ext_free(ctx);
            mp_raise_msg(&mp_type_MemoryError, MP_ERROR_TEXT("c7map: no worker memory"));
        }
        c7map_ctx_init(ctx);
        ctx->cancel = &s_cancel;
        s_wctx = ctx;
        s_job = job;
    }
    #if C7MAP_WORKER
    if (s_aux_sem == NULL) {
        s_aux_sem = xSemaphoreCreateBinary();
        if (s_aux_sem == NULL) {
            mp_raise_msg(&mp_type_MemoryError, MP_ERROR_TEXT("c7map: no worker memory"));
        }
    }
    if (s_task == NULL) {
        if (xTaskCreatePinnedToCore(worker_task, "c7map", WORKER_STACK, NULL, WORKER_PRIO,
                                    &s_task, WORKER_CORE) != pdPASS) {
            s_task = NULL;
            mp_raise_msg(&mp_type_MemoryError, MP_ERROR_TEXT("c7map: no worker task"));
        }
    }
    #endif
}

void c7map_aux_hold(int on)
{
    s_hold_ms = (uint32_t)mp_hal_ticks_ms();
    s_hold = on;
    #if C7MAP_WORKER
    if (!on && s_task != NULL) {
        xTaskNotifyGive(s_task);       /* a map job that waited starts now */
    }
    #endif
}

int c7map_aux_run(c7map_aux_fn_t fn, void *arg)
{
    if (__atomic_load_n(&s_aux_state, __ATOMIC_ACQUIRE) != AUX_IDLE) {
        return -1;
    }
    worker_init();
    #if C7MAP_WORKER
    s_aux_fn = fn;
    s_aux_arg = arg;
    s_hold_ms = (uint32_t)mp_hal_ticks_ms();
    xSemaphoreTake(s_aux_sem, 0);      /* a give nobody took (a waiter that was deleted) */
    __atomic_store_n(&s_aux_state, AUX_POSTED, __ATOMIC_RELEASE);
    xTaskNotifyGive(s_task);
    C7_GIL_EXIT();
    /* the worker wakes this task when the slice is done (the tick is 10 ms:
     * polling would add half of one to every slice). By a semaphore: this
     * task may be deleted here by a soft reset, and a notification to a
     * deleted task's handle is undefined (finding c-1). */
    while (aux_posted()) {
        xSemaphoreTake(s_aux_sem, 2);
    }
    C7_GIL_ENTER();
    __atomic_store_n(&s_aux_state, AUX_IDLE, __ATOMIC_RELEASE);
    #else
    C7_GIL_EXIT();
    fn(arg);
    C7_GIL_ENTER();
    s_aux_runs++;
    #endif
    return 0;
}

/* aux_info() -> (slices run on the worker, map jobs that waited for a
 * route search, 1 while a search holds the worker) */
static mp_obj_t c7map_aux_info(void)
{
    mp_obj_t v[3] = {
        mp_obj_new_int_from_uint(s_aux_runs), mp_obj_new_int_from_uint(s_held_jobs),
        mp_obj_new_int(hold_active()),
    };
    return mp_obj_new_tuple(3, v);
}
static MP_DEFINE_CONST_FUN_OBJ_0(c7map_aux_info_obj, c7map_aux_info);

/* post(surface, tiles, origins, style, scale_q16, cos_q14, sin_q14, fill=-1)
 * Start rendering on the worker; returns None at once. fill >= 0: fill the
 * surface's clip rectangle with that colour first. The surface's clip at
 * the time of the call applies. OSError(EBUSY) while a job runs. */
static mp_obj_t c7map_post(size_t n_args, const mp_obj_t *args)
{
    if (job_busy()) mp_raise_OSError(MP_EBUSY);
    c7_surface_t *s = c7_gfx_get_surface(args[0]);
    size_t nt;
    mp_obj_t *items;
    mp_obj_get_array(args[1], &nt, &items);
    if (nt > C7MAP_MAXTILES) mp_raise_ValueError(MP_ERROR_TEXT("too many tiles"));
    mp_buffer_info_t ob;
    mp_get_buffer_raise(args[2], &ob, MP_BUFFER_READ);
    if (ob.typecode != 'i' || ob.len < nt * 2 * sizeof(int32_t))
        mp_raise_ValueError(MP_ERROR_TEXT("origins: array('i'), 2 per tile"));
    int nstyle;
    const uint8_t *st = style_buf(args[3], &nstyle);
    if (nstyle > 256) mp_raise_ValueError(MP_ERROR_TEXT("style length"));
    int scale = mp_obj_get_int(args[4]);
    int c = mp_obj_get_int(args[5]);
    int sn = mp_obj_get_int(args[6]);
    mp_int_t fill = n_args > 7 ? mp_obj_get_int(args[7]) : -1;
    worker_init();
    /* everything raised above; from here the job record is filled */
    c7map_job_t *j = s_job;
    mp_obj_t refs = mp_obj_new_tuple(nt + 1, NULL);
    mp_obj_tuple_t *rt = MP_OBJ_TO_PTR(refs);
    rt->items[0] = args[0];
    for (size_t i = 0; i < nt; i++) {
        j->tiles[i] = NULL;
        j->lens[i] = 0;
        rt->items[i + 1] = items[i];
        if (items[i] != mp_const_none) {
            mp_buffer_info_t bi;
            mp_get_buffer_raise(items[i], &bi, MP_BUFFER_READ);
            j->tiles[i] = bi.buf;
            j->lens[i] = (uint32_t)bi.len;
        }
    }
    memcpy(j->org, ob.buf, nt * 2 * sizeof(int32_t));
    memcpy(j->style, st, (size_t)nstyle * C7MAP_STYLE_LEN);
    j->surf = *s;
    j->ntiles = (int)nt;
    j->nstyle = nstyle;
    j->scale = scale;
    j->c = c;
    j->s = sn;
    j->fill = fill >= 0;
    j->fill_col = (uint16_t)(fill & 0xFFFF);
    MP_STATE_VM(c7map_job_refs) = refs;
    s_cancel = 0;
    __atomic_store_n(&s_state, JOB_RUNNING, __ATOMIC_RELEASE);
    #if C7MAP_WORKER
    xTaskNotifyGive(s_task);
    #else
    run_job();
    #endif
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(c7map_post_obj, 7, 8, c7map_post);

/* busy() -> True while a posted job runs */
static mp_obj_t c7map_busy(void)
{
    return mp_obj_new_bool(job_busy());
}
static MP_DEFINE_CONST_FUN_OBJ_0(c7map_busy_obj, c7map_busy);

/* result() -> None while a job runs or when none was posted since the last
 * result(); else the finished job's count (as render_tiles; -2 malformed
 * payload, -3 cancelled), and the job's objects are let go. */
static mp_obj_t c7map_result(void)
{
    int st = __atomic_load_n(&s_state, __ATOMIC_ACQUIRE);
    if (st != JOB_DONE) return mp_const_none;
    MP_STATE_VM(c7map_job_refs) = MP_OBJ_NULL;
    __atomic_store_n(&s_state, JOB_IDLE, __ATOMIC_RELEASE);
    return mp_obj_new_int(s_rc);
}
static MP_DEFINE_CONST_FUN_OBJ_0(c7map_result_obj, c7map_result);

/* cancel(): a running job stops at its next feature (result() is then -3) */
static mp_obj_t c7map_cancel(void)
{
    if (job_busy()) s_cancel = 1;
    return mp_const_none;
}
static MP_DEFINE_CONST_FUN_OBJ_0(c7map_cancel_obj, c7map_cancel);

/* wait(timeout_ms=-1) -> True when no job runs (blocks without the GIL) */
static mp_obj_t c7map_wait(size_t n_args, const mp_obj_t *args)
{
    int t = n_args > 0 ? mp_obj_get_int(args[0]) : -1;
    return mp_obj_new_bool(job_wait(t));
}
static MP_DEFINE_CONST_FUN_OBJ_VAR_BETWEEN(c7map_wait_obj, 0, 1, c7map_wait);

/* job_info() -> (rc, us, core, features, points, stack_free) of the last
 * finished job: its time on the worker in microseconds, the core it ran on
 * (-1: inline) and the worker stack never used so far in bytes (-1: none) */
static mp_obj_t c7map_job_info(void)
{
    int stack_free = -1;
    #if C7MAP_WORKER
    if (s_task != NULL) {
        stack_free = (int)uxTaskGetStackHighWaterMark(s_task);
    }
    #endif
    mp_obj_t v[6] = {
        mp_obj_new_int(s_rc), mp_obj_new_int_from_uint(s_us), mp_obj_new_int(s_core),
        mp_obj_new_int_from_uint(s_jstats.features), mp_obj_new_int_from_uint(s_jstats.points),
        mp_obj_new_int(stack_free),
    };
    return mp_obj_new_tuple(6, v);
}
static MP_DEFINE_CONST_FUN_OBJ_0(c7map_job_info_obj, c7map_job_info);

static const mp_rom_map_elem_t c7map_globals_table[] = {
    { MP_ROM_QSTR(MP_QSTR___name__), MP_ROM_QSTR(MP_QSTR_c7map) },
    { MP_ROM_QSTR(MP_QSTR_render), MP_ROM_PTR(&c7map_render_one_obj) },
    { MP_ROM_QSTR(MP_QSTR_render_tiles), MP_ROM_PTR(&c7map_render_tiles_obj) },
    { MP_ROM_QSTR(MP_QSTR_polyline), MP_ROM_PTR(&c7map_polyline_obj) },
    { MP_ROM_QSTR(MP_QSTR_stats), MP_ROM_PTR(&c7map_stats_obj) },
    { MP_ROM_QSTR(MP_QSTR_labels), MP_ROM_PTR(&c7map_labels_obj) },
    { MP_ROM_QSTR(MP_QSTR_post), MP_ROM_PTR(&c7map_post_obj) },
    { MP_ROM_QSTR(MP_QSTR_busy), MP_ROM_PTR(&c7map_busy_obj) },
    { MP_ROM_QSTR(MP_QSTR_result), MP_ROM_PTR(&c7map_result_obj) },
    { MP_ROM_QSTR(MP_QSTR_cancel), MP_ROM_PTR(&c7map_cancel_obj) },
    { MP_ROM_QSTR(MP_QSTR_wait), MP_ROM_PTR(&c7map_wait_obj) },
    { MP_ROM_QSTR(MP_QSTR_job_info), MP_ROM_PTR(&c7map_job_info_obj) },
    { MP_ROM_QSTR(MP_QSTR_aux_info), MP_ROM_PTR(&c7map_aux_info_obj) },
    { MP_ROM_QSTR(MP_QSTR_ASYNC), MP_ROM_INT(C7MAP_WORKER) },
    { MP_ROM_QSTR(MP_QSTR_LREC), MP_ROM_INT(C7MAP_LREC) },
    { MP_ROM_QSTR(MP_QSTR_NO_VALUE), MP_ROM_INT(C7MAP_NO_VALUE) },
    { MP_ROM_QSTR(MP_QSTR_STYLE_LEN), MP_ROM_INT(C7MAP_STYLE_LEN) },
    { MP_ROM_QSTR(MP_QSTR_MAXTILES), MP_ROM_INT(C7MAP_MAXTILES) },
};
static MP_DEFINE_CONST_DICT(c7map_globals, c7map_globals_table);

const mp_obj_module_t c7map_user_cmodule = {
    .base = { &mp_type_module },
    .globals = (mp_obj_dict_t *)&c7map_globals,
};

MP_REGISTER_MODULE(MP_QSTR_c7map, c7map_user_cmodule);
