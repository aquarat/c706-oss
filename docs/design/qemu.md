# Booting the firmware in QEMU

The firmware image can be booted in Espressif's QEMU fork, so problems that otherwise show only
on silicon (boot chain, PSRAM, frozen imports, the start-up policy in `c706_boot`, the eMMC
mount, the app's start order with peripherals missing) can be found without a C706. Decision:
261228-103521-23.

## What QEMU offers for the ESP32-S3

Release `esp-develop-9.2.2-20261109` (pinned in `tools/qemu.sh`; the IDF v5.4.2 image ships
the older `esp_develop_9.0.0_20240606`, which caps PSRAM at 4 MB and has no ESP32-S3 SDMMC).

| Feature | In QEMU | Notes |
|---|---|---|
| Boot ROM, 2nd-stage bootloader, IDF, both cores | yes | real ROM code |
| Flash | 2, 4, 8 or 16 MB only | the C706's 32 MB is refused; DIO reads fixed in this release |
| PSRAM | yes, octal | `-m 8M -global driver=ssi_psram,property=is_octal,value=true` |
| UART0..2 | yes | QEMU's 1st, 2nd and 3rd `-serial` |
| USB-Serial-JTAG | register stub | reads 0, writes dropped: the real console is invisible |
| SDMMC | yes (`-drive if=sd`) | SD card model (not eMMC); image size a power of two |
| SAR ADC | no | the IDF's ADC calibration constructor spins forever |
| Bluetooth radio | no | the BT controller task panics in ROM |
| Wi-Fi | no | starting an access point (`network.WLAN(AP_IF)`, `active(True)`) never returns (2026-12-29) |
| LCD_CAM (i80), I2C | no | registers read 0 |
| Timer group / task watchdog | modelled, but never fired | `machine.WDT(2000)` ran 60 s unfed |
| Virtual RGB panel, open_eth, crypto | yes | not used |

`idf.py qemu` in IDF v5.4 builds a merged image and starts this QEMU with UART0 on stdio;
it needs a project built by idf.py with a flash size QEMU accepts, so the tools below do the
same steps themselves.

## Files

```
tools/qemu.sh                     fetch | build [--real] | run [--real] | selftest | check
tools/qemu.py                     selftest / boot: drives QEMU and the raw REPL, PASS/FAIL report
firmware/boards/MAGENE_C706_QEMU/ the C706 board with console and REPL on UART1 (never flashed)
firmware/qemu/Makefile            includes ../Makefile with BOARD/BUILD/OUT overridden; qemu-image
firmware/qemu/partitions-qemu.csv vendor table with ota_1 cut to fit 16 MB
firmware/qemu/run.sh              QEMU + gdb in the build container (serial ports, SD, probe)
firmware/qemu/quirks.gdb          the three workarounds below, applied through QEMU's gdbstub
firmware/qemu/monitor.py          QEMU monitor client (registers, RTC memory) for --probe-after
firmware/qemu/mkfat.py            FAT32 SD card image with files (pure Python, long names)
firmware/qemu/selfcheck.py        checks run on the device over the raw REPL; draw_scene() on both
tests/test_qemu_board.py          board variant, partition table, mkfat, verdicts (always runs)
tests/test_qemu_selftest.py       boots the image (only with C706_QEMU_TEST=1)
build/qemu/                       tool/ (QEMU), qemu/ and real/ (builds), run-*/, selftest*/
```

## How it works

**Images.** `tools/qemu.sh build` runs `tools/build.sh -f qemu/Makefile qemu-firmware`: the
normal firmware build of `MAGENE_C706_QEMU` into `build/qemu/qemu/`, then
`build/qemu/qemu/flash-16mb.bin` = our bootloader at 0x0, `partitions-qemu.bin` at 0x8000,
otadata left erased (as `tools/flash.py flash` leaves it, so ota_0 boots), the app at 0x20000,
16 MB, with the bootloader header's flash size set to 16 MB by `esptool merge_bin`. The app
keeps its 32 MB setting and boots, because the IDF compares the detected chip with the
bootloader header. `--real` builds the unchanged `MAGENE_C706` the same way into
`build/qemu/real/`. The overrides live in `firmware/qemu/Makefile` because variables given on
the make command line reach every sub-make (MAKEFLAGS) and break the port's mpy-cross build.

**Board variant.** `MAGENE_C706_QEMU` uses MAGENE_C706's sdkconfig fragments, header and
frozen set (`tests/test_qemu_board.py` checks the manifests freeze the same files) and adds
only `sdkconfig.qemu` (IDF console on UART1) and `MICROPY_HW_UART_REPL 1`. UART1 because UART0
is the GNSS port and UART2 the nRF port in `c706.hal.device`, so the device HAL runs unchanged.
Board name "Magene C706 QEMU" (a name with parentheses came out empty in the banner).

**Running.** `firmware/qemu/run.sh` (in the build container) starts
`qemu-system-xtensa -machine esp32s3` with 8 MB octal PSRAM, a copy of the flash image, the SD
card image on SDMMC, UART0 to `uart0.log` (ROM messages, GNSS TX), UART1 to stdio or
`console.log`, UART2 to `uart2.log` (what the app sends to the nRF52), the monitor on a unix
socket, and `-s -S`. gdb (`xtensa-esp32s3-elf-gdb` from the IDF) then applies `quirks.gdb` and
lets the guest run; its breakpoints stay across resets and each one logs a `qemu-gdb:` line:

1. `adc_hw_calibration` (esp_adc global constructor) returns at once: without it the image
   hangs before `app_main` polling the missing SAR ADC.
2. `nimble_port_init()` returns -1, so `BLE().active(True)` raises OSError(EIO), as a failed
   controller start would on a device (`--real-ble` to see the panic instead).
3. `esp_lcd_new_i80_bus()` returns ESP_ERR_NOT_SUPPORTED, so `lcd.init()` raises OSError
   (`--real-lcd` to see the hang instead).

`--probe-after N` writes both CPUs' registers, their PCs resolved against the ELF, and
c706_boot's RTC record (`rtc_user_mem_data`, 0x500007f8) to `probe.txt`; that is how the real
image, whose console QEMU cannot show, is observed.

**Self-check** (`tools/qemu.sh selftest` = `tools/qemu.py selftest`). Makes
`build/qemu/selftest/sd.img` (64 MB FAT32 with `c706/maps/oakham.c7m` and a
`c706/config/settings.json` holding `{"backlight": 33}`), computes the host references with
the host library, boots the QEMU image with the console on its pipes and watches the start-up
(`--boot-seconds`, default 30). Then Ctrl-C, raw REPL, soft reset (a fresh heap; `main.py`
does not run after a soft reset from the raw REPL), `selfcheck.py` sent once, and one call per
check, each printing `C706CHECK {json}`:

| Check | What passes |
|---|---|
| boot | with a card: one start, no traceback, no panic, app still running at the end of the window; without (`--no-sd`): that, or the REPL through c706_boot's policy after at most 3 starts |
| imports | every module in the build's `frozen_content.c` imports (except `main`, `_boot`, `webrepl_setup`) |
| memory | an IDF heap region of at least 7 MB (the PSRAM) |
| boot_state | reports `c706_boot.failures()` (0 means the app called `mark_ok()`) |
| gfx | `draw_scene()` (most of the gfx API, two fonts) in a PSRAM surface; sha256 of the pixels equals the host library's |
| mount | `c706.hal.device.mount_storage()` mounts the card at /sd |
| storage | 1 MB written to the card and read back |
| settings | the seeded settings.json (long name) is read; `Settings` save and load round trip |
| map_tiles | four z15 tiles read with `Pack` from the card (payload sha256 equal to the host's), drawn with `c7map.render_tiles` rotated 30 degrees with the host's style bytes and origins; pixels equal the host's |
| map_view | `MapView.render` at Oakham z15 from integer 1e-7 degree coordinates (`proj.world`'s exact path) draws tiles; pixels equal the host's |
| watchdog | run before the soft reset: `c706_boot.watchdog_armed()` (the app armed it once `hal.start()` returned); QEMU's WDT never fires, so only arming is checked |
| runtime | `c706sys` answers (reset reason, `pm_get()`, `usb_host()`); `c7rt.Buffer`, `crc16_fit` equal to Python's, `c7rt.heap()` not None; the crash log the app opened (card, else the coredump partition) holds the boot; with a card, `c706/logs/events.log` exists and starts with the app's "evlog: start" line |
| wifi | the hotspot's modules import and `c706.hal.net.WlanAp()` builds without creating `network.WLAN` (no radio touched). Nothing starts: this QEMU has no Wi-Fi model and `WlanAp.ap_start()` never returns (tried 2026-12-29, the check timed out after 60 s) ([wifi-admin.md](wifi-admin.md)) |

`build/qemu/selftest/report.json` holds every value; exit status 0 when all pass.
`tools/qemu.py boot [--no-sd]` runs only the start-up part.

## What happens at boot (2026-12-28, sources as of that morning)

- **Real MAGENE_C706 image** (`tools/qemu.sh run --real --probe-after 40`, card present): ROM,
  bootloader and app run (ROM log on UART0, then silence: console on USB-Serial-JTAG). Before
  the BLE workaround existed it reset 3 times (RTC_SW_CPU_RST, the BT controller panic below),
  sending the nRF hello frame on UART2 at each start, and then sat in the REPL (both CPUs in
  `esp_cpu_wait_for_intr`, RTC record `C7BT 00 00`: c706_boot cleared the count). Same
  behaviour as the QEMU variant at every step that could be compared.
- **QEMU variant, no workarounds:** hangs in `read_cal_channel` (ADC calibration) before
  `app_main`; nothing printed.
- **No card:** `storage: mount at 40 MHz failed: 16`, then 20 MHz, then
  `TypeError: unsupported types for __add__: 'NoneType', 'str'` from
  `c706/config.py config_dir` (via `Settings.load(None)` in `App.__init__`), 3 starts, then
  `c706: app did not start 3 times; REPL`. The start-up policy works; the app does not run
  without its eMMC (open problem 1).
- **Card, real BLE:** `storage: eMMC at /sd, 40 MHz`, then a Guru Meditation
  (LoadStorePIFAddrError in ROM `r_rf_em_init`, `btdm_controller_task`) at each of 3 starts,
  then the REPL through the policy (the count raised before import survives panics, as
  designed). QEMU-only (no radio).
- **Card, real LCD:** the nRF hello and panel reset frames (`E2 02 00/07/09`) go out on UART2
  after the bounded nRF wait, then `lcd.init()` never returns: CPU1 spins in
  `lcd_ll_get_interrupt_status` (`esp_lcd_panel_io_tx_param` has no timeout). No watchdog,
  no reset, no output (open problem 2).
- **Card, all workarounds (the self-check's case):** `storage: eMMC at /sd, 40 MHz`,
  `hal start: OSError('lcd bus: ESP_ERR_NOT_SUPPORTED',)`, then the app keeps running; it
  repeats the panel power frames to the silent nRF (72 frames in about 45 s) and calls
  `mark_ok()` although the display never came up (failures = 0; open problem 3).

## Measured (QEMU on this host, 20 arm64 cores; emulated time runs close to wall time)

Timings are QEMU's, not the S3's; they only show nothing is pathologically slow.

- Self-check: 25 s with a 20 s boot window; both QEMU tests 35 s.
- Import of all 132 frozen modules after a soft reset: 171 to 232 ms, 204 KB of GC heap.
- IDF heap regions: PSRAM 8,388,608 bytes (7.9 MB free with the app stopped), internal
  226 KB + 32 KB + 22 KB + 8 KB. `gc.mem_free()` 7.9 MB (MicroPython 1.29 grows its GC heap
  from the IDF heap and counts what it could still take).
- Surface pixels at 0x3C340E50 (PSRAM); `draw_scene` 16 to 37 ms.
- Card: 1 MB written in 477 ms, read in 460 ms (40 MHz, emulated).
- Map: 4 tiles, 1128 features in 18 ms; MapView z15 6 tiles, 1499 features in 45 ms. The
  MapView picture first differed from the host's in 13 % of pixels (all rows):
  `proj.world(52.6705, -0.7270)` in floats gives y 175700094 on the device and 175700098 on the
  host (4 Z21 units, 1/16 px at z15). Since `proj.world` has an exact integer path and the
  check passes 1e-7 degree ints, the pictures are identical (final run below).
- QEMU image 2,633,328 bytes. Without a card, the SD driver's first error is logged at
  1585 ms after reset (IDF log time), after the 1 s Ctrl-C window.

## How to use it

```
tools/qemu.sh fetch                       # once: QEMU into build/qemu/tool/
tools/qemu.sh build                       # MAGENE_C706_QEMU -> build/qemu/qemu/flash-16mb.bin
tools/qemu.sh selftest                    # boot + checks, PASS/FAIL, report.json
tools/qemu.py boot --no-sd                # start-up without the eMMC
tools/qemu.sh run                         # console on this terminal: Ctrl-C goes to the guest,
                                          # Ctrl-A x quits; logs in build/qemu/run-qemu/
tools/qemu.sh run --seconds 60 --console file --probe-after 50
tools/qemu.sh build --real; tools/qemu.sh run --real --seconds 45 --probe-after 40
C706_QEMU_TEST=1 .venv/bin/python -m pytest tests/test_qemu_selftest.py -q
```

`run` keeps `sd.img` in its run directory between runs (delete it for a fresh card).

## CI

The QEMU check is not part of the public CI (`.github/workflows/`): run it locally with
`tools/qemu.sh fetch` and `tools/qemu.py selftest`.

## Final integration run (2026-12-28 afternoon, all of the day's changes)

`tools/qemu.sh selftest`: every check passes, 12 of 12. The map view is now identical to the
host's (integer coordinates). Watchdog armed; `c706sys`: reset reason 1 (power_on),
`pm_get()` (240, 80, False) (the power policy's DFS setting took), `usb_host()` False;
`c7rt.heap()` (182 KB internal free, 96 KB largest, 7.5 MB PSRAM free); the crash log on the
card holds the boot and two notes (`hal start failed: OSError('lcd bus:
ESP_ERR_NOT_SUPPORTED')`, `nrf silent at start`); one display retry logged in the 30 s window.
`boot_state` failures=1: `mark_ok()` is not called because the display never came up (open
problem 3 below, fixed). QEMU image 2,714,864 bytes.

`tools/qemu.py selftest --no-sd`: the app now starts without storage (mount at 40 and 20 MHz
fails, then the same start as with a card), keeps running, arms the watchdog, and its crash log
is on the coredump partition (boot 1, the same two notes).

This run found that the linked copies of `mod_gfx.c` and `mod_c7rt.c` were their host variants
(no `ESP_PLATFORM` in the elf target, [build.md](build.md)): `c7rt.heap()` returned None,
`c7rt.Buffer` and `gfx.Surface` came from malloc / the GC heap. Fixed in the modules'
`micropython.cmake`; the runtime check now fails on that.

## Not done / open

1. *Fixed:* the app runs without its eMMC (defaults in RAM, "No storage" status).
2. *Fixed in code* (decision 261228-104225-28): `machine.WDT` armed by the app once
   `hal.start()` returned and fed on UI progress; parked in the REPL. It cannot be tested in
   QEMU (it never fires there); only its arming is checked.
3. *Fixed:* `mark_ok()` needs `hal.display.ready`.
4. Not exercised in QEMU: USB-Serial-JTAG console, LCD flush, touch, BLE, ADC, watchdogs,
   real timings, eMMC (QEMU's card is an SD card), 32 MB flash addressing, the vendor
   bootloader (QEMU runs ours).
5. No fake nRF or GNSS on UART2/UART0 yet: the simulator's emulators (`sim/nrf_emu.py`,
   `sim/gnss_emu.py`) could answer through a QEMU socket chardev, which would let the app get
   past the nRF wait with keys and a fix.
