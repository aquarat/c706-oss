# One pack for the United Kingdom, one for the Canary Islands, built in parts

- Status: accepted (the storage and transfer questions below are open for the owner)
- Decided by: agent (map regions), on the owner's request "can we expand the maps pack to the
  whole of the UK and the Canary islands?"
- Date: 2026-12-29

## Context

The device holds `gb-london` (London and the South East, 88 MB, 1.6 MB DEM). The owner wants
the whole UK and the Canary Islands. What the firmware does with packs (checked 2026-12-29):
the map page opens **every** `.c7m` in `c706/maps` at start; each open `Pack` keeps its own
512 KB tile cache and up to 1 MB of directories in PSRAM (8 MB in all); `MapView` draws every
pack whose box meets the view, one after the other, so where packs overlap both are decoded
and drawn (the later one on top) and labels are deduplicated by key. Packs are boxes, not
outlines. The eMMC is 8 GB (FAT); files must stay under 4 GB. Packs reach the device by
`tools/c706push.py` over USB (raw REPL; 99 KB/s measured on another ESP32-S3 with the same
mechanism, the author's unpublished notes on that project), Wi-Fi downloads are not built yet.

## Decision

- **Two packs:** `gb` "United Kingdom" (Great Britain, Northern Ireland, the islands; box
  -8.7, 49.8 .. 1.8, 60.9) and `es-canarias` "Canary Islands" (-18.25, 27.55 .. -13.3, 29.5),
  default classes, labels and sea areas (261229-181500-97), each with a 3" `.c7d` of the same
  id and box. `gb` replaces `gb-london` on the device (it covers it with the same data).
- **Not several UK packs** (England South / North, Wales, Scotland, Northern Ireland): every
  extra open pack costs about 0.5-1.5 MB of PSRAM, the borders of boxes overlap (Wales and
  England, England and Scotland) so overlap areas are drawn twice, and splitting does not
  reduce the total to copy. One pack opens in one read of 553 KB of directories (zoom 8, 11,
  13 in RAM); zoom 15's 6.7 MB directory uses the cached 3 KB block reads, which the reader
  already does for big packs.
- **Built in parts** (`tools/mappack/regions.py`): one zoom-8 tile per part from an osmium
  extract with a 0.05 degree margin, in parallel, merged into one pack; ten osmium extracts
  per run.

## Measured (2026-12-29, OSM of 2026-12-28, sea polygons of 2026-12-27)

| pack | map | DEM | map build |
|---|---|---|---|
| `gb` | 673 MB (z8 1.1 MB, z11 41 MB, z13 175 MB, z15 448 MB; 570,672 z15 tiles) | 27.4 MB | 5 min extracts + 13.5 min build, 20 cores |
| `es-canarias` | 16.3 MB | 0.97 MB | 89 s |

## Open for the owner

- **Storage:** both packs and DEMs take 718 MB, about 630 MB more than now once `gb-london`
  is removed. The free space on the eMMC is not recorded here (the self-test and the web app's
  Device tab show it).
- **Transfer:** at 99 KB/s the UK pack is about 1 h 50 min over USB (`c706push.py`,
  resumable); Wi-Fi downloads would be faster but are not built.
- **Size:** 673 MB is about twice the earlier estimate (200-350 MB). At zoom 15 green areas
  (84 MB), woods (67 MB), paths (44 MB), service roads (40 MB), minor roads (36 MB) and
  streams (30 MB) are the largest classes; labels add about 7 %, the sea 11 MB. A smaller pack
  needs a smaller box, fewer classes at zoom 15, or `--deflate` (8-17 %, an inflate per tile
  on the device).

## Consequences

- No firmware change is needed for the big pack: zoom 15's directory uses the existing block
  cache; two zoom-11 tiles in central London are over the 128 KB the tile cache keeps (146 KB,
  read each time they are drawn), as they already are in `gb-london`. FAT fast seek covers a
  file of up to 2047 fragments (`0002-oofatfs-fastseek-readonly.patch`); a 673 MB file copied
  onto a fragmented eMMC could exceed that and fall back to chain walks on backward seeks
  (untested).
- With `gb` and `es-canarias` both installed the map page holds two caches and about 680 KB of
  directories; opening packs lazily (roadmap idea) would drop the far one's share.
