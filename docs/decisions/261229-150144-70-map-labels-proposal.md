# Map labels: a separate label pass drawn into the tile canvas, placed at build time

- Status: superseded by 261229-172445-71-map-labels-owner-answers.md
- Decided by: agent (map labels design study, owner request 2026-12-29)
- Date: 2026-12-29

## Context

The owner (2026-12-29): "The map lacks labels for streets and features, it could be nice to have
this, but for performance we may want to draw these separately? Think about this." The pack
format reserves payload kind 2 for labels (maps.md). The full study is
`docs/design/map-labels.md`.

## Proposal (what the agent would do by default)

- Labels live in one kind-2 group (class 255) at the end of each tile payload. The builder
  pre-places them: anchors, world angle, priority, lowest display zoom, pack-wide name key, and
  a per-tile string list. The format version stays 1: older firmware never reaches the group.
- On the device, a separate pass after the tiles collects candidates per fetch batch, collides
  them in a 4 px occupancy grid (UI controls, arrow and route reserved, last placement first),
  and draws them into the tile canvas with halo fonts. Canvas reuse, drag frames and the radar
  bar's uncover cost nothing extra.
- Stages: v1 point labels (places, peaks, water, cycling POIs, ref shields), v2 straight road
  names (C collect/place/draw, rotated run blit), v3 curved text.

## Why

Labels redrawn only with the canvas add an estimated 1-4 ms (v1) or 8-15 ms (v2) to a
105-370 ms raster, and nothing to the frames that matter while riding and panning. Build-time
placement keeps polyline analysis off the device. Estimated pack growth is about 9 % (SE
England: about +7.8 MB on 87.7 MB, counted from the OSM extract).

## Open questions for the owner

Labels under the route line with names moved beside it, or on top; the default POI set; road
name abbreviations; `name` or `name:en`; a density setting; whether +9 % pack size is
acceptable; fewer labels at speed. The study's last section has the details.
