# c706-micropython-oss

Open firmware for the **Magene C706** bike computer, written in MicroPython with a small C
drawing core: configurable data pages with zone-coloured HR and power graphs, an offline
vector map with on-device routing and re-routing, ANT+ and BLE sensors, FIT recording with
ride history, radar alerts, iPhone music control and notifications, map downloads over
Wi-Fi, and a companion iPhone app for routes, destinations and ride files.

**Status:** riding on the author's C706 since December 2026; under active development. It
starts straight into the data pages with nothing to choose first. Hardware facts come from
the c606-oss project's reverse engineering and from measurements on the unit
([docs/hardware/c706.md](docs/hardware/c706.md)). This project is not affiliated with or
endorsed by Magene, Garmin, Wahoo, Hammerhead, SRAM, Strava or Apple; their names are used
only to say what the firmware works with or is compared against.

## On the bike

| Data page | Map with a banner | Music control |
|:--:|:--:|:--:|
| ![Power, heart rate, speed and distance on the C706 while riding](docs/img/ride-data-power-hr.jpg) | ![The map page while riding, with a "Power meter zeroed" banner](docs/img/ride-map-banner.jpg) | ![The music page showing the track playing on the phone](docs/img/ride-music-closeup.jpg) |

| Map by a river | Music page on the bars |
|:--:|:--:|
| ![The map page beside a river, with speed and distance below](docs/img/ride-map-river.jpg) | ![The music page seen from the saddle](docs/img/ride-music-bars.jpg) |

Distance after the same 101 km ride, against a Hammerhead Karoo recording alongside
(101.5 km against 101.6 km; the Karoo is shown for comparison only, and this project has no
connection with Hammerhead):

![The C706 and a Hammerhead Karoo side by side after a 101 km ride](docs/img/ride-map-101km.jpg)

The photos show firmware from December 2026; the status bar has changed since (the page
dots now appear briefly after a page change).

## Screens (from the simulator)

| Data page (day) | Graphs (night) | Map |
|:--:|:--:|:--:|
| ![](tests/golden/ui/day_page1_power_hr.png) | ![](tests/golden/ui/night_page5_graphs.png) | ![](tests/golden/ui/map_oakham_day_heading.png) |

## Quick start

```sh
python3 -m venv .venv && .venv/bin/pip install pytest pillow fitdecode
tools/test.sh        # host C library, pytest, then the MicroPython unix-port gate
tools/sim.sh         # simulator: open http://127.0.0.1:8000/
tools/build.sh       # firmware in the pinned ESP-IDF container -> firmware/out/
```

Flashing (app slot only, vendor bootloader kept, backup first): `docs/design/build.md`.
Don't flash until you have followed the first-day procedure in `docs/hardware/bring-up.md`
(it backs up the vendor firmware first and refuses to flash without a verified backup).

**No warranty.** This is unofficial firmware, provided as is under the GPL (sections 15 and
16 of `LICENSE`). Flashing it can make your device unusable, may void its warranty, and
nothing here is tested or approved by the manufacturer. Keep your backup.

## Documentation

| Doc | Contents |
|---|---|
| [AGENTS.md](AGENTS.md) | How to work on this repo (agents and people) |
| [docs/decisions/](docs/decisions/index.md) | Decision log, one file per decision |
| [docs/roadmap.md](docs/roadmap.md) | Features, milestones and status |
| [docs/design/architecture.md](docs/design/architecture.md) | Layers and the shared contracts |
| [docs/design/build.md](docs/design/build.md) | Build, test, flash, restore, CI |
| [docs/design/gfx.md](docs/design/gfx.md) | Drawing core, fonts, performance |
| [docs/design/ui.md](docs/design/ui.md) | Pages, fields, graphs, menus, keys, screenshots |
| [docs/design/telemetry.md](docs/design/telemetry.md) | Channels, sources, units, zones, ride stats, FIT |
| [docs/design/devices.md](docs/design/devices.md) | nRF link, ANT+, GNSS, touch, LCD, HAL; bring-up checklist |
| [docs/design/maps.md](docs/design/maps.md) | Region pack format, builder, renderer, hosting |
| [docs/design/sim.md](docs/design/sim.md) | Desktop simulator and emulators |
| [docs/design/companion-app.md](docs/design/companion-app.md) | iPhone companion app and routing study |
| [docs/design/ble.md](docs/design/ble.md) | BLE central, sensor profiles, sensor manager |
| [docs/design/axs-controls.md](docs/design/axs-controls.md) | SRAM AXS gears, batteries, remote buttons; Quarq |
| [docs/design/gnss-view.md](docs/design/gnss-view.md) | GNSS satellite table and diagnostic field |
| [docs/design/power.md](docs/design/power.md) | Backlight, CPU clock, power-off, auto-off, power log |
| [docs/design/diag.md](docs/design/diag.md) | Self-test, capture modes, crash log |
| [docs/design/qemu.md](docs/design/qemu.md) | Booting the firmware image in ESP32-S3 QEMU |
| [docs/design/replay.md](docs/design/replay.md) | Real-ride replay, soak and fault injection |
| [docs/design/routes.md](docs/design/routes.md), [dem.md](docs/design/dem.md) | Routes, progress, climbs; elevation packs |
| [docs/design/media.md](docs/design/media.md) | iPhone music control (AMS) and the track popup |
| [docs/design/link-protocol.md](docs/design/link-protocol.md), [sync.md](docs/design/sync.md) | Device ↔ phone/desktop protocol; ride pull and Strava upload tool |
| [docs/design/ios-app.md](docs/design/ios-app.md) | The iOS companion app (`ios/`) |
| [docs/hardware/c706.md](docs/hardware/c706.md) | C706 hardware facts and evidence |
| [docs/hardware/bring-up.md](docs/hardware/bring-up.md) | First-day procedure when the device arrives |
| [docs/research/](docs/research/) | Surveys, competitor comparisons, gap analysis |
| [docs/reviews/](docs/reviews/) | UX, battery and performance reviews with fix status |

## Licence

GPL-3.0-or-later (see [LICENSE](LICENSE)); parts are ported from c606-oss
(open firmware for Magene C606/C706, GPL-3.0-or-later, by Vitalii Tomin and contributors;
each ported file names its source). Map data © OpenStreetMap contributors
(ODbL). Fonts: Noto Sans and Adwaita Sans, SIL Open Font License (`assets/fonts/`).
