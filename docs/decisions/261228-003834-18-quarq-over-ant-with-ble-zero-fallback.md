# Quarq power meters over ANT+; BLE zero offset only as a fallback

- Status: accepted
- Decided by: agent (SRAM AXS / Quarq implementation session)
- Date: 2026-12-28

## Context

Quarq meters (DZero, DFour, AXS spiders) broadcast ANT+ bike power and BLE Cycling Power.
SRAM recommends adding the meter to a bike computer as an ANT+ sensor; BLE allows one
connection, which the AXS app or a phone may hold. The zero offset is page 0x01 on ANT+
(0xAA request, 0xAC / 0xAF answer with an int16 offset in 1/32 Nm) and the CPS control point
0x0C on BLE, which no public source confirms Quarq implements.

## Decision

- Pair Quarq as an ANT+ power meter by default (the existing decoder: 0x10 over 0x12, balance).
- Add ANT+ calibration to the power decoder (manual zero, auto-zero on / off, the 0x12
  auto-zero support answer) and a "Power meter" screen to zero and show the offset.
- For a meter paired over BLE, the same screen zeroes it through the sensor manager and the
  BLE agent's CPS client (control point 0x0C; `c706.ble.quarq.zero`).

## Consequences

- Several receivers (C706, AXS app, a phone) can listen to the meter at once.
- Whether head-unit auto-zero commands change Quarq's MagicZero is unknown; the toggle only
  appears when the meter answers with auto-zero support.
