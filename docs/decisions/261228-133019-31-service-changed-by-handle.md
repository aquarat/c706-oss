# Service Changed: indicate on NimBLE's characteristic by computed handle, once per bonded phone

- Status: accepted
- Decided by: agent (phone link builder session)
- Date: 2026-12-28

## Context

iOS caches the GATT table of bonded accessories. When firmware changes our table, iOS keeps
stale handles unless it receives a Service Changed indication. NimBLE has the characteristic
(in its GATT service) and `ble_svc_gatt_changed()`, but MicroPython 1.29 exposes neither, and
it does not persist CCCDs. GATT caching (Database Hash) is off in this build.

## Decision

- MicroPython's `gatts_indicate(conn, handle, data)` sends to any attribute handle, so the
  C706 indicates `01 00 FF FF` on NimBLE's Service Changed value handle itself. That handle is
  the first value handle of our first registered service minus 8 (GATT service: declaration,
  Service Changed declaration, value and CCCD, Server and Client Supported Features), or 8 when
  we register no service; from the IDF v5.4.2 NimBLE sources and sdkconfig.h.
- A signature of our table (FNV-1a over UUIDs, flags, sizes, order) is stored with the bonds.
  When it differs at start, every bonded phone goes on a pending list and gets the indication
  once, on its next encrypted connection.

## Why

It is the only way to send Service Changed without a C change to the binding. Sending once
per change, not on every connection, avoids iOS re-discovering each time.

## Consequences

- If the stack's layout differs (another IDF config), `c706.ble.peripheral` logs that the
  handles were mapped; the computed handle follows the real first handle, so it stays right
  as long as NimBLE's GATT service keeps its size. A small C binding for
  `ble_svc_gatt_changed()` would remove that assumption.
- Untested on hardware: whether iOS acts on it.
