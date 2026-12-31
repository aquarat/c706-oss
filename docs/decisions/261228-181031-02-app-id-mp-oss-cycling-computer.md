# iOS App ID uk.co.aquarat.mp-oss-cycling-computer

- Status: accepted
- Decided by: owner (2026-12-28)
- Date: 2026-12-28

## Decision

The companion app's bundle identifier is `uk.co.aquarat.mp-oss-cycling-computer`, replacing
`uk.co.aquarat.c706` from 261228-133312-34, so the ID is not tied to one device model. The
derived identifiers follow it: the background upload task (`.upload`), the CoreBluetooth
restore identifier (`.central`), the Keychain service and URL type name (`.strava`).

## Consequences

- The owner registers this App ID, not the old one; nothing was registered under the old ID.
- Unchanged: the Xcode target and scheme `C706`, the display name `C706`, and the Strava
  redirect `c706://localhost/strava` (the URL scheme is separate from the bundle ID; changing
  it would also change the redirect allowed in the Strava API settings).
