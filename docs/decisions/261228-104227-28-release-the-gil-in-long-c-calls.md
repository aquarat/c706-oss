# Release the GIL around long pure-C calls

- Status: accepted
- Decided by: agent (robustness fix round)
- Date: 2026-12-28

## Context

Review H5: the esp32 port delivers BLE events by having NimBLE's host task take the GIL
(synchronous events with interlock), and the map raster (up to about 300 ms), the LCD flush
(up to 17 ms) and large fills held it, so BLE events waited. `MICROPY_PY_THREAD_GIL` is 1 in
the esp32 port.

## Decision

`firmware/cmodules/c706gfx/c7gil.h` (`C7_GIL_EXIT` / `C7_GIL_ENTER`, no-ops without a GIL)
around: `c7map.render_tiles` and `render` (always), `c7map.polyline` (64 points or more),
`lcd.flush` (always: band copies, window commands, DMA waits), and `Surface.fill`,
`fill_rect`, `blend_rect`, `blit`, `graph` from 16 K pixels, `polyline` from 64 points,
`fill_poly` from 32 points. Arguments are parsed and checked first; nothing between the two
macros touches a Python object, allocates or raises; errors are raised after re-entry.

## Why

These calls only read caller-owned buffers that the caller's frame keeps alive (MicroPython's
GC does not move objects, and a collection from the other thread scans this task's stack).
Small calls keep the GIL because the release costs a few microseconds and maybe a task
switch. A core-0 worker (review H5 "L") would also free the UI task, but is a larger change.

## Consequences

- `c7map`'s static tables are not reentrant: only one task may call c7map (the UI task).
- A second Python thread (the FIT repair runs in one on the device) can now run while the UI
  task draws; it must not use gfx or c7map on the same surfaces.
- Not measured on a device; the BLE latency gain is expected, not shown.
