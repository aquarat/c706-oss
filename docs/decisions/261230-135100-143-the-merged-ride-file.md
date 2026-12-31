# A merged ride is one standard FIT activity under a new id, swapped in by a journal

- Status: accepted
- Decided by: agent (ride-merge session), within the owner's decision 261230-135000-142
- Date: 2026-12-30

## Context

The merge tool (261230-135000-142) needs a file format importers accept, totals that are true
for what is in the file, bounded memory for rides of many hours, and a way to replace the
parts that a power cut cannot turn into a lost or doubled ride.

## Decision

- **Structure** (`c706.record.merge`):
  - file_id, file_creator, device_info, zones_target and sport from the first part only.
  - Every part's records, events and laps in time order, the bytes as the part wrote them.
    A local message number is defined again whenever the next message needs another
    definition (another part's layout, or one of the messages added here), so parts with
    different field sets merge as they are. Developer fields, their `developer_data_id` and
    `field_description` messages pass through.
  - At each join: a timer `stop_all` event when the part did not end with one, a lap message
    for records that had none (trigger `session_end`), and a timer `start` before the next
    part's first record. The gap is standard FIT; no private message is written and the
    parts' save notes (0xFF06) are dropped (261230-135300-145).
  - Lap `message_index` renumbered from 0.
  - Record distances are one rising count. A part whose session began before the file did
    (a file opened again mid-ride) carries on its ride's count: it gets the distance that was
    written before that ride began. Any other part counts from zero again, and is added to
    what came before, when its first record is within 100 m and below the last distance of
    the part before; otherwise it carries on with the offset in force. The count never goes
    back.
  - A lap whose `start_time` lies before its file's first timestamp (the first lap of a file
    opened again mid-ride, which covers time recorded in the earlier file) is written again
    from that file's records; its ascent, descent, calories and zone times are the lap's own
    less those of the laps already written that ended after it began (its earlier pieces).
  - One session and one activity. From the records (`recorder._Rebuild`): timer time (one
    second per record), moving time, distance, average and maximum speed, heart rate,
    cadence, power, normalised power (the 30 s window runs on over a join as over a pause),
    work, altitude range, temperature, balance. From the first to the last timestamp:
    elapsed time. Summed from the laps: ascent, descent, calories, time in zones (the records
    cannot give them). TSS and IF from the FTP in the parts.
- **A new id.** The merged ride is `<first part's start>-N.fit`: N above the -N of every
  part with that start, and not an id that a file or the link's index uses (the index also
  knows the ids that merged rides replaced). It never takes the id of a part, and merging a
  merged ride again does not come back to an id that was used.
- **The swap is journaled** like the clock correction (261230-124500-121):
  1. The merged file is written as `<id>.fit.mrg` and read back (`fit.Check`: whole, one
     session, as many records as were copied).
  2. `merge.json` is written atomically: the id, the parts, the record count, the route name.
  3. The file is renamed to `<id>.fit`, the parts are removed, the bookkeeping is done
     (below), the journal is removed.
  A failure or a power cut before step 2 leaves the parts as they were; the `.mrg` is removed
  at once or by `recorder.sweep` at the next start. From step 2 on, `merge.recover(root)` at
  the next start (before the ride repair) finishes the swap and repeats the bookkeeping. It
  removes parts only for a merged file that is the one the journal names (its size, and its
  record count read back); otherwise the journal goes and the parts stay. A part is removed
  only after the merged file has its name.
- **One merge at a time.** Before step 2 the parts are checked again (still there, the same
  size). A merge is not planned while a journal is there: the earlier merge is finished
  first, and its journal is never written over.
- **A damaged part stops the merge.** A finished part's CRC is checked while it is copied; a
  part that fails, overlaps the part before it, or cannot be parsed ends the merge with the
  parts unchanged and the reason on screen.
- **Bookkeeping** (`merge.settle`): the parts' history records and graph sidecars go, the
  merged ride gets its record (with the first part's route name that has one) so the totals
  count the outing once; the link's index drops the parts and holds the merged ride as
  **unsynced**, with `parts: [ids]` in its `ride.list` row: every ride it stands for (a part
  that was itself merged hands its own `parts` on). A connected phone gets `ride_saved` for
  the new id; a transfer of a part ends. Repeating the bookkeeping changes nothing.
- **Parts already synced:** the device does nothing about copies a phone or a site already
  has. The merged ride is a new file for the phone; `parts` tells a client which of its rides
  it replaces.
- **Work in steps.** `Merge.step()` reads 512 bytes of a part (about 17 records) or 4 KB of
  the read-back; the screen runs steps for 25 ms per frame. Live heap between steps is the
  block, an output buffer of at most 4 KB and the totals.

## Why

- Bytes copied as written keep whatever the parts hold (sensor fields, gear events,
  developer data) without a profile of every message; redefinition is what FIT provides for
  mixed layouts.
- Totals from the records, because the session then describes the file. A file opened again
  mid-ride carries the whole ride's totals, which count seconds no record holds; summing
  sessions would count them twice, taking one would not match the records. Ascent, calories
  and zone times are not in the records, and the laps partition the ride, so their sum is the
  ride's.
- A new id, because the phone and the sites it uploads to key rides by id: the same id with
  other bytes would be skipped as already synced, or rejected as a changed file.
- A journal, because between the rename and the last removal both the merged ride and a part
  exist: without a record of the intent the next start would list both and count the outing
  twice.

## Consequences

- `fit.check` is now `fit.Check` in steps (`check()` runs them all) and accepts definitions
  with developer fields.
- The merged file needs free space for a second copy of the parts for a moment (checked
  before anything is written).
- The seconds a ride went on without a file are not in the merged file's timer time; they are
  the difference between elapsed and timer time, under a timer stop. Distance ridden in that
  gap is in the total (the next record carries the ride's distance).
- Measured on the MicroPython unix port (arm64 host), two parts of 2.5 h each (18,000
  records, 523 KB): 0.55 s in 1,159 steps (0.39 s copying, 5 ms reading back), the longest
  step 5 ms, live heap between steps 16 KB, the same for a 10 min ride. On CPython 0.44 s.
  **Untested on the C706**: by the ratios this project expects for Python code (30 to 100
  times slower) about 15 to 55 s of work for that ride, done 25 ms per frame, plus reading
  the 0.5 MB twice and writing it once. A record costs about 20 µs on the host; the totals
  (`recorder._Rebuild`, two accumulators per record) are probably the larger part of it,
  not measured apart, and the first place to look if the device needs it faster.
- Merging three files in one go and in two steps gives the same file, except where the
  first step loses what the second would need: a file that was opened again, then itself cut
  off and repaired, merged after an unrelated earlier ride was merged in front of it, starts
  at the earlier distance without the metres ridden while no file was open.
- An independent review of the first version found, and tests now cover: a second merge
  writing over a kept journal, two merges alive at once, lap figures and distance counted
  twice when merging by repeating, a merged id used again, a copy removed while open after a
  failed last write, and a journal trusted without looking at the file it names.
- Not done: device_info of sensors that joined only in a later part; a part whose timeline
  was never moved onto the clock (a ride cut before its clock came) sits years away from its
  other part and is not offered; import of a merged file into Strava and Garmin Connect is
  untested (fitdecode and the repo's reader accept it).
