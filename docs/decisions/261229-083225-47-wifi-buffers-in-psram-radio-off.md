# Wi-Fi in the firmware: coexistence stated, buffers in PSRAM, 16 sockets, radio off without deinit

- Status: accepted
- Decided by: agent (Wi-Fi admin session)
- Date: 2026-12-29

## Context

MicroPython's esp32 port already builds `network.WLAN` and the IDF Wi-Fi driver into our
image (`CONFIG_ESP_WIFI_ENABLED=y`, software Wi-Fi/BT coexistence on by default), so the
hotspot needs no new component. Internal RAM is the scarce kind: BLE with 8 links, the LCD
bounce buffers and the SD staging buffer live there. `CONFIG_SPIRAM_TRY_ALLOCATE_WIFI_LWIP` was
off and `CONFIG_LWIP_MAX_SOCKETS` was 10. MicroPython never calls `esp_wifi_deinit()`;
`WLAN.active(False)` with no other interface active calls `esp_wifi_stop()`.

## Decision

- `sdkconfig.board`: `CONFIG_ESP_COEX_SW_COEXIST_ENABLE=y` (stated, unchanged),
  `CONFIG_SPIRAM_TRY_ALLOCATE_WIFI_LWIP=y`, `CONFIG_LWIP_MAX_SOCKETS=16`.
- Stopping the hotspot is `WLAN(AP_IF).active(False)`: radio and PHY off, the driver's memory
  kept until the next reset. No `esp_wifi_deinit()` through `c706sys`.
- `c706.hal.net.WlanAp` creates `network.WLAN` only on the first start, and configures SSID,
  password and WPA2 in one call before `active(True)`.
- The hotspot records `c7rt.heap()` before the first `network.WLAN()` and after the server
  started in the crash log, to measure the run-time cost on the device.

## Why

- Wi-Fi and lwIP allocations in PSRAM leave internal RAM to the parts that need DMA-capable
  or fast memory; the hotspot moves files, not real-time data.
- 16 sockets: the listener, the DNS responder and up to 6 browser connections (Safari opens
  several) with room for other uses; each extra socket costs about 60 bytes (.bss +360 B).
- `esp_wifi_deinit()` behind MicroPython's back would leave its "initialised" flag set, and
  the next `WLAN()` would use a freed driver; a reset frees the memory safely.
- Building the WLAN object lazily keeps the radio untouched at boot and in QEMU (no Wi-Fi
  model there: `ap_start()` never returns).

## Consequences

- Measured: image +36,928 B (2,859,856 -> 2,896,784; frozen Python and the page), static
  internal RAM +676 B. The Wi-Fi driver itself was already in the image (about 272 KB of
  flash and 15 KB of static RAM in net80211, pp, wpa_supplicant, esp_wifi, coexist).
- The run-time RAM of the running AP is unmeasured until the first start on the C706 (crash
  log note "wifi: hotspot on ...").
