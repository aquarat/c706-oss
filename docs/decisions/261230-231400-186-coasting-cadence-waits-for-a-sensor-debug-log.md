# Review finding 22d' waits for a sensor debug log of a coast; it stays a strict xfail

- Status: accepted
- Decided by: owner (record a log first), agent (last three findings session) for the form
- Date: 2026-12-30

## Context

Finding 22d' (`docs/reviews/261230-external-review-triage.md`): an ANT+ power meter's standard
power page (0x10) carries a cadence byte. When the crank stops and the meter repeats its last
event, the decoder puts power 0 after 3 s but goes on publishing the cadence byte as it comes.
Whether a real meter goes on sending its last cadence there, or sends 0, is not known. The
owner agreed to record a sensor debug log of a coast first and not to change the behaviour
until then.

Decision 261230-110000-118 keeps open findings as strict-xfail tests stating the wanted
behaviour, and writes none where the wanted behaviour is the owner's choice.

## Decision

- **No change to the decoder.**
- **The test stays a strict xfail**, the last one of the triage:
  `tests/test_triage_sensors.py::test_repeated_standard_power_event_stops_cadence`. Its reason
  names the log needed, and a comment above it gives the owner's steps. The wanted behaviour is
  not a choice of the owner's here (a cadence while the crank stands is wrong); what is missing
  is whether it happens. A strict xfail keeps the case reproducible and fails the gate if a
  change zeroes the cadence without the evidence, which is the owner's instruction. A skip
  would hide such a change and a passing test of today's behaviour would state a behaviour
  nobody wants.
- **`tools/sensorlog.py --coast`** reads the log for it: each run of 3 s or more of pages
  0x10, 0x11 or 0x12 with the event count still (or 0x10 with power 0), the cadence bytes in it
  and a reading ("the cadence byte is 0 after 3 s: the meter zeroes it itself", or "still N
  after 3 s").

The owner's steps:

1. Menu > Sensors > Sensor debug log: on.
2. Ride with the power meter paired over ANT+, pedalling steadily.
3. Coast for 10 s with the cranks still; pedal for a minute; coast for 10 s again; stop.
4. Switch the log off and copy `c706/logs` off the device (Wi-Fi web app, Device tab, or
   `tools/bringup.py pull`).
5. `tools/sensorlog.py --coast <logs folder>`.

## Consequences

- If both coasts read "0 after 3 s" on page 0x10: delete the test and close 22d' in the triage
  document (decision 118's rule for a finding that is not fixed).
- If a coast reads "still N after 3 s": zero the 0x10 cadence after the 3 s that zero the
  power, remove the mark; the test becomes the regression test.
- The xfail count of the gate is 1 until then.
