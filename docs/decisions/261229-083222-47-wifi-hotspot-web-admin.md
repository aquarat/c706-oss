# Wi-Fi hotspot with a web app, only while its screen is up

- Status: accepted
- Decided by: agent (Wi-Fi admin session; the owner asked for the feature)
- Date: 2026-12-29

## Context

The owner: "A small web app via an admin hotspot sounds quite novel, and it's particularly
cool that it doesn't need an app per se." First use: load a route (GPX exported from Strava,
or a FIT course) from the iPhone's Files onto the C706. The native companion app
(261227-225652-01) is not on the phone yet; routes otherwise need a USB copy with a computer
(`tools/c706push.py`). The ESP32-S3 has Wi-Fi beside BLE.

## Decision

- The C706 runs a WPA2 access point and a web server on request, with a single-page web app
  for routes, rides, device state and logs (`src/c706/wifi/`, docs/design/wifi-admin.md).
- **Where:** Menu > Phone > Wi-Fi hotspot (phone management sits there with pairing), and a
  shortcut Menu > Routes > Upload from phone (Wi-Fi), since routes are the first use.
- **When it runs:** only while its screen is up. Opening the screen starts it, leaving it
  (A, B, back arrow, swipe, UI restart) stops it; the screen has no menu timeout. It stops by
  itself after 10 minutes without an HTTP request or key press (not while a transfer or a
  route conversion runs) and closes its screen with a banner saying why.
- **Rides:** allowed with no ride; while paused or auto-paused it asks first; refused while a
  ride runs ("Pause the ride first"); a ride that starts moving again stops it.
- **Stopping** turns the radio off (`esp_wifi_stop()` through `WLAN.active(False)`).
- **Credentials:** SSID `C706-XXXX` from the AP's MAC; a new 12-character password (60 bits)
  and API token at every start, never logged; WPA2 only, no open mode; at most 2 stations.
  Shown as text and as a Wi-Fi QR code, with a second QR code for the address.

## Why

- No app to install or maintain, and it works today; the same API can serve a computer.
- Tying the access point to a visible screen means it never runs unnoticed: no radio power
  spent and no network offered while riding or in a pocket.
- Paused, not running: a café stop is when a rider loads a new route; while moving the
  rider needs the ride pages, and the hotspot screen would hide them. Asking first keeps a
  paused ride from being forgotten behind the screen.
- 10 minutes is long enough to export a route on the phone and come back, short enough not
  to drain the battery when forgotten.
- A per-session password avoids a stored secret and leaves nothing to leak from an old
  session; the QR code makes the long password painless.

## Consequences

- BLE (sensors, the phone link) shares the radio with Wi-Fi while the hotspot runs
  (software coexistence, 261229-083225-47); acceptable at a stop.
- The phone has no internet over Wi-Fi while joined (261229-083223-47).
- Untested on the C706 and an iPhone; the checklist is in docs/hardware/bring-up.md.
