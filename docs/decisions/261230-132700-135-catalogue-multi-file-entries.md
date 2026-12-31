# Catalogue: entries with several files, groups and a base address; what is installed is recorded

- Status: accepted (the example folder for routing packs is `c706/maps`, not `c706/routing`: 261230-164500-153)
- Decided by: agent (map installer session)
- Date: 2026-12-30

## Context

Catalogue format 1 (`docs/design/maps.md`, decision 261227-232924-12) lists one map pack per
region, with an optional `dem` object. Routing packs (`.c7n`, branch `routing`) are coming,
the installer has to group the list by region, and one country should install and delete as
one thing whatever files it has. The installer must not depend on the routing code.

## Decision

The format stays `"catalog": 1`; every addition is optional and older parsers ignore it.

- Region entry: `"group"` (the heading it is listed under) and `"files"`, a list of extra
  files `{"kind", "dir", "name", "size", "sha256", "url"}` plus optional `"version"` (default:
  the region's) and `"format"`. `dir` is the folder on the device relative to the storage root:
  under `c706/`, at most three levels below it, plain names, and not `config`, `rides`, `logs`,
  `diag` or `routes`. `name` is the file's name there (default: the region id plus the
  extension of the URL). `kind` is free text other than `map` and `dem`. A bad extra file is
  left out and the region stays usable.
- Top level: `"groups"` (group names in display order; other groups follow by name, entries
  without one last, under "Other") and `"base"` (where the files are when not beside the
  catalogue; absolute, or relative to the catalogue's URL).
- **One entry = map + DEM + extra files**, installed in that order and removed together. The
  installer treats extra files as opaque: it downloads, checks and places them, nothing else.
- What the installer put on the device is recorded in `c706/maps/installed.json`: per pack
  its name, version and files (kind, path, size, SHA-256, version). An entry is *installed*
  when every file the catalogue lists is on the device with the same size and hash, *update*
  when its map is there but something differs or is missing, *partly downloaded* when only
  partial files exist. Packs copied over USB have no record: they are found by file name and
  compared by size and the version in the pack's own metadata.
- `tools/mappack/mkcatalog.py scan DIR --out UPLOAD` writes the catalogue from a folder of
  built packs (id, name, version, bounds, attribution and licence from each pack's metadata;
  size and SHA-256 from the file; `<id>.c7d` as the `dem`; `--extra .c7n=routing:c706/routing`
  for extra files) and fills the upload folder with the files under the names the catalogue
  uses, `<id>-<version><ext>`. It refuses a file that is already there with other content.

## Why

- Additions keep format 1 readable by every parser written so far, and a catalogue without
  them means what it meant.
- The target folder comes from the catalogue because the device code that reads those files
  is not in this branch; the deny list keeps a catalogue from writing over settings, rides or
  logs even though it arrives over checked HTTPS.
- Recording the hash per installed file tells an update of one file from an update of all, so
  a routing pack that appears later downloads alone. The version alone could not tell a
  rebuilt file under the same date.
- Versioned file names: a new build never replaces a file that a catalogue already fetched
  still names, so a download in progress across an upload stays consistent.

## Consequences

- A device that does not know a `kind` still installs it (it cannot tell). A breaking change
  of an extra file's format needs a new `kind` or file name, with the old one kept in the
  catalogue while older firmware is in use.
- The routing branch decides its folder; the catalogue generator's `--extra` names it. Nothing
  here needs to change.
- `mkcatalog.py`'s old mode (entries written by `build.py --entry`) still works.
