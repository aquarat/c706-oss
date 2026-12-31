# The clock correction at Save writes a second file and journals itself

- Status: accepted
- Decided by: owner (fix the confirmed findings); agent (fix-ride-file session) for the method
- Date: 2026-12-30

## Context

When the clock stepped during a ride (the RTC was off or unset and the GNSS or phone time
came later), the recorder moved the finished file onto the clock at Save: `fit.retime` read
the whole file, changed every date_time and wrote it back through `open(path, "r+b")`. That
was the only copy. A write error or a power cut part way left a half-shifted file with a wrong
CRC, which was then renamed to `.fit` and shown as saved; the same ran in the
critical-battery shutdown, when the supply is weakest (reliability review R1; external review
03a, 03b, 03c). Decision 261228-102549-22 introduced the correction; this record changes how
it is carried out, not when.

## Decision

- **The correction is a copy.** `fit.retime(src, dst, offset)` reads the finished file in
  4 KB pieces and writes a corrected copy (`<final name>.fit.new`); the source is only read.
  `recorder.apply_shift` then reads the copy back (`fit.check`: whole, the same number of
  records), renames it to the final name and only then removes the original `.fit.part`.
- **A journal says what is left to do.** Before the copy is started, the checkpoint sidecar
  (`<name>.fit.ckpt`, its two CRC-checked slots) gets a slot `{"done": 1, "shift": seconds,
  "final": name}`. Whatever happens after that, the next start finds the original with its
  journal and makes the correction (`repair` -> `_repair_done`): from the original again, so a
  correction cut after its rename is not applied twice and does not leave two rides.
- **One more try, then the file as it is.** A correction that fails at Save leaves the
  original (whole, read back) as a `.part` with its journal; the start-up repair tries once.
  When that fails too, the file is listed under its own name with its own times.
- **Not in the critical-battery shutdown.** `Recorder.urgent` (set by `App.finish_ride` when
  the power policy's reason is "battery") writes the journal and stops there. The next start
  corrects the file.
- **No journal, no correction.** When the journal cannot be written, the file keeps its own
  name and times and the summary says by how much they are off.
- `recorder.sweep(root)` runs once at start (`c706.main.sweep_rides`) and removes what a cut
  can leave: `.fit.new` and `.fit.tmp` files and checkpoints whose `.part` has gone.

## Why

- At every instant there is one whole, readable copy of the ride on storage: the original
  until the corrected file has been read back and renamed.
- A journal instead of a rule of thumb: after a cut between the rename and the removal, the
  corrected file and the original both exist, under different names; without a record of the
  intended name the repair would list both, or shift twice.
- Streaming removes the two file-sized buffers of the old `retime` (about 1 MB for a 10 h
  ride).
- With GNSS time as an integer (decision 261230-114500-119) the correction is rare: it needs
  a real step of the clock during the ride. Before, single-precision GNSS time made a lost
  fix look like a step. `tests/test_triage_recorder.py::test_ride_times_under_single_precision_floats`
  and `tests/mpy/test_utc_int_flow.py` show no correction for a ride with a right RTC that
  loses its fix before Save.

## Consequences

- A ride whose correction is pending is not in Rides and not on the link until the next
  start ("Ride saved / Its times are corrected at the next start."); the start-up repair then
  announces it as "Ride recovered".
- The correction needs free space for a second copy of the file for a moment. When there is
  none, the ride is kept uncorrected after the one retry.
- Cost, MicroPython unix port, an 18,000-record ride (5 h, 523 KB): read-back 4 ms, corrected
  copy 14 ms. Untested on the C706, where the same passes run on the UI task: expect them to
  be a hundred or more times slower.
- Not done: a ride cut by a power loss after its clock stepped is still recovered on its old
  timeline (reliability review R9, first part): the mid-ride checkpoints carry no clock
  offset.
