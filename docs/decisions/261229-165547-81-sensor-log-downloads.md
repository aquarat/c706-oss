# Sensor debug log downloads: Wi-Fi web app and bring-up pull; no link protocol name yet

- Status: accepted
- Decided by: agent (sensor-log session)
- Date: 2026-12-29

## Context

The sensor debug log ([261229-165547-79](261229-165547-79-sensor-debug-log.md)) is up to four
4 MB binary files in `c706/logs`. The owner fetches logs from the Wi-Fi web app.

## Decision

- Wi-Fi web app, Device tab: "Sensor debug log" (and "Sensor debug log, file 2 .. 4" for the
  older files) with Download buttons when a file exists; `GET /api/logs/sensors.slg` and
  `/api/logs/sensors.1.slg` .. `sensors.3.slg` (`application/octet-stream`, attachment
  `c706-<dev>-sensors.slg`); `sensor_log` (bytes of each of the four) in `/api/info`. The
  buffered records are written before a download of `sensors.slg` and no file is rotated while
  one is sent.
- `tools/bringup.py pull` already copies `c706/logs`, so it brings the files over USB.
- The link protocol's `logs.get` gets no `name` for it for now.

## Why

The web app needs no app or cable and already serves the other logs. A 16 MB transfer over the
BLE link would take minutes and the iOS app has no use for the file; the host tool reads the
files the browser saves.

## Consequences

The page grew by about 130 bytes (6.2 KB gzip). `tools/sensorlog.py` takes the downloaded
files in any order (or the pulled `c706/logs` directory) and reads them oldest first.
