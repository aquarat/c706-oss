# Sensor values used under the precedence: torque-page cadence, an FE-C trainer, the worst battery

- Status: accepted
- Decided by: agent (last three findings session), under the owner's rule in 261230-231200-184
- Date: 2026-12-30

## Context

The owner's rule (decision 261230-231200-184): every value a sensor sends is used where
reasonable, ranked by decision 261230-182300-163 when several sensors give the same quantity.
Review finding 22d was one dropped value; the ANT+ and BLE decoders were swept for others that
are decoded, or cheap to decode, and dropped although a telemetry channel exists for them.

## Decision

Added:

- **ANT+ power, crank torque (0x12):** the cadence byte is published when it is not 0xFF, at the
  power meter's cadence priority (1), on every page while events arrive and between them; 0
  after 3 s without a new event, as the page's worked-out cadence already did. Without the
  byte the cadence is still worked out from the event period (finding 22d).
- **ANT+ power, wheel torque (0x11):** its cadence byte likewise (0 after 3 s without an event
  when the meter sends one); before, the page gave no cadence at all.
- **ANT+ FE-C trainer (device type 17), pages 16 and 25:** speed to `wheel_speed` and cadence
  to `cadence` at priority 1 (the kind of a power meter's derived values and an e-bike's speed:
  a dedicated sensor wins); power to `power` (accumulated power over the events, held between
  them, 0 after 3 s without one) and heart rate to `hr` (when the trainer names a source) at
  priority 0. Decision 261230-182000-160 left "a trainer's own speed and distance": an indoor
  ride on a trainer now has a speed, a distance (speed over time, no revolution count) and
  auto-pause on that speed.
- **The arbiter, for `power` and `hr`:** priorities from 1 up stay one kind (every page of a
  power meter, every heart-rate sensor); priority 0 is a trainer's, a lesser kind, so a power
  meter or a heart-rate sensor of either radio takes the channel from a trainer at once and the
  trainer is the fallback after 3 s of their silence. Heart-rate sensors (ANT+ and BLE) put `hr`
  at priority 1 for this (it was 0); with one source nothing changes.
- **Common page 0x52 with several batteries** (both pedals of a power meter): the worst one is
  the sensor's (the highest of new, good, ok, low, critical; the lower voltage between equals),
  so a low pedal battery does not come and go with the page.

Checked and already used: HR (`hr`, RR from page 4 or a count step, battery page 7), speed and
cadence (pages 0..7, battery page 4), power 0x10 (power, cadence, balance when the right pedal
is named), 0x13 (torque effectiveness and pedal smoothness, both sides), shifting and Di2
(gears, counts, batteries per component), radar (all four fields), LEV (every field with a
channel), BLE CPS (power, balance with its left reference, crank and wheel revolutions), CSC
(both), HRS (HR, RR), the BLE battery service, and the battery status of common page 0x52 for
every ANT+ type (in the sensor list and its "low" mark).

Left out, on purpose:

- **0x10 pedal power without the right-pedal bit:** the share belongs to an unknown pedal;
  `balance` is the right pedal's share.
- **A power meter's cadence while coasting** (finding 22d'): needs a sensor debug log first
  (decision 261230-231400-186).
- **The FE-C distance byte** (page 16 [3]): speed over time gives the same distance on the
  ride's rules and has no wrap to follow; the byte would need a channel of its own.
- **FE-C elapsed time, equipment state, page 17 (incline, resistance), page 18 (calories):** no
  channel (the ride keeps its own time and calories; `grade` is the ride's own).
- **BLE CPS accumulated energy, torque, extreme forces and angles, dead spots; HRS energy
  expended:** no channel.
- **The heart rate source of FE-C page 16** is kept on the decoder (`hr_source`), not shown.

Candidates (each needs a channel, a field or data the firmware does not have):

- ANT+ crank torque frequency (0x20, SRM): cadence is cheap; power needs the offset from the
  calibration page.
- LEV gear state (pages 1 and 3, byte 4) into `gears`: needs a priority below a shifting
  sensor's (both put 0) and the bike's gear teeth.
- ANT+ bike lights (device type 35): the light state page carries a battery field for
  `bat_light`; not decoded against the lighting profile here.
- BLE FTMS indoor bike data (speed, cadence, power, heart rate, distance): a new profile
  client.
- A speed sensor's "stopped" flag (page 5) to zero the speed before the 3 s rule.

## Why

The owner's rule, applied to every decoder rather than only to 22d. Each addition is a channel
the firmware already has and a field the profile defines; the precedence keeps a trainer's
values from displacing the rider's own meter, strap or speed sensor, as the kind rule does for
a power meter's derived cadence.

## Consequences

- A meter that sends only 0x12 or 0x11 with a cadence byte now shows a cadence.
- An FE-C trainer now feeds four channels; untested against a real trainer, and the stock nRF
  may not open device type 17 at all (as for LEV, docs/design/ebike.md). A trainer given a
  ride type in its menu now also shows the selector that the bike is being ridden.
- Tests: `tests/test_sensor_values.py`; `tests/test_triage_sensors.py` (22d, unmarked);
  `tests/test_ble_profiles.py` (HR at priority 1). Docs: `docs/design/devices.md`, `ble.md`,
  `ebike.md`, `telemetry.md`, `docs/roadmap.md`.
- Untested on the C706.
