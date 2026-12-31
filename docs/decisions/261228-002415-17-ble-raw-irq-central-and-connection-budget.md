# BLE through MicroPython's raw `bluetooth` IRQ API (not aioble); 8 connections

- Status: accepted
- Decided by: agent (BLE builder session)
- Date: 2026-12-28

## Context

The owner's primary sensors are BLE (heart rate, Quarq power meters, SRAM AXS). The C706 has
to be a BLE central for several sensors at once and later a peripheral for the iPhone (AMS /
ANCS, companion app). The rowing computer used aioble on NimBLE and recorded its traps
(the author's unpublished notes on that project): one GAP procedure at a time, GATT registration
failing (EBUSY) while a scan or connection is live, ENOMEM from the mbuf pool, 20-byte write
buffers, no connection-parameter update.

## Decision

1. `hal.ble` is `c706.ble.central.Central`, written directly on the `bluetooth.BLE` IRQ API.
   One IRQ handler copies events into one bounded queue; a pump task runs all callbacks in
   asyncio context. Scans are shared by owners and paused for every connect (one GAP lock);
   discoveries are serialised across links; ENOMEM / EBUSY / EALREADY from the stack are
   retried for 2 s; service registration is refused after the first central activity; bond
   keys are stored by us on the eMMC.
2. The simulator emulates the `bluetooth.BLE` object (sim/ble_emu.py), not `hal.ble`, so the
   device's own Central runs in the simulator and in tests.
3. `CONFIG_BT_NIMBLE_MAX_CONNECTIONS=8` (HR, power, speed/cadence, two AXS links, a second
   meter or radar, the phone, one spare), `CONFIG_BT_CTRL_BLE_MAX_ACT=10` (8 links + scan +
   advertising), `CONFIG_BT_NIMBLE_GATT_MAX_PROCS=8`, `CONFIG_BT_NIMBLE_MSYS_1_BLOCK_COUNT=24`.

## Why

- aioble keeps a one-deep deque per characteristic and drops all but the newest
  notification; RR intervals and control-point indications must not be dropped.
- aioble owns the single IRQ handler, so the phone layer would have to use aioble too; with
  our own dispatcher the central and peripheral roles share one handler and one queue, and the
  phone link gets the same GATT client calls on its incoming connection (AMS/ANCS).
- MicroPython 1.29's NimBLE binding keeps one pending characteristic result globally: two
  links discovering at once corrupt each other. aioble does not guard this.
- The IDF limits NimBLE to 9 links on the ESP32-S3; 8 leaves one, and the controller's 10
  activities cover 8 links plus scanning and advertising. The esp32 port uses the IDF's NimBLE
  (`MICROPY_BLUETOOTH_NIMBLE_BINDINGS_ONLY`), whose `esp_nimble_cfg.h` reads
  `CONFIG_NIMBLE_MAX_CONNECTIONS`, an alias the IDF defines for the BT_ name, so the setting
  takes effect (checked in the generated sdkconfig.h; not yet on a device).

## Consequences

- aioble stays frozen in the image (other code may use it) but must not be imported while
  `hal.ble` is active: it would replace the IRQ handler.
- Extra internal RAM, estimated (not measured): 4 more controller activities x 828 B, 12 more
  mbufs x ~280 B, NimBLE per-link state ~0.5 KB x 4, about 8 to 10 KB in total. Measure with
  `esp32.idf_heap_info` before and after `ble.active(True)` on the device.
- Long writes, connection parameter updates after connecting and the RSSI of a live link are
  not available (not in the 1.29 binding); a small C binding could add them later.
