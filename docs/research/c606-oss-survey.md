# Survey of c606-oss for the C706 MicroPython firmware

Source surveyed: a local checkout of c606-oss (our fork of the GPL-3.0-or-later
ESP-IDF / LVGL 9 firmware for the Magene C606 / C706, Geoid CC700 Pro and C606 Pro).
Read-only; nothing in it was changed. This note collects what the new MicroPython
firmware for the C706 can reuse. HARDWARE.md is assumed known; facts from it are
repeated only where the code adds detail or where they decide a design question.

Where a statement is about the C606 or the CC700 Pro rather than the C706, it says
so. "Measured" means c606-oss reports a measurement; "computed" means I derived it.
Statements about MicroPython internals come from my knowledge of that project, not
from c606-oss, and are marked "verify".

---

## 1. Flashing and coexistence with the vendor firmware

### What c606-oss does (`tools/flash_poc.py`, 126 lines)

1. `esptool --chip esp32s3 read_flash 0 0x10000` and parse the partition table
   (magic `AA 50`; tries 0x8000, 0x7000, 0x9000, then every 4 KB in the first 64 KB).
   The table on the device is authoritative; `partitions_c706.csv` in the repo is only
   used at build time to size-check the image.
2. Pick the app slot: `ota_0`, else `factory`, else `app0`; pick `otadata` as the
   partition with type 1 / subtype 0. Refuse if the image is larger than the slot.
3. Back up `ota_0` and `otadata` to `backup-<YYYYmmdd-HHMMSS>-<name>.bin`
   (`--full-backup` dumps the whole flash instead, `--no-backup` skips it).
4. `write_flash <ota_0 offset> <image>`, then `erase_region <otadata offset> <size>`,
   then `chip_id` with `--after hard_reset`. Every other esptool call uses
   `--after no_reset`.
5. `--restore <file>` does the same with the vendor backup as the image (it erases
   otadata again; it does not write the otadata backup back).

The C706 vendor table (read from a device, `partitions_c706.csv`):

| name | type | offset | size |
|---|---|---|---|
| nvs | data/nvs | 0x9000 | 0x4000 (16 KB) |
| otadata | data/ota | 0xd000 | 0x2000 |
| phy_init | data/phy | 0xf000 | 0x1000 |
| coredump | data/coredump | 0x10000 | 0x10000 |
| ota_0 | app/ota_0 | 0x20000 | 0xEA6000 (15,360,000 bytes, 14.6 MiB) |
| ota_1 | app/ota_1 | 0xED0000 | 0xEA6000 |

Without the helper the equivalent is `write_flash 0x20000 image.bin` plus
`erase_region 0xd000 0x2000` (FLASHING.md).

**Preserved:** second-stage bootloader, partition table, NVS (PHY calibration, the
vendor's device config blob `Res1Page11`, the vendor's Wi-Fi settings), `phy_init`,
`coredump`, `ota_1`, the nRF firmware, and everything on the eMMC (c606-oss writes
only under `/sdcard/c606oss/`). c606-oss stores its own settings in NVS namespace
`c606oss` and Wi-Fi credentials in `c606wifi`, never erases the partition, and starts
Wi-Fi with `WIFI_STORAGE_RAM` so the driver does not overwrite the vendor's saved
Wi-Fi config.

**How otadata is set:** it is not written, only erased. With an all-0xFF otadata
the bootloader finds no valid OTA select entry and, there being no `factory`
partition, boots `ota_0`.

**Pitfall in restore:** if the vendor firmware had been running from `ota_1` (after
a vendor OTA update), `ota_0` may hold an older vendor build; `--restore` erases
otadata and so boots that older `ota_0`. The otadata backup exists but the helper
never writes it back. Our helper should restore otadata too (or at least warn), and
should record which slot otadata selected before we erase it.

### How the vendor bootloader treats a foreign image

- No secure boot, no flash encryption, no key blocks, and JTAG / USB / download
  mode not disabled in eFuses. This was checked on the CC700 Pro only
  (HARDWARE.md). For the C706 the evidence is indirect but strong: unsigned,
  unencrypted c606-oss builds (ESP-IDF 5.4.2, `COMPATIBILITY.md`) boot on a real C706.
- The vendor apps are ESP-IDF 5.3+ builds (driver component names in the image).
  The bootloader checks the usual image header (magic `E9`, chip id 9, min/max chip
  revision, segment layout, appended SHA-256). Nothing in c606-oss sets an app
  descriptor field specially: `PROJECT_VER` is `poc-0.1`, no `secure_version`, no
  rollback configuration. The bootloader does not care about the project name.
- c606-oss matches the vendor header's flash fields: DIO, 80 MHz, 32 MB on the
  C706 (vendor header byte 3 = `0x5f`). PSRAM is 8 MB octal at 80 MHz
  (`CONFIG_SPIRAM_MODE_OCT`, `CONFIG_SPIRAM_IGNORE_NOTFOUND`).
- `ota_0` (0x20000 to 0xEC6000) lies wholly below 16 MB, so an app there needs no
  32-bit flash addressing, despite the 32 MB chip. `ota_1` (0xED0000 on) does not: an
  app there above about 1.1 MB runs partly above 16 MB, which depends on the vendor
  bootloader (note added 2026-12-28, review 261228-first-flash-review-2 F3).

**Would a MicroPython app built with ESP-IDF 5.4 / 5.5 boot from ota_0?** Very
probably yes. c606-oss proves that an IDF 5.4.2 app boots under the vendor
bootloader on the C706. IDF keeps the second-stage bootloader and the app image
format compatible across 5.x minor releases. Conditions:

- match the flash settings exactly: `CONFIG_ESPTOOLPY_FLASHMODE_DIO=y`,
  `FLASHFREQ_80M`, `FLASHSIZE_32MB`. MicroPython's S3 boards default to QIO
  (verify); do not ship QIO;
- octal PSRAM (the MicroPython `SPIRAM_OCT` variant of the generic S3 board);
- target chip revision v0.2 is covered by the default min/max revision;
- the image must be smaller than 15,360,000 bytes, which is no constraint in
  practice (c606-oss is 1.77 MB, including LVGL and five font sets).

The first hardware step should be a minimal IDF 5.5 "hello" app flashed this way,
before MicroPython, because nobody has yet booted an IDF 5.5 app on this
bootloader.

**What the vendor partition table means for MicroPython.** MicroPython's frozen
`_boot.py` looks for a data partition labelled `vfs` (`flashbdev.py`,
`esp32.Partition.find(TYPE_DATA, label="vfs")`) and mounts it as `/` (verify the
current code). There is none here, and changing the partition table breaks
"install next to the vendor firmware". Options:

1. **Freeze all Python into the app image** (`FROZEN_MANIFEST`) and override
   `_boot.py` so it mounts the eMMC instead of a flash VFS. The 14.6 MiB slot has
   room for any amount of frozen bytecode. This is the clean option.
2. User data, settings, maps, routes and rides go on the eMMC FAT volume
   (see section 2, eMMC, for why the mount should be IDF's FATFS rather than
   MicroPython's `VfsFat`).
3. Small settings can use `esp32.NVS` in our own namespace in the shared `nvs`
   partition, as c606-oss does. NVS is 16 KB, shared with the vendor and with
   PHY calibration: keep blobs small.
4. Not recommended: using `ota_1` as a raw block device
   (`esp32.Partition(... label="ota_1")` with `vfs.VfsLfs2`) would work
   mechanically but destroys whatever vendor image is there and breaks the
   vendor's OTA fallback.

The `coredump` partition (64 KB) exists; enabling `CONFIG_ESP_COREDUMP_ENABLE_TO_FLASH`
in our build would give post-mortem dumps without touching the table.

### USB, esptool and the ROM loader

- The USB-C port goes to the S3's native USB pins (19/20). c606-oss keeps the
  console on **USB-Serial-JTAG** (`CONFIG_ESP_CONSOLE_USB_SERIAL_JTAG=y`). esptool
  resets into the ROM loader through the USJ peripheral's own reset logic while the
  firmware is running; no button combination is needed (stated for the CC700 Pro;
  `flash_poc.py` relies on it for the C606 and C706 too). OpenOCD attaches over
  the built-in USB-JTAG without a reset (CC700 Pro).
- Download mode by strapping is not an option: GPIO0 is the GPS UART RX line.
  DEVELOPMENT.md's "GPIO0 low at reset" wording is generic and does not apply.
- **The PHY mux trap.** TinyUSB (USB-OTG) and USJ share one PHY. The mux bit
  `RTCCNTL.usb_conf.sw_usb_phy_sel` is an RTC register: it survives software resets.
  If the firmware leaves it on OTG and resets, console and esptool stay dead until
  a power-on reset. c606-oss calls `usb_serial_jtag_ll_phy_enable_external(false)`
  first thing in `app_main`, before leaving USB-MSC mode, and before power-off.
- **Consequence for MicroPython:** MicroPython's S3 builds normally run the REPL over
  TinyUSB CDC on the OTG controller (verify). That would take the PHY away from USJ
  on every boot, which means no esptool auto-reset and a recovery that relies on
  catching the bootloader window after a hardware reset. Build with the REPL on
  USB-Serial-JTAG instead (MicroPython's esp32 port has a USJ REPL path, used on
  the C3; verify it for the S3). Switch to TinyUSB only for USB mass storage mode,
  and always put the mux back before any reset, as c606-oss does.
- Serial gotcha (CC700 Pro): opening the port with DTR/RTS deasserted before
  `open()` resets the S3. Open with the defaults to attach to a running device.
- Flash dump gotcha (CC700 Pro): `read_flash` with the stub failed at sector
  0x5BE000; read that sector with `--no-stub`.

### Hardware reset

Holding "all three buttons" makes the nRF power-cycle the ESP32 (a real power-on
reset: RTC registers clear, so it also fixes the PHY mux). That was found on the
3-key C606. **For the 5-key C706 nobody has documented which keys do it.** It has to
be found on our unit before we rely on it. Power-off is never done by the nRF on its
own from a key: the ESP32 must send the power-off command.

---

## 2. C706 subsystems: init and runtime details

### Boot order (`main.c`)

`usb_phy_route_to_serial_jtag()` → backlight init (duty 0) → `lcd_init()` (brings
up the nRF UART first, because the panel reset goes through the nRF) → touch → config
from NVS → UI → 100 ms for the first frame → backlight on → ANT state → nRF link
task → GPS task → eMMC mount → maps → route. The main loop then runs once a second.

### LCD (`lcd.c`, `ui_port.c`, `board_c706.h`)

- Panel reset first: nRF frame type 2, cmd 0x10, payload `E2 02 09 00 00 02 00 00`
  (module power "2" = reset pulse), then 150 ms. `0` = off, `1` = on (the touch
  ESD recovery uses 0, 2 ms, 1, 150 ms). The UART to the nRF must be up before this.
- RD (GPIO39) is configured as an output and driven high.
- `esp_lcd_i80_bus_config_t`: DC 40, WR 3, `LCD_CLK_SRC_DEFAULT` (vendor: PLL_F160M),
  data `{4, 38, 5, 48, 6, 47, 7, 11}`, `bus_width = 8`,
  `max_transfer_bytes = 320 × 48 × 2 = 30,720` (the vendor uses 0x4B000, a full frame).
- `esp_lcd_panel_io_i80_config_t`: CS 2, `pclk_hz = 20 MHz`, `trans_queue_depth = 10`,
  `lcd_cmd_bits = 8`, `lcd_param_bits = 8`, `dc_levels = {idle 0, cmd 0, dummy 0,
  data 1}`, `flags.swap_color_bytes = 1`. The vendor renders big-endian RGB565 with
  bus flags 0; c606-oss renders little-endian and lets the bus swap. A C draw module
  can do either; the swap flag is free.
- No panel init sequence. The panel configures itself; the vendor sends only INVOFF
  (`0x20`) after the reset. c606-oss sends nothing else: no MADCTL, no COLMOD, no
  SLPOUT. `0x29` / `0x28` (DISPON / DISPOFF) turn the screen on and off.
- Drawing: `CASET` (`0x2A`) and `RASET` (`0x2B`) with inclusive end coordinates
  (`x2 - 1`), then `esp_lcd_panel_io_tx_color(io, 0x2C, px, bytes)`. Every window must
  start and end on 4-pixel boundaries: the vendor driver logs `"444444"` otherwise.
  c606-oss rounds every LVGL dirty area outward to multiples of 4 (`rounder_cb`).
- Buffers: two 30,720-byte buffers (48 lines × 320) in internal DMA RAM
  (`MALLOC_CAP_DMA | MALLOC_CAP_INTERNAL`), double-buffered, partial render. The
  "flush ready" comes from the `on_color_trans_done` ISR callback.
- Frame rate: **no measurement exists.** Computed bus limit: 320 × 480 × 2 =
  307,200 bytes at one byte per 20 MHz WR clock is 15.4 ms, so about 65 frames/s
  for full frames, ignoring command overhead. LVGL ran at a 33 ms refresh period
  (`CONFIG_LV_DEF_REFR_PERIOD=33`).
- For our own draw module: keep the full framebuffer in PSRAM (300 KB) and either
  push it through internal-DMA bounce chunks of about 30 KB (proven) or try esp_lcd's
  PSRAM DMA path on the S3 (`psram_trans_align`, unproven here). Track dirty
  rectangles and round them to 4 px.
- Colours on the C706 match the C606 without any MADCTL. The vendor's
  `rgb_ele_order` is BGR, but that only matters to its no-op init.
- The CC700 Pro display was found to be transflective (light theme readable with the
  backlight off). The C706 has not been checked.

### Backlight (`backlight.c`)

LEDC low-speed mode, timer 0, channel 0, 10-bit, 20 kHz, `LEDC_AUTO_CLK`, GPIO10,
active high, duty 0 at init. c606-oss clamps the level to 10..100 % (default 70 %)
and turns it on only after the first frame has rendered. MicroPython's
`machine.PWM(Pin(10), freq=20000)` maps onto LEDC; check it gets 10-bit resolution
at 20 kHz.

### Touch (`touch.c`)

- I2C0, SDA 21, SCL 12, internal pull-ups, glitch filter 7, 400 kHz, 100 ms
  transaction timeout. No interrupt or reset GPIO is known; it is polled. Under
  LVGL the poll rate was the 33 ms refresh.
- Probe: `i2c_master_probe(0x3B)`, then read 4 bytes. Then the firmware version:
  write `5A A5 AB B5 00 00 00 01 00 80 89`, read 1 byte, up to 3 tries 100 ms apart
  until the value is above 0x12. Then enable the "ESD firmware": write
  `B5 AB 5A A5 00 02 00 00 00 00 00 21 00`.
- Every poll is three transactions:
  1. write `AB B5 5A A5 00 00 00 01 00 80 1F`, read 1 byte. Only `0x05` means a new
     record is pending (idle: once per ~630 ms; while touched: every poll).
  2. write `B5 AB A5 5A 00 00 00 0F 00 00 00`, read 15 bytes.
  3. write `AB B5 5A A5 00 01 00 00 00 80 1F 0A` (12 bytes, "consumed"), always.
- Record: `00 FF×13 F3` = idle. Checksum: `buf[14]` = sum of bytes 0..13 mod 256.
  `buf[1]` = points (1 or 2); `buf[2] >> 4` = event (4 = lift-off);
  `x = (buf[2] & 0x0F) << 8 | buf[3]`, `y = (buf[4] & 0x0F) << 8 | buf[5]`, raw
  coordinates map 1:1 onto 320 × 480; reject anything outside.
- The vendor power-cycles the module after 56 consecutive bad polls. c606-oss only
  logs that (`AXS_ESD_RECOVERY 0`) because the power cycle blanks the panel too; the
  counter stays around 20 in normal use.
- Python is fast enough for this: three short I2C transfers about 30 times a second.

### Keys and the nRF link (`nrf_link.c`, `main.c`, `board.h`)

- UART2, TX 42, RX 41, 115200 8N1, RX and TX buffers of 1 KB. Frames:
  `A5 N 6F DIR TYPE CMD payload CRClo CRChi`, `N = len + 4`, total `N + 4`; the ESP32
  sends `DIR = F1`. Accept only `f[0] == A5`, `f[2] == 6F`, `1 <= TYPE <= 5`,
  `N < 0x85`, and a good CRC; otherwise drop one byte and resync. CRC-16/XMODEM
  (poly 0x1021, init 0, no reflection; `"123456789"` → `0x31C3`) over all bytes but
  the CRC, stored little-endian.
- **Boot handshake** (vendor `INIT_QUERY`): once, type 2 cmd 0x01 payload
  `24 01 FF FF 00 FF FF FF` ("query slave mode"), 50 ms; then every second until the
  nRF answers with a cmd 0x10 `E2 02 …` frame: `SendPowerOnCmd` (type 2, cmd 0x10,
  `E2 02 00 00 00 01 00 00`) and GPS power on (`E2 02 07 00 00 01 00 00`). The
  replies are an ack (type 5), the power-on reason in `[5]` (4 = key, 5/6 = charger)
  and a firmware version frame (cmd 0x01, payload[0] 0x01, version in `[7..9]`;
  the C706 reported 0.42.11).
  Repeating the power-on command every 5 s is harmless; c606-oss stops once it gets
  an answer.
- **Key events**: cmd 0x10 payload `49 <idx> 00 00 00 00 <evt> 80`, key index 0..4.
  `evt` 1 = click (one frame, sent on release); 4 = long press (first ~0.5 s after
  press-down, then repeated about every 250 ms while held); 5 = release after a
  long press. c606-oss acts on 1 and on 5 (long-press actions fire on release).
  C706 roles (vendor map): key 0 click lap, hold power-off popup; key 1 vendor bell /
  intercom (free); key 2 start/pause, hold end ride; keys 3 / 4 next / previous page.
  Menus: 0 back, 2 select, 3 / 4 down / up.
- **Power-off**: confirmation popup (key 0 again or "Off" confirms; any other key,
  Cancel or 8 s dismisses), then end the ride, flush the debug log, uninstall
  TinyUSB if active, restore the PHY mux, send `E2 02 00 00 00 00 00 00`. The nRF
  then cuts the ESP32's power; the next power-on is a full power-on reset.
- **Periodic frames**: every 300 ms cmd 0 `'R'` (0x52): battery mV as u16 at
  payload[4..5], percent at [6]. Every 300 ms cmd 0x10 `F0 02 <status>`: status byte,
  probably charger state, **not decoded**. About 5 Hz, cmd 0 `'S'` (0x53): RTC
  `ss mm hh dd(&0x1F) MM-1 yy-1900`, UTC. c606-oss ignores RTC years before 2020 (a
  never-set RTC) and can't write the RTC (command unknown). The CC700 Pro's RTC was
  79 minutes off.
- **Sensor stream** (cmd 0x10, `F1 <sub>`, 5 Hz): starts only after the power key
  has been **held** once (part of the nRF's own power-on gesture). After an
  ESP-only reset (esptool, `esp_restart`) it stays off until key 0 is held again;
  nothing the ESP32 sends starts it. Once on, it runs until the nRF power-cycles.
  c606-oss uses only sub 03: int16 at [2] = temperature in 0.01 °C, u32 at [4] =
  pressure in 0.01 Pa. The decoding of sub 01 (accelerometer ±8 g), 02 (gyro
  ±2000 dps), 00 (magnetometer OTP), 04 and 0A is unverified guesswork.
- Everything not understood is logged as hex. That habit is worth copying.

### Battery and charging

Voltage and percent come from the nRF `'R'` frame (above). c606-oss records the
voltage as a statistic and shows the percent. Charging state, charger detection
during runtime and the charge-complete status are not implemented; only the
power-on reason tells "started by charger". This needs our own work: watch the
`F0` status byte while plugging and unplugging a charger.

### GPS (`gps.c`, `gps_aid_protocol.c`, `epo.c`, `agnss.c`)

- Airoha AG3352Q on UART0, TX 1, RX 0 (GPIO0 is a strapping pin). Power is via the
  nRF, `E2 02 07 00 00 <v> 00 00` with v = 0 off, 1 on, 2 hard reset.
- Baud probing: the list is `{board default, 921600, 115200, 9600, 460800, 230400,
  38400, 57600}`, with 115200 first on the C706. Rotate every 2 s until a sentence
  with a valid NMEA checksum arrives; then stay. RX buffer 4 KB, TX 1 KB; task
  reads 256-byte chunks with a 100 ms timeout.
- On the C706's first boot the first NMEA came about a minute after flashing: the
  vendor firmware parks the module in RTC mode (`$PAIR650,0`) and wakes it with the
  nRF GPS power "on" command, which c606-oss sends with every power-on retry.
- **No Airoha init commands are sent.** The default NMEA output (~20 sentences/s:
  RMC/GGA/GSA/GSV…) is used as it is. The vendor's `$PAIR867,0,0` → `$PAIR866,0,0,0`
  → `$PAIR490,1` → `$PAIR491` and `$PAIR470,0` only tune EPO/AGNSS behaviour.
  Reducing the sentence set or raising the fix rate is untried.
- Parsing: `$PAIR001,<cmd>,<result>` acks (0 = OK, 1 = still processing, anything
  else is an error); RMC (time, A/V status, lat/lon, speed in knots × 1.852, course,
  date); GGA (quality, satellites used, HDOP, altitude); GSV (satellites in view,
  summed per talker). GSA is ignored.
- Time assistance: `$PAIR590,Y,M,D,h,m,s*CS\r\n` (UTC; the age of the request is
  added just before sending); wait up to 4 s for `$PAIR001,590,0`.
- **EPO (host ephemeris) upload**: `$PAIR471,0,<SV hex>,<W0>,…,<W17>*CS\r\n`, one
  per 72-byte record (18 little-endian u32 words, all in hex, no leading zeros), 32
  records, each waiting for `$PAIR001,471,0` before the next. Any rejection or
  timeout aborts. All UART writes go through the GPS task so they never race the
  baud probe. EPO lives in receiver RAM and is lost when the receiver loses power.
- Archive format: see section 6.

### eMMC (`sdcard.c`, `sdkconfig.defaults`)

- SDMMC host slot 1, 4-bit, CLK 13, CMD 14, D0 16, D1 17, D2 18, D3 15, internal
  pull-ups, `max_freq_khz = 40000` with a retry at 20 MHz if the mount fails (the
  vendor runs the 20 MHz default). Mount point `/sdcard`, `max_files = 8`,
  `allocation_unit_size = 16 KB`, **never** `format_if_mount_failed` (the vendor
  formats on failure; we must not).
- FATFS: long file names on the heap, 255 characters, UTF-8 API
  (`CONFIG_FATFS_LFN_HEAP`, `MAX_LFN=255`, `API_ENCODING_UTF_8`), and
  `CONFIG_FATFS_USE_FASTSEEK=y` with `FAST_SEEK_BUFFER_SIZE=512`.
- The C706's card: 8 GB `MV3608`. The CC700 Pro's was one FAT volume with no
  partition table; the C706's layout is not recorded.
- Speeds measured on the C606, sequential reads through an 8 KB internal buffer:
  4.5 MB/s at 20 MHz, 6.9 MB/s at 40 MHz. Writes about 2.1 MB/s. Not re-measured on
  the C706.
- Three lessons that decide the map design:
  1. **Fast seek**: without the cluster link map every backward `fseek` in a 180 MB
     file walks the FAT chain. A 9-tile view took 2.4 s without it, 80 ms with it.
  2. **No stdio for bulk reads**: newlib's stdio buffer on ESP-IDF is 128 bytes, so
     `fread()` reaches FatFS in 128-byte pieces (about 1.2 MB/s). Plain `read()` on
     the descriptor into an 8 KB buffer, with the first read aligned to a 512-byte
     file sector: a 214 KB tile went from 172 ms to 42 ms.
  3. **DMA-capable destination**: the read buffer is internal DMA RAM, so FatFS
     can do multi-sector transfers straight into it. A PSRAM buffer gets bounced
     through the driver one sector at a time.
- **Consequence for MicroPython (verify all three):** MicroPython's `VfsFat` uses
  its own copy of FatFS (`lib/oofatfs`), not IDF's, and I believe it is built without
  fast seek. Its block-device reads go through `machine.SDCard.readblocks` into
  buffers from the GC heap, which on a PSRAM board lives in PSRAM. That would bring
  back problems 1 and 3. The recommendation is to mount the card with IDF's
  `esp_vfs_fat_sdmmc_mount` from C, with the settings above, and give Python file
  access through POSIX. Either enable MicroPython's `VfsPosix` on the esp32 port
  over IDF's VFS, or write a thin custom VFS. Map tile reads then stay entirely in
  C. Only one FAT driver may own the card at a time.

### USB mass storage (`usb_msc.c`)

Enter: stop the track log, close the maps, stop the debug log, unmount FAT, re-init
the SDMMC host and slot and `sdmmc_card_init`, then `tinyusb_msc_storage_init_sdmmc`
and `tinyusb_driver_install`. The strings are manufacturer "c606-oss" and product
"C706 eMMC"; VID:PID came out as `303a:4002`. CDC is disabled and the MSC buffer is
8 KB. The host sees the whole card as a removable disk, and the USB console is gone
while it is active. Leave: `tinyusb_driver_uninstall`, restore the PHY mux,
`esp_restart`. Exit is "Reboot" on screen or holding key 1. Keep this in C (it needs
`esp_tinyusb`, which MicroPython's own TinyUSB integration may conflict with;
verify).

### BLE sensors

**Not implemented in c606-oss.** `sensor_list.c` skips `ConnType 1` entries. The
vendor handles BLE sensors with Bluedroid on the ESP32 itself (`kaka:` log lines),
not through the nRF. The nRF only does ANT. So BLE sensors in our firmware are our
own work on the S3's radio: GATT centrals for the Heart Rate, Cycling Speed and
Cadence and Cycling Power services through MicroPython's `bluetooth` (NimBLE), with
Wi-Fi coexistence to watch.

### ANT+ via the nRF (`ant.c`, `shifting.c`, `sensor_list.c`)

- The nRF is only the radio. ESP32 → nRF, type 2, cmd 0x01:
  - connect `17 <devtype> <num lo> <num hi> <trans> 00 19 00` (search timeout
    0x19 = 25 s);
  - close `17 <devtype> 00 00 00 01 00 00`.
  The nRF reports channel events in cmd 0x01 `17 <type> <num lo> 00 <trans> <st> …`:
  3 connected, 4 not connected, 5 search timeout.
- Scan: type 2, cmd 0x10, `E1 02 00 <T lo> <T hi> FF 00 00` for T seconds (0
  stops). The UI scans for 30 s. Results arrive as cmd 0x10
  `F3 03 <type> <num LE16> <trans> <rssi> <flag>`, within 1-3 s; `flag == 0` marks
  the end. Tapping a result connects it and adds it to the config.
- Data: one frame per received page, cmd byte = ANT device type, 8-byte page,
  about 4 Hz. TX to a sensor (Di2 requests) is symmetric: type 2, cmd = device
  type, 8 page bytes.
- **Timing pitfalls (measured)**:
  - The nRF stays powered across ESP resets and keeps its channel list. After our
    power-on command it tears the channels down, and it re-reports them every 5 s.
    A connect sent in the first ~6 s after power-on is accepted, then killed at the
    nRF's next 5 s tick. Doing that repeatedly silences the ANT stack until a
    hardware reset. c606-oss waits until uptime is over 8 s, the nRF has answered
    and the card is mounted, then connects once.
  - Closing channels at boot has the same silencing effect. Close only in the
    forget / re-pair flow.
  - Status 4 also comes as the 5 s status report: it is not a reason to reconnect.
    Treat a channel as lost only if it is "connected" and no page arrived for 3 s.
    On status 5 (search timeout) reconnect, forever, like the vendor.
  - A channel the nRF reports as connected (status 3) after an ESP reset is only
    tracked, not re-opened. The event carries only the low byte of the device
    number.
- First run: the vendor's `/sdcard/CONFIG/sensor_list.json` (`DevInfo[]`:
  `ConnType` 0 = ANT; `DevType` vendor index 0 HR, 1 cadence, 2 speed, 3 speed+cadence,
  4 power, 5 trainer, 6 radar, 7 shifting, 8 light; `DevID` `"<num>-<trans>"`;
  `Switch` must be non-zero) is imported once into our own config, at most 8 sensors.
- Decoding:
  - HR (type 120): byte 7 of every page = computed HR. The toggle bit is masked off
    the page number.
  - Cadence (122) and speed (123): bytes 4-5 event time (1/1024 s), 6-7 cumulative
    revolutions; rpm = Δrevs × 60 × 1024 / Δt; km/h = Δrevs × wheel × 1024 / Δt × 3.6
    (wheel default 2105 mm). If the event time does not advance for 3 s the value
    drops to 0. Combined speed and cadence (121): cadence in bytes 0-3, speed in 4-7.
    Distance comes from accumulated wheel revolutions.
  - Power (11): **only page 0x10** (standard power-only: byte 3 cadence, bytes 6-7
    instantaneous power). Torque pages 0x11/0x12, 0x13 (torque effectiveness and
    pedal smoothness), L/R balance and the accumulated-power averaging are not
    implemented. Using instantaneous power alone loses data on dropped pages.
  - Shifting (34): page 1, byte 3 = rear gear bits 0-4 and front bits 5-7 (0-based,
    all-ones invalid); byte 4 = rear and front totals in the same layout; a gear
    counts only if its total is non-zero and not below the index. Common page 82
    gives batteries: count/identifier nibbles, operating time, voltage
    `[7] & 0x0F` + `[6]` / 256 V, status bits 4-6. The voltage is shown, no
    percentage.
  - Di2 (128): page 0 `[2]` front, `[3]` rear (1-based), `[4]` battery %; 0x11
    gear counts; 0x0B chainring/cassette codes (tooth tables not ported). Counts
    arrive only after the private request `80 08 FF 00 FF FF FF FF`, repeated every
    ~10 s until answered.
  - Trainer / FE-C (17), light (35) and **radar (40) are recognised as device types
    but not decoded**. Radar threat display needs the ANT+ bike radar profile pages,
    from the spec.

---

## 3. Per-file recommendations

Line counts are `wc -l`. "Python" means port the logic into the Python application
layer; "C" means a C user module; "skip" means do not port (rewrite or not needed).
Files marked **verbatim** contain algorithms worth carrying over unchanged.

| file | lines | verdict | reason |
|---|---:|---|---|
| main.c | 395 | Python | Glue and the boot / handshake / key state machine. Port the sequencing and the ANT 8 s rule exactly. |
| board.h | 112 | Python + C header | nRF protocol constants, key events, pins. Split into `board.py` and a C header for the modules. |
| board_c706.h | 105 | Python + C header | C706 pins, panel and key roles. |
| board_c606*.h, board_cc700pro.h | 210 | skip | Other devices. |
| lcd.c | 248 | **C** | esp_lcd i80 bus, async DMA push, done callback. The C706 part is about 40 lines; drop the ST7789 sequences. |
| ui_port.c | 195 | skip | LVGL glue. Keep the facts: 4 px rounding, two internal DMA buffers, flush-done from ISR, touch coordinate clamping. |
| touch.c | 254 | Python | AXS15231 path only (about 120 lines); three I2C transactions per poll is Python-speed. |
| backlight.c | 40 | Python | `machine.PWM` on LEDC. |
| nrf_link.c | 186 | Python | 115200 baud framing and CRC-16/XMODEM; frames are small and a few per 100 ms. Use a viper or C CRC if profiling says so. |
| ant.c | 347 | Python | Page decoding at ~4 Hz per sensor. Port the channel-state rules **verbatim**. |
| shifting.c | 302 | Python | Low-rate page decoding, Di2 request timer. |
| sensor_list.c | 71 | Python | `json` load of the vendor file, once. |
| gps.c | 331 | Python | NMEA at 115200, ~20 lines/s, is fine in Python (keep the parser allocation-free). Baud probe and the ack-wait logic **verbatim**. |
| gps_aid_protocol.c | 19 | Python **verbatim** | PAIR590 frame. |
| epo.c | 83 | Python **verbatim** | Archive validation and 6-hour set selection, PAIR471 frame. |
| agnss.c | 154 | Python | HTTPS download, cache rotation (`agnss.download` / `.previous`). Watch TLS memory. |
| wifi_aid.c | 194 | Python | `network.WLAN` station, one-shot, then off; SNTP. |
| sdcard.c | 102 | **C** | IDF FATFS mount with fast seek, LFN, 40/20 MHz fallback (see section 2). |
| usb_msc.c | 82 | **C** | esp_tinyusb MSC over the card plus the PHY-mux restore. |
| mapfile.c | 613 | **C** | Mapsforge varint decoding of hundreds of KB per view; streaming reader with fixed RAM. Keep almost as is. Host-buildable (mapdump). |
| mapview.c | 947 | **C** (renderer) + Python (policy) | Rasteriser (Bresenham lines, scanline even-odd fill, per-pixel priority buffer), style table, projection per tile, route/trail polylines, GCJ-02 → C. Refresh policy, zoom buttons and layer settings → Python. |
| map_zoom.c | 56 | Python **verbatim** | Speed-based auto zoom with hysteresis and dwell. |
| map_header.c | 14 | Python | Coordinate text. |
| route.c | 400 | Python, maybe C helper | GPX streaming scan and Mercator points (`array('i')`); nearest-segment search with the sticky window **verbatim**. A full search over 16k segments may want viper/C. |
| trail.c | 84 | Python | Ridden path with 40 px (zoom-20) jitter filter and halving thinning **verbatim**; drawing goes through the C polyline call. |
| fit.c | 138 | Python **verbatim** | FIT header, definition and data messages, nibble-table CRC. One record per second is Python-speed. |
| tracklog.c | 777 | Python **verbatim** (tables) | The FIT activity layout: message tables, invalid values, laps, session, gear events, fsync every 10 records. The largest port job. |
| fitread.c | 405 | Python | Tolerant FIT reader for history and "ride as route". A 4-hour ride is ~14k records: may want a C or viper inner loop later. |
| history.c | 116 | Python | Lists our and the vendor's (`FITS/FIT/*.fit`) rides. |
| stats.c | 151 | Python **verbatim** | Time-weighted average, 5 s gap cap, skip-zero for HR and cadence, staleness. |
| health.c | 250 | Python **verbatim** | Calories (power → HR → speed), zones, BMI, BMR. |
| sun.c | 149 | Python **verbatim** | NOAA sunrise / sunset, position cached in NVS. |
| utc.c | 108 | Python **verbatim** | Clock from RTC / GPS / NTP with the learned RTC-to-GPS offset; `days_from_civil`. |
| trip.c | 112 | Python **verbatim** | Distance (wheel, else GPS with 2 km/h floor and 200 m glitch cap, 15 s wheel hold-off), auto laps. |
| ride.c | 109 | Python **verbatim** | Idle / riding / paused; auto pause below 1.5 km/h for 3 s, resume above 3 km/h, never auto-resume a manual pause. |
| fields.c | 338 | Python (concept) | Field catalogue and formatting. No need to keep the numeric IDs. |
| layouts.c | 93 | Python **verbatim** | The 18 + 3 "fence" layouts and cell geometry. |
| datapage.c | 184 | skip | LVGL. Keep the font-fit heuristic (section 5). |
| config.c | 225 | skip (rewrite) | Packed binary NVS blob with a version table. Take the defaults and the validation ranges; store our config differently. |
| menu.c | 1887 | skip | LVGL settings UI. Use it as a map of which settings exist. |
| ui.c | 982 | skip | LVGL pages, header and popups. |
| theme.c | 68 | skip | LVGL styles; reuse the colours. |
| ui_fonts.c | 31 | skip | LVGL font fallback chain. |
| font_cyrillic_{8,14,20,28,48}.c | 13,083 | skip | LVGL-format DejaVu Sans Cyrillic bitmaps; regenerate in our own format. |
| l10n.c (+ l10n_ru.inc) | 52 | optional Python | English / Russian string table. |
| dbglog.c | 303 | Python (rewrite) | Log ring in PSRAM to `logs/logNNNN.txt`, new file per boot and every 4 MB, keep 10, UTC marker every minute. Good design to copy. |
| devcon.c | 442 | skip (rewrite smaller) | The REPL and mpremote replace file transfer and shell. Keep the ideas: screenshot from a mirrored framebuffer, key / tap / swipe injection, GPS simulation through the real parser, `sdbench`. |
| CMakeLists.txt (main) | 13 | reference | `-O2` on the map reader and rasteriser only; rest `-Os`. |
| idf_component.yml | 4 | reference | `idf >= 5.3`, `lvgl ^9.2`, `esp_tinyusb ^1.4.0`. |
| Kconfig.projbuild | 22 | skip | Board choice. |
| sdkconfig.defaults(.c706) | 71 + 9 | reference | Flash DIO / 80 / 32 MB, octal PSRAM, TLS in PSRAM, FATFS LFN and fast seek, USJ console, `FREERTOS_HZ=1000`. Carry these into the MicroPython board definition. |
| partitions_c706.csv | 9 | reuse | Size check only. |

Tools:

| tool | lines | verdict |
|---|---:|---|
| tools/flash_poc.py | 126 | Reuse and adapt. Add otadata restore, slot reporting and an image-header check (DIO, 32 MB). |
| tools/tests/test_flash_selection.py | 49 | Adapt with the helper. |
| tools/devcon.py | 231 | Skip; mpremote plus a small screenshot command. |
| tools/make_release.sh | 27 | Adapt (zip of image, helper, FLASHING, VERSION with sha256). |
| tools/mapdump/ | 149 + stubs | Reuse as the host harness for the C map module (renders a PPM). |
| tools/tests/*.c, tools/test_*.sh | — | Port test_epo, test_gps_aid_protocol and test_map_zoom to pytest on CPython against the Python ports. |
| tools/serial_log.py | — | Optional. |
| tools/build_podman.sh | — | Referenced in the docs but **missing from our copy**. |

Two smaller notes on C structure. If we keep LVGL-free drawing (decision 03),
`mapview.c`'s rasteriser primitives (`draw_line`, `fill_edges`) belong in the
general draw module, with the map module calling them. The per-pixel priority
buffer is map-specific.

---

## 4. The map stack

### Reader (`mapfile.c`)

- Mapsforge binary map versions 3, 4 and 5. Header: magic `"mapsforge binary OSM"`,
  header size (≤ 64 KB), version, bounding box in microdegrees, tile size,
  projection must be `"Mercator"`, flags (debug, start position and zoom,
  language, comment, created-by), POI and way tag tables (≤ 1024 each, strings in
  PSRAM), zoom intervals (≤ 4: base, min and max zoom, sub-file start and size).
- Tile index: 5-byte big-endian entries per base tile, bit 39 = "all water", the rest
  an offset; a tile's size is the next entry's offset minus its own. It reads the
  two entries with one `lseek` + `read`.
- Tile body: per-zoom-level table of POI and way counts; ways whose minimum zoom is
  at or below the requested zoom are read. POIs are skipped wholesale (the vendor
  maps have none). Ways stream one at a time through an 8 KB buffer. A way record:
  sub-tile bitmap, layer, tag ids (v5 tag values for tags ending `%b %h %i %f %s` are
  skipped), flags, then name / house number / ref strings, label position, data
  blocks, single- or double-delta VBE-S coordinates relative to the tile origin.
- Tile origin in microdegrees is truncated exactly like the writer
  (`(int)(deg × 1e6)`); getting this wrong shifts every way.
- An optional tag filter callback runs before coordinates are decoded, so disabled
  layers cost almost nothing.
- Limits: ways over 8 KB are skipped; coordinate blocks over 2048 points are
  truncated (both counted); files must be under 2 GiB (32-bit seek); POIs ignored.
- RAM per open map: 8 KB way buffer, 512-byte string buffer, 16 KB of point arrays,
  the tag tables, plus one shared 8 KB internal DMA read buffer.

### Renderer (`mapview.c`)

- Render task (priority 2, 8 KB stack) draws into a PSRAM back buffer; when done,
  under the UI lock, it copies to the front buffer the canvas shows. There is no
  tile cache: every render re-reads every base tile that covers the view.
- Re-render when the position moved more than 12 px at the display zoom, the zoom,
  theme, layers or route changed, or (at most every 5 s) the trail grew. The refresh
  check runs every 500 ms.
- Zoom: display zoom 10–17. Data is read from the zoom interval that covers the
  display zoom (searching down if none does). Above an interval's `max_zoom` the
  ways of the enclosing base tile are drawn scaled up (vendor maps: base 14 serves
  12–15, so 16 and 17 are drawn from base-14 data). Below the base zoom, all base
  tiles under the view are read. The view's base-tile range is computed directly
  in display pixels.
- Projection: per base tile, the Web Mercator projection is linearised around the
  tile origin (x scale constant, y scale taken at the tile's middle latitude), so
  each point is two float multiply-adds. Error stays below a pixel.
- Drawing: a per-pixel priority byte (`s_prio`) replaces sorting. Pixels are only
  overwritten by equal or higher priority (sea 1 < land use < green < water <
  buildings < waterways 10 < other < minor roads < major roads < overlay 255), so
  ways can be drawn in file order. Lines are Bresenham with a fixed width per class
  (1–5 px), drawn as a perpendicular run per step. No anti-aliasing, no round
  caps or joins.
- Areas: closed ways (or multi-block polygons: first block outer ring, others
  holes) with an area style are filled by a scanline even-odd fill (edge table
  of up to 8192 edges, qsort by y, active list, insertion sort per row). Buildings
  get an outline from zoom 16. The fill can be switched off (outlines only).
- Styling: a table of tag prefixes → light colour, dark colour, width, priority,
  layer group, area flag. It is resolved once per map into a per-tag-id byte array,
  so styling a way costs one array read per tag. The first styled tag of a way
  wins. 18 user-switchable layer groups are stored as a bitmask in the config.
  Footways and paths draw only from zoom 14, buildings from zoom 15 (filtered
  before decoding: halves the points read at zoom 13). `leisure=nature_reserve` is
  never drawn (would cover everything); `natural=nosea` paints background.
- Overlays: the route (magenta, 4 px, green start / red end squares) and the trail
  (blue, 3 px), both stored as zoom-20 Mercator integer pixels and scaled by
  `2^(zoom-20)`. Position marker, zoom buttons and scale bar (largest of 20 m .. 50 km
  that fits 80 px) are LVGL widgets on top.
- GCJ-02: maps whose file name contains "china" get the position (and the route
  shift) converted WGS-84 → GCJ-02 with the usual "eviltransform".
- Names, refs and label positions are decoded but **no labels are drawn**. North-up
  only, no rotation.
- Compiled `-O2`.

### Measured performance (all on the C606, ESP32-S3 at 240 MHz; none on the C706)

| case | time |
|---|---|
| Official Mapsforge map, city centre, zoom 15, areas filled | ≈ 240 ms per view (fill ≈ 40 ms of it; the rest is reading and drawing ways) |
| Same, zoom 13 | ≈ 190 ms |
| Vendor roads-and-water maps | "well under 100 ms per view" |
| 9-tile view without FAT fast seek | 2.4 s; with fast seek 80 ms |
| One 214 KB tile via `fread` | 172 ms (~1.2 MB/s); via `read()` into the 8 KB DMA buffer 42 ms |
| eMMC sequential read | 4.5 MB/s at 20 MHz, 6.9 MB/s at 40 MHz; write ~2.1 MB/s |

The C606's map area is 240 × 292. The C706's is 320 × 452 (480 minus a 28 px
header, minus 60 px per strip row), about twice the pixels, so expect fill and draw
times to roughly double and tile counts per view to grow.

Memory on the C706 (computed): front and back buffers 2 × 289 KB, priority buffer
145 KB, edge table 98 KB + 16 KB + 32 KB, all in PSRAM. That is about 870 KB plus
about 25 KB per open map. Route 16,384 points × 12 bytes (196 KB); trail
16,384 × 8 bytes (128 KB).

### What they learned about map data

- The vendor's maps are `osmosis --mw … zoom-interval-conf=5,0,7,10,8,11,14,12,15
  type=hd` with an iGPSPORT tag file: base zooms 5 / 10 / 14, no POIs, only 17–21
  way tags (highways, water, coastline, locks), names and refs present. The 0–7
  interval holds only coastline. Water appears from zoom 12. The largest records
  seen were a 407 KB base-10 tile, a 174 KB base-14 tile, and a 3 KB / 1031-node way.
- Official Mapsforge v5 maps (e.g. `v5/europe/germany/berlin.map`) carry land use,
  green, buildings and ~330 way tags; the reader needed the v5 tag-value fixes.
- **The C706 unit examined had no plain `.map` files**: its `MAP/` holds only
  encrypted `.etu` files plus `map.key.101` (2048 bytes) and `map.trans`. The format
  is unknown and unsupported, so on a C706 we cannot rely on vendor maps. This
  matches decision 04 (our own region packs).
- `mars_china_*.map` is GCJ-02-shifted (about 700 m off at the Forbidden City);
  the Siberia map is plain WGS-84 despite the prefix.

### Limits worth fixing in the new design

No tile or way cache (pan by 12 px re-reads and re-draws everything); no labels;
fixed line widths regardless of zoom; no anti-aliasing; single-threaded decode
and draw; reads at low zooms (10–11) can pull 400 KB tiles; skipped ways over
8 KB. Our own region-pack format could fix most of these at the source: pre-styled,
pre-simplified per zoom, and laid out for sequential reads.

### Routes and the trail

- GPX (`route.c`): streaming scan in 4 KB chunks with a 2 KB carry for
  `<trkpt` / `<rtept` elements, the `lat` / `lon` attributes and an optional
  `<ele>`; no XML parser. GPX 1.0 / 1.1 tracks and routes both work. Points become
  zoom-20 Mercator integers in PSRAM, with cumulative metres (haversine) per point.
  At 16,384 points the set is halved and the input stride doubled, so any length
  fits. Climb and descent use a 5 m hysteresis. Reverse flips the arrays and
  recomputes the cumulative distance. A recorded FIT ride can be loaded as a route
  (`fitread.c` positions and altitude).
- Route progress: on every GPS fix, find the nearest segment, first in a window of
  ±32 segments around the last match; keep it if it is within 50 m, else search
  the whole track. This stops out-and-back tracks from flipping legs. It gives
  "route left" (length minus distance along) and the off-track distance. There is
  no turn-by-turn and no off-course alert.
- The preview (`route_scan`) thins to 512 points for the outline and computes
  length, point count, climb / descent and the elevation range.
- Trail (`trail.c`): GPS fixes while recording, zoom-20 pixels, dropped if within
  40 px (zoom 20, ~3.5–6 m) of the last kept point, same halving at 16,384
  points, cleared at the next ride start.

---

## 5. Data pages, fields and configuration

- **Pages:** up to 5 data pages plus one map page, each `{enabled, layout,
  field[12]}`. Idle shows idle ↔ status ↔ map. Riding shows the enabled data
  pages plus the map. Header 28 px (`▶ h:mm:ss`, gear icon, battery).
- **Layouts** (`layouts.c`): "fences" named like Bryton/Magene: `1, 2, 3A, 3B, 4A,
  4B, 4C, 5A, 5B, 6A, 6B, 6C, 7A, 7B, 8A, 9A, 10A, 12`. Each is up to 6 rows; a row
  has 1 or 2 cells and a weight of 1 or 2 for its height. The last row takes the
  remainder; the last cell of a row takes the rounding remainder. Map layouts:
  `Map` (map only), `M1` (one field strip), `M2` (two fields side by side), with
  60 px strip rows under the map.
- **Fields** (`fields.h`): `uint8` IDs, stable because they are stored.
  1–7 time of day, session time, battery %, satellites, heading (compass point
  from GPS course), sunrise, sunset. 8.. = statistic × aggregate
  (`8 + stat × 4 + agg`; agg = current / min / max / avg) over 9 statistics: GPS
  speed, GPS altitude, HR, cadence, ANT speed, power, temperature, pressure, battery
  mV. 64.. = distance, laps, lap distance / time / speed, previous lap time /
  distance, sunset-in, route left, calories, kcal/h, HR zone, %max HR, %LTHR, time
  in zone, power zone, %FTP, W/kg, gear, front gear, gear combo, shifting battery.
  Chooser categories: one per statistic plus Distance, Lap, Health, Gears, Other.
- **Staleness:** a value shows grey `--` when its statistic has not been updated
  within `stale_ms` (speed and altitude 3 s; HR, cadence, ANT speed and power 6 s;
  temperature, pressure and battery 5 s). Averages are time-weighted, so they do
  not depend on update rates.
- **Cell rendering:** field name in a 16 px row; the value uses the largest of
  Montserrat 48 / 28 / 20 / 14 that fits the remaining height (size + 6 px) and
  the width (digits ≈ 0.62 em, plus about 9 px per unit character).
- **Configuration storage:** NVS namespace `c606oss`, key `cfg`: one packed C
  struct `app_cfg_t`, magic `0xC606`, version 16, 196 bytes. Older blobs are upgraded
  in place from a table of the blob size of each version. Contents: time-zone
  offset (minutes, 30 min steps), 5 pages + map page, theme and auto theme, lap
  length (0.5 km steps, 0 = off, default 1 km), backlight %, auto pause, wheel mm
  (1000–3000, default 2105), up to 8 ANT sensors (type, number, transmission type)
  and an "imported" flag, map layer mask, route file name (40 characters) and
  reverse flag, rider profile (weight, height, birth year, sex, max HR / LTHR (0 =
  estimate: 220 − age, 89 % of max), HR zone mode, FTP, bike weight), debug-log
  flag, language, auto map zoom. Also `c606oss/sunpos` (last position, rewritten
  after ~10 km moves) and `c606wifi/ssid`, `password` (plain NVS strings).
- Default pages: page 1 `7A` (time, speed, avg speed, HR, cadence, distance,
  session time); page 2 `6C` (time, altitude, temperature, pressure, max speed,
  max HR); page 3 `12` (speed cur / max / avg, HR cur / max / avg, cadence cur / avg,
  power cur / avg, ANT speed, satellites); page 4 (off) `6A` laps; page 5 (off) `1`;
  map page `M2` with speed + heading.
- For comparison: a binary blob tied to a C struct is fragile and opaque. A JSON (or
  similar) file on the eMMC, with a small NVS key for "where is the config", is
  easier from Python and survives format changes. Field and layout names (not
  numbers) make the file readable.
- Files on the eMMC used by c606-oss: `c606oss/<local date-time>.fit` (rides),
  `c606oss/routes/*.gpx`, `c606oss/agnss.bin`, `c606oss/logs/logNNNN.txt`,
  `MAP/*.map` (read), `CONFIG/sensor_list.json` (read), `FITS/FIT/*.fit` (vendor
  rides, read and optionally deleted).

### FIT output (what to replicate)

`file_id`, `file_creator`, `software`, `device_info` (unit + paired ANT sensors),
`user_profile`, `zones_target`, `sport` (cycling), `bike_profile` (wheel, bike
weight, gear counts), `course` (route name), timer start / stop events around
pauses, `front_gear_change` / `rear_gear_change` events, one `record` per second
(position, altitude, distance, speed from the wheel sensor if live else GPS, HR,
cadence, power, temperature, grade over ≥ 30 m from barometric altitude when live,
calories), `lap` per lap (averages, maxima, calories, work, moving time, grade,
time in HR and power zones), `session`, `activity`. Manufacturer 255
(development), protocol 2.0, profile 21.32, `fsync` every 10 records. The file opens
only once the clock is known (RTC or GPS date; after 20 s without either, it
records anyway from 2000-01-01).

---

## 6. Wi-Fi, A-GPS sources, audio

- **Wi-Fi (`wifi_aid.c`)**: a one-shot worker task. It calls `esp_netif_init`,
  creates the default event loop if none exists and a default STA netif, sets
  `WIFI_STORAGE_RAM` (never touch the vendor's Wi-Fi config) and STA mode with
  PMF capable, then connects with a 25 s timeout. Credentials go to NVS
  `c606wifi` only after a successful connection. Then SNTP from `pool.ntp.org` with
  a 30 s wait, then a time sanity check (after 2024-01-01). Then PAIR590 to the GPS
  and, for "Update A-GPS", the EPO download and upload. Everything is torn down
  afterwards; Wi-Fi never starts at boot. 2.4 GHz only, no captive portals.
  SSID ≤ 32 bytes; password empty or 8–63 characters, or exactly 64 hex digits.
  Network time is trusted for 6 h for the clock, GPS taking precedence.
- **TLS memory**: with Wi-Fi, maps and logging active, internal RAM lacked a
  contiguous block for mbedTLS (`-0x7F00`). The fix was
  `CONFIG_MBEDTLS_EXTERNAL_MEM_ALLOC=y` (TLS buffers in PSRAM), with certificate
  verification still on (IDF certificate bundle). MicroPython's `ssl` / `tls` will
  hit the same wall; set the same option in the board's sdkconfig.
- **A-GPS source**: the vendor's endpoint
  `https://rfs-fitness.rfsvr.net/indoor/v1/app/config/loda_agnss/download`, found in
  the C606 firmware. It needs no token and returns `<download time>_<expiry>_agnss.bin`
  (Content-Type may be `text/html`). The observed archive is 167,912 bytes:
  - a 224-byte header: count = 6, six entries of a 28-byte name + u32 size,
    version 1 at offset 216, magic `0xAA555AA5` at 220;
  - then `EPO_BDS_3.DAT` and `EPO_GPS_3_1..5.DAT`, each GPS file being 12 sets of
    32 × 72-byte records. A record: bytes 0–2 = hours since the GPS epoch, byte 3 =
    satellite (1–32), the last u32 = XOR of the previous 17 u32s.
  - A set is valid for 6 h from its start. Pick the newest valid set, at least
    2 minutes before its expiry.
  Only GPS is uploaded (BDS is kept but not sent). This is an undocumented vendor
  service that can change or vanish. The vendor also leaves
  `EPHEMERIS/<unix time>_agnss.bin` on the eMMC, probably the same format, which
  could be used offline (not tried). Reference: Quectel LC26G/LC76G/LC86G AGNSS
  Application Note v1.1 (same AG3352 platform). End-to-end EPO was verified only on
  a C606.
- **Audio**: the C706 has an ES8311 codec on I2C at 0x18 plus I2S, used by the
  vendor through `mg_esp_adf` for the bell and the intercom ("talkback", hold key 1).
  **c606-oss does not touch it.** Nothing about its I2S pins, MCLK source,
  amplifier enable or which I2C bus it shares is recorded. Using the speaker
  needs our own reverse engineering of the vendor's codec init. The vendor
  eMMC has an `AUDIO/` directory, probably the clips it plays.

---

## 7. Licensing

- c606-oss is GPL-3.0-or-later (top-level `LICENSE`, README). Its source files carry
  **no per-file copyright or SPDX headers** and no author names; authorship lives in
  the upstream git history, which our copy lacks (the tree here is not a git
  checkout). Before copying, get the upstream repository URL and author list from the
  upstream project, so the notices can name them.
- Our project is already GPL-3.0-or-later (decision 02), so ported code is
  compatible. GPL §5 asks for prominent notices that we modified the work. Put on
  each ported file (C or Python):
  `SPDX-License-Identifier: GPL-3.0-or-later`, plus "Derived from c606-oss
  `<file>` (`<upstream URL>`, GPL-3.0-or-later), modified for the C706 MicroPython
  firmware". Keep a `NOTICE` or `CREDITS` file naming c606-oss and its authors.
  This applies to Python translations as well: a line-by-line port of
  `stats.c`, `health.c` or `tracklog.c` is a derivative.
- Text copied from c606-oss's docs (HARDWARE.md tables and so on) is part of the
  same GPL work. Facts about the hardware and protocols are not copyrightable, but
  copied prose is.
- The vendor firmware: c606-oss contains RE-derived constants (pins, command bytes,
  the calorie model, MET table), not vendor code. The Di2 tooth tables were
  deliberately not copied. Keep it that way.
- Fonts in c606-oss:
  - Montserrat 14 / 20 / 28 / 48: LVGL's built-in fonts, SIL Open Font License 1.1.
  - unscii-8: public domain (LVGL built-in).
  - `font_cyrillic_*.c`: generated by `tools/generate_cyrillic.sh` from DejaVu Sans
    with `lv_font_conv` 1.5.3 (4 bpp, U+0400–045F, U+2010–2026, U+2116). Licence is
    Bitstream Vera plus public-domain DejaVu changes (`main/DejaVu-LICENSE.txt`).
    It allows redistribution and modification; modified fonts must not be named
    "Bitstream" or "Vera", and the notice must ship with the font.
  - With our own draw module (decision 03) we will regenerate fonts in our own
    format anyway. Pick fonts under OFL or the Vera licence, keep each licence text
    next to the generated bitmaps, and record the generator command, as c606-oss
    does.

---

## Open questions this survey could not answer

1. Which key combination hard-resets a C706 (it has five keys, not three)?
2. Does an IDF 5.5 app boot under the C706 vendor bootloader (5.4.2 is proven)?
3. Does MicroPython's S3 build run its REPL on USB-Serial-JTAG cleanly, and does its
   `machine.SDCard` / `VfsFat` path have fast seek and DMA-capable buffers? If not,
   the eMMC goes through IDF's FATFS in C.
4. The meaning of the nRF `F0` status byte (charging), the RTC write command, and
   the IMU sub-streams.
5. The C706's real map render times on its 320 × 452 area, and the i80 push time
   per full frame.
6. ES8311 wiring and init.
7. Radar, FE-C and the full power-meter pages: all still to be written, from the
   ANT+ profiles.
