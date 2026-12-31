# Build, test, flash and restore

How the firmware image is built, how the code is tested, how the image gets onto a C706 and
off it again, and what CI does. Decisions: 261227-232027-10 (versions),
261227-232028-10 (start-up and REPL), 261227-232029-10 (board settings).

## Versions

| What | Pin |
|---|---|
| MicroPython | v1.29.0, commit `0fd6c573ea815774668bbb16b8e197c8822368b2` (`firmware/Makefile` `MPY_TAG`, `MPY_COMMIT`) |
| ESP-IDF | v5.4.2 (supported by 1.29.0; the only IDF version known to boot under the C706 vendor bootloader) |
| Build image | `docker.io/espressif/idf:v5.4.2@sha256:4317595a911886e04cbc6d731315d5fc2918e510b6733fc7d03381ab2d270082` (multi-arch index; arm64 manifest `sha256:5d8a86433af19024bc2cb4940bf68ed73cf846e09eaf536fa83b2e7c14efcada`) |
| Toolchain in it | xtensa-esp-elf GCC 14.2.0 (esp-14.2.0_20241119), CMake 3.30.2, Python 3.12.3, Ubuntu 24.04 |
| IDF components | `firmware/patches/dependencies.lock.esp32s3`: mdns 1.3.2, tinyusb (git) `e4c0ec3caab3d9c25374de7047653b9ced8f14ff` |
| Submodules | `lib/berkeley-db-1.xx`, `lib/micropython-lib` (`ee4bb8ff`), `lib/mbedtls` (unix port only), depth 1 |

The same digest is in `firmware/Dockerfile` and the CI workflows;
`tests/test_build_config.py` checks they agree. Changing any pin needs a decision record.

## Layout

```
firmware/Dockerfile               FROM the pinned IDF image; sets HOME=/tmp, ccache on
firmware/Makefile                 fetch / patch / firmware / artifacts / unix (runs in the container)
firmware/patches/                 0001-esp32-stdin-ringbuf-8k.patch,
                                  0002-oofatfs-fastseek-readonly.patch,
                                  0004-esp32-board-threads-ended-hook.patch (a second hook
                                  after the Python threads are deleted: ends a route search
                                  slice of a deleted thread; maps.md "Core-0 raster worker")
                                  0003-esp32-board-end-soft-reset-hook.patch (stops the c7map
                                  core-0 worker before a soft reset sweeps the heap, decision
                                  261230-003452-106), dependencies.lock.esp32s3
firmware/boards/MAGENE_C706/      mpconfigboard.cmake/.h, sdkconfig.board, partitions-c706.csv,
                                  manifest.py, modules/{_boot.py, main.py, c706_boot.py}
firmware/cmodules/micropython.cmake        USER_C_MODULES entry; includes c706gfx and c706sys
firmware/cmodules/c706sys/                  device-only esp_pm / reset reason / USB host module
                                            (C706SYS=OFF leaves it out; never in the unix port)
firmware/cmodules/c706gfx/micropython.cmake globs core/*.c and mod_*.c; links esp_lcd
                                            (mod_gfx, mod_c7map, mod_lcd, mod_c7rt; c7gil.h)
firmware/cmodules/c706gfx/host/Makefile     host shared library
firmware/cmodules/c706gfx/host/mpunix/      c706gfx as a user module of the unix port
firmware/micropython/             MicroPython checkout (gitignored, made by `fetch`)
build/firmware/                   idf.py build directory
firmware/out/                     c706-micropython.bin, .sha256, .elf, build-info.json
```

## Building the firmware

```
tools/build.sh                    # fetch, patch, build, check, artifacts -> firmware/out/
tools/build.sh unix               # MicroPython unix port -> build/mpunix/micropython
tools/build.sh --shell            # shell in the container
```

`tools/build.sh` builds `localhost/c706-build:<hash of the Dockerfile>` from
`firmware/Dockerfile` if needed and runs `make -C firmware <args>` in it with podman,
`--userns=keep-id` (files written as you), the repository mounted at its own path,
`--memory 8g` (`C706_BUILD_MEM`), and ccache plus the IDF component cache in `build/`. With
`IDF_PATH` already set (CI's job container) it runs make directly. Wrap heavy runs on shared
hosts in `systemd-run --user --scope -p MemoryMax=8G ...`.

`make firmware` does, in order:

1. `check-idf`: refuses to run outside the container or with another IDF version.
2. `fetch`: shallow-fetches tag v1.29.0, refuses if it is not the pinned commit, checks it
   out, and inits the three submodules at depth 1.
3. `patch`: applies `firmware/patches/*.patch` (skips ones already applied, then checks the
   stdin buffer is 8192; 0002 turns on FatFs fast seek for files opened read-only, see
   maps.md "Tile I/O and memory" and decision 261228-104226-28), copies `partitions-c706.csv` into `ports/esp32/` (the IDF resolves
   the CSV name relative to the project directory) and our lockfile into `ports/esp32/lockfiles/`.
4. `sdkconfig-fresh`: if a board file or MicroPython `sdkconfig.*` fragment is newer than
   `build/firmware/sdkconfig`, moves it to `sdkconfig.stale`, because the IDF applies
   `SDKCONFIG_DEFAULTS` only when no sdkconfig exists.
5. `idf-build`: `idf.py -C firmware/micropython/ports/esp32 -B build/firmware -D MICROPY_BOARD_DIR=... -D USER_C_MODULES=firmware/cmodules/micropython.cmake build`.
   The IDF's own size check fails the build if the app is larger than the smallest app
   partition (ota_0/ota_1, 0xEA6000).
6. `image-check`: `tools/flash.py check` reads the image header and fails unless it is
   ESP32-S3, DIO, 80 MHz, 32 MB and fits ota_0.
7. `artifacts`: copies to `firmware/out/` and writes the sha256 and `build-info.json`
   (header fields, size, slot size, IDF and MicroPython versions, source `git describe`).

Only `micropython.bin` is shipped. The build also produces a bootloader, a partition table
and `ota_data_initial.bin`; never flash those (the IDF's printed "To flash, run" lines would
overwrite the vendor bootloader and table).

Temporary options, for checking the rest of the build when someone's C file does not
compile: `GFX_EXCLUDE="core/c7map.c mod_c7map.c"` (files of c706gfx to leave out, firmware
and unix port), `C706GFX=0` (whole module out), `MPUNIX_GFX=0` (unix port without it).

### User C modules are compiled twice; `ESP_PLATFORM`

MicroPython adds user-module sources as `INTERFACE` sources of `usermod`, so they reach both
the main component (`__idf_main`, a static archive) and the `micropython.elf` target, and the
link uses the elf target's objects (the archive's copy is pulled only for symbols the elf copy
lacks). The elf target is not an IDF component and gets no `-DESP_PLATFORM`. Until
2026-12-28 that meant `mod_gfx.c` and `mod_c7rt.c` were linked as their host variants
(surfaces and `c7rt.Buffer` from malloc / the GC heap, `c7rt.heap()` None), while `mod_lcd.c`
and `mod_c706sys.c`, empty without the macro, came from the archive. Both modules'
`micropython.cmake` now add `target_compile_definitions(... INTERFACE ESP_PLATFORM)` under
`if(IDF_TARGET)`; `tests/test_build_config.py` checks the cmake files and, after a build,
`compile_commands.json`; the QEMU runtime check fails on a None `c7rt.heap()`.

### Measured (2026-12-29, field-log branch)

- `field-log` (event log, phone link recovery, on `integration`): 2,945,392 bytes, 19.2 % of the
  OTA slot, 12,414,608 bytes free (12,928 bytes more than `integration`); QEMU image 2,948,880
  bytes, `tools/qemu.sh selftest` all PASS (192 modules imported; the app's event log on the
  card held 11 lines after the 30 s boot window, the first "2.064 - evlog: start, firmware
  0.1.0"). Built from a plain clone of the branch.

### Measured (2026-12-29, integration of six feature branches)

- `integration` (ride fixes, drag scrolling, radar bar, sounds, Wi-Fi hotspot, phone routes):
  2,932,464 bytes, 19.1 % of the 15,360,000-byte OTA slot, 12,427,536 bytes free; QEMU image
  2,935,952 bytes, `tools/qemu.sh selftest` all PASS (191 modules imported). The Wi-Fi branch
  alone was 2,896,896 bytes (wifi-admin.md).

### Measured (2026-12-28, final integration pass)

- Firmware image with the `ESP_PLATFORM` fix and everything of the day frozen: 2,711,504
  bytes, 17.7 % of ota_0 (15,360,000 bytes), 12,648,496 bytes free. QEMU image 2,714,864 bytes.

### Measured (2026-12-28, robustness round)

- Image with c706gfx (9 C files: the core plus `mod_gfx.c`, `mod_c7map.c`, `mod_lcd.c`,
  `mod_c7rt.c`), the fast seek patch and all of `src/c706` frozen (including the other agents'
  work of the day, and the power agent's c706sys): 2,710,384 bytes, 17.6 % of ota_0, 12,649,616
  bytes free. No compiler
  warnings from the changed files. The unix port builds with the same patch and `mod_c7rt.c`.
- The QEMU board variant and its tools: [qemu.md](qemu.md).

### Measured (2026-12-27, this host: 20 arm64 cores)

- Image with all of c706gfx (8 C files: core, `mod_gfx.c`, `mod_c7map.c`, `mod_lcd.c`) and
  all of `src/c706` frozen: 2,096,432 bytes (0x1FFD30), 13.6 % of ota_0 (15,360,000 bytes),
  13,263,568 bytes free. Header: ESP32-S3, DIO, 80 MHz, 32 MB, IDF v5.4.2.
- Cold build as CI runs it (raw IDF image as root, fresh copy of the tree, MicroPython
  fetched, IDF components downloaded, ccache off): 47 s. Rebuild after a board or C-module
  change: 21 to 27 s. Unix port: about 5 s incremental, 13 s for the whole CI test job.
- Earlier in the day two c706gfx files did not compile yet (`core/c7map.c` conflicting
  prototype, `mod_c7map.c` missing `mod_gfx.h`); `GFX_EXCLUDE` built the rest (1,833,264 bytes).

## Board configuration (MAGENE_C706)

- `mpconfigboard.cmake`: `sdkconfig.base`, `.ble`, `.240mhz`, `.spiram_quad` (turns PSRAM on),
  `.spiram_oct` (octal), then our `sdkconfig.board`. Not `sdkconfig.flash_qio_80m`.
  Board name "Magene C706" (`os.uname().machine` should read "Magene C706 with ESP32-S3"; not seen on a device yet).
- `sdkconfig.board`: DIO / 80 MHz / 32 MB flash; octal PSRAM 80 MHz; custom partition CSV;
  console on USB-Serial-JTAG only; 64 KB data cache with 64-byte lines (the instruction cache
  stays at the default 16 KB, and code and read-only data run from flash, not PSRAM: both
  were tried on the device and not adopted for their RAM cost, decisions 261230-025824-108 and
  -109); app rollback off;
  NimBLE GAP name "C706"; IDF FATFS long names (UTF-8) and fast seek, in case the eMMC is
  mounted through the IDF's FATFS; for the Wi-Fi hotspot ([wifi-admin.md](wifi-admin.md),
  decision 261229-083225-47) software Wi-Fi/BT coexistence stated, Wi-Fi and lwIP buffers in
  PSRAM (`CONFIG_SPIRAM_TRY_ALLOCATE_WIFI_LWIP`) and 16 lwIP sockets (Wi-Fi itself was already
  in the image: MicroPython's esp32 port builds `network.WLAN`); for downloads over a joined
  network ([map-install.md](map-install.md) "Speed on a real network", decision
  261230-204800-168) a TCP receive window of 32 segments (46,080 bytes) with a receive
  mailbox of 64, 64 dynamic Wi-Fi receive buffers, a block-ack window of 10, no limit on
  out-of-order segments and SACK.
- `mpconfigboard.h`: `MICROPY_HW_ENABLE_USBDEV 0`, `MICROPY_HW_USB_CDC 0`,
  `MICROPY_HW_ENABLE_UART_REPL 0`, so the REPL is on USB-Serial-JTAG (USB VID:PID 303a:1001;
  its descriptors are fixed in silicon and say Espressif). TinyUSB strings are set to
  "c706-micropython-oss" / "C706" for a later mass-storage mode. Default I2C0 pins SCL 12 /
  SDA 21 (touch bus).
- Generated values are checked by `tests/test_build_config.py` when a build exists.
- Power management: `CONFIG_PM_ENABLE=y` comes from `sdkconfig.base`; `CONFIG_PM_DFS_INIT_AUTO`
  stays off (it would make 40 MHz the floor). The app sets 80..240 MHz at run time through
  `c706sys.pm_configure` (decision 261228-105529-27, [power.md](power.md)). No clock-source
  setting was needed: `machine.UART` already uses the XTAL clock on the S3.

## Frozen Python and start-up

`manifest.py` freezes: the port's `machine.py` (Counter/Encoder), our `_boot.py`, `main.py`
and `c706_boot.py`, `asyncio`, micropython-lib `bundle-networking` and `aioble`, and the
whole `src/c706` package (`package("c706", base_path="../../../src")`). Its own paths are
relative to the manifest file (`freeze("modules", ...)`), not `$(BOARD_DIR)`, so another
board's manifest (MAGENE_C706_QEMU, [qemu.md](qemu.md)) can `include()` it; MicroPython's
`tools/manifestfile.py` resolves both forms to the same 139 files and target paths, so the
frozen output is identical. Freezing runs mpy-cross over
every `src/c706` file, so a MicroPython syntax error anywhere fails the firmware build.

There is no filesystem in flash (no `vfs` partition), so nothing is mounted at `/`; the app
mounts the eMMC. At every hard or soft reset MicroPython runs frozen `_boot.py`, then frozen
`main.py`, which calls `c706_boot.start()`:

1. If `request_repl()` was called before the reset: REPL (one shot; it powers the unit off
   after 10 minutes without a USB host, like the crash-loop REPL below: external review 261230
   finding 30e). If `request_diag()` was
   (key E held at power-on, or the menu): `c706.diag.run(charge_cycle=True)`, then REPL.
2. If the start-failure count is 3 or more: REPL, count cleared (the next reset tries again);
   a crash-loop REPL powers the unit off after 10 minutes without a USB host
   (`c706sys.usb_host()`), `c706_boot.stay()` cancels that.
3. 1 s window: `c706: starting app in 1000 ms; Ctrl-C for the REPL`. Ctrl-C: REPL.
4. Count + 1, `import c706.main`, `c706.main.device_main()`.
   - returns: REPL. KeyboardInterrupt: REPL.
   - exception: traceback on the console and a crash-log record, then `machine.reset()` (or
     REPL once the count is 3, with the power-off above; a crash after 60 s of running counts
     as the first failure).
   - panic / watchdog: the count raised in step 4 stays, so a crash loop ends in the REPL on
     the fourth boot.

Watchdog (decision 261228-104225-28): `c706.main` arms the task watchdog through
`c706_boot.arm_watchdog(30000)` once `hal.start()` has returned and feeds it while the UI
makes frames. `machine.WDT` cannot be disarmed, so whenever `start()` returns to the REPL with
it armed, a `machine.Timer(3)` feeds it every 5 s: an idle REPL is not reset, a hang in C still
is.

The count lives in RTC memory (survives software, panic and watchdog resets; cleared at
power-on). **The app must call `c706_boot.mark_ok()` once it runs normally** and must not use
`machine.RTC().memory()`. `mark_ok()` clears the count only once the app has run
`FRESH_FAIL_MS` (60 s) and returns False before that; `c706.main` asks again every 5 s after
the first frame. So an app that draws a frame and fails seconds later, at every start,
reaches the crash-loop REPL after three starts instead of resetting without limit
(reliability review 2 R7, external review 261230 finding 25e). A run that ends on purpose
(the app returns, or Ctrl-C) clears the count whatever its length, and so does a restart
the app asks for: `request_repl()` (USB maintenance, key B at start), `request_diag()` (the
self-test) and `planned_reset()` (`hal.reset()`, the map installer's restart). Before, three
such restarts in a row, each within a minute of its start, made the next start stay in the
REPL (independent review 261230 sens-2). On the bench: three
resets from outside, each within a minute of the start, make the fourth stay in the REPL
("app did not start 3 times"); one more reset starts the app. A soft reset from the raw REPL (mpremote) skips `main.py`.
Tested on CPython with stand-ins (`tests/test_build_boot.py`, `tests/test_robust_boot.py`);
not yet on hardware.

## Host library

`tools/hostlib.sh` builds every `firmware/cmodules/c706gfx/core/*.c` into
`build/host/libc706gfx.so` with the host gcc (`-O2 -fPIC -Wall -Wextra -std=c99`, `-lm`).
`--san` builds `build/host-san/libc706gfx.so` with `-fsanitize=address,undefined` (load it
with `LD_PRELOAD=$(gcc -print-file-name=libasan.so) C706_GFXLIB=build/host-san/libc706gfx.so`).
`--container` (automatic without a host compiler) builds in the build image.

## MicroPython unix port (the gate)

`tools/mpunix.sh` builds the unix port from the same checkout (`make -C firmware unix`, in
the container; `--native` uses the host toolchain, as CI does) into
`build/mpunix/micropython`. It is built device-like: single-precision floats
(`MICROPY_FLOAT_IMPL_FLOAT`, as on the ESP32), no FFI, and the c706gfx core plus the
bindings except `mod_lcd.c` as built-in modules (`host/mpunix/micropython.mk`; objects in
`build/mpunix-obj-<hash of the C file set>/`, because the port's incremental qstr scan misses
a file that joins the set). arm64 has no
native or viper emitter, so `@micropython.native`/`viper` code is not exercised there.

`tests/test_build_mpunix.py` imports every module of `src/c706` in its own `micropython`
process with only `src/` on the path. A module may fail only on a device-only module
(`machine`, `esp32`, `bluetooth`, `aioble`, ..., or `gfx`/`c7map` when the binary lacks
them); anything else fails. `sim/hostmods` is not on the path: its ctypes wrappers do not
parse on MicroPython. It also runs every `tests/mpy/test_*.py` under MicroPython, calling
each top-level `test_*` function: put MicroPython-runnable tests there (plain `assert`, no
pytest). The unix port prints some tracebacks on stdout and some on stderr; the gate reads both
and the exit status.

## Tests

```
tools/test.sh            host library, the unix port (built when missing), pytest on tests/,
                         then the MicroPython gate
tools/test.sh --no-mpy   without the unix port and the gate;  --san: sanitizer build too;
                         -- ARGS: pytest args
```

The unix port is built before pytest: about 30 tests in `tests/` run a script under
`build/mpunix/micropython` (`C706_MPUNIX`) and skip without it, so a clean checkout (CI) that
built the binary only for the gate used to skip them (external review triage, 2026-12-30).

Build-area tests: `tests/test_build_flash.py` (flash tool on a fake flash),
`test_build_boot.py` (start-up policy), `test_build_config.py` (pins and board settings),
`test_build_mpunix.py` (the gate).

## Flashing and restoring

`tools/flash.py` (adapted from c606-oss `tools/flash_poc.py`) writes only ota_0 and otadata.
It needs esptool (`.venv/bin/pip install esptool`, or `--esptool "CMD"`).

```
tools/flash.py check   [--image firmware/out/c706-micropython.bin]
tools/flash.py info    -p /dev/ttyACM0
tools/flash.py flash   -p /dev/ttyACM0 [--image IMG] [--backup-dir backups] [--dry-run]
tools/flash.py restore -p /dev/ttyACM0 --from backups/backup-<stamp>.json
```

`flash`: reads the first 64 KB and finds the partition table (the device's table is
authoritative), checks the image, records which slot otadata selects, backs up ota_0
(15 MB) and otadata to `backup-<stamp>-ota_0.bin` / `-otadata.bin` with a
`backup-<stamp>.json` holding offsets, sizes and SHA-256s, writes the image to ota_0, erases
otadata (with no valid otadata and no factory partition the bootloader boots ota_0) and
resets (`chip_id --after hard_reset`). `--full-backup` also dumps the whole 32 MB.

`restore`: checks the backup files against the record and the device's table, writes ota_0
**and otadata** back (c606-oss only erased otadata, which boots an older vendor ota_0 when
the vendor had been running from ota_1), and resets. Without an otadata backup it erases
otadata and warns.

`--fake-flash FILE` runs any command against a file standing in for the flash; that is how
the tool is tested. It has not been run against a device. Backups contain the vendor
firmware: keep them out of the repository.

## CI (GitHub Actions)

`.github/workflows/ci.yml`, on every push and pull request, two jobs on GitHub-hosted
`ubuntu-24.04` runners (pull requests from forks get a read-only token and no secrets):

- `test`: a venv with pytest, Pillow and fitdecode, then `tools/test.sh` with
  `C706_MPUNIX_NATIVE=1` (the unix port is built in the job with the runner's compiler).
- `firmware` in the pinned IDF image: `source $IDF_PATH/export.sh` (job containers do not run
  the image's entrypoint), `make -C firmware firmware`, then the .bin, .sha256, .elf and
  build-info.json as an artifact.

`.github/workflows/ios.yml` builds and checks the iOS app on GitHub-hosted macOS runners
(`docs/design/ios-app.md`, "CI"). The QEMU self-check (`docs/design/qemu.md`) runs locally:
`tools/qemu.sh fetch`, then `tools/qemu.py selftest`. Releases are made from the development
repository.

## Not done / open

- Nothing here has run on a C706: boot under the vendor bootloader, the USB-Serial-JTAG REPL,
  octal PSRAM detection and the start-up policy are untested on hardware.
- `nodejs` from Ubuntu 24.04 (v18) runs the JavaScript actions in the firmware job; not yet
  confirmed on the runners.
- No CI caching; no coredump-to-flash (the vendor's 64 KB `coredump` partition exists).
- The release is not signed.
