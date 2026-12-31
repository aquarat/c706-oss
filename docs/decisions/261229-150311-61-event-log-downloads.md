# Event log downloads: Wi-Fi web app, link protocol logs.get name, bring-up pull

- Status: accepted
- Decided by: agent (field-log session)
- Date: 2026-12-29

## Context

The event log ([261229-150311-60](261229-150311-60-persistent-event-log.md)) is only useful if
the owner can get it after a ride without a cable and a host tool.

## Decision

- Wi-Fi web app, Device tab: "Event log" (and "Event log, previous file" when `events.1.log`
  exists) with Download buttons; `GET /api/logs/events.log` and `/api/logs/events.1.log`
  (attachment, `c706-<dev>-events.log`), `events_log` sizes in `/api/info`. The buffered
  lines are written before the download and the file is not rotated while it is sent.
- Link protocol: `logs.get` takes an optional `name`: `"crash"` (default, unchanged),
  `"events"`, `"events.1"`; the file is streamed with its size and CRC-32 taken when the
  request arrives; new `feat` tag `events`. Additive, `proto` stays 0; vectors regenerated.
- `tools/bringup.py pull` already copies `c706/logs`, so it brings the event log with it.

## Why

The Wi-Fi web app needs no app and is how the owner already fetches the crash and power logs.
`name` on `logs.get` reuses its transfer, resume and CRC rules instead of a new op; the
`feat` tag tells a client whether the device knows the field (an older device ignores it and
sends the crash log).

## Consequences

The iOS app does not fetch the event log yet. docs/design/wifi-admin.md and
docs/design/link-protocol.md (3.6, change log) describe the requests.
