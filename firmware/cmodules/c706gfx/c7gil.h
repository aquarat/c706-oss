/*
 * Releasing the MicroPython GIL around pure-C work (robustness round,
 * decision 261228-104227-28; list of released calls in docs/design/gfx.md,
 * "GIL").
 *
 * The esp32 port runs NimBLE's host task as a second MicroPython thread
 * that takes the GIL to deliver BLE events (synchronous events with
 * interlock), so a long C call that holds the GIL delays every BLE event.
 * Between C7_GIL_EXIT() and C7_GIL_ENTER() the code must not touch any
 * Python object, allocate on the GC heap, raise, or call mp_* functions:
 * parse and check every argument first, keep raw pointers (the caller's
 * frame keeps the objects alive; the GC does not move objects), and raise
 * only after C7_GIL_ENTER(). A collection run by the other thread meanwhile
 * scans this task's stack, so pointers held in C locals stay valid.
 *
 * Small calls keep the GIL: releasing and taking it costs a few
 * microseconds and possibly a task switch. C7_GIL_MIN_PX is the pixel area
 * (or work estimate) from which a call releases it.
 *
 * Builds without a GIL (the unix port) compile these to nothing.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef C706_C7GIL_H
#define C706_C7GIL_H

#include "py/mpstate.h"

#if MICROPY_PY_THREAD && MICROPY_PY_THREAD_GIL
#define C7_GIL_EXIT()  MP_THREAD_GIL_EXIT()
#define C7_GIL_ENTER() MP_THREAD_GIL_ENTER()
#define C7_HAVE_GIL    (1)
#else
#define C7_GIL_EXIT()  do { } while (0)
#define C7_GIL_ENTER() do { } while (0)
#define C7_HAVE_GIL    (0)
#endif

#define C7_GIL_MIN_PX  (16 * 1024)

/* Run `stmt` with the GIL released when `big` is true. */
#define C7_NOGIL_IF(big, stmt) do { \
        if (big) { C7_GIL_EXIT(); stmt; C7_GIL_ENTER(); } \
        else { stmt; } \
} while (0)

#endif /* C706_C7GIL_H */
