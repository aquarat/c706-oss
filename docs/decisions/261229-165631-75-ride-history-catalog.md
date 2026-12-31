# Ride summaries in one fixed-record catalog, history.bin, appended at save

- Status: accepted
- Decided by: agent (ride history session)
- Date: 2026-12-29

## Context

The owner asked whether the firmware has any way of reviewing previous activities in summary.
It did not: the summary shown after "Save" lived in RAM until the next start ("Last ride"),
and the link's `index.json` (decision 261228-132925-33) caches only start, elapsed time,
distance, size, CRC and the synced flag per ride, for the phone link.

A history needs per ride: start (UTC and local), moving, timer and elapsed time, distance,
ascent and descent, speeds, power (average, maximum, normalised, work), heart rate, cadence,
calories, laps, TSS / IF, the file's name and size, and the route followed. It must survive a
power cut while being written, scale to hundreds of rides without an object per ride in the
heap, and cover rides saved before it existed.

Options considered:

- **More fields in index.json.** Every ride becomes a dict of about 20 keys when the index is
  parsed (around 1 KB of heap each in MicroPython: 500 KB for 500 rides), and the whole file
  is rewritten on every acknowledgement. Rejected.
- **One JSON sidecar per ride.** Crash-safe per ride and readable, but the list and the totals
  then open one file per ride: on FAT each open searches the directory, so a year of rides
  costs hundreds of directory scans every time the list opens. Rejected as the only store.
- **One file of fixed-size binary records.** Chosen.

## Decision

- `<root>/c706/rides/history.bin`: a 16-byte header (`C7H1`, u16 record size, reserved), then
  one 104-byte little-endian record per ride (`c706.record.history.FMT`): id, start UTC,
  UTC offset (minutes), flags, file size, elapsed / timer / moving s, distance m, ascent,
  descent, average and maximum speed (mm/s), average / maximum / normalised power, work kJ,
  average and maximum HR and cadence, kcal, laps, TSS x10, IF x1000, route name (24 bytes of
  UTF-8, cut between characters). Missing values are the all-ones value of their field.
- **At save** the app reads the summary back from the finished FIT file's session and activity
  messages (the last 4 KB) and appends its record (append + fsync). A torn append leaves a
  partial record that the next load drops. The end-of-ride screen shows the same summary.
- **The FIT files stay the truth.** Loading (one directory pass with sizes, `os.ilistdir` on
  the device) drops records of vanished files, keeps the last of duplicates, and queues every
  finished ride without a record, or whose file size changed, for a summary. Rewrites (after
  drops, appends out of order, deletes) use `compat.atomic_write` and leave the records
  sorted by id; a catalog that cannot be read is rebuilt from the files, falling back to its
  `.tmp` first.
- **Backfill.** A ride is summarised from its FIT session (one small read). Without a session
  (a file that was never repaired) the file is scanned 4 KB per step with the recorder's own
  rebuild code and the summary is marked partial. The work runs in steps of a few tens of
  milliseconds: once per start in a background task (`c706.main.history_task`, 20 s after the
  ride repair), and between frames while Menu > Rides is open. Route names are only known at
  save; re-deriving a ride keeps the old record's route.
- The records are held in one bytearray only while something uses them (`hold` / `unhold`:
  the Rides screens, the start-up pass, the web app's ride list); 104 bytes per ride, no
  object per ride. One `History` per storage root (`history.get(root)`), shared by the app,
  the link's ride store and the web app; deleting a ride through any of them drops its record.

## Why

A fixed record is the smallest form that the list and the totals can walk without parsing,
appending is the cheapest crash-safe write, and keeping the FIT files authoritative means the
catalog can always be rebuilt, so its loss costs only route names.

## Consequences

- 1,000 rides take 104 KB of file and, while the list is open, 104 KB of heap (PSRAM).
- A firmware with a longer record later reads this one (record size in the header); this one
  reads only the first 104 bytes of longer records and rewrites them at its record size.
- `index.json` stays as it is: the synced flag still lives there, and the link protocol's ride
  rows are unchanged. Summary fields for the phone (`ride.list`) are a follow-up.
- Rides summarised from the records lack calories from heart rate or speed, TSS and IF (as the
  repaired files themselves, decision 261227-231739-13).
