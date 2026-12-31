# Map data notice in the page menu, About and the web app, not on the map

- Status: accepted
- Decided by: agent (map UX session), on the owner's feedback after a 7-hour ride
- Date: 2026-12-29

## Context

The map page drew "© OpenStreetMap contributors" in the map's bottom-right corner whenever
tiles showed. After a long ride the owner wrote: "The map has 'OpenStreetMap contributors' on
it at all times, which takes up space and is distracting, can this be moved to a menu instead?
This is what Wahoo and Hammerhead do." They had called Garmin's boot-time statement "clunky".

The packs are built from OpenStreetMap data, so the rendered map is a Produced Work under the
ODbL 1.0. Section 4.3 asks for "a notice associated with the Produced Work reasonably
calculated to make any Person that uses, views, accesses, interacts with, or is otherwise
exposed to the Produced Work aware that Content was obtained from the Database". It names no
place for the notice. From memory (not re-read for this decision; check before a public
release): the OSMF attribution guidelines want the notice where the map is shown in general,
and accept a credits, about or legal screen where screen space is small and the map is not a
browsable web map. The owner says Wahoo and Hammerhead put it in a menu. Garmin shows a
statement at boot.

## Decision

- **Nothing on the map.** The corner text is gone in both themes and in pan frames.
- **The notice is shown in three places:**
  - the map page's menu (B on a map page): an information row "© OpenStreetMap contributors"
    under the page's own items, so it is one press from any map;
  - Menu > About: a "Map data" section (attribution, "Licence ODbL 1.0",
    "openstreetmap.org/copyright"). The same screen also gets an "Elevation data" section
    (the Copernicus DEM short notice, as the route menu already shows it) and a "Software"
    section (MicroPython MIT, ESP-IDF Apache-2.0, Noto Sans and Adwaita Sans fonts OFL 1.1)
    under the firmware version and GPL licence it already listed;
  - the Wi-Fi web app's Device tab: a "Map data" row under "Map packs" (attribution, licence
    and a link to the copyright page) and, with elevation packs installed, an "Elevation
    data" row with the full Copernicus statement.
- **Where the text comes from:** the packs' own metadata (`attribution`, `licence`,
  `licence_url`, written by `tools/mappack/build.py`), through `c706.maps.catalog.notices()`,
  with the OpenStreetMap notice as the fallback (every pack is built from OSM data; a pack
  that cannot be read still gets it). The catalogue's own fields are parsed too
  (`Catalog.notices()`), for the download screen when the network layer lands. The device
  reads the metadata of the packs the map page has open; the web app reads each pack's
  header and metadata (`maps.pack.read_meta`) when the Device tab asks.
- **No boot or first-map notice.** Showing it for a few seconds the first time a map page
  appears after boot was considered and left out: it is the "clunky" Garmin pattern the owner
  disliked, it covers part of the map exactly when the rider first looks at it, and the
  three places above already reach everyone who uses the maps (the menu row is on the map
  page itself). The companion app should show the notice where it lists or downloads packs.

## Why

The rider sees the map for hours; the notice there costs map space and attention on every
frame and tells them nothing new after the first time. A menu row on the map page, the About
screen and the web app page are places associated with the map that people who use or set up
the maps will see, which we take to meet section 4.3's "reasonably calculated" test for a
small bike-computer screen, as other bike computers do.

## Consequences

- The map's bottom-right corner is free: the north indicator uses it (decision
  261229-150617-65).
- Goldens with a map changed (no corner text): `map_oakham_day_heading`,
  `map_oakham_night_north`, `bars_map_day`, `palette_*_map_night`.
- If a future pack source needs a different notice, its metadata carries it and every place
  above shows it without a code change.
- The roadmap's "DEM attribution in Menu > About" item is done.
