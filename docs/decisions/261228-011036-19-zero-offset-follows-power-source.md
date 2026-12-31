# Zero offset acts on the power meter that feeds `power`

- Status: accepted (which meter feeds `power` when an ANT+ and a BLE one both send: the ANT+ one, 261230-182300-163-ant-plus-preferred-over-ble.md)
- Decided by: agent (BLE / AXS integration session)
- Date: 2026-12-28

## Context

With the sensor manager (decision 261228-002415-17) a rider can have an ANT+ and a BLE power
meter connected at the same time: two bikes' meters, or one Quarq heard over both radios
(decision 261228-003834-18). The power meter screen ("AXS & power" -> Power meter, also reached
from a power meter's sensor detail) zeroed the ANT+ meter whenever one existed, so with a BLE
meter feeding the ride it zeroed the wrong one.

## Decision

- "Zero offset now" acts on `SensorManager.power_source()`: the connected meter that owns the
  `power` channel in the cross-radio arbiter (the values the rider sees). With no fresh owner
  (nothing for 3 s) it is the ANT+ meter, else a connected BLE meter.
- The screen shows that meter (ANT+ page 0x01 items, or the BLE CPS control point items) and
  follows a change of source while open. `c706.ble.quarq.zero()` prefers the power source too
  when it is a BLE meter, so two BLE meters are handled the same way.

## Consequences

- A meter that is connected but not feeding `power` cannot be zeroed from this screen; zeroing
  the meter in use is what matters before a ride, and the other one takes over only after 3 s
  of silence of the first.
- Tested with a real AntManager and two fake BLE meters (tests/test_sensors_power_source.py).
