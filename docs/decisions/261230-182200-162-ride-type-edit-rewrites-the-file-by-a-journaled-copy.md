# Changing a ride's type: in place while the file is open, by a journaled copy afterwards; the phone is told without taking "synced" back

- Status: accepted
- Decided by: owner ("Allow a user to edit the type of ride in the activity sub menu"); agent (e-bike and ride types session) for the method
- Date: 2026-12-30

## Context

The type is in the FIT file (261230-182000-160): the sport message at the head, every lap,
the session. It can change after the head was written (a sensor sets it about 30 s in, the
rider at any time) and after the ride was saved. A saved ride may already be on the phone.
Decisions 261230-124500-121 and 261230-135100-143 set the rule for rewriting a finished
ride: a second file and a journal, never a write into the only copy.

## Decision

**While the ride's file is open** (`Recorder._set_type`):

- The sport message at the head is changed in place (`fit.Writer.patch`) and a checkpoint is
  written. The CRC is not read back: the FIT CRC is linear (start 0, no final XOR), so the
  new CRC is the old one XOR the CRC of the difference carried over the bytes after it.
- Laps and the session written from then on carry the new type; laps already written keep
  theirs.
- The repair takes the type from the head (changed before the checkpoint), so a power cut
  between the two is finished with the new type.
- A change that cannot be written is tried once more at the stop.

**After the ride** (`c706.record.retype.Job`, from Menu > Rides > the ride > Ride type; the
row is with the actions, above the merge rows and "Delete ride", and the type shows in the
detail's heading):

1. `<id>.fit` is copied to `<id>.fit.new` with the new sport / sub_sport in the sport
   message (and its name), every lap and the session; the source's own CRC is checked on the
   way and a damaged file is refused.
2. The copy is read back: whole, a session, the same number of records, the same size, the
   new type.
3. The journal `retype.json` is written atomically; the original is removed and the copy
   takes its name; the bookkeeping; the journal goes.

- From the journal on, `retype.recover` at the next start (after the merge recovery, before
  the sweep) finishes the change: bookkeeping when the file says the new type, the copy
  renamed when only the copy is there, the change made again from the file when the file
  still says the old type (the start-up's `unshare` removes a copy of the same size as a
  second name of one file). A copy that no longer reads back as the only file becomes a
  `.part` for the ride repair.
- One change at a time, and not beside a merge. The work is done in steps, 25 ms per frame.
- **Same id, same size.** Only the type bytes and the CRC differ.
- **Bookkeeping:** the history record's type (4 bits of its flags, the record size
  unchanged); the link index entry's CRC-32 dropped, its `type` set, and `edited` when a
  client had acknowledged the ride.
- **The phone:** `ride.list` rows carry `type`; a ride changed after it was acknowledged
  keeps `synced: true` and gets `changed: true` until `ride.ack` with the new file's CRC-32;
  the event `ride_changed`; a running transfer of the ride ends (ABORT `changed`). No
  `feat` tag, `proto` stays 0, the vectors are unchanged.
- **A merged ride** has one type everywhere: the first e-bike type among its parts when a
  part has one, else the first part's type that is set. Nothing is asked.

## Why

- **In place while open:** the file is unfinished then (the header's size and the CRC are
  written at the end), the repair reads such files, and the alternative, a copy at every
  Save of an e-bike ride, would put the journaled swap on the path of every ride, the
  critical-battery stop included. A second sport message at the change, or the sport message
  moved to the end, were not taken: an importer that reads the first one would get the
  default, and the file's shape would differ from the files importers have accepted so far.
- **A copy after the ride:** the rule of 121 and 143; the walk is needed anyway to find
  every lap.
- **`synced` stays:** the phone app that is out lists unsynced rides, finds a ride it holds
  and acknowledges it with the CRC of its own copy. For a changed file that would answer
  `crc mismatch` at every connection, for ever. `changed` is a key it ignores.
- **Not a new id** (as a merged ride gets): the ride is the same ride with the same records;
  a new id would make the phone and the sites it uploads to hold it twice.
- **E-bike wins in a merge:** a part that is e-bike was set by a sensor or by the rider; the
  other part of the same outing is the default because it was cut off before the sensor's
  30 s, or never had the sensor.

## Consequences

- A cut between the journal and the swap costs a second copy at the next start.
- The time on the device is not measured: the copy walks every message in Python (about
  18,000 for a 5 h ride) and writes the file once more.
- What the phone app needs is listed in docs/design/ios-app.md ("Ride types"); until then a
  changed ride's copy on the phone, and its Strava activity, keep the old type.
- Tested with a cut at every step of the copy and the read-back and at every write of the
  swap and the bookkeeping, on CPython, and the journal cases on the MicroPython unix port
  (`tests/test_ride_retype.py`, `tests/mpy/test_ridetype_flow.py`). Untested on the C706 and
  on its FAT file system.
