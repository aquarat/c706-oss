# gfx core: integer-only rendering, capsule polylines, surfaces outside the GC heap

- Status: accepted
- Decided by: agent (graphics builder session)
- Date: 2026-12-27

## Context

The C drawing core (`firmware/cmodules/c706gfx/core/`) runs on the ESP32-S3 and, as
`libc706gfx.so`, in the simulator and tests (261227-231500-01). Golden-image tests are only
useful if host and device produce the same pixels. Map roads are polylines of 1 to 6 px with
many short segments; the rowing computer's large GC-heap buffers fragmented its heap.

## Decision

1. **Integer arithmetic only** in the core: Q8 sub-pixel coordinates, Q16 distances, integer
   square roots, 5-bit blend weights in RGB565. No floating point anywhere, so results do not
   depend on FPU, FMA contraction or compiler flags, and host and device pixels are identical.
2. **Lines:** width 1 `line()` is a Wu line; thicker lines and **all polylines** are rendered by
   distance to the segment (capsules with round caps). A polyline is drawn as the **union** of
   its capsules: per row, coverage is max-accumulated in a 512-byte buffer and blended once, so
   joins are round and there are no double-blended seams. Work is done in 16-row bands with up
   to 32 cached segments; denser bands fall back to row-by-row streaming. No heap allocation.
3. **Polygons:** even-odd fill sampled at pixel centres, crossings toggling bits in a per-row
   bit set (any number of crossings, no sorting), edges cached per band.
4. **Surfaces on the device** take their pixels from PSRAM outside the GC heap
   (`heap_caps_aligned_alloc(64, ..., MALLOC_CAP_SPIRAM)`), freed by `Surface.deinit()` or the
   finaliser; without PSRAM they fall back to the GC heap (`m_malloc`).

## Why

1. Pixel-exact golden tests across host and device, and no float work on the S3's FPU in loops.
2. Union-of-capsules gives the best road joins for the cost; distance coverage is the same code
   for every width.
3. The bit-set toggle is simpler and has no capacity limit.
4. A 300 KB framebuffer and map tile buffers must not fragment the Python heap.

## Consequences

- A `memoryview` from `Surface.buffer()` does not keep the Surface alive on the device; keep the
  Surface referenced while using the view (documented in `docs/design/gfx.md`).
- Polygon edges are not anti-aliased (outline them with a polyline if needed).
- Polyline cost includes a per-band scan of all segments, so very long polylines should be
  pre-clipped or split by the caller (the map renderer).
