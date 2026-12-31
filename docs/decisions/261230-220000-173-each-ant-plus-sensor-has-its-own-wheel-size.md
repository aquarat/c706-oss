# Each ANT+ sensor has its own wheel size; the ride counts with the size of the sensor that sends

- Status: accepted
- Decided by: agent (xfail clean-up session; the owner approved fixing the leftover review
  findings and may overrule this)
- Date: 2026-12-30

## Context

External review 261230, finding 19c. The sensor menu stores a wheel size per paired sensor
(`sensors.json`, `wheel_mm` of each entry), but the ANT+ manager had one circumference for
every decoder and the arbiter one per source `ant:<device type>`. Setting the size of a
standby speed sensor (bike B) changed the speed of the active one (bike A): 12 m/s for
10 m/s with 2400 mm against 2000 mm. At start-up the last size in the file served every ANT+
sensor. BLE sensors already had their own (one client and one source per sensor).

## Decision

- **A wheel size belongs to one paired sensor.** Its decoder turns revolutions into speed
  with that size, whether the sensor is active or on standby. A sensor without a size of
  its own uses the rider profile's (`AntManager.set_wheel_mm(mm)` is that default;
  `set_wheel_mm(mm, type, num, trans)` sets one sensor's size).
- **The ride's `wheel_mm` is the size of the sensor whose revolutions are counted**, at the
  time they are counted: the ANT+ bridge tells the arbiter that sensor's size before each
  `wheel_revs_delta` it passes on, and the arbiter puts `wheel_mm` when it changes. Setting
  the size of a standby sensor changes nothing until it sends.
- When the rider gives the channel to the other sensor of the type (Menu > Sensors), its
  own size applies from its first revolutions.

## Why

- Two bikes with one type of speed sensor each is the case the per-sensor setting exists
  for; one size per type made the setting a trap.
- Taking the size from the sensor that sends, rather than from which sensor is marked
  active, needs no notice of channel changes and cannot pair one sensor's count with
  another's size.
- A size change applies from then on, as it did before: revolutions already counted keep
  the distance they gave.

## Consequences

- `ant_bridge.hook(ant, put, save, wheel)` has a fourth argument; the sensor manager passes
  `Arbiter.set_wheel_mm`, which now ignores a size it already has.
- Without the sensor manager (diagnostics, tools), the ANT+ manager puts the size of the
  sensor it counts.
- A wheel size chosen as "profile" is stored as the profile's value at the time, as before:
  a later change of the profile's wheel size reaches it at the next start.
- Tests: `tests/test_sensors_wheel_size.py`, and finding 19c's test in
  `tests/test_triage_sensors.py`. Untested with two real ANT+ speed sensors.
