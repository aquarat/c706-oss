# A quiet sensor's assumed stop gives way to GNSS travel, not to a GNSS speed

- Status: accepted
- Decided by: agent (fixes for the independent review 261230, track `sens`)
- Date: 2026-12-30

## Context

Decision 261230-114800-122 drops the zero a BLE speed sensor is assumed to read while it is
connected and silent whenever `gnss_speed` is 2 km/h or more, so a sensor that stops sending
while the bike moves cannot pause the ride. Most BLE speed sensors are also silent at every
real stop. The speed of a standing receiver under a poor sky reaches 2 to 3 km/h for seconds
at a time; each such burst dropped the assumed zero, `speed` became the drift 4 s later and the
ride resumed. Independent review 261230, finding sens-4: a 240 s stop with 0.8 m/s for 5 s in
every 30 gave 7 auto-resumes and 29 s and 11 m counted as riding (53 s and 34 m with 8 s
bursts). Before decision 122: none.

## Decision

The arbiter drops an assumed `wheel_speed` of 0 only while GNSS shows **travel**
(`Arbiter.gnss_travel()`), which is either of:

- `gnss_speed` at or above 3 m/s (10.8 km/h, `GNSS_FAST`);
- `gnss_speed` at or above 2 km/h (`GNSS_MOVING`) with ground covered: 25 m in a straight line
  (`GNSS_MOVED_M`) from the anchor, over at least 5 s the first time (`GNSS_MOVED_MS`), and
  25 m again within every 30 s after that (`GNSS_WINDOW_MS`). The anchor is the position where
  the speed last rose above 2 km/h, then the position where the last 25 m were completed. A
  speed below 2 km/h, or no fix, ends it at once.

The arbiter looks at GNSS with every `wheel_speed` a sensor puts, measured or assumed (about
once a second while a sensor is connected), so the ground covered while the sensor still
measured counts when it goes quiet. After 3 s in which nobody put a wheel speed the count of
ground starts again.

Everything else in decision 122 stands: assumed values, their priority, the hold that is not
renewed, a measured zero that is left alone, ANT+ unchanged.

## Why

- Drift moves the reported speed, not the position: a standing receiver stays within a few
  metres. 25 m is beyond that, and at 2 km/h it takes 45 s, so the speed alone cannot fake it.
- A sensor that fails while the bike moves is caught as before: at 3 m/s or more at once, and
  below that because the ground was already being covered when it went quiet. Decision 122's
  purpose is kept: the assumed zero is never published in that case and the ride never pauses.
- The window is what ends "travel" when the speed never falls below 2 km/h at a stop: without
  it the ground covered before the stop would count for as long as the drift lasted.
- Still no state in the ride or the store: the rule and its five values are in the arbiter.

## Consequences

- A real stop with a quiet BLE speed sensor stays auto-paused through drift bursts (tested:
  5 s and 8 s in every 30 for 4 min: no resume, no distance). On a stop where the GNSS speed
  never falls below 2 km/h the pause comes within one window (30 s) plus the usual seconds.
- When the GNSS speed stays above 2 km/h for some seconds after the wheel has stopped, the
  pause comes when it falls, and the metres GNSS saw until then are counted (under 7 m in the
  8 s case tested). For GNSS the bike has not stopped yet.
- A sensor that has failed (connected, silent) **and** a ride that sets off from a stop: the
  ride resumes once GNSS shows travel and the sensor's last value has gone stale (4 s): within
  about 6 s at 11 km/h or more, about 15 s at 9 km/h, and not below 3 km/h on average (25 m in
  30 s). Under decision 122 alone this took about 5 s at any speed above 2 km/h. The seconds
  and metres until then are not recorded.
- `arb.gnss_moving` still counts the dropped zeros.
- Not verified on a real sensor or receiver: the drift figures are the review's synthetic ones.
