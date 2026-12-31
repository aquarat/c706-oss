# The first country packs: one box per entry, the snapshot date as the version, Geofabrik's cut of the country

- Status: accepted
- Decided by: owner (which countries, public hosting: "UK, the EU countries including the
  Canaries, South Africa"; first set United Kingdom, Canary Islands, South Africa); agent
  (pack build session) for the rest
- Date: 2026-12-30

## Context

The first packs for the device's installer were built and published: `gb`, `es-canarias`
and `za`, each a map pack, an elevation pack and a routing pack (format version 2, with node
elevations). The United Kingdom and Canary Islands map and elevation packs existed from
2026-12-29 (decision 261229-181500-98); their routing packs had been built from another
day's extract and without a box, the United Kingdom's without elevation.

## Decision

- **One box per entry.** The routing pack is built with `--bbox` set to the map pack's box,
  and the elevation pack has the same box, so the three files of an entry have the same
  bounds: `gb` -8.7, 49.8, 1.8, 60.9; `es-canarias` -18.25, 27.55, -13.3, 29.5; `za` 16.3,
  -35.0, 33.0, -22.0.
- **One snapshot per entry.** The three files are built from the same extract and carry its
  date as their version (`gb` and `es-canarias` 2026-12-28, `za` 2026-12-29). Entries need
  not share a date.
- **A reused pack is published only when the current builder gives the same bytes** for it
  (or, for the United Kingdom's map pack, for a sample of its parts).
- **The routing pack comes from the country's whole extract in one process**, not from the
  map pack's part extracts: `--parts` saved 4 % of the memory and gave a pack with four
  ferry ways fewer.
- **South Africa is Geofabrik's `africa/south-africa` extract in the mainland's box.** The
  Prince Edward Islands (2,000 km south) are left out. Lesotho and Eswatini, inside the box
  but not in the extract, are blank on the map and have no roads; their elevation is there.
- Routing packs are installed beside the map packs (`c706/maps/<id>.c7n`), so the catalogue
  generator is called with `--extra .c7n=routing:c706/maps`.

## Why

- `routing.pack.pack_for` chooses the smallest pack whose bounds hold both ends of a trip.
  Bounds taken from an extract's header are Geofabrik's polygon box (South Africa's reaches
  48.5 degrees south for the islands), which says nothing about where the pack has roads.
- A version that means one snapshot lets the device's "Update" compare one string, and a
  routing pack's roads match the map's.
- Merging Lesotho and Eswatini in is a choice about what "South Africa" means to a rider
  crossing at Maseru; it costs 30 MB of extract and can be made at the next build.

## Consequences

- `docs/design/packs.md` is the runbook and holds the measured sizes and times.
- The EU countries are not built: the routing code is under review and a format change
  would mean building them again. The plan with sizes is in packs.md.
- Neighbouring countries' boxes will overlap; the first set's do not. Open in packs.md.
