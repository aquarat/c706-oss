# Lower map density at zoom 13 and below

- Status: accepted
- Decided by: owner (the idea), agent (which classes)
- Date: 2026-12-30

## Context

On the C706 at zoom 13 (scale bar "1 km" in the south of the UK and the Canaries) a city view
draws every residential street, track and stream plus a dense cycleway network. The owner:
"I think the map renderer can switch to a lower density output above the '1 km' scale."

## Decision

`c706.maps.style.SHAPES` minimum zooms:

- `minor` (residential, unclassified, living street, road, pedestrian): 14 (was 12).
- `track` and `stream`: 14 (were 13).
- `cycleway`: 13 (was 11), 0.75 px at 13 (was about 1.3).

Unchanged: tertiary and larger roads, railways, rivers, water, woods, green and residential
areas. `path` (14), `service` and `building` (15) were already hidden at 13.

The rule is by display zoom, not by the scale bar's text: at 58° N zoom 13 shows "500 m".

## Why the style, not the pack

`c7map_render_ctx` skips a group whose class has width 0 by its byte length, so hiding a class
in the style table also saves its decoding and drawing; no pack rebuild. Tile reads are
unchanged (the z13 level still stores those classes for zoom 14, which it also serves).

## Consequences

- Overview goldens z11, z12 and z13 updated (`tests/test_maps_render.py --update`).
- Render time saved on the device: not measured yet.
- Cycleways are kept at 13 because the device is a cycling computer; dropping them there too is
  one line.
