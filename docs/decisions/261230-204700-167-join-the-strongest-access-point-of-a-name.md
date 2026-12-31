# The station joins the access point of a name that the scan heard strongest

- Status: accepted
- Decided by: agent (download speed session)
- Date: 2026-12-30

## Context

The owner's first real download on the C706 (Menu > Maps, firmware d64a085, the home Wi-Fi)
ran at 9 KB/s, "25 KB/s at first, then back to about 10": 20 hours for the 673 MB UK map. The
unit sat beside an access point with line of sight.

Measured on that unit and network (verified on hardware 2026-12-30, `tools/download_bench.py`;
the table is in `docs/design/map-install.md`, "Speed on a real network"): the network has two
access points under one name, one beside the unit at -50 dBm on channel 11 and one further
away at -74 dBm on channel 6. The unit was joined to the far one. MicroPython's
`WLAN.connect(ssid, key)` leaves the IDF's `scan_method` at `WIFI_FAST_SCAN`: the driver joins
the first access point it hears with the name, which is the one on the lowest channel, not the
strongest. On the far one a download ran at 14 KB/s in the app and in a clean REPL with
Bluetooth off (5 s samples between 5 and 20 KB/s, gaps of 1 to 10 s between reads: TCP
retransmission timeouts), whatever the power save mode. Joined to the near one by its address,
the same firmware ran at 240 KB/s from the REPL and 83 to 96 KB/s in the app. With every other
change of this session in place and the join left as it was, the job still ran at 18 KB/s
(26, 13, 8, 12, 21, 25, 22, 24 KB/s per 5 s: what the owner saw).

## Decision

- `hal.net.sta_scan()` remembers, per network name, the address and channel of the strongest
  access point it heard; `sta_connect(ssid, password)` asks the driver for that access point
  (`WLAN.connect(..., bssid=...)`), and for any access point of the name when the last scan
  did not hear it. `sta_pinned` says which happened, `sta_unpin(ssid)` forgets the address,
  `sta_channel()` is the joined access point's channel.
- `Station.connect()` tries once more with any access point of the name when the named one
  does not answer ("no such network" or no answer); a wrong password or a join without an
  address is not tried again.
- The addresses stay inside the HAL object: never logged, never shown. The join's log line
  gains the channel ("wifi: joined a network, signal -54 dBm, channel 11"). The download
  screen shows the signal while bytes arrive ("Wi-Fi signal -52 dBm, channel 11"), with
  ": weak" from -70 dBm down.

## Why

- It is the cause of the report: a factor of 17 on the owner's network, where no other
  change moved the speed on the far access point.
- The installer scans before every join anyway (the saved networks in range, the network
  list), so the strongest access point is known at no cost. The IDF's own switch
  (`WIFI_ALL_CHANNEL_SCAN` with `WIFI_CONNECT_AP_BY_SIGNAL`) is not reachable from
  MicroPython's `network` module, and would scan a second time.
- A join by address does not roam. The unit lies still during a download, and the installer
  joins again (with what the last scan knew) after a drop.

## Consequences

- A re-join after a drop names the access point of the last scan, which may be minutes old;
  when that one is gone the fallback takes any, which may be a weak one until the pack list
  is opened again (a new scan). Not built: a scan before every re-join (it blocks the UI for
  2.5 s).
- The PHY mode and the negotiated rate are not logged: MicroPython's `network.WLAN` binds
  neither `esp_wifi_sta_get_negotiated_phymode()` nor the rate of
  `esp_wifi_sta_get_ap_info()`. Signal and channel are.
- The hotspot is not affected (the C706 is the access point there).
- Tests: `tests/test_wifi_strongest_ap.py` (the HAL over a stand-in `network` module, the
  fallback, nothing logged); `tests/test_wifi_station.py` unchanged and green.
