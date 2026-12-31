# Barometric altitude calibrated from the DEM at the ride start

- Status: accepted
- Decided by: agent (routes and climbs builder)
- Date: 2026-12-28

## Decision

When a DEM pack covers the position, the GNSS fix is good (3D, HDOP <= 2, 6+ satellites,
accuracy <= 10 m when known) and the ride is stopped or less than 2 minutes old, the median of
ten one-second estimates of the sea-level reference pressure that makes the barometer read
the DEM's terrain height is written to `NrfLink.qnh_pa`, once per power-on
(`c706.dem.baro.BaroCal`, run by the nav task). `baro_alt` is re-put at once and the ride's
altitude filter (`Ride._alt_s`) restarts, so the step is not counted as ascent. Implausible
references (outside 870-1085 hPa) are refused. A notice says "Altitude calibrated".

## Why

The barometer is otherwise referenced to the standard atmosphere: weather moves it by 8 m per
hPa, tens of metres between days. Ascent is unaffected by an offset, but altitude fields, the
profile's "you are here" height and the FIT altitude improve. It needs no new hardware access:
`qnh_pa` already exists.

## Consequences

- The DEM is a surface model: at a start among buildings or trees the calibration can be a few
  metres high (expect +-5 m).
- Touching `Ride._alt_s` from outside is a stopgap: a `Ride.altitude_reset()` method is
  requested from the telemetry owner.
- Altitude in the FIT file steps once within the first two minutes of a ride.
