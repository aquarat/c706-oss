# Ride synced flags and metadata in one atomically written index.json

- Status: accepted
- Decided by: agent (companion link builder session)
- Date: 2026-12-28

## Context

The link needs a per-ride "synced" flag that survives resets, and the ride list needs start,
duration, distance and size without parsing every FIT file on every listing. Options: an
empty marker file per synced ride, a FIT file rename, or one index file.

## Decision

`<root>/c706/rides/index.json`: `{"v": 1, "rides": {id: {size, start, dur, dist, crc, synced}}}`
written with `compat.atomic_write` (temp file and rename) when something changed
(`c706.link.store`). The files stay the truth: ids come from the `.fit` names, entries of
vanished files are dropped, an entry whose size differs from the file is worked out again (the
FIT session message is read from the last 2 KB of the file), a missing or unreadable index is
rebuilt. The CRC-32 is computed on the first `ride.get` or checked `ride.ack` and cached.

## Why

One small file keeps the directory listing to the FIT files the recorder, the repair code and
USB tools already expect, and serves the metadata cache too. Renaming finished rides would
change ids and break the recorder's and repair's naming. Marker files would double the
directory entries on a FAT volume and still leave the metadata uncached.

## Consequences

- A lost or corrupt index loses the synced flags only: every ride reads as unsynced and a
  client fetches it again; clients dedup by ride id (the Strava upload uses the id as
  `external_id` and treats "duplicate of" as done).
- The whole index is rewritten on each acknowledgement (tens of KB at most for hundreds of
  rides).
