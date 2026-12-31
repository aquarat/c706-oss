# The map canvas is drawn on a core-0 worker

- Status: accepted (on branch map-core0, for the owner's review)
- Decided by: agent (map core-0 worker session; the owner approved moving the map raster to
  core 0 on a separate branch, measured on the C706 first)
- Date: 2026-12-30

## Context

Review H5 "(L)" and H3: the map raster is one long C call on core 1 (100-400 ms on the C706:
Trafalgar z15 367 ms, Brighton z14 309, Edinburgh 310, Las Palmas 384, maps.md
"Performance"). Decision 261228-104227-28 releases the GIL around it, so BLE events get
through, but the UI task still waits: touch is not sampled, keys and swipes queue, the frame
is late. Core 0 runs only the BT controller, the Wi-Fi task and esp_timer. `mp_task`, the
NimBLE host, the UART and LCD interrupts and `_thread` threads are on core 1. The owner asked
for the raster on core 0 with the UI on core 1 staying responsive, measured on the device.

## Decision

1. **A FreeRTOS task pinned to core 0** (`mod_c7map.c`, priority 5: below the BT controller
   (23), Wi-Fi (23) and esp_timer (22), above idle; 6 KB stack in internal RAM, about 2 KB of
   it never used in the benches). It is created on the first `c7map.post()` and lives across
   soft resets. Its `c7map_ctx_t` (17 KB) and the job record (2.6 KB, with copies of the
   style table, origins and tile pointers) are in PSRAM: internal RAM is short (72-200 KB
   free) and the context costs 3 % in raster time there (below).
2. **API** (`c7map`, maps.md "Native module c7map"): `post(surface, tiles, origins, style,
   scale, cos, sin, fill=-1)` copies what the raster needs, keeps the surface and the tile
   objects referenced from a root pointer (`c7map_job_refs`) and wakes the task; `busy()`,
   `result()` (once, then the references are let go), `cancel()` (stops at the next
   feature), `wait(timeout_ms)` (blocks without the GIL), `job_info()`, `ASYNC`. The task
   touches no Python object and never takes the GIL. One job at a time (`OSError(EBUSY)`).
3. **`core/c7map.c` reentrant**: the static point buffer, per-tile tables and counters became
   a `c7map_ctx_t`; the plain functions use one static context (the UI task), the worker its
   own, so `c7map.polyline` (route, track) runs on core 1 while core 0 rasterises.
4. **Memory the job uses stays valid until it is collected**: the collector neither frees nor
   moves the referenced objects; `Surface.deinit()` / its finaliser and `c7rt.Buffer.deinit()`
   / its finaliser first cancel and wait for a job on that memory; `MapView` fetches the next
   batch (which may overwrite payloads in the `Arena` ring) only when the worker is idle and
   draws into the canvas only when no job runs on it.
5. **Soft reset**: `firmware/patches/0003-esp32-board-end-soft-reset-hook.patch` adds
   `MICROPY_BOARD_END_SOFT_RESET()` at the start of the esp32 port's soft reset (before BLE,
   threads and `gc_sweep_all()`); the C706 board maps it to `c706_board_end_soft_reset()`
   (`mod_c706sys.c`), which cancels and waits for the job and drops the root pointer. No job
   runs on freed memory after Ctrl-D, `machine.soft_reset()` or the app ending.
6. **MapView** (`async_raster`, on when `c7map.ASYNC` is 1 and there is a canvas): a second
   canvas surface is the worker's target; `render()` never waits for tiles, `poll()` drives
   the job one step per call (fetch on core 1 and post; collect the batch's labels on core 1
   while core 0 draws it; collect the result; at the end the label pass and the swap). While a job runs the previous canvas is shown
   for the current position with its own zoom and rotation (as decision 261229-204911-100's
   stale frame; background when there is none). A job whose result still covers the view is
   kept through small moves; any other change cancels it and starts a new one.
7. **Map page**: polls the job every UI pass (`animating` while it runs) and renders again
   when it is done; a pending map may be panned (`begin_pan` uses the canvas that was shown),
   except the frame shown on return to the page (decision 261229-204911-100: a flick there is
   the page swipe). A worker error shows "Map not available" and retries later, as before.
8. The unix port and the host twin run `post()` inline (`ASYNC` 0) and keep the synchronous
   `MapView` path; tests drive the asynchronous one with a fake worker.

## Why

Measured on the C706 (verified on hardware 2026-12-30; `tools/map_core0_bench.py` from the raw
REPL with the app stopped; `gb` and `es-canarias` packs; the 416 x 548 canvas of a full
320 x 452 map; warm tiles; ms):

| view | raster on core 1 (before) | on the worker, core 1 asleep | worker while core 1 spins in Python |
|---|---|---|---|
| Trafalgar z15, heading 30 | 355 | 364 | 405 |
| Brighton z14 | 290 | 299 | 332 |
| Edinburgh z15, heading 300 | 274 | 283 | 315 |
| Las Palmas z15 | 326 | 334 | 373 |

- The worker is 3 % slower than core 1 with core 1 idle (PSRAM context), 11-12 % slower
  while core 1 runs Python flat out. Core 1 slows down too while core 0 renders: a Python
  loop by 4-5 %, a PSRAM-to-PSRAM blit loop by 19 % (both cores share the PSRAM bus and
  cache). Pixels are identical to the core-1 render.
- `MapView.render` with labels (cap 8), as the page drives it (a pass, then an 8 ms sleep):
  the longest gap between passes during a render was 8-9 ms with warm tiles (11-65 ms when
  the first batch's tiles came from the eMMC: the reads stay on core 1), the longest single
  `poll()` 9-16 ms (the label pass; 46-70 ms with cold tiles), the first frame (previous
  canvas shown) 27-55 ms. Before, the UI waited for the whole render (309-384 ms). The new
  map is on the screen 373-480 ms after the request (the synchronous render: 309-384 ms
  plus the blit), 60-100 ms later: the shown previous canvas, the 3 % and the pass that
  notices the end.
- The split of one render across both cores was measured and not taken (decision
  261230-003452-107).

## Consequences

- The UI loop, touch sampling and BLE event delivery no longer stop for a map render. The map
  catches up a little later (above), showing the previous canvas meanwhile.
- PSRAM: a second canvas (372 KB for the default map page's 320 x 351 view, 456 KB for a full
  map page) plus 20 KB for the worker; internal RAM: the 6 KB stack.
- In the running app (bench desk, 2026-12-30) the longest UI frame during a render fell from
  430-1010 ms (the render inside the frame) to 250-450 ms; what is left is the label
  collection and the label pass, Python on core 1, which `poll()` runs in separate passes.
  The asyncio loop there was late by 0.5-0.9 s at the median with or without a render,
  because the GNSS parser took 7.8 s of the first 16 s after start (also on a999bdf): the
  worker cannot fix that, and it delays the new map to 1.9-3.2 s in that setting. Numbers in
  maps.md "Core-0 raster worker".
- `firmware/patches/0003` must be carried with MicroPython upgrades (or replaced by an
  upstream hook).
- Tests: `tests/test_map_core0.py` (fake worker: same pixels as the synchronous path, previous
  canvas shown while drawing, cancel and supersede, no fetch or post while a job runs, no
  Python drawing into the job's canvas, pan from a pending frame, the page's polling, events
  during a render, errors), `tests/mpy/test_c7map_worker_flow.py` (the API on the unix port).
