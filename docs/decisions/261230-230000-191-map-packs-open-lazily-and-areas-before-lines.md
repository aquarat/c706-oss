# Map packs open lazily; with several packs in a view, every pack's areas before any lines

- Status: accepted
- Decided by: agent (country packs session); the owner's brief: measure the PSRAM an open pack
  costs, make packs open lazily if needed, define a rule so a border area draws cleanly
- Date: 2026-12-30

## Context

Every installed map pack was opened together when the first map was drawn: a 512 KB tile
cache, the whole directories of its lower levels up to 1 MB (12 bytes a tile) and a 96 KB
directory-block cache, in PSRAM; 8 KB of internal DMA RAM for staging (maps.md). The United
Kingdom's pack holds about 1.16 MB; any pack at most about 1.67 MB. About 3.4 MB of PSRAM is
free while riding: two or three packs fit, not the 27 EU countries.

MapView drew every pack whose box met the view, one after the other. A country's pack holds
no land outside its country but holds the sea over its whole box, so where boxes overlap
along a coast the pack drawn second painted its sea over the first one's piers, docks and
bridges, and a wood or lake that crosses a border, held whole by both extracts, could cover
the first pack's roads.

## Decision

- **Lazy opening.** The map page opens packs with `Pack(path, lazy=True)`: header, levels
  and metadata are read and the file is closed. The cache, directories and staging buffer
  are made at the first lookup, which comes when a view meets the pack's box. A pack that
  no view has met for 12 renders is released (cache, directories, staging, the file) when
  the view that last used the raster worker has nothing on it; its metadata stays.
- **When a pack does not fit**, the packs that this render has not met are released and it
  is tried once more; if it still does not fit it is left out of that render
  (`packs_left_out`), not out of the list.
- **Several packs in a view: two passes.** The area classes (land use, wood, water and the
  sea, buildings) of every pack meeting the view are drawn first, in pack order, then the
  lines of every pack (coast, rivers, railways, paths, roads); labels are collected in the
  second pass. One pack: one pass, as before.
- Routing and elevation packs need nothing: routing packs are opened for one search; an
  elevation pack is a few KB of index and a 64 KB cache in the heap.

## Why

- Memory follows where the rider is, not what is installed: a rider in one country with 27
  installed holds one or two packs.
- Two passes give the same picture whatever the pack order, at the cost of reading each
  tile's payload twice where two packs meet (only along borders and coasts).

## Consequences

- 27 installed countries cost no PSRAM until met; a border view holds the packs that meet it.
- A pack met again after release is read again (its directory, then its tiles).
- Tests: `tests/test_maps_overlap.py`.
