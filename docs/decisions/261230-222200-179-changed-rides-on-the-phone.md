# On the phone a ride changed on the C706 is checked by an ack, fetched again from 0 and replaced, copies included

- Status: accepted
- Decided by: agent (iOS summary session, branch `ios-summary`), following decision
  261230-182200-162 and link-protocol.md 3.5 "Changed rides"
- Date: 2026-12-30

## Context

After the rider changes a finished ride's type on the C706, the file has the same id and
size and other bytes. The device keeps `synced`, marks the row `changed: true` until a
client acknowledges the new CRC-32, sends `ride_changed`, and ends a running transfer of the
ride with ABORT `changed`. Its index is a cache, so `changed` can be lost; the row's `type`
is read from the file.

## Decision

- **Each ride keeps its row's `type`** (`RideRecord.type`, an optional key).
- **After the unsynced rides, one full `ride.list`.** A ride the phone holds is looked at when
  its row says `changed` or its type differs from the stored one: first `ride.ack` with the
  phone's CRC-32. Accepted: the files are the same, nothing is downloaded, and the ack clears
  `changed`. `crc mismatch`: `ride.get` from offset 0 (a `.fit.part` of the old bytes is
  dropped, an interrupted refetch is not resumed), size and CRC checked, the stored file
  replaced atomically (the old CRC kept in `formerCRC32s`; the Strava state, merge keys and
  download time kept), then `ride.ack` with the new CRC-32. A merged-away part is not fetched.
- **The event `ride_changed`** runs the same for that ride on the open connection (after a
  sync that is running).
- **ABORT `changed`** during any download: the bytes are dropped and the ride starts again
  from 0, at most 3 times; then the row's type is stale and the full list is read once more.
  ABORT `deleted` skips the ride instead of ending the sync.
- **An unsynced ride the phone holds whose ack answers `crc mismatch`** is fetched again the
  same way instead of ending the sync.
- **The app's own copies** in Files and the picked folder are replaced when they still have
  the bytes the app gave them (the mirror's state keeps each copy's CRC-32; a copy whose CRC is
  that or one of the ride's former CRCs). A copy the rider changed, renamed or moved stays.
- **Shown:** "Ride type changed on the C706: E-bike." under the link row; the ride's summary
  is worked out again.
- **Strava** (not built): a comment in `UploadQueue.pass()`; a changed ride already uploaded
  is not uploaded again, its activity's type would be changed with `PUT /activities/{id}`.

## Why

- The ack first costs one small request and avoids downloading every ride once more after
  this build first syncs (its index has no types yet), after a lost ack, and for an event of a
  ride already up to date. The device's CRC is the proof the files match.
- From 0 and never resumed: the device's bytes before and after the change differ only in a
  few places, and a resumed copy would mix the two files.
- Replacing only untouched copies keeps the rule of decision 261230-160000-152: the phone
  never overwrites the rider's own files.

## Consequences

- A ride changed while the phone is away is replaced at the next connection, after the new
  rides.
- Tested on Linux against fakes of the device and the vectors' changed-ride session (made by
  the device's engine); not against a real C706 or on an iPhone.
