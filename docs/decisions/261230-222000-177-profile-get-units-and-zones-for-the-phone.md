# A link op `profile.get` gives the phone the rider's units, clock and zones; no `feat` tag

- Status: accepted
- Decided by: agent (iOS summary session, branch `ios-summary`), within the owner's brief
  ("units follow the device's profile", zones "from the device's profile if the link exposes
  them"; a firmware change only when the summary needs data the link does not expose: small,
  additive, documented, tested)
- Date: 2026-12-30

## Context

The phone works out a ride's summary from the FIT file (261230-222100-178). The file holds
the ride's figures, its time in zones and the zone references at the start (zones_target:
max HR, LTHR, FTP), but not the rider's units, clock style or zone fractions; the device's
own graphs colour heart rate and power by the profile's current zones. The link exposed none
of them.

## Decision

- **`profile.get`** `{op}` -> `{units, clock, hr_zone_mode, max_hr?, lthr?, ftp?, hr_zones?,
  power_zones?}` (link-protocol.md 3.11): the zone bounds in bpm and W as the device computes
  them (`zones.bounds_abs`), integers only, worked out from the fraction rounded to 1e-4 and
  rounded half up so float32 on the device and doubles anywhere give the same numbers; a key
  whose reference is 0 is left out. Authenticated like every op but `info` and `auth.*`.
- **Optional on the device side:** the engine calls `device.profile()` when the device has it
  (`AppDevice` from the app's profile); otherwise `unknown op`.
- **No `feat` tag, `info` unchanged, `proto` 0** (the rule of 261230-182200-162 for ride
  types): a client sends the op and reads `unknown op` as "not on this firmware". The seven
  vector sessions are unchanged; sessions 8 (a changed ride, then `profile.get`) and 9
  (`unknown op`) were appended.
- **The phone** reads it on every connection after `time.set` and keeps it per device; no
  failure there stops the sync.

## Why

- The values are settings on the device; the phone guessing them (its region for units, the
  default fractions for zones) would contradict the device's own screens for a rider who
  changed them.
- Bounds rather than fractions: the client needs no copy of the device's zone rules, and the
  integer rounding makes the numbers identical on both sides.
- No `feat` tag: adding one changes `info` and every vector session that holds it, for a
  question the op answers itself with one request.

## Consequences

- A C706 with older firmware shows the phone's region's units and no zones on the graphs,
  with a sentence saying so, until it is updated.
- Tested on CPython (`tests/test_link_profile.py`, the vectors) and on the MicroPython unix
  port (imports, the link flow); untested on the C706.
