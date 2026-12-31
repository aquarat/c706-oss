# ANT+ LEV (an e-bike's own system) is built like every other profile; whether the stock nRF opens it is unverified

- Status: accepted
- Decided by: owner (the request: e-bike telemetry over ANT+ from a Specialized Turbo Levo SL); agent (e-bike and ride types session) for what is built
- Date: 2026-12-30

## Context

The ANT+ light electric vehicle profile (device type 20) carries an e-bike's battery, assist
level, range, speed and odometer. The owner's Levo SL (2020) is reported to broadcast it,
beside ANT+ speed/cadence and the rider's power. The ANT+ radio is the nRF52832 with the
vendor's application; the offline analysis of it (`docs/research/c706-companion-spec.md`,
"ANT channel plan", unverified on hardware) finds thirteen fixed channels, one per device
type, selected by type through one map for open, close and transmit; a type that is not in
the map is dropped without a status. **20 is not in it.**

## Decision

- **Built as the other profiles are:** device type 20 in `ant.LABELS` ("E-bike", kind
  `ebike`), the decoder `ant_profiles.LightEV`, scanning and pairing in Menu > Sensors, the
  sensor's detail rows.
- **Decoded:** pages 1, 2, 34, 3, 4, 5 and the common pages 80 / 81, from the profile
  document D00001390 Rev 1.1, cross-checked against two open implementations
  (maca88/E-Bike-Edge-MultiField, OpenSourceEBike/TSDZ2_wireless); our own code. Assist
  levels are shown through the document's table 6-1 ("2/3"), since they are not 1..N.
  Page 5 is asked for with common page 70, three times at most per connection.
- **Telemetry and fields:** `ebike_battery`, `ebike_assist`, `ebike_mode`,
  `ebike_assist_pct`, `ebike_range`, `ebike_speed`, `ebike_odo`; seven field sources in a
  page-editor category "E-bike", one of them an estimate of the motor's power from the
  rider's power and the assist share (the profile carries no motor power).
- **FIT:** record fields 117 to 120 (261230-182000-160) and a `device_info` with ANT+ device
  type 20.
- **Status bar:** a wheel with a bolt in the 16 px box of decision 261230-131900-141, drawn
  after the heart and before the crank and the cog, so those two are left out first when
  the bar is full; the low bar at 20 % or less of the bike's battery.
- **Notice:** "E-bike battery 20 %" and "… 10 %", once each on the way down (setting
  `alert_sensors`).
- **The bike's speed** is put as `wheel_speed` with priority 1: below a dedicated wheel
  sensor (2), level with a power meter's wheel speed, above GNSS. Only once that bike has
  reported a speed above zero in the connection, so a bike that never fills the field cannot
  pause a ride as a standing wheel.
- **The ride type** follows 261230-182100-161, and does not depend on this channel: the
  bike's speed/cadence or power sensor can carry the type.
- **When the nRF does not answer the open** (no status and no data after two opens): the
  sensor stays "Searching", its detail says "Radio: No answer to the open request", the
  event log says once "the nRF has not answered an open for device type 20". No protocol
  extension is tried (decision 261228-212120-43).

## Why

- Building it costs little next to the other profiles and settles the question the first
  time the bike stands beside the unit; the analysis is of a firmware image, not of the
  device.
- The speed guard: a measured wheel speed of 0 holds the ride auto-paused against GNSS
  (decisions 122 and 155 only drop *assumed* zeros).
- The icon before the crank and the cog: for an e-bike rider the bike's link (its battery,
  the ride's type) says more than the crank's.

## Consequences

- **Every page layout is from the document and untested on hardware.** No e-bike has been
  heard by this firmware.
- **If the stock nRF refuses the type** (expected by the analysis), the battery, the assist
  mode and the range are not available with the stock nRF. They would need our own nRF
  firmware (`docs/research/nrf-own-firmware.md`) or the bike's own Bluetooth protocol.
- The bench steps for the owner, with the log line of each outcome, are in
  docs/design/ebike.md ("Bench steps"); what is known and assumed about the Levo SL is
  there too (its range is reported as always 1 km on this generation).
- Not built: the display page 16 (changing the assist mode from the unit), light and gear
  states as fields, an emulated e-bike in the simulator.
