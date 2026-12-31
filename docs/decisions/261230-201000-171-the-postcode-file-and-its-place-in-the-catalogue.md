# The postcode file: districts and 6-byte postcodes, Helmert positions, an extra file with a version of its own

- Status: accepted
- Decided by: agent (postcodes session)
- Date: 2026-12-30

## Context

Code-Point Open 2026-11 has 1,749,385 postcodes, 1,748,497 of them with a position
(decision 261230-195500-170 for the licence). The device must find one with a few reads
from the eMMC and no large allocation, the file should be 10 to 20 MB or less, and it is
to install with the United Kingdom maps without making an installed unit fetch 1.1 GB
again. Format, lookup, builder and measurements: docs/design/postcodes.md.

## Decision

- **Three sorted tables**: areas (8 bytes), districts (outward codes, 56 bytes: where their
  postcodes start, how many each sector has, the bounds, the area point), postcodes
  (6 bytes: the inward code as a 12-bit number, a mark, 17 + 18 bits of position counted in
  1e-5 degrees from the district's south-west corner). 10,652,982 bytes for 1,748,497
  postcodes. Records of 12 bytes with absolute positions would be 21 MB.
- **A lookup opens the file, makes four reads and closes it**: header, areas (960 bytes),
  the area's districts (at most 4.4 KB), the sector's postcodes (at most 2.4 KB). Nothing
  is cached and no file stays open: the installer may replace the file at any time, a new
  file is used at once, and a lookup happens once per destination.
- **The outward code alone, or with the sector, gives the postcode nearest the mean** of
  the district's or sector's postcodes, not the mean itself: a real address has a road. The
  district's is worked out by the builder, the sector's at lookup (at most 400 postcodes,
  read byte by byte).
- **Postcodes with no position (quality 90, 888 of them) are left out; those placed at
  their sector's mean (quality 60, 241) are kept with a mark** and named "<postcode> area".
  Leaving them out would call real postcodes unknown.
- **Positions by the Helmert transformation, not OSTN15.** Measured against OSTN15 over
  every postcode: 1.7 m in the mean, 4.7 m at most; 99.9 % within 4 m. A postcode's point
  is one building of a street, the GNSS is good to a few metres, arrival is 30 m. OSTN15
  would add a 15 MB grid to fetch and a second data set to keep track of, for 2 m. The
  measurement is in the design document and can be repeated.
- **1e-5 degrees** (1.1 m by 0.6 m): the source is on a 1 m grid. A district wider than
  17 / 18 bits takes a shift and coarser steps (none in the 2026-11 data).
- **The file's version is the data's copyright date** (from the archive's
  `Doc/metadata.txt`), with no build time in the file: the same archive gives the same
  bytes (as decision 261230-160500-147 asks of a re-published pack).
- **In the catalogue it is an extra file of the `gb` entry**, kind `postcodes`, in
  `c706/maps` as `gb.c7p` (the name rule of decision 261230-164500-153), **with its own
  version**: `mkcatalog.py` takes a `.c7p`'s version from the file, so its name on the host
  changes with Code-Point Open's releases and not with the maps'. The entry also carries
  the file's `attribution`, `licence` and `licence_url`; the device ignores them there and
  reads the file.
- **`mkcatalog.py add`** puts one extra file into a catalogue that exists and changes
  nothing else (but `generated`). The published packs (1.68 GB) were not on the
  development machine any more; `scan` would have needed them all to produce the same
  entries. An installed entry then differs by one missing file, which the installer
  already handles: "Update", that file only (decision 261230-132700-135).
- **The installer itself is unchanged but for one table**: `install._KINDS` knows `.c7p`,
  so a postcode file copied over USB belongs to its map pack (one row, one size, deleted
  together), as `.c7n` does.

## Why not

- A hash table or a trie: more code on the device for no fewer reads than three small
  sorted blocks.
- Keeping the area and district tables in RAM (170 KB): the lookup is rare; four reads are
  about 10 ms.
- Splitting by area into 120 files: 120 catalogue files for one entry.

## Consequences

- The builder stops when an inward code uses a letter outside the twenty Royal Mail uses,
  when a postcode is listed twice, or when the archive's licence file changes.
- A new Code-Point Open release (four a year) is `build.py`, `mkcatalog.py add`, an upload
  of one 10 MB file, `LICENCE.txt` if the year changed, and the catalogue.
