# Phone advertising: silent without a bond, solicitations take turns, Apple's intervals

- Status: accepted
- Decided by: agent (phone link builder session)
- Date: 2026-12-28

## Context

iOS lists accessories in Settings > Bluetooth that solicit ANCS or AMS; the companion app
scans for its own service UUID. These are three 128-bit UUIDs (18 bytes each as AD
structures), and a legacy advertisement and scan response hold 31 bytes each, so at most two
fit, one per packet. MicroPython 1.29's binding has no extended advertising here.

## Decision

- No bond and no pairing window: no advertising.
- Pairing window: 20 ms, alternating every 2 s between (ANCS solicitation in the
  advertisement, AMS solicitation in the scan response) and (companion service in the
  advertisement, AMS solicitation in the response); flags, appearance "cycling computer" and
  the name "C706" fill the rest.
- Bonded phone not connected: companion service + AMS solicitation, 20 ms for 30 s after start
  or a lost link, then 417.5 ms. NimBLE stops advertising when the phone connects.

## Why

Advertising nobody can use costs radio time beside the sensor scans. 20 ms and 417.5 ms are in
Apple's accessory design guidelines (fast discovery, then a listed slow interval). Alternating
shows each UUID to a scanning iPhone within seconds.

## Consequences

Untested on hardware: that iOS lists the C706 with these payloads, and the reconnection time
at 417.5 ms.
