# The distance of a wheel-sensor gap is counted once: the wheel's count, else GNSS

- Status: accepted
- Decided by: agent (external review fixes, sensors and alerts; the owner approved fixing the confirmed findings)
- Date: 2026-12-30

## Context

External review 261230, findings 19a and 19b. `Ride._distance_step` followed c606-oss
trip.c: revolutions while `wheel_revs` is live, else `wheel_speed` × dt, else GNSS steps, and
no GNSS steps for 15 s after the wheel sensor was last heard. Two effects:

- The revolution baseline was dropped when `wheel_revs` went stale (4 s). A speed sensor
  that is not received for 4 to 15 s came back with its counters intact (the ANT+ decoder
  reports the gap's revolutions for any gap, the BLE one up to 62 s), but the ride had no baseline to
  measure them against, and GNSS was held off for the same time: the whole gap was lost (80 m
  for a 7 s gap at 10 m/s). The same drop lost the first revolutions after every stop longer
  than 4 s.
- The decoders refuse a speed above 40 m/s and keep the revolutions on purpose (the count
  can be right when the event time is not). The ride added them: one page with 60
  revolutions in a second added 126 m.

## Decision

- The revolution baseline is kept while the sensor has been heard within the last 64 s;
  after a longer silence the next count is a new baseline, as before. Distance from a source
  with a revolution count comes from the count only; `wheel_speed` × dt is for a source
  without one.
- Revolutions that would mean more than 40 m/s over the time since the count last moved,
  plus 1 s, add no distance.
- While a wheel sensor that was there is not heard, GNSS steps are kept back for the
  existing 15 s, then counted, the kept ones included. When the sensor is heard again the
  gap's distance is the wheel's count if it covers at least half of what GNSS saw of the
  gap, otherwise the GNSS distance, less what GNSS had already added.
- The GNSS distance kept for a gap starts when the wheel last moved if the sensor went
  silent within 8 s of that, and at the silence otherwise.

## Why

- A gap should cost nothing when either source saw it. The wheel's count is exact when it
  survives; GNSS is the only witness when it does not (a BLE sensor that reconnects starts
  its count again).
- "At least half" tells the two cases apart without knowing why the sensor was silent: a
  surviving count is close to the GNSS distance or above it, a restarted one is a second's
  worth against many.
- The 15 s stay: short dropouts are the common case and the wheel then gives the exact
  figure, so GNSS noise is not mixed into a ride with a speed sensor. What changes is that
  the kept-back distance is no longer thrown away when the 15 s end.
- The 8 s: the store holds a sensor's last values for 4 s and a BLE client repeats its held
  rate for 3 s, so a sensor that failed while moving is "silent" up to 8 s after its last
  revolution. A sensor that goes to sleep after a stop is silent much later, and GNSS drift
  during the stop must not be added.
- The 64 s: the BLE decoder's own limit for a difference it trusts, and short enough that
  a sensor whose counter restarted (a battery change) is not read as a huge step: within it
  the speed check bounds a wrong count to 40 m/s times the gap.
- The speed check uses the ride's own clock, not the sensor's event time, so a wrong event
  time cannot pass it, and the decoders keep their rule.

## Consequences

- During a gap the distance field stands still for up to 15 s, then jumps: by the wheel's
  count when the sensor returns, by the GNSS distance when the 15 s end. Before, it stood
  still and the distance was gone.
- A gap with neither a surviving count nor a fix (a tunnel and a sensor that reconnects) is
  still lost.
- When the count does not cover the gap, the revolutions of the second in which the sensor
  returns are not added on top of the GNSS distance (they may overlap it).
- After a stop of any length a spike passes the speed check if it is under 40 m/s averaged
  over the stop. The check catches a spike while riding, which is where the review found it.
- One wheel size per ANT+ device type (finding 19c) is not changed by this.
