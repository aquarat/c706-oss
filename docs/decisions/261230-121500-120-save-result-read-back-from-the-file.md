# The end of a ride has a save result, read back from the file

- Status: accepted
- Decided by: owner (fix the confirmed findings); agent (fix-ride-file session) for the states and the wording
- Date: 2026-12-30

## Context

"Ride saved" was shown whenever the recorder had a finished path, and at a critical-battery
shutdown whatever happened. After a fault that could be a file without one record (external
review 01a, 08c), a file an independent FIT reader refuses (02, 03b), or no file at all (04a).
The message was not checked against the file. A discarded ride was announced to the phone as
saved before its file was deleted, and could come back at the next start (10a, 10b).

## Decision

- **`Recorder.result` is a `SaveResult`** after every ride end, with one of four states:
  - `complete`: the finished `.fit` was read back from storage (`fit.check`: header and its
    CRC, the declared size against the file's, every message from the first to the last byte,
    the file CRC, at least one record and a session) and holds one record for every second the
    ride recorded.
  - `partial`: something is kept that is less than the ride, or not finished: a finished file
    with fewer records than seconds recorded, or without a lap, event or sensor message that
    could not be built (`path`), or an unfinished `.fit.part` that the repair at the next
    start completes (`part`): the close, the read-back or the rename failed.
  - `failed`: nothing of the ride is on storage. A ride without one record counts here and
    its file is removed, as the start-up repair already did.
  - `discarded`: the rider chose Discard. `Recorder.discard()` runs before the ride stops and
    removes the file, its checkpoint and every earlier part the ride left after a storage
    error.
- **What the rider reads** (`App.save_texts`, `App.save_line`):

  | Result | Summary title | Note | Critical-battery banner |
  |---|---|---|---|
  | complete | Ride saved | | Ride saved. Powering off. |
  | partial, finished file | Ride saved with gaps | "0:00:40 of 0:01:40 recorded", or "1 message could not be written" when every record is there | Ride saved with gaps. Powering off. |
  | partial, unfinished file | Ride not finished | "0:00:40 of 0:00:47 kept. The file is finished at the next start." | Ride kept, not finished. Powering off. |
  | failed | Ride not saved | the reason | Ride not saved. Powering off. |
  | discarded, file not removed | (banner) Ride not removed | "The ride file could not be deleted" | |

- **A partial file says so itself.** Before its session message it carries one save note: a
  message with the manufacturer-specific number 0xFF06 (FIT keeps 0xFF00 to 0xFFFE for those)
  holding the records in the file, the seconds the ride recorded, the failed writes and a
  magic value. Only partial files have it; a complete ride's file is byte for byte what it was
  before. The history (`gaps` in the summary, flag 4 in the catalog record) and the link
  (`gaps: true` in a `ride.list` row and in the `ride_saved` event, cached in `index.json`)
  read it from the last bytes of the file, so the flag survives a rebuilt catalog or index.
- **No file is opened by the end-of-ride lap.** A file opened then held the whole ride's
  totals and not one record.
- **An unfinished file is never listed.** It stays a `.part` (not in Rides, not on the link)
  until the repair has finished it.

## Why

- Reading the file back is the only check that covers every cause at once: a storage error, a
  writer fault, a tick that never reached the recorder. It costs one pass over the file in
  4 KB pieces, stepping over data messages by their size.
- The flag in the file, not only in `history.bin` or `index.json`: both are caches that are
  rebuilt from the files, and the FIT file is what leaves the device. Readers skip a message
  number they do not know (fitdecode decodes these files; checked by the tests).
- Four states and not a boolean: "kept but with gaps" and "kept, finished later" are
  different facts for the rider and for the phone than "nothing kept".

## Consequences

- A ride started and ended within the same second is "Ride not saved / Nothing was recorded"
  and leaves no file (it used to leave a FIT with a session and no record).
- The iOS app does not read `gaps` yet (it ignores keys it does not know): to do with the
  next app build. `tools/c706sync.py` and the web app get the key in their rows.
- Not decided here (the owner's): one ride identity when a file is opened again mid-ride. Such
  a file still carries the whole ride's totals (telemetry.md), now with the note and the flag;
  the part given up before it is recovered as a ride of its own at the next start (external
  review 01b, 01c).
- A ride whose tick fails every second (08c) gets the true message at its end. During the
  ride the storage alert reads "Not recording: ride timer error" after five seconds without a
  recorded second while the tick is being called (`App._ticks_stopped`, added after this
  record was first written).
- Untested on the C706: the time `fit.check` takes for a long ride (one pass over about
  100 KB per hour).
