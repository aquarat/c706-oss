# Architecture and shared contracts

How the firmware is put together, and the interfaces every part is written against. Change an
interface here first (with a decision record if it is structural), then the code.

## Layers

```
 ┌──────────────────────────────────────────────────────────────────────────┐
 │ app (Python, src/c706/)                                                  │
 │   ui: pages, fields, layouts, widgets, menus, theme                       │
 │   telemetry: store, sources, units, zones, averages, ride stats           │
 │   devices: nrf link, keys, battery, baro/IMU, ANT+ profiles, GNSS, BLE    │
 │   record: FIT writer, laps, auto-pause; nav: routes; maps: pack reader    │
 │   phone: AMS (media), ANCS (notifications); wifi: hotspot + web app,     │
 │   station + download client; maps.install: packs over Wi-Fi              │
 ├──────────────────────────────────────────────────────────────────────────┤
 │ HAL (src/c706/hal/): byte streams, display, touch, clock, storage, BLE,   │
 │ network. Two implementations: hal/device.py (C706) and sim/hal_sim.py     │
 ├──────────────────────────────────────────────────────────────────────────┤
 │ native modules (C): gfx (drawing + fonts), c7map (map tiles), c7route    │
 │ (route search), c7rt (unscanned buffers, CRCs), lcd (i80 panel),         │
 │ c706sys (ESP-IDF calls)                                                  │
 │ Portable C core, built into MicroPython on the device and as a host       │
 │ shared library (ctypes) for the simulator and tests                       │
 └──────────────────────────────────────────────────────────────────────────┘
```

The guiding rule: **protocol and application code is shared; only byte transport and pixels
differ.** The simulator emulates the nRF coprocessor and the GNSS at the byte level (it produces
the same UART frames and NMEA sentences the real chips do), so the device's parsers, the ANT+
decoders and the key handling run unchanged in the simulator and in tests.

## Repository layout

```
README.md  AGENTS.md  LICENSE
assets/
  fonts/            font sources for tools/fontbuild.py
  www/index.html    the hotspot's web app (tools/mkpage.py -> src/c706/wifi/page.py)
docs/
  decisions/        one file per decision (rules in its index.md)
  design/           architecture.md (this), maps.md, ui.md, sim.md, build.md ...
  hardware/         c706.md (pins, protocols, quirks, verified-on-hardware notes)
  research/         surveys of the reference projects
  roadmap.md        features and status
firmware/
  Dockerfile        build image (ESP-IDF + pinned MicroPython), pinned by digest
  Makefile          fetch / build / artifacts, run inside the container
  boards/MAGENE_C706/   MicroPython board definition, partition table, manifest.py
  boards/MAGENE_C706_QEMU/  the same image with the console on UART1, for QEMU (qemu.md)
  cmodules/c706gfx/     gfx, c7map, c7route, lcd, c7rt: core/ (portable C), mod_*.c
                        (MicroPython bindings; c7route's is also in the unix port),
                        micropython.cmake, host/ (Makefile for libc706gfx.so)
  cmodules/c706sys/     device-only ESP-IDF calls (power management, reset reason, USB host)
  patches/              patches applied to MicroPython (FAT fast seek ...)
  qemu/                 QEMU runner, guest quirks, selfcheck.py
src/c706/           the app package, frozen into the firmware and imported by the simulator
  main.py           entry: builds HAL, starts and supervises tasks, watchdog, ride repair
  power.py          power policy and the power-off sequence
  sound/            sound cues: settings gate, priority queue, the audio task, synthesis (audio.md)
  routing/          routing packs (.c7n), road preferences, the route search driver (routing.md)
  places/           postcodes to positions from a postcode file (.c7p) (postcodes.md)
  diag/             self-test, captures, crash log
  hal/              base.py (interface docs + helpers), device.py
  ...               (see the package's own __init__ docstrings)
sim/                desktop simulator (CPython): hal_sim.py, nRF and GNSS emulators,
                    web server + browser UI, ride tapes
tools/              build.sh (container wrapper), flash.py, font builder, map pack builder,
                    routing pack builder and bench (routepack/), postcode file builder
                    (postcodes/)
tests/              pytest, run on CPython against src/ with the sim HAL and host gfx
.github/workflows/  CI (GitHub-hosted runners)
```

## Code rules for `src/c706/`

- Must run on MicroPython 1.29 (ESP32 port) **and** CPython 3.11+. Use only what both have:
  `asyncio`, `struct`, `json`, `math`, `array`, `time` via `c706.compat` (`ticks_ms`,
  `ticks_diff`, `sleep_ms`), `micropython.const` via `c706.compat.const`.
- No f-string formatting with `=` or nested format specs, no dataclasses, no `typing` at runtime,
  no walrus in comprehensions; keep to the MicroPython language subset.
- Hot paths allocate nothing per frame: preallocate `array`/`bytearray` buffers and reuse them.
  Strings for numbers on screen are built once per change, not per frame.
- Plain, factual user-facing text (no "Sorry", no personified messages).

## Files on the data volume (`c706.compat`)

The data volume is FAT (the eMMC, MicroPython's `VfsFat` over oofatfs). Two of its properties
shape every file the firmware replaces or renames; both were shown on the firmware's own FatFs
with a power cut after every block write (`tests/test_fat_rename.py`, the MicroPython unix
port over a RAM disk; fable review 261230 ride-1 and its unconfirmed rename suspicion).

- **Replacing a file is two steps.** `os.rename` onto an existing name is an unlink, then a
  rename (`extmod/vfs_fat.c`). A cut between them leaves no file under the name and the whole
  new content as `<name>.tmp`. `compat.atomic_write(path, data)` (temp file, sync, close,
  rename) therefore pairs with `compat.read_text(path)`: when the name gives nothing it reads
  `<path>.cp`, then `<path>.tmp`; the next `atomic_write` gives a lone temp file its name
  before it writes a new one. A temp file beside its intact file is from a write that was cut
  earlier and is never read. `read_text(path, False)` reads the name only. Every JSON file
  written with `atomic_write` and read with `read_text` is covered: settings, pages, profile,
  sensors, controls, drivetrain, link keys, BLE bonds and known devices, the route and ride
  indexes, the installer's state. Not covered, because they read with their own `open`: the
  saved POIs (`maps/userpois.py`) and the kept destination (`route/guide.py`, `nav.json`),
  which read as empty after such a cut. The ride history (`history.bin`) and the graph
  sidecars are rebuilt from the ride files when they cannot be read.
- **A rename is two directory writes when the old and the new entry lie in different
  sectors**, and between them both names exist on the same clusters (ff.c `f_rename` says so
  itself: "an interruption can cause a cross-link"). Removing either name, renaming onto
  either, or opening either for writing then frees the clusters under the other, and the next
  file written takes them: a ride saved a moment before the cut read back as 9,582 bytes of
  another file in the test. With two or more other files in the folder the rename at Save has
  such a window. Python cannot see cluster numbers; it can see two names of one rename with
  the same size. `compat.unshare(path, twins)` takes such a pair for one file: it copies the
  content to `<path>.cp` (clusters of its own, synced), removes the twins and then `path`
  (the first removal frees the clusters, the next finds them free), copies `<path>.cp` to
  `path`, syncs and removes the copy. It uses no rename, so nothing can be cut in half again,
  and a call that finds `<path>.cp` goes on where the last one stopped. `atomic_write` calls
  it for its temp file before it opens that again; `recorder.unshare(root)` calls it for the
  rides folder first thing at start (telemetry.md, "Recording").

What remains: the two removals in `unshare` are separate directory writes. A second cut
exactly between them leaves `path` on freed clusters with the content safe in `<path>.cp`;
the next call removes `path` first, which is harmless unless something was written to the
volume in between. And renames outside the two callers above are not separated: the map
installer's `.part` to pack rename, the route store's and route upload's, and the log
rotations (`evlog`, `sensorlog`, the power log) can still leave two names on one chain.

## HAL contract (`src/c706/hal/base.py`)

The app receives one `hal` object. Attributes and methods:

| member | meaning |
|---|---|
| `hal.board` | `"c706"` or `"sim"` |
| `hal.display` | `.surface` (a `gfx.Surface` of 320x480), `.flush(x, y, w, h)` pushes that rectangle of the surface to the panel (rounded out to 4 px on the C706), `.backlight(level)` 0..1023 |
| `hal.touch` | `read()` returns `None` or `(x, y)` for the current contact (polled by the UI task, ~30 Hz) |
| `hal.nrf_uart` | byte stream to the nRF: `async read(n)` returns 1..n bytes, `write(b)`; optional `any()`: bytes waiting to be read (the sensor debug log's backlog figure) |
| `hal.gnss_uart` | byte stream to the GNSS, same methods, plus `set_baud(b)` |
| `hal.clock` | `utc()` integer seconds since 1970, or `None` before any time source; `ticks_ms()`; `set_rtc(utc)`, `set_gnss(utc)`, `set_net(utc)` feed it from the nRF RTC, the GNSS and the network |
| `hal.storage_root` | path of the data volume (`/sd` on the device, a work dir in the simulator), or `None` when the eMMC did not mount; the firmware's files live under `<root>/c706/` |
| `await hal.start(link)` | bring-up that needs the running nRF link (panel reset, display, touch, eMMC); a backlight level the app set before the panel was up is kept (applied after the first flush; the HAL default only when none was set); `hal.safe_mode` is True when key B was held at power-on (the app then requests the REPL and resets) |
| `hal.flash_root` | optional: a directory standing in for internal flash (simulator only; the device keeps bond keys in NVS) |
| `hal.ble` | the BLE central (`c706.ble.central.Central`; API in `docs/design/ble.md`); sensors go through `c706.sensors` (one manager over ANT+ and BLE). The peripheral role for the phone (`c706.ble.peripheral`: register, on_write, notify, mtu, add_listener) shares the same `bluetooth.BLE()`; AMS and the link service sit on it |
| `hal.net` | Wi-Fi access point for the hotspot ([wifi-admin.md](wifi-admin.md)), `None` without Wi-Fi: `.ip`, `.http_host`, `.http_port`, `.dns_port` (None: no DNS responder), `.active`, `.mac()` -> bytes or None, `.ap_start(ssid, password)` -> ip (WPA2, configured before the interface goes active; `OSError` when it does not start), `.ap_stop()` (AP and radio off), `.ap_clients()` -> stations joined. C706: `c706.hal.net.WlanAp` (makes `network.WLAN` only on the first start); simulator: `sim.hal_sim.SimNet` on loopback. **Station mode** for the map installer ([map-install.md](map-install.md), decision 261230-132500-133), never while the access point is on (each start raises `OSError` while the other runs): `.sta_start()`, `.sta_scan()` -> `[(ssid, rssi dBm, kind)]` strongest first, one row per name, kind `"open"` / `"psk"` / `"enterprise"` (blocks about 2.5 s), `.sta_connect(ssid, password)` (returns at once; joins the access point of that name the last scan heard strongest, by its address, when the HAL knows it: `.sta_pinned`, and `.sta_unpin(ssid)` forgets it; decision 261230-204700-167), `.sta_status()` -> `"off"` / `"idle"` / `"connecting"` / `"connected"` / `"wrong_password"` / `"no_network"` / `"failed"` (`.sta_code`: the driver's reason), `.sta_linked()` (joined at radio level, with or without an address), `.sta_rssi()`, `.sta_channel()` (optional), `.sta_ip()`, `.sta_stop()` (station off; radio off when the access point is off too), `.sta_active`, `.set_clock(utc)` (the system clock mbedtls checks certificate dates against), and in the simulator only `.plain_http` (true with `C706_SIM_PLAIN_HTTP=1`: the installer may then use a plain-HTTP local server; the C706's HAL has no such attribute, so the device fetches over HTTPS only). A `hal.net` without `sta_start` has no station mode (the installer then says "Wi-Fi not available") |
| `hal.reset()`, `hal.power_off_ready()` | soft reset; tidy-up before the nRF cuts power (marks a clean shutdown in the crash log, then unmounts). The unmount first waits for a writer on another thread: `hal.storage_busy` is True while the ride repair's thread step runs and `hal.import_busy` while the route import's does (each thread clears its own flag; one flag per writer, only ever assigned), and `hal.storage_idle(limit_ms, sleep_ms)` waits for both, at most 5 s |
| `hal.cpu_pm(max_mhz, min_mhz)` | optional (device HAL only; callers use `getattr`): CPU frequency scaling through `c706sys.pm_configure`; False when refused or absent. [power.md](power.md) |
| `hal.usb_host()` | optional (device HAL only): True while a USB host sends frames to the USB-Serial-JTAG port (`c706sys.usb_host`) |
| `hal.audio` | the speaker, or `None` (no speaker configuration, no codec answer, tests): `rate`, `tail_ms`, `open() -> bool`, `close()`, `volume(db)`, `await play(pcm, name, stop) -> bool` (16-bit LE mono PCM; `stop()` true cuts it short). Device: `c706.hal.device.Audio` (ES8311 + `machine.I2S` + amplifier, set up after the touch bus in `start()`); simulator: `SimAudio`. Only `c706.sound` calls it. [audio.md](audio.md) |

`storage_root` may be `None` (no eMMC): the app then starts with default settings and pages in
RAM, records nothing and says so; nothing may build a path from `None`.

## Native module `gfx` (contract for C and the host build)

Pixel format: RGB565 stored as native little-endian `uint16` in memory. On the C706 the LCD
driver has the DMA swap bytes for the 8-bit bus. Colours in the API are RGB565 ints;
`gfx.rgb(r, g, b)` makes one.

```
gfx.rgb(r, g, b) -> int
gfx.Surface(w, h)                       # framebuffer; PSRAM on the device
  .width, .height
  .buffer()                             # memoryview / bytes of the pixels (for flush, tests, sim)
  .fill(c)
  .fill_rect(x, y, w, h, c)
  .blend_rect(x, y, w, h, c, alpha)     # alpha 0..255 over existing pixels
  .rect(x, y, w, h, c, t=1)             # outline, thickness t
  .hline(x, y, w, c) / .vline(x, y, h, c)
  .line(x0, y0, x1, y1, c, width=1)     # anti-aliased when width >= 1 (Wu / thick AA)
  .polyline(xy, c, width=1, closed=False)   # xy: array('h') of x0,y0,x1,y1,...
  .fill_poly(xy, c)                     # even-odd scanline fill, array('h')
  .circle(x, y, r, c, fill=False)
  .blit(src, x, y, sx=0, sy=0, w=-1, h=-1)  # copy from another Surface
  .text(font, s, x, y, c) -> int        # alpha-blends glyphs over existing pixels; returns advance width
  .graph(x, y, w, h, values, zones, palette, head, vmin, vmax, mode)
        # values: array('h') ring of w samples, zones: bytearray ring of w zone indices,
        # palette: array('H') zone -> colour, head: index of the newest sample,
        # mode 0 = filled columns, 1 = line; newest sample at the right edge.
        # A sample of -32768 means "no data" (column left empty).
  .set_clip(x, y, w, h) / .clear_clip()
gfx.Font(data)                          # data: bytes/bytearray of a .c7f font file
  .height, .ascent, .descent
  .measure(s) -> int                    # advance width in px
```

Map tiles are drawn by a separate native module, `c7map` (API in `docs/design/maps.md`), whose
C core (`core/c7map.c`) draws through the `c7gfx.h` functions. On the device `c7map.post()`
runs the raster on a FreeRTOS task pinned to core 0 that touches no Python object (decision
261230-003452-106); everything else, Python and the other native calls, runs on core 1.

### Glue between native modules

- C: the `gfx` binding provides `firmware/cmodules/c706gfx/mod_gfx.h` with
  `c7_surface_t *c7_gfx_get_surface(mp_obj_t obj)` (raises `TypeError` if `obj` is not a
  `gfx.Surface`) and `const c7_font_t *c7_gfx_get_font(mp_obj_t obj)`. Other bindings
  (`mod_c7map.c`, `mod_lcd.c`) use these.
- Host: `sim/hostmods/_c7lib.py` loads `libc706gfx.so` (path from `C706_GFXLIB` or
  `build/host/libc706gfx.so`), declares the ctypes `c7_surface_t` / `c7_font_t` structs and the
  prototypes. `sim/hostmods/gfx.py` and `sim/hostmods/c7map.py` wrap it with the device API;
  a host `gfx.Surface` exposes `._cs` (its `c7_surface_t`) and `.buffer()`.
- Every core `.c` file in `core/` is built into both targets automatically (the cmake and host
  Makefile glob `core/*.c`), so adding a file needs no build edits.

Text strings are UTF-8; glyphs missing from the font draw as the font's `?` glyph.

Additions (graphics implementation, 2026-12-27; details in `docs/design/gfx.md`): `gfx.NO_DATA`,
`Surface.deinit()`, `Surface.pixel(x, y[, c])`, `fill_round_rect(x, y, w, h, r, c)`,
`round_rect(x, y, w, h, r, c, t=1)`, `ring(x, y, r, t, c)`. `Surface.buffer()` is a byte ('B')
memoryview and on the device does not keep the Surface alive. `c7gfx.h` also offers sub-pixel
(Q8) `c7_line_fx`, `c7_polyline_fx`, `c7_fill_poly_fx`, `c7_hairline_fx` (1 px Wu polyline), plus `c7_utf8_next`, `c7_font_find`,
`c7_pixel`, `c7_blend_pixel` and the font error codes.

### Font file `.c7f`

Built by `tools/fontbuild.py` from a TTF/OTF at a given pixel size and character set.
Little-endian:

```
0   4  magic "C7F1"
4   2  height (px), 2 ascent, 2 descent (positive), 2 glyph count N, 2 flags (bit0: 4-bit alpha)
14  2  reserved
16  N × 16-byte glyph records, sorted by codepoint:
       u32 codepoint, u32 bitmap offset (from file start), u8 w, u8 h, i8 xoff, i8 yoff,
       u8 advance, u8 reserved[3]
... bitmaps: 4-bit alpha, two pixels per byte, high nibble first, rows padded to a byte
```

`xoff` is the left bearing; `yoff` is the height of the bitmap's top above the baseline
(top = y + ascent − yoff). Flag bit 1 (for glyphs taller than 127 px): `yoff` is instead an
unsigned offset from the line top (top = y + yoff).

### Native module `lcd` (device only; the simulator's display object has the same role)

```
lcd.init()                       # i80 bus + panel IO (panel power/reset is done by the app via the nRF first)
lcd.flush(surface, x, y, w, h)   # blocking DMA of a rectangle; rounds out to 4 px; returns ms taken
lcd.backlight(level)             # 0..1023, LEDC 20 kHz on GPIO10
```

An LCD transfer timeout marks the bus dead: `lcd.flush` raises `OSError` from then on (decision
261228-104225-28). Long C calls (`lcd.flush`, map rendering) release the GIL so the ride
repair thread runs meanwhile (decision 261228-104227-28, `c7gil.h`).

### Native module `c7rt` (device and unix port; `mod_c7rt.c`)

Runtime helpers, decision 261228-104226-28:

```
c7rt.Buffer(n, kind=0)       # n zeroed bytes outside the GC heap (never scanned, never moved);
                             # buffer protocol, len(), deinit(). kind 0 PSRAM (internal if none),
                             # kind 1 internal DMA-capable RAM (SD staging). malloc off the ESP32
c7rt.heap()                  # (internal free, internal largest, PSRAM free, PSRAM largest) or None
c7rt.crc16_xmodem(data, crc=0)   # nRF link, crash log
c7rt.crc16_fit(crc, data)        # same arguments and result as c706.record.fit.crc16
```

Python code reaches it through fallbacks (`c706.maps.arena.buffer()` gives a `bytearray` without
it), so the simulator and CPython tests run without it. The FAT fast-seek patch
(`firmware/patches/0002-oofatfs-fastseek-readonly.patch`) is part of the same decision.

### Native module `c706sys` (device only; `firmware/cmodules/c706sys/`)

```
c706sys.pm_configure(max_mhz=240, min_mhz=80, light_sleep=False)   # esp_pm_configure (DFS)
c706sys.pm_get() -> (max_mhz, min_mhz, light_sleep)
c706sys.reset_reason() -> int     # esp_reset_reason(); c706sys.RESET_NAMES[i] is its name
c706sys.usb_host() -> bool        # a USB host is sending frames to USB-Serial-JTAG
```

Not in the unix port. Callers import it inside `try` (`hal.cpu_pm`, `hal.usb_host`,
`crashlog.reset_cause()`, `c706_boot`). Details: [power.md](power.md), [diag.md](diag.md).

Every C module built for the ESP32 is compiled twice (main component and elf target) and the
link uses the elf target's copy; both get `ESP_PLATFORM` from the module's `micropython.cmake`
([build.md](build.md)).

## nRF frame helpers (shared by the device driver and the simulator's nRF emulator)

`c706.devices.nrf` provides `crc16_xmodem(buf, n=None) -> int`,
`build_frame(type_, cmd, payload, dir_=0xF1) -> bytes` and a `FrameParser` with
`feed(data) -> list of (dir_, type_, cmd, payload)`. The simulator's emulator builds nRF->ESP
frames with `build_frame(..., dir_=0xF1)` and parses ESP->nRF frames with `FrameParser`.

## Maps (`src/c706/maps/`; full text in [maps.md](maps.md))

- `proj.world(lat, lon) -> (x, y)` integer Z21 units. With two ints it takes 1e-7 degrees
  (`Gnss.lat_e7` / `lon_e7`) and is exact on MicroPython's 32-bit
  floats, so device and host pixels match; callers that have the integers pass them. Floats
  still work (about 4 Z21 units off on the device).
- `Pack.fetch(li, coords, out) -> n` is the frame path: payloads of a batch of tiles (None for
  missing ones) appended to `out`, misses read in ascending file offset (forward seeks only).
  It may handle fewer than `len(coords)` (at least one) so that every payload it handed out
  stays valid until the next `fetch()`. Payloads are memoryviews into an `Arena` (one
  `c7rt.Buffer` outside the GC heap on the device, `maps/arena.py`). `Pack.tile()` remains for
  single tiles.
- Tracks and routes (`overlay.Path`) store points in fixed blocks of `BLOCK` (512) points,
  never in one growing array; past `MAX_POINTS` the track drops every other point. Draw ranges
  with `pts.pieces(start, count)`, one `c7map.polyline` per block.

## Telemetry model (`src/c706/telemetry/`)

Python API (the UI is written against exactly this):

```
tel = telemetry.store.Telemetry(clock)          # clock: object with ticks_ms()
tel.put(ch, value)                               # value in base units (below)
tel.get(ch) -> value or None                     # None when never set or stale
tel.age_ms(ch) -> int or None
tel.history(ch) -> History or None               # for graphable channels
  History.values (array('h'), ring), .zones (bytearray, ring), .n (ring size),
  .head (index of newest), .scale (stored = round(value * scale)), .count (samples so far)
ride = telemetry.ride.Ride(tel, profile)         # timer state, accumulators, laps; .tick() at 1 Hz
ride.state -> 'stopped' | 'running' | 'paused' | 'autopaused'
ride.start(), .pause(), .resume(), .lap(), .stop(), ride.get(name) -> value or None
ride.types -> telemetry.ridetype.Selector        # .type: 'road' | 'gravel' | 'mtb' | 'ebike' |
                                                 #   'emtb' | 'indoor'; .source: 'default' |
                                                 #   'sensor' | 'rider' (docs/design/ebike.md)
ride.set_type(key) -> bool                       # the rider's choice for the ride that is on
ride.votes = fn() -> [(sensor id, type, moving)] # set by the app (SensorManager.ride_votes)
ride.listeners: fn(event, ride); events 'start', 'pause', 'resume', 'autopause',
  'autoresume', 'lap', 'tick', 'type' (the ride's type changed), 'stop'
tel.indoor -> bool                               # set by the ride (type Indoor): `speed` is the
                                                 #   wheel's, never GNSS
telemetry.ridetype: TYPES, fit(key) -> (sport, sub_sport), from_fit(), label(), short()
src = telemetry.sources.SOURCES[id]              # Source objects, ordered dict-like registry
  src.id, .label (long, e.g. 'Power 3s'), .short (cell caption, e.g. 'PWR 3s'),
  .quantity ('power', 'hr', 'speed', 'distance', 'duration', 'clock', 'altitude', 'grade',
             'cadence', 'temperature', 'energy', 'percent', 'count', 'gears', 'text'),
  .history (channel name or None), .zone ('hr' | 'power' | None),
  .read(tel, ride) -> value in base units or None
telemetry.units.UNITS[quantity] -> tuple of unit ids, first = default
telemetry.units.format(quantity, value, unit, profile) -> (text, suffix)   # '--' for None
telemetry.zones.zone_of(kind, value, profile) -> int (0 = below zone 1) or None
ui.theme.zone_palette(kind, palette="standard") -> array('H') of RGB565 colours, index = zone
ui.theme.zone_inks(kind) -> array('H') black or white text per zone   # (decisions 261228-110637-26,
ui.theme.get(name, palette=None) -> RGB565 of a named colour         #  261228-130854-30)
ui.palette: every colour that carries meaning (zones, grades, ok/warn/bad, route, track,
  status icons); palettes standard | redgreen | blueyellow | contrast; drawing code holds no
  colour literals outside the allowed files (enforced by tests/test_ui_palette.py)
telemetry.profile.Profile.load(path) / .save(path); fields max_hr, lthr, ftp, weight_kg,
  hr_zones, power_zones (upper bounds as fractions), units ('metric' | 'imperial'),
  ride_type (the default ride type)
```

Base units: speed m/s, distance m, durations s, altitude m, power W, HR bpm, cadence rpm,
temperature °C, energy kcal, grade %, battery %, clock = UTC seconds.

Additions made by the telemetry implementation (2026-12-27; full list in `docs/design/telemetry.md`):
- Producers put raw channels; the store derives `speed` from `wheel_speed`, else `gnss_speed`,
  and `alt` from `baro_alt`, else `gnss_alt`. Other channels: `wheel_revs`, `wheel_mm`,
  `balance` (right pedal %), `gears` = (front idx, rear idx, front teeth, rear teeth), `bat_*`,
  `radar_*` (`radar_targets` a tuple, see telemetry.md), `route_*`, `utc`; `temp` and `grade`
  have history rings too.
- Overlays over the pages (2026-12-29): the radar bar (`ui/radar.py`, decision
  261229-070000-46) draws after the page and the pause frame, before the status bar, banners
  and popups. When it hides, the app calls `page.uncover(surf, dirty, x, y, w, h)` before the
  page renders; a page redraws what lay under that rectangle (cells, the map) in the same frame
  and adds the dirty rectangles (base `Page`: a page redraw).
  The page hint (`ui/pagehint.py`, decision 261230-131900-139: the page position for 2 s after
  a page change) is drawn after the radar bar and given back through the same `page.uncover`.
- GNSS quality channels (`c706.devices.gnss`, docs/design/gnss-view.md): `sats` (used),
  `sats_view`, `hdop`, `pdop`, `vdop` (ratios), `fix_type` (int: 0 none, 2 2D, 3 3D, 4 DGPS,
  5 RTK float, 6 RTK, 7 DR), `gnss_acc` (estimated horizontal accuracy, m), `ttff` (time to
  first fix, s; None until the first fix after a restart). They are put with the sentences that
  carry them; those not in the store's `CHANNELS` table get its 5 s default timeout. Sources
  `gnss_sky` (the diagnostic view; reads as the fix label), `sats_view`, `fix_type`, `hdop`,
  `pdop`, `gnss_acc`, `ttff` are in the Sensors category.
- `Source` also has `.units`, `.category`, `.default_unit(profile)` (use this, not the
  quantity's default) and `.format()`. Extra quantities: `ratio`, `balance`, `heading`, `vspeed`.
  Temperature unit ids are `C`/`F` (suffixes `°C`/`°F`).
- **`hal.clock.utc()` returns an int** (a MicroPython float32 rounds today's date to 128 s).
  The rule holds for every UTC epoch on the device, from the GNSS parser to the FIT file:
  whole seconds as an int, integer arithmetic, sub-second time carried separately as integer
  milliseconds (decision 261230-114500-119; checked on the unix port by
  `tests/mpy/test_utc_int_flow.py`).
- Recording: the app owns a `Recorder(tel, ride, root)`; the stats task calls `ride.tick()` at
  1 Hz. Rides cut off by a crash or power loss (`.fit.part`, listed at start before a new ride
  can begin) are repaired after the first full frame, one file per step of
  `recorder.repair_steps(paths, profile)` (each step in a thread on the device;
  `c706.main.recover_task`). `recover(root)` / `recover_async(root)` remain for tools.
  Details: [telemetry.md](telemetry.md), [replay.md](replay.md).
- Ride history (2026-12-29, decision 261229-165631-75): `app.history` is
  `c706.record.history.get(root)` (None without storage), one summary record per finished
  ride in `<root>/c706/rides/history.bin`; `App.finish_ride` adds the saved ride's record,
  `RideStore.remove()` drops one; `hold()` / `unhold()` around any use of the records.
  Ride graphs (decision 261229-172517-84): `c706.record.series` makes a ride's graph columns
  from its records in steps and caches them in `<root>/c706/rides/graphs/<id>.c7g`.
  Merging rides (decisions 261230-135000-142, 261230-135100-143): `c706.record.merge.Merge`
  makes one FIT file of rides that are parts of one outing, in steps run by its screen
  (`app.merge_job` while it runs; `App.power_off` stops it), and swaps it in under a journal
  (`<root>/c706/rides/merge.json`); `c706.main.sweep_rides` finishes an interrupted swap at
  the start (`merge.recover`) before the ride repair.

- **Store:** one `Telemetry` object holding the latest value and timestamp of every channel
  (`hr`, `power`, `cadence`, `speed`, `distance`, `alt`, `grade`, `temp`, `lat`, `lon`,
  `heading`, `gears`, `battery`, `radar` ...). Producers call `store.put(channel, value)`;
  stale channels (no update for a channel-specific timeout) read as `None` and render as `--`.
- **Ride state:** timer state (stopped / running / auto-paused), ride and lap accumulators,
  derived metrics (averages, maxima, normalised power, ascent, calories, time in zone), updated
  once per second by the `stats` task.
- **History:** 1 Hz rings for graphable channels (`hr`, `power`, `cadence`, `speed`, `alt`),
  sized for the longest graph window (default 600 samples), shared by every field that graphs
  that channel, each with a parallel ring of zone indices.
- **Sources:** a registry maps a source id to how to read it, e.g.
  `power`, `power_3s`, `power_10s`, `power_30s`, `power_lap`, `power_avg`, `power_max`, `np`,
  `hr`, `hr_avg`, `hr_max`, `hr_lap`, `hr_zone`, `power_zone`, `speed`, `speed_avg`,
  `speed_max`, `cadence`, `cadence_avg`, `distance`, `distance_lap`, `ride_time`, `lap_time`,
  `elapsed`, `clock`, `alt`, `ascent`, `descent`, `grade`, `temp`, `calories`, `battery`,
  `laps`, `sunrise`, `sunset`, `gears`, `music`. Each has a label, a quantity (speed, distance,
  power, ...), the units it can show, a history channel (or none) and a zone model (or none).
- **Units:** formatting per quantity with selectable units: speed km/h, mph, min/km; distance
  km, mi, m; altitude m, ft; power W, W/kg, %FTP; HR bpm, %max, %LTHR, zone; temperature °C, °F.

## Page and field configuration

Stored as JSON at `<storage_root>/c706/config/pages.json`, edited on the device or in the
simulator, written atomically (temp file + rename):

```json
{
  "version": 1,
  "pages": [
    {"type": "data", "layout": "6", "fields": [
      {"src": "power_3s", "unit": "W",    "style": "graph", "window": 120},
      {"src": "hr",       "unit": "bpm",  "style": "solid"},
      {"src": "speed",    "unit": "km/h"},
      {"src": "distance", "unit": "km"},
      {"src": "ride_time"},
      {"src": "cadence",  "style": "graph", "window": 60}
    ]},
    {"type": "map", "zoom": 15, "orient": "heading", "fields": [{"src": "speed"}, {"src": "distance"}]},
    {"type": "data", "layout": "2", "fields": [
      {"src": "climb", "scale": 2000},
      {"src": "route_profile"}
    ]},
    {"type": "data", "layout": "2", "bars": false, "fields": [
      {"src": "gnss_sky", "orient": "heading"},
      {"src": "speed"}
    ]},
    {"type": "music"},
    {"type": "gnss", "orient": "heading"}
  ]
}
```

- `style`: `plain` (default), `graph` (zone-coloured history behind the value; only sources
  with a history channel), `solid` (the cell's background takes the current zone colour; only
  sources with a zone model). `window`: graph span in seconds (30..600).
- `bars` (optional, any page type): `false` hides the HR and power bars on that page while
  they are on in the settings; kept only when it is exactly `false` (absent = shown).
- `type`: `data`, `map`, `music` or `gnss` (the GNSS page, `src/c706/ui/pages/gnss.py`; its
  `orient` is `"heading"` or absent for north up; [gnss-page.md](gnss-page.md)).
- `orient` on a field (only for `gnss_sky`, the GNSS diagnostic view of
  `src/c706/ui/gnss_view.py`): `"north"` (default, also when absent) or `"heading"` for the
  sky plot. Map pages have their own page-level `orient` (`"heading"` default, `"north"`) and
  `labels` (absent: at most 8 map labels; `"few"`: 4; `"off"`; decision 261229-172445-72).
- `scale` on a field (only for `climb` and `route_profile`, `src/c706/ui/route_view.py`): the
  metres the chart shows ahead, one of `config.CLIMB_SCALES` (500, 1000, 2000, 5000, 10000) or
  `config.PROFILE_SCALES` (5000 ... 100000); absent = the automatic scale (the rest of the
  climb, or the whole route). Set by a D / E hold on the page or the page menu (decision
  261228-181031-01).
- Layouts are named grids for the 320x480 portrait screen below a status bar, defined in
  `src/c706/ui/layouts.py`: `1`, `2`, `3`, `3t` (1 wide + 2), `4`, `5` (1 wide + 4), `6` (2x3),
  `7` (1 wide + 2x3), `8` (2x4), `10` (2x5). A page has as many fields as its layout has cells.
- Zones come from the rider profile `<root>/c706/config/profile.json` (max HR, LTHR, FTP,
  weight, zone boundaries; Garmin %max-HR and Coggan %FTP defaults as in c606-oss).

## Entry points

`c706.main`: `async main(hal)` is the app coroutine (the simulator awaits it on its virtual-time
loop); `run(hal)` wraps it in `asyncio.run`; `device_main()` builds the C706 HAL, opens the
crash log and runs it (called by the frozen boot, see decision 261227-232028-10). Importing `c706.main` starts nothing.
Time on CPython comes from `c706.compat`'s `_mono_ns` and `utc_now` hooks, which the simulator
patches for virtual time; keep them.

## Tasks

`asyncio` tasks started by `main.py`: `nrf` (reader) and `nrf-handshake`, `ant`, `gnss`,
`sensors` (the sensor manager over ANT+ and BLE), `stats` (`ride.tick()` at 1 Hz), `ui` (input,
render with dirty cells only), `nav` (routes, 1 Hz), `audio` (sound cues through `hal.audio`), the ride repair, the ride
history's catch-up (`history_task`: summaries for rides without one, once after the repair;
[telemetry.md](telemetry.md) "Ride history"), GC (collects right after a frame), and on the
device the watchdog feeder, `mark_ok`, the crash-log monitor and the event log's writer
(`c706.diag.evlog`, once a second, [diag.md](diag.md) "Event log"). Producers never draw; the UI
reads the store. While the Wi-Fi hotspot runs (only while its screen is up,
[wifi-admin.md](wifi-admin.md)) it adds its own tasks: the HTTP server's connections, the DNS
responder and a 1 Hz monitor (phones joined, idle stop, ride moving); they end when it stops.
The map installer ([map-install.md](map-install.md)) adds a task while it joins a network or
fetches the catalogue and one for a download batch (`maps.install.Job.run`, which starts one
short-lived task per download attempt); they end with the pack list's screen.

**Cores.** `mp_task` (asyncio, every task above), `_thread` threads, the NimBLE host, the UART
and LCD interrupts run on core 1. Core 0 has the BT controller, the Wi-Fi task, esp_timer and the
`c7map` raster worker (decision 261230-003452-106; priority 5, below the radio tasks), which
draws the map canvas without the GIL while the UI task polls it (`MapView.poll`), and runs
the route search's slices (`c7route.Router.run`, decision 261230-132500-126) while the thread
that drives the search waits; a search holds the worker and the map is drawn after it.

**Supervision** (decision 261228-104225-28): every long-running task runs under
`main.Supervisor.run(name, factory)`: an exception is printed and written to the crash log,
then the task starts again after 0.1, 0.2, 0.5, 1, 2, 5 s (reset after a minute without
failure; `MemoryError` collects first). The UI restarts with a full redraw, from its second
failure in a row with popups and menus closed, from its fourth on the first page. A task never
resets the unit. A factory must be safe to call again (keep parser state on the object).

**Watchdog** (device): `c706_boot.arm_watchdog(30000)` once `hal.start()` returned;
`main.Watchdog` feeds it every 2 s only when the UI made a frame since the last check (or is in
a supervised back-off), so a blocked loop, a C call that never returns or a stuck UI resets the
unit and the crash log shows it. In the REPL c706_boot keeps feeding it ("parked"). After a
crash loop the REPL powers off after 10 minutes unless a USB host is present. Blocking work
longer than a few seconds belongs in a thread (`main._in_thread`) or in steps that yield.

## Power (`src/c706/power.py`)

`app.power = PowerPolicy(app)`: backlight levels (day, night, dim after a timeout; wake on
input, alerts and ride events), CPU frequency scaling (`hal.cpu_pm`), GNSS power mode, auto
power-off and battery actions, and `shutdown(app)`, the ordered power-off sequence (GNSS park,
ANT+ close, display, BLE, storage, then the nRF's power-off frame). The app calls `apply()`,
`note_input(ev)`, `tick(now)` and `shutdown()` (`App.apply_backlight()` goes through
`apply()`). Details:
[power.md](power.md).

## Diagnostics (`src/c706/diag/`; [diag.md](diag.md))

- `c706.diag`: a self-test that runs without the app (on the device through c706_boot's
  one-shot flag, key E at power-on, or the Settings menu), captures of the raw nRF, GNSS, ANT+
  and BLE traffic, and the files they write under `<root>/c706/diag/`.
- `c706.diag.crashlog`: a persistent fault ring, `<root>/c706/logs/crash.ring` on the eMMC,
  else the vendor's `coredump` flash partition, else RAM. `device_main()` opens it and calls
  `boot()` (reset cause from `c706sys.reset_reason()`), `hal.power_off_ready()` marks a clean
  shutdown, the Supervisor, the asyncio exception handler and c706_boot write records; any
  module may call `crashlog.record(kind, msg)`, which never raises and is rate limited.

