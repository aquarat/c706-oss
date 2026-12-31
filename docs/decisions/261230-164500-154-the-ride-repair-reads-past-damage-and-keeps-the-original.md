# The ride repair reads past damage and keeps a damaged original

- Status: accepted
- Decided by: owner (keep the original, salvage past a bad region); agent (fix-review-ride session) for the method
- Date: 2026-12-30

## Context

The start-up repair without a checkpoint (`recorder._repair_full`) walked the `.part` to the
first byte it could not parse, wrote that prefix as the ride and removed the original. One bad
byte at the first record of a ten-minute part deleted the whole ride; one in the middle of a
file that had been closed whole and read back at Save cut it there (fable review 261230,
ride-4). Only a file in which not one message parsed was kept, as `<name>.fit.bad`
(reliability review R15). The repair from a checkpoint read only the end of the file, so it
could list a ride that `fit.check` refuses, against decision 261230-121500-120 ("nothing is
called saved that was not read back"). The full repair also held the file twice in memory: a
6 h part failed with 1.3 MB free, at every start, and left its `.tmp` (ride-6).

## Decision

- **The full repair is a copy made message by message, in pieces** (`fit.Salvage`, 4 KB at a
  time, no file-sized buffer), read back with `fit.check` before it gets the ride's name.
- **It goes on past a damaged region.** A message is what this firmware's recorder writes: a
  normal header, a definition with known base types, a data message under a definition, a
  timestamp at most 60 s before and 7 days after the one before it, and after the file's head
  no message without a timestamp. Where that fails, the reader searches forward byte by byte
  for four such messages in a row whose times continue from the last good one, each record a
  later second than the one before, and goes on there. A local number whose definition is
  missing or leads nowhere is read with the firmware's own layout.
- **The message right before a damaged place is left out.** The damage may have begun inside
  it and FIT has no check per message; a record with a zeroed position is worse in a ride than
  a missing second. When nothing readable follows at all, it is kept: that is the torn end of
  a power cut.
- **The original is removed only when nothing of it was left out.** Bytes skipped inside the
  file, more than 4 KB unreadable at its end, a damaged file header or a copy that does not
  read back: the `.part` becomes `<name>.fit.bad`. The repair does not try a `.bad` again;
  Menu > Rides > Unreadable parts lists it with its size and can delete it, the Wi-Fi web app
  offers it for download. The rider reads "Ride recovered in part" / "<name>: damaged file
  kept".
- **The repair from a checkpoint is read back too.** After its end messages are written the
  file goes through `fit.check`; a file that fails goes to the full repair (which then finds
  the session the first attempt wrote). It also hands over when more than 128 KB, or more
  than 4 KB of unreadable bytes, follow the checkpoint.
- **A journaled file that no longer reads back** (closed whole at Save, clock correction left
  to do) goes to the full repair and the correction is then made on the result.
- A storage error or `MemoryError` during the copy removes the `.tmp` and leaves the `.part`.

## Why

- A ride that was on storage must not be lost to one unreadable byte, and what the device
  cannot read a tool on a computer may: the bytes stay until the rider deletes them.
- Four messages in a row with times that continue the file's cannot be met by chance: a
  candidate needs a valid header byte and four bytes inside a 7-day window of 2^32 seconds,
  four times over. Internal agreement alone is not enough: a first version accepted twelve
  "records" read 15 bytes out of step, whose "timestamps" were the same bytes of consecutive
  records, and wrote them into the ride. Hence the anchor to the last good time and the rule
  that records move forward.
- The stricter reading applies only to `.part` files, which only this firmware's recorder
  writes; `fit.scan`, `fit.Check` and the merge keep reading any FIT layout.
- Reading back costs one pass over the file (under 1 s for a 6 h ride by the review's
  estimate), in the repair's thread, after a power cut only.

## Consequences

- A repaired ride can have a gap where the damage was; its session (rebuilt from the records)
  counts what is in the file. A file that had its own session keeps the ride's totals.
- Not detected: a changed byte inside a message whose neighbours still read. Not recovered:
  what follows a region across which the time jumps back more than 60 s or forward more than
  7 days; a file of other layouts once its definitions are gone.
- Up to one good message is given up at each damaged place.
- A `.bad` takes the space of the original until it is deleted. "Unreadable parts" now also
  holds originals whose ride is in the list.
- The repair from a checkpoint is no longer independent of the ride's length (one read of the
  file); the full repair no longer needs memory in proportion to it.
- Tests: `tests/test_ride_repair_salvage.py`; the two ride-4 tests of
  `tests/test_fable_review_ride.py`.

## Also decided in this session: names a cut rename leaves on one chain

No record number was free for it (153 to 155 were given out to three sessions), so it is kept
here; it concerns the same files.

- **Confirmed** (the review's unconfirmed suspicion): FatFs renames in two directory writes
  when the old and the new entry lie in different sectors. A power cut between them leaves
  both names on one cluster chain. The start-up code then removed one name (the sweep) or
  renamed onto the other (the repair), which frees the chain; the next file written took the
  clusters. On the firmware's FatFs, with two or more other files in the rides folder: a ride
  saved and read back, cut inside its rename at Save, was 9,582 bytes of another file after
  the next start; a merged ride cut inside its rename likewise, its parts already removed.
- **Decision:** `compat.unshare(path, twins)` treats two names of one rename that have the
  same size as one file and separates them by copy (content to `<path>.cp`, remove the twins
  and `path`, copy back, remove the copy; no rename). `recorder.unshare(root)` runs it over
  the rides folder first thing at start, before `merge.recover`, the sweep and the repair;
  `compat.atomic_write` runs it for its temp file. `compat.read_text` reads `<path>.cp` and
  `<path>.tmp` when the name gives nothing, so every file written with `atomic_write` survives
  the cut between FAT's unlink and rename (the review fixed that for the ride index only).
- **Why a copy:** Python sees names and sizes, not clusters, so a shared chain cannot be
  proved; the copy is right whether the two names share one or not. Any rename used in the
  recovery could be cut the same way.
- **What remains:** a second cut between the two removals inside `unshare` leaves a name on
  freed clusters (the content is in `<path>.cp`); that is harmless unless the volume was
  written to before the next call. Renames outside the rides folder and `atomic_write` (the
  map installer's, the route store's, the log rotations) are not separated.
- Tests: `tests/test_fat_rename.py` (the firmware's FatFs, a cut after every block write of
  the rename, of `atomic_write` and of the recovery), `tests/test_atomic_write_users.py`
  (settings, pages, profile, sensors, link keys, bonds and the route index cut at every step
  of a write).
