# One BLE link reserved for the phone

- Status: accepted
- Decided by: agent (phone link builder session)
- Date: 2026-12-28

## Context

NimBLE has 8 links (261228-002415-17), shared by sensor links (the C706 as central) and the
phone link (the C706 as peripheral). If sensors took all 8, the phone could not connect.

## Decision

Once the phone link is set up, `Central.reserve = 1`: `connect()` refuses (ENOMEM) a sensor
link that would take the last free link while no phone is connected. A connected phone uses
its own link and holds no reservation. One phone link at a time; a second central is
disconnected.

## Why

Seven sensor links cover the owner's set (HR, power, speed / cadence, two AXS, a second meter
or radar) with one spare; music and the companion link should never depend on how many
sensors happen to be around.

## Consequences

The sensor manager sees ENOMEM for an eighth sensor and backs off as for any failed connect.
