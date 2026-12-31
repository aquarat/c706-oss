# Wi-Fi hotspot and web app

The C706 starts its own Wi-Fi network on request and serves a small web app, so an iPhone (or
any phone or computer) manages it from the browser with no app installed: load routes (GPX
from Strava, FIT courses) from Files, download recorded rides as FIT files for Strava, delete
both, see the device's state and fetch its logs. Decisions: 261229-083222-47 (the hotspot and
when it runs), 261229-083223-47 (keeping the phone on the network), 261229-083224-47 (uploads
and the session token), 261229-083225-47 (firmware settings and radio off), 261229-083226-47
(the QR codes and the page in flash).

Status: built and tested in the simulator, on CPython and under the MicroPython unix port;
**untested on the C706** (the owner's checklist is in `docs/hardware/bring-up.md`, "Owner
checks in person").

## Using it

1. On the C706: Menu > Phone > Wi-Fi hotspot (also Menu > Routes > Upload from phone (Wi-Fi)).
   The screen shows two QR codes, the network name (`C706-XXXX`), a password made for this
   session and the address `http://192.168.4.1/`.
2. On the iPhone: point the Camera at code 1 and tap "Join network" (or type the password in
   Settings > Wi-Fi), then point it at code 2 (or type the address in Safari).
3. In the page: Routes > Choose GPX or FIT files (several at once). Each file shows a progress
   bar while it is sent; the C706 then converts it as it does a file copied over USB, and it
   appears in the list with its distance and ascent. Rides > Download saves a FIT file to Files
   (Downloads). Device shows firmware, battery, storage, map and elevation packs, A-GNSS and
   the logs (crash and fault log, power log, event log).
4. Key A (or the back arrow) on the C706, or "Stop hotspot" in the page, ends it. It also ends
   by itself after 10 minutes without use, and when a paused ride moves again.

While joined, the phone has no internet over Wi-Fi (export the GPX from Strava first).

## Pieces

| piece | file |
|---|---|
| service: credentials, start/stop, idle and ride rules | `src/c706/wifi/hotspot.py` |
| screen and the menu action | `src/c706/wifi/screen.py` |
| HTTP/1.1 server (asyncio streams) | `src/c706/wifi/http.py` |
| the web app's routes | `src/c706/wifi/api.py` |
| DNS responder | `src/c706/wifi/dns.py` |
| the page (gzip, generated) | `src/c706/wifi/page.py` from `assets/www/index.html` by `tools/mkpage.py` |
| QR encoder | `src/c706/ui/qr.py` |
| receiving a route file over the hotspot | `src/c706/route/upload.py` |
| access point (`hal.net`; its station half is the map installer's, [map-install.md](map-install.md)) | `src/c706/hal/net.py` (C706), `sim/hal_sim.py` `SimNet` |
| tests | `tests/test_wifi_*.py`, `tests/mpy/test_wifi_flow.py`, goldens `tests/golden/ui/wifi_*.png`, `tests/fixtures/qr/` |

Hooks in shared files: `phone/menu.py` and `ui/route_menu.py` (the entries), `app.py`
(`_menu_timeout` skips a screen with `keep_open`), `power.py` (`keep_awake()`), `route/nav.py`
(the import queue and `failed`), `link/engine.py` (`abort_ride()`), `ui/theme.py` (`qr_dark`,
`qr_light`), `hal/device.py` (`hal.net`), `sim/run.py` (`--wifi-port`).

## When it runs (decision 261229-083222-47)

- **Only while its screen is up.** Opening the screen starts the hotspot; leaving it (A, B,
  the back arrow, a swipe right, a UI restart that closes menus) stops it. The screen has no
  menu timeout. When the hotspot stops by itself the screen closes with a banner saying why.
- **Rides:** with no ride it starts at once. While a ride is paused or auto-paused it asks
  first ("The ride stays paused. The hotspot stops when it moves again."); while a ride runs
  it is refused ("Pause the ride first"). If the ride goes back to running, the hotspot stops:
  a café stop can load a route, riding off ends it.
- **Idle stop:** 10 minutes (`IDLE_MIN`) without an HTTP request the hotspot serves (one
  refused for its Host or its token does not count: external review 261230 finding 31a) or
  a key press on the screen;
  never while a file is being received or sent or a route converts. The screen counts the last
  two minutes down. A request also restarts the power policy's auto power-off timer
  (`PowerPolicy.keep_awake()`, which does not wake the backlight).
- **Stopping** closes the web server and its connections, the DNS responder, then the access
  point; with no station interface active that is `esp_wifi_stop()`: radio and PHY off. The
  password and token are forgotten.

## Credentials and security

- SSID `C706-XXXX`: the last two bytes of the AP's MAC address, so it is stable per unit.
- WPA2-PSK only; there is no open mode. The password is new at every start: 12 characters from
  `abcdefghijkmnpqrstuvwxyz23456789` (no l, o, 0, 1) from `os.urandom` (the ESP32's hardware RNG,
  random while the radio runs), shown as `xxxx-xxxx-xxxx` (60 bits). The SSID, password and
  WPA2 are configured in one `config()` call before the interface goes active, so the AP never
  runs open with defaults.
- At most 2 stations (`MAX_CLIENTS`).
- The password and the token are never logged. The crash log gets "hotspot on (SSID), heap
  before -> after" and "hotspot off (reason)".
- The API (decision 261229-083224-47) needs the session token on every `/api/` request but
  `/api/session`: header `X-C706-Token`, or `?t=` for links the browser downloads. The page
  reads the token from `/api/session`. Another site in another tab cannot read that answer
  (same-origin policy, no CORS headers) and cannot add the header without a CORS preflight,
  which is refused. Requests must name the C706 in `Host` (`192.168.4.1`, or `127.0.0.1` /
  `localhost` in the simulator), which also shuts out DNS rebinding. HTTP Basic auth adds
  nothing over WPA2 with a per-session password.

## Keeping the phone on the network (decision 261229-083223-47)

An iPhone that joins a network checks for internet by fetching
`http://captive.apple.com/hotspot-detect.html`. If the check fails it marks the network "No
Internet Connection" and, with a known network that has internet in range (home Wi-Fi), may
move to it within a minute; if the check returns something other than Apple's "Success" page it
opens the captive-portal sheet, a limited browser (no downloads to Files; Cancel may leave the
network). Neither suits a file manager.

So the C706 answers the check as the internet would. The access point's DHCP server gives the
C706 itself as DNS server (`CONFIG_LWIP_DHCPS_ADD_DNS`, IDF default). `wifi/dns.py` answers
the connectivity-check names of iOS/macOS (`captive.apple.com`, `www.apple.com`, the old
`www.appleiphonecell.com` family), Android (`connectivitycheck.gstatic.com`, ...) and Windows
with `192.168.4.1`, and every other name with NXDOMAIN and no SOA (not cached), so apps fail at
once instead of waiting. The web server answers `/hotspot-detect.html` and `*/success.html`
with `<HTML><HEAD><TITLE>Success</TITLE></HEAD><BODY>Success</BODY></HTML>`, `/generate_204`
with 204, `/connecttest.txt` and `/ncsi.txt` with Microsoft's texts, for any Host. The phone
then believes it is online, stays joined, opens no sheet, and Safari works normally (downloads
included). The cost: while joined, the phone has no internet over Wi-Fi.

Untested on an iPhone (iOS 26 reportedly changed how the portal sheet appears; the success
answer is the path that avoids the sheet). If iOS still leaves the network, the fallback is to
drop the DNS answers (the phone then shows "No Internet Connection" but keeps a manually
joined network unless a known one is in range).

## HTTP server (`wifi/http.py`)

asyncio streams, the same code on MicroPython and CPython. HTTP/1.1 with keep-alive (Safari
reuses connections); a connection closes on `Connection: close`, after 15 s idle, or after an
error. Limits: request line plus headers 8 KB and 40 lines (431), bodies only with
`Content-Length` (chunked: 411), `Expect: 100-continue` honoured, at most 6 connections (the 7th
gets 503 after its head is read, so the client sees it), 10 s for a head, 30 s per body read or
write. A body the handler did not read is drained when under 64 KB, otherwise the connection
closes. A handler exception answers 500 and closes the connection; the server goes on.
Responses carry `Cache-Control: no-store`. Downloads stream from the file in 4 KB pieces
through one reused buffer.

## API (`wifi/api.py`)

| request | answer |
|---|---|
| `GET /` | the page, `Content-Encoding: gzip` |
| `GET /api/session` | `{"token", "ssid", "fw", "max_mb"}` (no token needed) |
| `GET /api/info` | `fw, board, dev, bat, free_kb, rec, time, storage, maps[{name, kb, title (the region name from the pack, when readable)}], dem[{name, kb}], map_data[{text, licence, url}], dem_data (with elevation packs), epo{file, kb, state, expires}, log{records, boots, cause, store}, power_log, events_log [bytes of events.log, of events.1.log], sensor_log [bytes of sensors.slg, sensors.1.slg, .2, .3], hotspot{ssid, clients, idle_left_s}` |
| `GET /api/routes` | `routes[{id, name, distance, ascent, climbs, elevation, src, created, active}], importing{name, pct}, queued[], failed[{name, error}], units` |
| `PUT /api/routes?name=F` | body: the raw file. 201 `{"name", "import": true}`; 415 not GPX/FIT, 413 over 16 MB, 507 not enough space, 411 without a length |
| `DELETE /api/routes/<id>` | removes the `.c7r` and its source (`nav.delete`) |
| `POST /api/routes/<id>/load`, `POST /api/routes/unload` | navigate this route / stop (`nav.load`, `nav.unload`) |
| `GET /api/rides` | `rides[]` (the link protocol's ride rows: id, start, dur, dist, size, synced, and `type`, the ride type key, when the file has one; plus each ride's summary figures from the ride history: moving, timer, ascent, speed_avg, power_avg, np, hr_avg, kcal, laps, route, partial), `rec`, `totals[{key: week\|month\|year\|all, rides, dist, moving, ascent}]`, `bad[{name, size}]` (unreadable parts), `units` (decision 261229-165631-77; rides without a summary are worked out first, up to 5 s) |
| `GET /api/rides/<id>.fit` | the FIT file, `application/vnd.ant.fit`, attachment |
| `GET /api/rides/<name>.fit.bad`, `DELETE /api/rides/<name>.fit.bad` | a ride file the repair could not read, or the damaged original of a ride it read in part (decisions 261230-135000-142, 261230-164500-154): download as `application/octet-stream`, or delete. Only names that `GET /api/rides` lists in `bad[{name, size}]`; the page shows them under "Unreadable parts" when there are any |
| `DELETE /api/rides/<id>[?force=1]` | 409 `not synced` without force for a ride no phone or tool acknowledged; aborts a link transfer of it |
| `GET /api/logs/crash.txt`, `/api/logs/power.csv` | the crash and fault log (as `logs.get`), the power log |
| `GET /api/logs/events.log`, `/api/logs/events.1.log` | the event log and the file before it ([diag.md](diag.md) "Event log"); the buffered lines are written first, and the file is not rotated while it is sent; 404 when there is none |
| `GET /api/logs/sensors.slg`, `/api/logs/sensors.1.slg` .. `sensors.3.slg` | the sensor debug log, newest first ([diag.md](diag.md) "Sensor debug log", decision 261229-165547-81), `application/octet-stream`; buffered records are written before `sensors.slg` is sent, no file is rotated while one is sent; 404 when there is none |
| `GET /api/pois` | the rider's POIs: `{"version": 1, "pois": [{lat, lon, name, kind, id?}]}` (`c706/pois.json`; [map-labels.md](map-labels.md)) |
| `PUT /api/pois` | body: such a document (at most 64 KB) replacing the list; 200 `{"count"}` after validation (bad entries dropped, at most 500), 400 not a version-1 document, 413 too large, 409 without storage; the map shows them at once |
| `POST /api/stop` | stops the hotspot half a second later |

Errors are `{"error": text}` with the status. Ride operations go through the link engine's
`RideStore` (`engine_for(app).store()`: the same index and synced flags as the phone link);
logs through the link's `log_bytes()`; device facts through its `AppDevice`.

**Uploads** (decision 261229-083224-47): the page sends each file with `XMLHttpRequest` as the
raw request body (`PUT`, name in the query), which gives an upload progress bar and needs no
multipart parsing. `c706.route.upload` checks the name (`route.store.source_name`, the link's
rule: folders stripped, ASCII letters, digits, space and `-_.()` kept, `.gpx` or `.fit`), the
size (16 MB at most, 1 MB left free) and writes the body in 4 KB pieces to a partial file of
the upload's own, `c706/routes/<name>.<n>.part` (two uploads of one name at once do not share
one: external review 261230 finding 31c). `app.nav.start_import_file(path, name)` puts the
finished file in the one import queue, which moves it into place at its turn (so it is never
renamed over a file a conversion is reading; an earlier source of that name waits as
`<name>.keep` until the new one has converted). The queue is the one that USB copies and link uploads use too (`routes.md`, "One
import queue", decision 261229-092757-59): converted in a thread on the C706, one file at a
time, "Route loaded" when done; a file that does not convert is removed and its reason kept in
`nav.failed` for the page. A cut connection removes the partial file. A finished upload that
a power cut catches before the queue moved it is lost (as a link upload's file is): the next
upload of that name removes partial files left by an earlier start.

```
up = upload.begin(root, name, size, free)   # UploadError (args: text, "name"|"type"|"size"|"space"|"storage")
up.write(data); name = up.commit()          # or up.abort()
app.nav.start_import_file(up.path, name)
```

## The page (`assets/www/index.html`)

One HTML file with inline CSS and JS, no external resources: 16.9 KB, 6.4 KB gzip (15.7 KB before the event log rows, 16.1 KB before the ride summaries and the sensor debug log rows). Mobile-first,
light and dark (`prefers-color-scheme`), three tabs (Routes, Rides, Device). The Rides tab
shows the totals (this week, month, year, all rides) above the list, and per ride distance,
moving time, ascent, average power (or HR), size, the synced tag and the route; the ride's
type as a tag after the date (Road, Gravel, Mountain bike, E-bike, E-mountain bike, Indoor;
[ebike.md](ebike.md)). The Device tab
shows the map data notice under "Map packs" ("Map data": the packs' attribution and licence
from `map_data`, read from each pack's metadata through `maps.catalog.notices()`, with a link
to the copyright page) and, with elevation packs, "Elevation data" with the full Copernicus
statement (decision 261229-150617-64: the notice is not drawn on the map). The file chooser
has no `accept` filter (iOS greys out GPX files under some filters); names are checked in the
page and on the device. Polling only while something is in progress (uploads, imports), so an
open page does not hold the hotspot up forever. After a restart of the hotspot the old token
is refused and the page says to reload. `tools/mkpage.py` writes `src/c706/wifi/page.py` (the
gzip bytes as a literal, frozen in flash, served as they are); `tests/test_wifi_parts.py`
fails when the two differ.

## The screen

Two QR codes side by side (each in a 150 px box, 2-module quiet zone, black on white in both
themes): `WIFI:T:WPA;S:<ssid>;P:<password>;;` (version 3-M), which the iPhone Camera offers to
join, and the address (version 2-M). Below: network, password, address, the phones joined
(`hal.net.ap_clients()`, polled once a second), what is happening ("Receiving x.gpx 45 %",
"Converting x.gpx 30 %", "Sending ....fit", the last action; each request keeps its own
transfer record and the screen shows the one started last, so a download that ends beside an
upload no longer fails the upload: external review 261230 finding 31b) and the idle stop. The status
lines redraw only when they change (checked every 500 ms); frames between allocate nothing
(`tests/test_wifi_mpy.py`). Goldens: `tests/golden/ui/wifi_hotspot_{day,night,countdown,failed}.png`.

The QR encoder (decision 261229-083226-47) is byte mode, versions 1-10, levels L/M/Q/H, mask
by penalty; it matches Nayuki's qrcodegen module for module for fixed masks
(`tests/fixtures/qr/reference.json`), and OpenCV decodes the codes rendered in the goldens.

## Firmware (decision 261229-083225-47)

MicroPython's esp32 port already builds `network.WLAN` and the IDF Wi-Fi driver into our
image, with software coexistence on (`CONFIG_ESP_COEX_SW_COEXIST_ENABLE`, BLE and Wi-Fi time
share the radio). `sdkconfig.board` now states coexistence, puts Wi-Fi and lwIP buffers in
PSRAM where the driver allows (`CONFIG_SPIRAM_TRY_ALLOCATE_WIFI_LWIP`) and raises
`CONFIG_LWIP_MAX_SOCKETS` from 10 to 16. Since decision 261230-204800-168 (map downloads)
every TCP connection has a receive window of 46,080 bytes instead of 5,760, the hotspot's
too: an upload from the phone may hold that much in PSRAM per connection. Untested with the
hotspot.

Measured on the build (2026-12-29, `esp_idf_size` on the map files; the decision record has
the numbers of a build a few edits earlier):

| | before (ba8f568) | after (a07adeb) | change |
|---|---|---|---|
| image | 2,859,856 B | 2,896,896 B | +37,040 B (frozen Python and the 5.9 KB page) |
| static internal RAM (D/IRAM) | 173,015 B | 173,691 B | +676 B (`.bss` +360: six more lwIP sockets; IRAM text +316) |
| Wi-Fi in the image already | | | net80211 141 KB, lwIP 118 KB, wpa_supplicant 61 KB, pp 60 KB, coexist 5 KB of flash; about 15 KB of static RAM (net80211 8.7 KB, pp 3.8 KB, wpa 1.3 KB) |

Run-time RAM of the access point (driver task, RX/TX buffers, lwIP) is not measured: it shows
only on silicon. The hotspot records `c7rt.heap()` (internal free and largest block, PSRAM
free and largest) before the first `network.WLAN()` and after the server started in the crash
log ("wifi: hotspot on ..."): download the log from the Device tab after the first start.
Espressif quotes tens of KB for the Wi-Fi driver; most of the buffers go to PSRAM with the
setting above. The driver's memory stays allocated after the hotspot stops: MicroPython has no
`esp_wifi_deinit()`; adding one through `c706sys` would leave MicroPython's own "initialised"
flag stale, so a reset frees it.

QEMU has no Wi-Fi: `c706.hal.net` imports and builds `WlanAp()` without touching the radio
(the QEMU self-check's `wifi` step checks this); `ap_start()` never returns there (tried
2026-12-29), so the self-check does not start it. On the C706, `ap_start()` blocks the loop
only while the driver starts (`active(True)` waits for the AP-started event); a driver that
never started would stop UI frames and the task watchdog would reset the unit, with the crash
log saying so.

## Simulator

`SimHal.net` is a `SimNet` on loopback: `python -m sim.run` serves the web app on
`127.0.0.1:8706` (`--wifi-port`) once the hotspot is started from the menu; `--host 0.0.0.0`
lets a phone on the LAN open it (development only: the Host check then accepts any name). No
DNS responder in the simulator.

## Tests

- `tests/test_wifi_hotspot.py`: real HTTP against the hotspot of the app on a loop in a thread:
  page and gzip, token and Host rules, probes, info (with the map and elevation data notices
  from the packs), two GPX uploads converted one after the
  other, navigate/unload/delete, refused and cut uploads (the partial file goes), no space,
  rides list (with the summary figures and totals)/download/delete with and without force,
  a ride being recorded, logs and the event
  log download (buffered lines included, sizes in info), keep-alive,
  malformed and oversized heads, the connection limit, stop from the phone, idle stop (not
  while busy), auto-off timer, ride moving, phones joined.
- `tests/test_wifi_parts.py`: QR against the reference, DNS answers and a responder over UDP,
  upload names and refusals, the page module current, `WlanAp` over a stand-in `network`
  module (configured before active, WPA2, stop).
- `tests/test_wifi_screen.py`: goldens, menu entries, ride rules, the hotspot only while the
  screen is up, the screen closing when the hotspot stops itself, no menu timeout.
- `tests/test_wifi_sim.py`: the whole simulator: a recorded ride, the menu, a client thread
  doing what Safari does.
- `tests/test_wifi_mpy.py` and `tests/mpy/test_wifi_flow.py`: the same flows under the
  MicroPython unix port; the screen's pixels equal CPython's.

## Not done

- Tested on the C706 and an iPhone: everything above is untested on hardware.
- Map and elevation pack uploads through the page (they are 10-100 MB; the 16 MB limit and
  the routes folder are for routes), EPO upload, settings and page editing in the browser.
- Station mode is built (2026-12-30, [map-install.md](map-install.md)): the map installer
  joins a saved network through the same `hal.net`. The station and the access point never
  run together (decision 261230-132500-133): `ap_start()` raises while the station is on, and
  the hotspot then shows "Wi-Fi did not start: Wi-Fi is joined to a network". Both are menu
  screens, so it takes leaving one to open the other.
- mDNS name (`c706.local`): MicroPython's responder would need the hostname set; the IP and
  the QR code are enough for now.
