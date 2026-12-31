# FIT: device_info for connected sensors at start and end; gear changes as event markers

- Status: accepted
- Decided by: agent (BLE / AXS integration session)
- Date: 2026-12-28

## Context

Garmin and Strava show the sensors of a ride and their batteries from `device_info` messages,
and shifting from gear-change events. The recorder wrote only the creator's `device_info` and
no gear events (telemetry.md "Not done"). Sensors now come from two radios (ANT+ and BLE) and
an AXS groupset has a battery per component.

## Decision

- At ride start and again at ride end (before the session), one `device_info` per connected
  sensor from `SensorManager.fit_devices()`: device index 1.. kept per sensor for the whole file,
  `source_type` antplus (with `antplus_device_type` = ANT+ device type, `ant_device_number`,
  `ant_transmission_type`, `ant_network` antplus) or bluetooth_low_energy (with
  `ble_device_type` from the kind), manufacturer / product / serial / software and hardware
  version where the sensor told us (ANT+ common pages 0x50 / 0x51; BLE device information,
  manufacturer names mapped to FIT ids for a fixed list of brands), `product_name` (BLE model,
  else the sensor's name), `battery_level` %, `battery_voltage` and `battery_status` (ANT+).
- An AXS groupset adds one `device_info` per component battery (rear / front derailleur,
  shifters) with its own volts and status; the groupset entry carries the lowest %.
- Gear changes from the ANT+ shift handler (AXS, Di2) are `event` messages 42
  `front_gear_change` / 43 `rear_gear_change`, event type marker, with `data` packed as FIT's
  `gear_change_data` (rear gear number, rear teeth, front gear number, front teeth, one byte
  each; 0 = unknown), buffered like records (no fsync per shift).

## Consequences

- Sensors that connect during the ride appear only in the end set; a sensor lost before the
  end appears only in the start set. Garmin does the same with start / end snapshots.
- Teeth are 0 until the rider picks the chainrings and cassette (decision
  261228-003832-18); fitdecode then shows gear numbers with teeth 0.
- Validated with fitdecode 0.11 (CRC checked, component expansion of `gear_change_data`,
  sub-field names `antplus_device_type` / `ble_device_type`); not yet checked in Garmin
  Connect or Strava uploads.
