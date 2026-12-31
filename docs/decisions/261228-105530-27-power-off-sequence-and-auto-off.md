# Power-off sequence, idle auto power-off and the critical-battery shutdown

- Status: accepted (its "External power" bullet superseded by 261228-212656-42)
- Decided by: agent (battery review fix round)
- Date: 2026-12-28

## Context

Power-off did not park the GNSS (the vendor sends `$PAIR650,0`), there was no idle power-off and
no low-battery shutdown (battery review H3, H4); a replay of a long ride ran its last hours at 0 % with
no warning and no save.

## Decision

- `c706.power.shutdown(app)`, called by `App.power_off()` after the ride is saved: GNSS
  `$PAIR650,0` (100 ms for it to drain) → close open or searching ANT+ channels (30 ms apart) →
  backlight 0 and DISPOFF → BLE radio off → `hal.power_off_ready()` (crash-log clean flag, sync,
  unmount) → nRF power-off, sent again after 500 ms. Every step is bounded (about 1 s in all) and
  may fail without stopping the next. The nRF GPS-off command (`E2 02 07 .. 00`) is not sent:
  the vendor never does, and the receiver must keep its RTC and ephemeris.
- `device.power_off_now()` (c706_boot's crash-loop power-off) also parks the GNSS (at 115200)
  and turns the backlight off before the nRF frame.
- Auto power-off: ride stopped, no input and no movement (speed under 1 km/h, or none) for
  `auto_off_min` minutes (default 15; 0 = never), not on external power → a 30 s "Powering off"
  popup; any key or "Keep on" cancels; then `App.power_off()`. Movement or a ride start closes
  the warning.
- External power = `hal.usb_host()` (c706sys) or a non-zero nRF status byte F0 (probably the
  charger state, unconfirmed; it is 0 on battery per c606-oss).
- Critical battery: `battery_mv` at or below 3400 mV for 30 s on battery → `App.finish_ride(True)`
  (the existing save path), a "Battery empty / Ride saved. Powering off." banner, power-off 5 s
  later. The threshold is a voltage, never the gauge percent (rowing-computer lesson D117).
- Warnings: one "Battery low" banner each at 20, 10 and 5 % (setting `alert_battery`, the UX
  round's key), re-armed when the gauge rises 5 points.

## Why

The order puts the parts that can drain an "off" unit (GNSS, ANT+ search) first and the step
that cuts our own power last. Voltage with a 30 s hold ignores load sags.

## Consequences

- 3400 mV is an assumption until the pack is known (review O1); the sim's curve reaches it at
  about 2.5 %.
- Whether the nRF keeps the ESP32 powered while charging after the power-off command is unknown
  (O4); then the app returns to c706_boot and its REPL, with the display off.
