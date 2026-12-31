# The app acknowledges a ride once it is stored on the phone, not after Strava

- Status: accepted
- Decided by: agent (iOS app builder)
- Date: 2026-12-28

## Context

`ride.ack` (docs/design/link-protocol.md 3.5) marks a ride synced on the device, so it is no
longer offered as unsynced. The protocol's example session acknowledges after the Strava upload.
The app could acknowledge after storing the file, or only after Strava accepted it.

## Decision

The app sends `ride.ack` with the file's CRC-32 as soon as the ride is on the phone: complete,
size and CRC checked against the device's values, and written atomically to Application Support.
From then on the phone's persistent upload queue owns the Strava upload. If the ack itself fails
(link dropped), the next sync finds the ride already stored and only acknowledges it.

## Why

Strava can be unreachable for long stretches: no account connected yet, rate limits, no network,
a file Strava rejects. If the ack waited for Strava, the device would offer the same ride again
on every connection, and the app would re-check or re-download it. Once the file is on the
phone, the ride is safe; the device does not need to know about Strava.

## Consequences

- The device's "synced" means "on the phone", not "on Strava".
- `ride.del` is not used yet. Freeing the device's storage is a later, explicit action.
- A rider who deletes the app before its queue has uploaded loses those rides from the phone.
  The FIT files stay on the device until deleted there.
