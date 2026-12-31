# Packs are regenerated about every six months; the catalogue address is a setting with the R2 bucket as default

- Status: accepted
- Decided by: owner ("regenerating them every 6 months would be fine", 2026-12-30); agent
  (map installer session) for the address setting
- Date: 2026-12-30

## Context

Decision 261227-231744-01 proposed one monthly CI job building the device packs and the
phone's routing tiles, and the roadmap carried "Monthly CI job building packs". A country
pack is hundreds of megabytes and the device now downloads it over Wi-Fi at well under 1 MB/s
(decision 261230-132600-134).

## Decision

- Map, elevation and routing packs are rebuilt and uploaded **about every six months**, not
  monthly. The catalogue's per-entry `version` is the date of the OSM snapshot; the device
  shows it and marks an installed pack "Update" when the catalogue's differs.
- The catalogue's address is the setting `map_catalog_url` (settings.json; empty = the
  firmware's default, `c706.maps.install.CATALOG_URL`). The default is
  `https://c706-packs.aquarat.co.uk/catalog.json`, the project's R2 bucket (one constant,
  `CATALOG_HOST`).

## Why

- Roads change slowly at the scale a ride needs, and each rebuild costs every rider a
  download of every pack they keep.
- A setting lets a device be pointed at another bucket (a test bucket, a LAN mirror) without
  a new firmware.

## Consequences

- The monthly part of decision 261227-231744-01 is replaced by this for the device packs; its
  routing proposal is otherwise untouched.
- Until `catalog.json` is uploaded, "Install or update maps" ends in "The map list is not
  available (HTTP 404)".
- There is no menu for the address; it is set in `c706/config/settings.json` (or by a build
  that changes the constant).
