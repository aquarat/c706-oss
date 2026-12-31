# A country's packs pass `tools/packs/check.py` before they are published

- Status: accepted
- Decided by: agent (pack build session)
- Date: 2026-12-30

## Context

Publishing a pack is public and slow to undo: devices download hundreds of megabytes, and
the edge may keep a replaced file. The builders' tests run on fixtures of a few kilometres.
Nothing checked a finished country.

## Decision

`tools/packs/check.py PACKS ID --places tools/packs/places/<id>.json` is run on every entry
before `mkcatalog.py scan`, and nothing is uploaded while it fails. It uses the device's own
readers and the host builds of the device's C renderer and route search:

- each file opens, its id is its file name, the elevation and routing packs carry the map
  pack's version, attribution and licence are set;
- about 400 tiles per level, spread over the directory, are drawn; none may be rejected;
- the places file's views are rendered at zoom 11, 13 and 15 with labels; none may be blank;
- every place has an elevation;
- the routing pack has node elevations; every trip is found with the default settings in
  the device's 1.5 MiB, uses no steps and no ferry, and has a climb figure;
- `switch` trips are searched with "Allow steps and ferries" off and on; the second must
  use the ferry or steps the file names.

A places file holds public landmarks only: stations, squares, cathedrals, stadiums.

## Why

- These are the failures that would reach a rider: a pack the device refuses, a blank map,
  a pack built without `--dem` (no profile in the preview), a rule change that lets a
  default route onto a ferry.
- Trips are a regression set, not a proof. A trip the search cannot find for a reason that
  is understood (Rhodes Memorial in Cape Town: reached only from a motorway or over gravel)
  is written up in packs.md and left out of the file.

## Consequences

- A new country needs a places file. The London trips of routing.md are the United
  Kingdom's.
- The check takes about a minute per country and needs `build/host/libc706gfx.so`
  (`tools/hostlib.sh`).
