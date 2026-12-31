# Postcodes (Great Britain)

Menu > Navigation > Postcode: the rider types a postcode on the C706 and gets the route
preview for it, with no phone. The positions come from a postcode file (`gb.c7p`, 10.2 MB)
that installs with the United Kingdom maps. Decisions: 261230-195500-170 (the data's licence,
Northern Ireland left out), 261230-201000-171 (the file, the conversion, its place in the
catalogue), 261230-202000-172 (the screens and messages).

Status: built and tested in the simulator, on CPython and under the MicroPython unix port;
the file is on the pack host since 2026-12-30 ("On the host"). **Untested on the C706**: the
lookup's time on the unit is an estimate ("What a lookup costs").

| | | | |
|---|---|---|---|
| ![](../../tests/golden/ui/menu_navigation_postcode.png) | ![](../../tests/golden/ui/postcode_entry_typed.png) | ![](../../tests/golden/ui/postcode_preview.png) | ![](../../tests/golden/ui/postcode_entry_none.png) |
| Menu > Navigation | the keyboard | the preview, as for any destination | not in the file |
| ![](../../tests/golden/ui/postcode_preview_area.png) | ![](../../tests/golden/ui/postcode_preview_line.png) | ![](../../tests/golden/ui/postcode_not_included.png) | ![](../../tests/golden/ui/about_postcode_data.png) |
| an outward code alone | no routing pack at the place | Northern Ireland | Menu > About |

Other goldens: `postcode_entry`, `postcode_entry_night`, `postcode_no_file`.

| piece | file |
|---|---|
| the `.c7p` format, text rules, lookup | `src/c706/places/postcodes.py` |
| the keyboard screen | `src/c706/ui/postcode_ui.py` (`PostcodeEntry`, on `ui/keyboard.py`'s `TextEntry`) |
| the menu row, the shared way in for destinations | `src/c706/ui/nav_ui.py` (`goto`) |
| the notices | `ui/pages/status.py` (`postcode_rows`), `wifi/api.py` (`postcode_data`) |
| builder | `tools/postcodes/build.py`, `tools/postcodes/osgb.py` |
| catalogue | `tools/mappack/mkcatalog.py` (`--extra .c7p=postcodes:c706/maps`, `add`) |
| tests | `tests/test_postcodes.py`, `test_ui_postcode.py`, `test_install_postcodes.py`, `tests/mpy/test_postcode_flow.py`, `tests/postcode_helpers.py` |

## Using it

1. Install or update "United Kingdom" under Menu > Maps. A unit that already has it shows
   "Update, 10.2 MB to download": only the postcode file is fetched ("Installing").
2. Menu > Navigation > **Postcode**. The row is there when a postcode file is installed.
3. Type the postcode: upper case first, the digits on the same page, the space optional
   ("SW1A 1AA", "sw1a1aa"). The first part alone works too: "SW1A" or "SW1A 1".
4. Done. The route preview opens with the postcode as its name; Go / Cancel as for every
   destination. The postcode is then in Recent destinations under that name.

## What is typed

`postcodes.parse(text)`: case and spaces do not matter, except that one space says where the
outward code ends. Only letters and digits; anything else is "Not a postcode".

| typed | meaning | name of the destination |
|---|---|---|
| `SW1A 1AA`, `sw1a1aa`, ` sw1a  1aa ` | the postcode | `SW1A 1AA` |
| `SW1A`, `M1` | the outward code (district) | `SW1A area` |
| `SW1A 1`, `SW1A1` | the outward code and the sector's digit | `SW1A 1 area` |
| `M11` | district M11 when the file has one, else sector 1 of M1 | `M11 area` or `M1 1 area` |
| `M1 1` | sector 1 of M1 (the space decides) | `M1 1 area` |

- Shapes: outward `A9`, `A99`, `A9A`, `AA9`, `AA99`, `AA9A`; inward `9AA`. `GIR 0AA` is
  taken as a shape of its own; it is not in the data ("No such postcode").
- **A district or a sector gives a real postcode's point**, the one nearest the mean of all
  its postcodes: an address, so the route has a road to end at (a mean can lie in a river or
  a field). The name says "area".
- **A postcode the source places only at its sector's mean** (241 of them, positional
  quality 60) is found and named `<postcode> area`.
- Postcodes without a position in the source (888, quality 90) are not in the file: "No
  such postcode".
- A large organisation's own postcode can be where its post is handled, not its building
  (Code-Point Open gives the delivery point).

## Messages

| when | text | where |
|---|---|---|
| the text is not one of the shapes | Not a postcode | the keyboard's hint line; Done is grey until the shape is right |
| the shape is right, the file has no such code | No such postcode | the hint line; the keyboard stays, the text can be corrected |
| area BT | Northern Ireland postcodes are not included | a question over the keyboard, titled with the postcode: A Cancel (back to the menu), C Change (type another) |
| areas GY, JE, IM | Guernsey / Jersey / Isle of Man postcodes are not included | the same |
| no postcode file (it went while the keyboard was open) | Install the United Kingdom maps to use postcodes | a question titled "No postcode data": A Cancel, C Maps (Menu > Maps) |

The two long ones are questions because the hint line holds one line of about 280 px and
they need 340 and 383 px in the smallest font; typing cannot mend them either. An area is
called absent only after the files were asked, so a file that held BT would be used.

No file is read while typing: the shape check is worked out once per text (the keyboard
asks every frame), the lookup runs at Done.

## The destination

`nav_ui.goto(app, lat, lon, name, "postcode")`, the function the recent list, Back to start
and the map's long tap use: `guide.goto()` and the preview screen
([routing.md](routing.md), "A destination"). So a postcode gets the search, the straight
line when routing is off or no routing pack covers both ends, the failures with "Straight
line", the kept destination after a restart and the recent list exactly as other
destinations do. The event log line is "nav: destination set by a postcode"; the postcode
itself is not logged. `nav.*` link operations are unchanged; the phone sees the
destination's name in `nav.status` as for any other.

One change to the shared path: a destination asked for on the device no longer raises the
"Route ready: tap to view" banner as well as its preview when the plan is there at once (a
straight line, or a search that runs inline). The banner lay over the preview and then over
the bottom row of the next screen for 20 s, and a tap on it opened an empty preview. Found
with the postcode keyboard, true of Recent destinations before.

## The file (`<region id>.c7p`, format 1)

Little-endian. Areas, districts and each district's postcodes are sorted, so each step of a
lookup is a search in one small block.

| part | size | content |
|---|---|---|
| header | 64 | `"C7PC"`, u16 version 1, u16 header length, u16 areas, u16 districts, u32 postcodes, u32 offsets of the areas, districts, postcodes and the metadata, u32 metadata length, bounds (w, s, e, n; 1e-7 degrees), zeros |
| metadata | JSON | `id`, `name`, `version` (the source's copyright date), `release`, `source`, `attribution` (the lines the licence asks for), `licence`, `licence_url`, `postcodes`, `districts`, `left_out`, `sector_mean`, `datum` |
| areas | 8 each | 2 bytes area (`"M "`, `"EC"`), u16 first district, u16 districts, 2 zero |
| districts | 56 each | 4 bytes outward code (`"M1  "`, `"EC1A"`), u32 first postcode, 10 x u16 postcodes up to and including sector 0..9, i32 x 6: south, west, north, east, and the area point's latitude and longitude (1e-7 degrees), u8 shift, 3 zero |
| postcodes | 6 each | u16 `w0`, u16 lat, u16 lon |

A postcode record: `w0` bits 0-11 the inward code (`digit * 400 + letter * 20 + letter`,
letters counted in `ABDEFGHJLNPQRSTUWXYZ`: Royal Mail uses no C, I, K, M, O, V there; the
builder stops if the data ever does), bit 12 "placed at the sector's mean", bit 13 bit 16 of
lat, bits 14-15 bits 16-17 of lon. lat and lon count `1e-5 degrees << shift` from the
district's south-west corner: 17 bits north (1.31 degrees) and 18 east (2.62 degrees) at
shift 0, which holds every district of the 2026-11 data (the largest, ZE2, is 143 km from
north to south); a wider district gets a shift and coarser steps. 1e-5 degrees is 1.1 m
north and 0.6 to 0.7 m east, the grid the source is on (1 m).

The 2026-11 file: 120 areas, 2,863 districts, 1,748,497 postcodes, 10,652,982 bytes
(the tables before the postcodes are 162,000 bytes).

Why this shape (decision 171): fixed 12-byte records with absolute positions would be
21 MB; grouping by district puts the outward code in a table and the position in 35 bits.
The inward code is a number, so the sector's block is searched without decoding text.

## What a lookup costs

The file is opened for each lookup and closed again; nothing is kept between lookups, so a
file the installer has just written is used at once and none is open when the installer
replaces one.

| step | read | largest in the 2026-11 file |
|---|---|---|
| which files are postcode files (`files()`) | 64 bytes per `.c7p` in `c706/maps` | 64 |
| header | 64 bytes | 64 |
| areas | all of them | 960 bytes |
| the area's districts | one block | 4,368 bytes (area B, 78 districts) |
| the sector's postcodes | one block | 2,376 bytes (396 postcodes) |

Five reads and two opens; 1.1 to 6.2 KB read in all. Measured under the MicroPython unix
port on the development machine (heap 8 MB, the collector off for the count): 50 to 110 us
for a postcode or a district, 0.23 ms for the middle of the largest sector; 6 to 13 KB of
heap allocated per lookup in all, the largest block the 4.4 KB above
(`tests/mpy/test_postcode_flow.py` holds it under 6 KB on the test table; the sector's
middle reads bytes one by one, with no object per postcode). Arithmetic is in integers that
stay under 31 bits.

A file whose tables claim more than a postcode table can hold (702 areas, 370 districts in
an area, 400 postcodes in a sector) is refused before the block is read: a damaged file
copied over USB cannot make a lookup read megabytes.

**On the C706 (an estimate, untested):** the routing bench measured 2.2 ms per read of
3 to 4 KB from the eMMC ([routing.md](routing.md), "On the C706"), so about 11 ms of reads,
plus two opens and one directory listing; the Python work is some hundred times the unix
port's, 10 to 25 ms, and about 0.1 s for a large sector's middle. A lookup happens once, at
Done.

## Positions

Code-Point Open gives eastings and northings on the National Grid (OSGB36), to 1 m.
`tools/postcodes/osgb.py` converts them with the seven-parameter Helmert transformation of
OS's "A guide to coordinate systems in Great Britain". OS's definitive transformation is
OSTN15, a grid of shifts. Measured on 2026-12-30 against OSTN15 (the NTv2 grid from OS's
download; a reader written for the measurement gave OS's own 40 test points to 8 mm):

| | Helmert against OSTN15 |
|---|---|
| OS's 40 test points | 4.9 m at most (St Kilda); 4.7 and 4.1 m in Scilly and west Cornwall, 0.2 to 2.7 m on the rest of the mainland |
| all 1,748,497 postcodes | 1.7 m in the mean, 4.7 m at most (the Isles of Scilly) |
| share within 2 m / 3 m / 4 m | 78 % / 97 % / 99.9 % |

A postcode's point is one building among about fifteen addresses, the unit's GNSS is good to
a few metres, arrival is 30 m, and the route starts at the nearest road within 750 m. 5 m is
enough, and the builder needs no second data set (decision 171). Stored to 1e-5 degrees:
0.6 m more at most.

End to end, eleven public buildings' postcodes (Buckingham Palace, the Houses of Parliament,
the British Museum, the Natural History Museum, York Minster, Cardiff Castle, Edinburgh
Castle, the Scottish Parliament, Inverness Castle, Land's End, Lerwick Town Hall) land 10 to
105 m from the building's usual coordinates, inside the building or its grounds
(`tests/test_postcodes.py`).

## Building it

```
.venv/bin/python tools/postcodes/build.py --work $W/codepoint -o $W/out/gb.c7p
```

It downloads the current Code-Point Open CSV archive from the OS Downloads API (no account,
no key; 14 MB; the MD5 the API gives is checked) into `--work`, or reads `--zip`. It
refuses to write the download or the output inside the repository. 23 s on the development
machine, pure Python. The acknowledgement lines are read from the archive's own
`Doc/licence.txt` and the build stops when that file does not have the three lines or no
longer names the OS OpenData licence: read the terms again then. The same archive gives the
same bytes (there is no build time in the file). After writing, every record is read back
and one in 200 is looked up with the device's code. `--dump FILE` prints a file.

Code-Point Open is published in February, May, August and November. A new release is a new
`version` and so a new name on the host; the maps need no rebuild for it.

## Installing

The file is an extra file of the catalogue's `gb` entry ([map-install.md](map-install.md),
"Catalogue"): `{"kind": "postcodes", "dir": "c706/maps", "name": "gb.c7p", "version",
"size", "sha256", "url": "gb-<version>.c7p"}` plus `attribution`, `licence` and
`licence_url` for people who read the catalogue (the device reads those from the file). In
`c706/maps` an extra file must be `<region id>.<ext>` (decision 261230-164500-153), which
`gb.c7p` is.

- **Its version is its own**, the data's copyright date, not the maps' OpenStreetMap date:
  `mkcatalog.py` reads it from the file, so rebuilding the maps does not rename it and a
  new Code-Point Open release does not touch the maps.
- Installed after the map, the elevation pack and the routing pack; recorded in
  `installed.json`; counted in the pack's size; deleted with the pack. A `.c7p` copied over
  USB beside its map is part of the same pack and compared with the catalogue by size and
  the version in its metadata (`install._KINDS`).
- **A unit that already has the United Kingdom** sees the entry as "Update" with "10.2 MB
  to download": the installer compares file by file, the map, elevation and routing files
  have the hashes they had, and only the new file is requested
  (`test_an_installed_entry_fetches_only_the_new_file`).
- Used without a restart: the menu row and the lookup look at the folder each time.

## Licence (decision 261230-195500-170)

Code-Point Open is OS OpenData under the **Open Government Licence v3.0**. The archive's
`Doc/licence.txt` says "Your use of data is subject to terms at
www.ordnancesurvey.co.uk/opendata/licence", which redirects to the OGL v3.0 at The National
Archives, and gives the acknowledgement. The OGL lets anyone copy, publish, distribute,
adapt and combine the information, commercially or not, on condition that the source is
acknowledged with the provider's statement and, where possible, a link to the licence. So:

- the file's metadata, the catalogue entry, Menu > About ("Postcode data"), the web app's
  Device tab and the pack host's `LICENCE.txt` carry, word for word:

  ```
  Contains Ordnance Survey data © Crown copyright and database right 2026.
  Contains Royal Mail data © Royal Mail copyright and database right 2026.
  Contains National Statistics data © Crown copyright and database right 2026.
  ```

  with "OGL v3.0" and the licence's address;
- nothing says or suggests that Ordnance Survey, Royal Mail or the ONS endorse the project
  (the OGL's non-endorsement clause);
- the data is not in this repository: the builder downloads it. The tests hold eleven rows
  (public buildings) and ten OSTN15 test points, with their acknowledgements.

**Northern Ireland is not included.** Code-Point Open covers Great Britain. The ONS postcode
products do hold BT postcodes, under other terms: a "Northern Ireland End User Licence (for
internal business use only)", with commercial use needing a licence from Land and Property
Services. That does not allow a public file, so BT is left out and the device says so. The
Channel Islands and the Isle of Man are not in Code-Point Open either.

Every third-party data set the packs carry: [packs.md](packs.md), "Data licences".

## On the host (2026-12-30)

`https://c706-packs.aquarat.co.uk/gb-2026-10-19.c7p`, 10,652,982 bytes, named by the
catalogue's `gb` entry since 2026-12-30T20:31:23Z; `LICENCE.txt` there carries the
acknowledgement. The upload, the checks from the public address and the installer's run
against it for a unit that already had the United Kingdom: [packs.md](packs.md), "The
postcode file (published 2026-12-30)".

## Tests

- `tests/test_postcodes.py`: the Helmert conversion against ten OSTN15 test points (under
  5 m) and eleven public buildings; the table written and read back, the layout's numbers,
  the same table giving the same bytes; `parse` on some fifty texts; full postcodes with
  short outward codes (`W1A 1AA`, `M1 1AE`, `EC1A 1BB`, `E1W`), `GIR 0AA`, lower case,
  spaces; districts and sectors; the refusals (BT, JE, GY, IM, wrong shapes); no file, a
  damaged file, two files; the reads of a lookup counted on the largest table the format
  allows; the builder on a made-up archive (quality 90 left out, 60 marked, the lines from
  `licence.txt`, a changed licence text refused, nothing written into the repository);
  the same answers under the MicroPython unix port.
- `tests/test_ui_postcode.py`: the row with and without a file and after an install; the
  keyboard to the preview, Go, the recent list; Cancel; "No such postcode" on the keyboard
  and corrected; Northern Ireland; the file gone while typing; lower case; an outward code
  and a sector; no routing pack and routing off (a straight line); About; the goldens.
- `tests/test_install_postcodes.py`: the catalogue's parser and the name rule; installed
  with its entry, counted, used at once, deleted with it; an installed entry fetching only
  the new file (one request); new data replacing the file; a file copied over USB;
  `mkcatalog scan` and `add`.
- `tests/mpy/test_postcode_flow.py` (the MicroPython gate): the committed made-up table,
  integers only, the heap a lookup takes.

The test table (`tests/postcode_helpers.py`, `tests/data/postcodes/test.c7p`) is made up:
round figures near public buildings and a fictional area "ZZ".

## Not done

- Run on the C706 (the lookup's time, the screens on the panel).
- Northern Ireland, the Channel Islands and the Isle of Man (no open data found).
- Suggestions for a mistyped postcode, street names or house numbers (the data has none).
- A postcode from the phone goes through the phone's own geocoder
  ([ios-app.md](ios-app.md), "Destinations"), not this file.
- OSTN15 in the builder (0.1 m instead of 5 m): not needed for a destination.
