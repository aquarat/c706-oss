# A route source file is new again when its size or its modification time changes

- Status: accepted
- Decided by: owner (the recommendation in review finding 16g: "Your suggestion sounds good"), built by an agent
- Date: 2026-12-30

## Context

`route.store.pending()` listed a source file (`*.gpx`, `*.fit` in `c706/routes`) as new when
it was not in the index or its size differed from the `src_size` kept at import. A file edited
on a computer and copied back over USB with the same length was never imported again (review
finding 16g, `docs/reviews/261230-external-review-triage.md`). The recommendation in the
finding's row: keep the file's modification time with its size and treat either changing as a
new file, one `stat` per file and no hashing.

## Decision

- At import the entry keeps `src_mtime`, the source's modification time in whole seconds as
  `stat` gives it (`compat.file_mtime()`), next to `src_size`.
- `pending()` lists a source whose size differs, or whose size is the same and whose time
  differs from `src_mtime`. It is re-imported under the same id, as a size change already was.
- A time of 0 or less (a clock that was never set) or one that cannot be read is not kept.
  When the entry has no `src_mtime`, or the file's time cannot be read now, the size alone
  decides, as before. Entries written by earlier builds have no `src_mtime` and keep the old
  rule until they are imported again.
- The times are compared for equality, not with a tolerance: FAT keeps 2 s steps, and the
  device reads the same stored value each time.

## Why

- The owner accepted the recommendation.
- `pending()` already calls `stat` for the size; the time comes from the same call, so listing
  the folder costs no extra reads. Hashing every source at every listing would read each file.

## Consequences

- An edit copied back within 2 s of the imported copy, with the same size, is still not seen.
  A USB copy is made after the device unmounts its storage, so this needs a second copy inside
  the same 2 s step.
- A file copied again unchanged (only its time changes) is imported again: one conversion, the
  same id and the same route.
- `docs/design/routes.md` describes the field. Tests:
  `tests/test_triage_nav.py` (16g and the cases beside it). Untested on the C706's FAT.
