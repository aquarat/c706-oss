# Station mode: never with the hotspot, saved networks in NVS, installing refused during a ride

- Status: accepted
- Decided by: agent (map installer session)
- Date: 2026-12-30

## Context

The map installer joins a Wi-Fi network (`docs/design/map-install.md`). Until now `hal.net`
could only be an access point for the hotspot. Internal RAM is the scarce memory: 89 KB free on
the first page, 66 KB with the map and a ride, and the hotspot takes about 39 KB (decision
261230-025824-108). Measured on the C706 (verified on hardware 2026-12-30, clean REPL,
`tools/net_bench.py`): creating `network.WLAN` (the driver's init) takes 34.7 KB of internal
RAM, switching the station interface on another 0.25 KB, a scan nothing that stays; switching
it off gives nothing back (MicroPython never calls `esp_wifi_deinit()`, decision
261229-083225-47). In the running app with the map page used (`tools/map_install_check.py`)
the station took 65.3 KB free down to 30.6 KB.

## Decision

- `hal.net` gains the station calls `sta_start`, `sta_scan`, `sta_connect`, `sta_status`,
  `sta_linked`, `sta_rssi`, `sta_ip`, `sta_stop` and `set_clock` (contract in
  `docs/design/architecture.md`); `c706.wifi.station.Station` is the service over them.
- **The station and the access point never run together.** `sta_start()` raises while the
  access point is on and `ap_start()` while the station is; the installer also refuses with
  "Stop the Wi-Fi hotspot first". Both are menu screens of one stack, so the rider cannot have
  both open either.
- **Saved networks** (name and password, at most six, newest first) are one JSON blob in the
  ESP32's NVS partition, namespace `c706wifi`, through the same `NvsKV` / `FileKV` classes as
  the BLE bonds (decision 261228-133018-31); a file under `hal.flash_root` in the simulator.
  A network is saved only after it was joined with an address. Passwords and network names are
  never logged; the crash log gets "station on, heap before -> after" and the signal strength.
  The same blob keeps which group of root certificates fitted the map server (decision
  261230-132600-134).
- The driver is told to retry twice (`reconnects=2`) and then report its reason. "Wrong
  password" and "Network not found" are believed once they have lasted 4 s, because the driver
  reports them while it still retries. A join that reaches the access point but gets no
  address within 20 s is "Joined, but the network gave no address".
- **Installing is refused while a ride is recording** (running, paused or auto-paused): "End
  the ride first / Maps are installed while no ride is recording". A ride that starts during a
  download stops it and keeps the partial file.

## Why

- Both interfaces at once would cost the driver's memory once but their buffers twice, and
  nothing needs it: the hotspot serves a phone, the station fetches maps. With the hotspot
  alone the heavy state already leaves 27 KB (decision 261230-025824-108).
- NVS keeps the passwords off the eMMC, where the logs, rides and settings live that the web
  app, the phone link and `bringup.py pull` hand out. The blob is small (six networks with
  32-character names and 63-character passwords fit 1.5 KB; the oldest go first when not).
- A rider does not download maps while cycling (owner, 2026-12-30). Refusing during a ride
  keeps the recorder's writes, the map's packs and BLE timing out of the picture, and lets the
  installer close the map packs while it replaces them.

## Consequences

- Anyone with the device and a USB cable can read the NVS partition; the passwords are not
  encrypted (as on any device without a secure element). "Forget" in Menu > Maps > Wi-Fi
  networks removes one.
- Enterprise networks (802.1X) are listed as "Not supported". Hidden networks are not listed.
- Untested on hardware: joining a network (the agent has no credentials). Verified on
  hardware 2026-12-30: the station starts inside the running app, a scan finds the networks
  in range, the figures above.
