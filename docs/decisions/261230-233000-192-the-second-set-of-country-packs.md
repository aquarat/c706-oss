# The second set of country packs: the EU-27, South Africa with Lesotho and Eswatini, the Canaries again

- Status: accepted
- Decided by: owner ("generating the EU packs and south african pack fixes", 2026-12-30;
  group names, versioned file names, the United Kingdom's entry kept exactly); agent
  (country packs session) for the rest
- Date: 2026-12-30

## Context

The runbook and the plan of [packs.md](../design/packs.md) left five items open before the
EU countries: the pack format, tag defaults per country, neighbours whose boxes overlap,
the PSRAM each installed pack holds, and a places file per country. Decisions
261230-230000-187 to -191 and 261230-233000-193 settled them without a format change.

## Decision

- **27 EU entries**, one per country, id its ISO code, from Geofabrik's country extracts of
  2026-12-29 (version 2026-12-29), the boxes of the plan (Spain's reaches 35.25 N for
  Melilla); group "Europe", Ireland (the whole island, Northern Ireland included) under
  "United Kingdom and Ireland". Routing packs with the EU neighbours' margins.
- **South Africa again**, version 2026-12-30: South Africa, Lesotho and Eswatini merged
  (`osmium merge`) in the same box; new map and routing packs. **Its elevation pack is kept**
  (`za-2026-12-29.c7d`, the same file and name): it already covered the box, Lesotho and
  Eswatini included (checked: heights at Maseru and Mbabane), and keeping it spares 130 MB.
- **The Canary Islands again**, version 2026-12-29: the cost model changed for them (62
  instead of 60 km/h, the surface guess, the routing pack's metadata), and an extra file
  carries its map pack's version, so the map pack is rebuilt with the routing pack (16 MB);
  the elevation pack is kept (`es-canarias-2026-12-28.c7d`).
- **The United Kingdom's entry is kept exactly** (`mkcatalog.py scan --keep live.json
  --keep-id gb`): its files, the postcode file `gb-2026-10-19.c7p` and their names. Its
  routing pack is not rebuilt: rebuilt, it gives the same traffic levels and routes (decision
  187), and the published pack has no surface-guess flag, so it routes as before.
- **The pack check lets an elevation pack keep an older version**; every other rule of
  decision 261230-160500-148 stands. Part extracts in runs of three (packs.md).
- Files first, `catalog.json` last, in one upload job; the replaced map and routing packs of
  `za` and `es-canarias` are removed after the new catalogue is live and verified.

## Consequences

See packs.md, "The second set", for sizes, build times and checks.
