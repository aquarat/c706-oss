# A silent BLE sensor's values are assumed; a standing wheel gives way to GNSS movement

- Status: accepted (what counts as GNSS movement revised by 261230-161000-155-a-quiet-sensors-stop-gives-way-to-gnss-travel-not-gnss-speed.md; between two sources that both measure, ANT+ is preferred to BLE: 261230-182300-163-ant-plus-preferred-over-ble.md)
- Decided by: agent (external review fixes, sensors and alerts; the owner approved fixing the confirmed findings)
- Date: 2026-12-30

## Context

External review 261230, finding 06 (`docs/reviews/261230-external-review-triage.md`). Many BLE
speed and cadence sensors stop notifying when the wheel or crank stands, so the BLE clients
read 3 s of silence on a connected link as 0 (`docs/design/ble.md`). The same silence comes
from a sensor that is connected and has stopped sending with the wheel turning. Its 0 went out
once a second at the sensor's own priority, which renewed its hold on the channel for ever:

- `wheel_speed` 0 beat GNSS at 10 m/s, so the ride auto-paused 5 s after the last notification
  and recorded nothing while the link stayed up (06a);
- cadence 0 hid a power meter's 90 rpm (06a), and a silent BLE power meter's 0 W could hold
  `power` against a live ANT+ meter (06b).

## Decision

- A value a BLE client puts from its 1 Hz tick was not received and is **assumed**: the rate
  held between notifications and the 0 after 3 s. It is put with prio `SILENT` (-1).
- The arbiter publishes an assumed value only for the channel's owner, or when no source has
  measured the channel within the 3 s hold, and **never renews the hold** with it. The hold is
  therefore the age of the sensor's last notification.
- An assumed `wheel_speed` of 0 is **not put while `gnss_speed` is fresh and at or above
  2 km/h** (`arbiter.GNSS_MOVING`, the speed below which the ride already treats a GNSS step
  as standing still). `wheel_speed` then times out after 4 s and the fused `speed` is the GNSS
  speed.
- A measured zero (the sensor keeps notifying an unchanged count) is left alone, whatever
  GNSS says. ANT+ decoders are unchanged: those sensors broadcast at a standstill, and the
  decoders put nothing while a sensor is silent.
- A lone silent sensor behaves as before: speed, cadence or power 0 while the link is up.

## Why

- Silence cannot tell a stop from a fault, so it must not outrank a source that measures.
  GNSS movement is the one independent witness the unit always has outdoors.
- The cost of being wrong is not symmetric: a false stop loses the ride's records, distance
  and track until the rider notices the "Auto pause" banner; a false "moving" at a real stop
  shows the speed a rider without a sensor would see (GNSS, below the 2 km/h step rule most
  of the time) and delays an auto-pause by a few seconds.
- 2 km/h is the constant the distance step already uses (`ride.GPS_MIN_SPEED`) and equals the
  default auto-resume speed, so the two rules cannot disagree about "moving".
- No new state in the ride or the telemetry store: the rule sits in the arbiter, where sources
  already meet, and keeps `out(channel, value, prio)` as the clients' only interface.

## Consequences

- In a tunnel or indoors (no GNSS) a silent sensor is still a standing wheel: the ride
  auto-pauses. Nothing else on the unit measures movement there.
- While a silent sensor's link stays up, `speed` and the recorded speed are GNSS values and
  distance comes from GNSS steps (after the wheel hold-off, `docs/design/telemetry.md`).
- `SensorManager.power_source()` no longer names a silent BLE meter as the owner of `power`
  after 3 s; with one meter the answer is the same, with two it is the one that sends.
- Not verified on a real sensor: no BLE speed sensor has been seen to stay connected and
  silent while moving; the case comes from the review's emulator run.
