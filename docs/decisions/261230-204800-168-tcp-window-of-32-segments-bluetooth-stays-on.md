# A TCP receive window of 32 segments; Bluetooth and the power save stay as they are

- Status: accepted
- Decided by: agent (download speed session)
- Date: 2026-12-30

## Context

Joined to the near access point (decision 261230-204700-167) a download still ran at 240 KB/s
from a clean REPL and 83 to 96 KB/s in the app (verified on hardware 2026-12-30). The IDF's
defaults give a TCP connection a receive window of 5,760 bytes (four segments), a receive
mailbox of 6 and keep 4 out-of-order segments. The reads showed one window per round trip:
half of them came 50 to 110 ms after the last, a 16 KB TLS record took three window fills,
and a round trip is 12 to 16 ms to the host plus up to one 10 ms scheduler tick
(`CONFIG_FREERTOS_HZ=100`) before the loop looks at the socket again: 5,760 bytes per 24 ms
is 240 KB/s. In that regime anything that delays a round trip costs in proportion: Bluetooth
advertising at 100 ms took the REPL figure from 253 to 94 KB/s, a passive scan to about 135
at any duty, and the app's slow advertising (417.5 ms) halved the app's (92 against 186 KB/s
without it).

## Decision

`firmware/boards/MAGENE_C706/sdkconfig.board`:

| setting | was | now |
|---|---|---|
| `CONFIG_LWIP_TCP_WND_DEFAULT` | 5760 | 46080 (32 segments; 65,535 is the most without window scaling, which needs PSRAM to be mandatory) |
| `CONFIG_LWIP_TCP_RECVMBOX_SIZE` | 6 | 64 (a full mailbox makes lwIP drop segments) |
| `CONFIG_LWIP_TCPIP_RECVMBOX_SIZE` | 32 | 64 |
| `CONFIG_ESP_WIFI_DYNAMIC_RX_BUFFER_NUM` | 32 | 64 (a window's worth of frames and room for others) |
| `CONFIG_ESP_WIFI_RX_BA_WIN` | 6 | 10 (the static receive buffers stay at 10) |
| `CONFIG_LWIP_TCP_OOSEQ_MAX_PBUFS` | 4 | 0 (no limit of its own: the window bounds it) |
| `CONFIG_LWIP_TCP_SACK_OUT` | off | on |

- **Bluetooth stays on during a download, untouched.** With the larger window the app's
  bench loop ran at 345 to 405 KB/s with Bluetooth as the app has it, 331 and 382 with a
  passive scan at 10 % and 100 % beside it, 444 without advertising and 405 with the
  controller off: within 15 %, inside the spread between runs. Nothing is paused and nothing
  has to be restored.
- **The station's power save stays at the driver's default** (minimum modem sleep). No
  modem sleep was not faster (506 against 661 KB/s in the REPL, and it stalled for 10 s
  once), and the IDF does not allow it while Bluetooth is on.

## Why

- Measured: 240 to 505 KB/s in the REPL with the window alone, 661 with the out-of-order
  queue and SACK (a lost segment in a window of 32 otherwise costs a timeout and the window
  again; the REPL's longest gap between reads went from 1.3 s to 0.65 s; one stall of 1.3 s
  was still seen in the app); the app's job from 83 to 236 KB/s with the window alone.
- No internal RAM: the window's data and lwIP's memory are PSRAM first
  (`CONFIG_SPIRAM_TRY_ALLOCATE_WIFI_LWIP`). The lowest internal RAM during the app's job was
  24.3 to 24.9 KB after the change and 23.9 to 25.7 KB before; PSRAM's lowest went down by
  about 50 KB.
- The window is not larger because the download is no longer limited by it: the time goes
  into the socket's read (TLS: 0.65 to 0.87 ms per KB) and the app's other tasks.

## Consequences

- The settings apply to every TCP connection of the firmware: the hotspot's web app gets
  the same window (its uploads are received the same way; not measured again).
- Not measured: a download with a phone connected over Bluetooth (the phone was not
  connected in any run) and with Bluetooth sensors connected (none are paired on the
  owner's unit, so no reconnect scan ran in the app; a scan was measured by starting one).
- `docs/design/map-install.md` "Speed on a real network" has the table;
  `docs/design/ble.md` "Coexistence" and `docs/hardware/c706.md` the summary.
