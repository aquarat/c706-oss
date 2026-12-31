# Faster map drawing: cheaper capsule rasteriser, banded polygons, sub-pixel hairlines

- Status: accepted
- Decided by: agent (graphics builder session, owner's request "make the map draw speed more
  efficient ... but high fidelity maps are desirable")
- Date: 2026-12-27

## Context

A full 320x452 map redraw was estimated at 155-320 ms on the S3 for Bristol at zoom 12-15
(`docs/design/maps.md`, "Performance"), 70 % of it in `c7_polyline_fx`'s coverage rasteriser.
Callgrind showed a quarter of all instructions in the bitwise integer square root of the round
caps, much of the rest in per-row and per-segment overhead (64-bit set-up per row, call
overhead for rows the segment does not touch), and the polygon fill falling back to a 64-bit
division per edge per row whenever more than 32 edges crossed a 16-row band. Fidelity (AA
quality, round joins, no double-blended seams, sub-pixel accuracy, integer-only maths so host
and device pixels match) was not to be traded away.

## Decision

1. **Capsule rasteriser** (`c7draw.c`, extends 261227-232737-11): cap pixels fully inside
   skip the square root; the anti-aliased cap rim takes its distance from a 257-entry table of
   sqrt over d^2/r^2 with linear interpolation (exact integer root only for ratios < 1/64);
   the start cap of every segment that continues a polyline is not evaluated, since it is the
   same disc as the previous segment's end cap; along/across coordinates are kept per segment
   and advanced with 32-bit multiplies; rows outside a segment's reach are skipped before the
   call; set-up is reused across 16-row bands (only segments starting in a band are set up);
   `clip_seg` accepts segments inside the margin box without dividing.
2. **Polygon fill:** one bit set per row of a 16-row band (1 KB of stack); every edge crossing
   the band is set up once (exact x at its first row, 32-bit division when it fits) and
   toggles its rows directly. No edge cache, so no overflow path.
3. **Hairlines** (`c7_hairline_fx`, new in `c7gfx.h`): 1 px Wu polylines at sub-pixel
   positions, each pixel column (or row) of a straight run drawn once; c7map uses them for
   lines of 1.25 px or less instead of Wu lines on rounded whole-pixel points.
   `C7MAP_HAIRLINE_SNAP=1` restores the snapped look.
4. **c7map:** the tile transform rotates first and scales with a 32x32-bit multiply (identical
   values); the run clipper is integer (Q30 parameters) instead of `double`.

## Why

Items 1, 2 and 4 cost nothing in quality: the golden images change by at most a few isolated
pixels by one 5-bit blend step (max 9 of 255, mean <= 0.001). They cut Bristol z15 from 28.6 M
to 18.8 M host instructions, and remove 64-bit and soft-float work that is far dearer on the S3
than the host count shows. Item 3 was asked for by the maps work. It removes the half-pixel
snapping that makes thin lines jump as the map pans or turns. It is cheaper on the S3: no 64-bit
divisions per segment.

## Consequences

- Hairline pixels in the map goldens moved (oakham z15 day: mean abs difference 1.09, 6 % of
  pixels; z13 night 0.79; z11 0.41; z17 0.001); side-by-side they are indistinguishable at 1:1
  and smoother on curves when enlarged. Goldens were regenerated.
- The polyline path uses about 2.5 KB of stack (was 1.6 KB), the polygon path about 1.1 KB.
- Remaining cost is mostly real per-pixel coverage work; the next step is measuring on the
  device.
