# One map render is not split across both cores

- Status: accepted
- Decided by: agent (map core-0 worker session; the owner asked for the idea to be measured)
- Date: 2026-12-30

## Context

The owner's extra idea for review H5 "(L)": split one map render between the cores, core 0
drawing some tiles or bands while core 1 draws the rest with the GIL released, the UI thread
yielding regularly. The owner said it may be too complex. Decision 261230-003452-106 moves the
whole render to a core-0 worker; this record is the comparison.

Splitting by tiles is not an option: `c7map` draws class by class across all tiles of a batch
(casings of a road run before its fills, areas before lines), and features cross tile edges, so
two cores drawing different tiles would paint the same pixels in another order and race on
the blends there. Splitting by bands keeps each pixel on one core: both cores decode every
tile of the batch and draw only the part inside their own clip rectangle.

Measured on the C706 (verified on hardware 2026-12-30, branch map-core0, `gb` and
`es-canarias` packs, the 416 x 548 canvas of a full 320 x 452 map with the 48 px margin,
tiles warm, no labels; `tools/map_core0_bench.py`, cases `core1`, `core0` and `split`), in ms:

| view | one core (core 1) | top half on core 0 + bottom half on core 1, wall | halves one after the other on core 1 | worker alone, core 1 idle |
|---|---|---|---|---|
| Trafalgar z15, heading 30 | 355 | 320 (-10 %) | 230 + 208 = 438 | 364 |
| Brighton z14 | 290 | 260 (-10 %) | 202 + 137 = 339 | 299 |
| Edinburgh z15, heading 300 | 274 | 260 (-5 %) | 177 + 173 = 350 | 283 |
| Las Palmas z15 | 326 | 257 (-21 %) | 178 + 185 = 363 | 334 |

Each half costs 55-75 % of the whole: decoding, transforming and clipping every feature is
done twice, and long lines and large areas cross the seam. The halves are not
pixel-identical with a one-piece render either (9 to 38 pixels by one blend step in the host
test pack, along the seam and where clipped segments start at a slightly different sub-pixel
point).

## Decision

Not built. The map renders on the core-0 worker in one piece (decision
261230-003452-106) and core 1 only fetches tiles, collects labels and runs the label pass.

## Why

- The split saves 15-70 ms of a 260-360 ms render (5-21 %), and only while core 1 renders
  its half, which takes 140-230 ms with the UI task stopped. The worker leaves core 1 free
  the whole time: the UI loop's longest pass gap during a render was 8-9 ms with the worker
  (warm tiles), against the whole render (270-360 ms) without it.
- Keeping the UI responsive while core 1 also draws would need a render that can stop and
  resume (by class range) between UI passes. Core 1's half would then be drawn in the gaps
  of a 33 ms loop and finish later than core 0's, so the wall time would come out close to
  the plain worker's while the code would be much more complex: two contexts on one canvas, a
  resumable renderer, and the seam differences.
- Both cores reading PSRAM slow each other: a PSRAM blit loop on core 1 ran 19 % slower while
  core 0 rendered, and the worker ran 11-12 % slower while core 1 polled `busy()` in a Python loop
  (`core0` case), which eats into a split's gain as well.

## Consequences

- One worker job at a time, one canvas, no shared clip bookkeeping.
- If renders must get shorter, the levers are in the raster itself (maps.md, "Performance":
  casings, hairline threshold, buildings) or in fewer full redraws (canvas reuse), not a
  second core.
- The bench's `split` case stays in `tools/map_core0_bench.py` to measure it again.
