# Hardware-software correctness review, round 2 (2026-12-28)

Scope: the firmware against the hardware it drives, with `docs/research/c706-companion-spec.md`
(stock nRF N74 1.156, offline analysis, not hardware-verified) and `docs/hardware/c706.md` as the
reference. Read: `devices/nrf.py`, `ant.py`, `gnss.py`, `power.py`, `hal/device.py`, `input.py`,
the key and power-off paths in `app.py` and `main.py`, `mod_lcd.c`, `sdkconfig.board` and the
generated `build/firmware/sdkconfig`, `sim/nrf_emu.py`, `tools/flash.py`, the nRF parts of
`diag/`, and the BLE security and link-count settings. The crash-log code is in progress
elsewhere and was not reviewed. No earlier review covers these findings.

Each finding says what was **verified** (in code, in the build output, or by running the code
on the host) and what **needs hardware** (or the ESP-IDF source in the build container). Tests
run: `test_build_flash`, `test_nrf_golden`, `test_devices_nrf`, `test_ant_channels`,
`test_power_source` (109 passed).

## Summary

| ID | Severity | Finding |
|---|---|---|
| HS1 | blocker (until checked) | The image installed into `ota_1` crosses the 16 MB flash boundary; the build has no 32-bit-address cache support and nothing shows the vendor bootloader maps flash above 16 MB |
| HS2 | high | nRF state 3 (started by the charger, reason 4) is treated like a normal start: no GNSS or sensors, power can vanish without a shutdown, and the first-day procedure runs straight into it |
| HS3 | medium | Power-off within the first minute can leave the GNSS receiver powered: `$PAIR650,0` goes out at whatever rate the prober is on, and the nRF does not cut the GNSS rail |
| HS4 | medium | The app's nRF link and ANT manager have no log, and loader / give-up / reject diagnostics are shown nowhere; the boot keys depend on the unverified reason format |
| HS5 | medium | Battery thresholds and the simulator's battery curve do not match the stock gauge table; the "falling voltage" tests can never fire on the nRF's filtered voltage |
| HS6 | medium | MicroPython erases the vendor's NVS partition on two init errors, and the default "going back" does not restore NVS |
| HS7 | medium | Key A still held after power-on opens "Power off?"; the emulator swallows those repeats so the simulator cannot show it |
| HS8 | low | `capture nrf` sends a second power-on exchange with type 1 |
| HS9 | low | `close_all()` at power-off sends one close frame, reports n |
| HS10 | low | A lost key release loses the next hold; a false frame header can drop good frames behind it |
| HS11 | low | After 6.2 days of uptime the link phase falls back to "guard" and ANT stops |
| HS12 | low | Loader detection needs a type-04 reply; `send()` lets any page 24 through in loader phase; nothing asks the mode again |
| HS13 | low | The nRF calendar is never set (`set_rtc()` has no caller); stale "cannot be written" texts |
| HS14 | low | Self-test: key handler is not raw (event 2 invisible), `rejects` not in the report, stale messages |
| HS15 | low | `flash.py`: otadata entries marked invalid or aborted count as valid; both sectors are rewritten |
| HS16 | low | Emulator fidelity: nRF reset, scan terminator, queue drops, double click |

Counts: 1 blocker (a check, not yet a proven fault), 1 high, 5 medium, 9 low.

## Blocker for the first hardware trial

### HS1. The `ota_1` install crosses the 16 MB boundary of the flash

Verified:

- `firmware/boards/MAGENE_C706/partitions-c706.csv:12`: `ota_1` starts at `0xED0000`. Only its
  first `0x130000` bytes (1.19 MB) lie below `0x1000000` (16 MB).
- `firmware/out/c706-micropython.bin` is 2,852,000 bytes, so it occupies
  `0xED0000..0x11884A0`: 1.6 MB of code and read-only data sit above 16 MB. The frozen
  bytecode is at the end of the image.
- `firmware/boards/MAGENE_C706/sdkconfig.board:13` still argues from the old target: "ota_0
  lies below 16 MB, so no 32-bit addressing is needed". Decision 261228-181031-05 moved the
  install to `ota_1` and says "an ESP-IDF application runs from either slot" (line 13) without
  looking at the boundary.
- `build/firmware/sdkconfig:435-437`: `CONFIG_BOOTLOADER_FLASH_NEEDS_32BIT_ADDR_QUAD_FLASH=y`,
  and `CONFIG_BOOTLOADER_CACHE_32BIT_ADDR_QUAD_FLASH` is absent (it depends on
  `CONFIG_IDF_EXPERIMENTAL_FEATURES`, line 2494, not set). In `build/firmware/micropython.map`
  `esp_mspi_32bit_address_flash_feature_check` is a 7-byte stub, so the feature is compiled out.
- The only hardware evidence for an IDF 5.4.2 application under the vendor bootloader is
  c606-oss running from `ota_0`, entirely below 16 MB. The vendor application (11.06 MB at
  `0x20000`) also ends below 16 MB, and `ota_1` was erased on this unit (spec §1). Nothing shows
  that code has ever executed from above 16 MB on a C706.

Why it matters: on the ESP32-S3 the cache reads flash through SPI0 with 24-bit addresses unless
the second-stage bootloader switches it to 32-bit address commands. From memory of the ESP-IDF
SPI flash documentation ("32-bit address support of QSPI flash chips"): space above 16 MB is for
data through the flash driver; mapping code or data above 16 MB needs
`CONFIG_BOOTLOADER_CACHE_32BIT_ADDR_QUAD_FLASH`, an experimental bootloader option. Here the
bootloader is the vendor's and is not ours to configure. The flash ID `1940C8` is a GD25Q256,
which (again from memory) IDF lists for the feature, so the vendor may have enabled it; that
is a guess.

If the vendor bootloader does not map above 16 MB, reads there alias to low flash: the hash
check of `ota_1` fails and the bootloader falls back to `ota_0`, so the vendor firmware starts
as if nothing had been flashed (the benign case); or, if it skips validation, our application
runs aliased vendor code and crash-loops before `c706_boot` can count failed starts (recovery
by esptool over USB only). If it does map it, our application probably runs, unless its own
start-up (octal PSRAM init, MSPI register set-up) undoes the mapping.

Needs checking before the trial (all read-only):

1. In the build container, read IDF 5.4.2's `docs/en/api-reference/peripherals/spi_flash/
   spi_flash_optional_feature.rst` and grep `CONFIG_BOOTLOADER_CACHE_32BIT_ADDR_QUAD_FLASH`
   and `bootloader_flash_32bits_address_map_enable` to see where the mapping is set up and
   whether the application touches it.
2. On the private backup of the vendor bootloader, search for a call to the ROM routine
   `esp_rom_opiflash_cache_mode_config` (literal `0x40000ad4`, little-endian `D4 0A 00 40`).
   Present: the vendor bootloader very likely enables the mapping. Absent: assume it does not.
3. `flash.py` (`check_image`, lines 253-264, checks header and slot size only): warn when
   `slot.off + len(image) > 0x1000000`, and after the reset check which application answered.

Fallback if the answer is no: `--slot ota_0 --overwrite-running` with the verified backup (the
c606-oss path), recorded as a superseding decision. Fix the comment in `sdkconfig.board` either
way.

## High

### HS2. nRF state 3 (charger start, reason 4) is handled like a normal start

Spec §5: with external power the nRF goes `1 -> 3` and powers the ESP with the reduced start
sequence (`H12, H10, L27, H7, pulse 11`): no P0.04, **no GNSS rail (P0.13)**, minimal peripheral
init (only the thermistor and battery reports; "full sensors run in state 5, not in state 3").
The power-on exchange answers reason 4. In state 3 event `09` (cable out, or the charge state
changing to "no charge" with the cable in) runs the output shutdown at once (`3 -> 1`). A long
A makes the nRF itself go `3 -> 5` with the full start sequence, which pulses the panel reset
(P0.11) and P0.15 and switches the GNSS on. The stock ESP shows a charge screen for reason 4.

Verified in code:

- `link.reason` is stored (`nrf.py:763`) and read only by the self-test (`diag/steps.py:296`,
  `945`). `app.py`, `main.py`, `power.py` and the GNSS driver never look at it. The app starts
  the full ride UI, the ANT manager, the GNSS prober and the recorder in state 3.
- `hal/device.py:271-278` resets and initialises the panel once. `mod_lcd.c:108-111` returns at
  once when `lcd.init()` is called again, so there is no way to send INVOFF again after a panel
  reset the nRF did on its own.
- `power.py:529`: auto power-off needs `supply() is None`, so on a charger the unit never turns
  itself off.
- `sim/nrf_emu.py:345-348`: after `E2 02 00 = 0` in state 5 the emulator stays in state 1 with
  the cable in. Spec §5 says the common teardown rechecks external power, and `1 --06--> 3`
  starts the ESP again (inferred from the transition table).

On the bike and on the bench:

- First day, bring-up step 3 ("power the C706 off ... power it on again by holding key A. Leave
  the USB cable connected"): after "Off" the nRF most likely restarts the ESP in state 3, so our
  firmware comes straight back up and looks as if power-off failed. Holding A then makes the
  nRF reset the panel under the running app (colours inverted or a blank screen until the next
  ESP reset), and the app answers the same hold with "Power off?".
- Charging at home, unit off: our firmware runs the whole time with the ride UI, the GNSS
  prober cycles baud rates against an unpowered receiver, no barometer, and a ride can be
  started without GNSS or elevation. Pulling the cable cuts the ESP's power without
  `shutdown()`: no FIT finalisation, no sync or unmount of the vendor's FAT volume.

Needs hardware: the re-entry into state 3 after power-off with the cable in, the panel state
after the nRF's own reset, whether ANT works in state 3, what P0.04 powers.
Fix: act on the reason. For reason 4 show a small charge screen (battery, "hold A to start"),
do not start ANT, GNSS probing or recording, keep eMMC writes to a minimum and synced. On the
first A hold in that mode wait about a second, call `request_exchange()` (reason 6 confirms
state 5), reset and re-initialise the panel and touch, and start the rest. Give `lcd` a way to
send INVOFF again (send it on every `init()` call, before the early return). Make the emulator
re-enter state 3 after a power-off with the cable in, and add a simulator test that starts in
state 3, unplugs, and starts with A.

Status 2026-12-30 (external review 30a): built without hardware: `App.charge_started()` and a
2 s sync of the ride file in that state, so a pulled cable costs at most 2 s of a ride. The
charge mode proposed above (no ANT, GNSS probing or recording on reason 4) **is not built, by
the owner's decision** (261230-135200-144: charging while riding stays possible); a ride cut
that way is recovered and can be merged with the ride that follows (power.md, "Charger
start"). The bench steps listed there stay.

## Medium

### HS3. Power-off in the first minute can leave the GNSS receiver on

Verified: `Gnss.park()` (`gnss.py:1080-1085`) writes `$PAIR650,0` at the UART's current rate.
Until the first valid sentence, `probe_step()` (`gnss.py:1033-1050`) rotates through 115200,
921600, 460800, 230400, 9600 every 2 s. `power.shutdown()` (`power.py:694-701`) calls `park()`
whatever the prober is doing. c706.md and the driver's own notes say the first NMEA can take
about a minute after the wake. Spec §5: the command shutdown sequence is `L11, L15, L12, L7, L4,
L10, H27, L23`; "P0.13 is not explicitly cleared here", so the nRF leaves the GNSS rail on in
standby.

Scenario: the rider switches on, changes a setting and switches off within a minute. Four times
in five the park command goes out at the wrong rate; the receiver keeps acquiring with the unit
"off" and drains the battery in the bag. Needs hardware: that P0.13 stays high in state 1, and
what the receiver draws when not parked.

Fix: when no rate is locked, `park()` sets 115200 (the C706's rate) before writing, as
`device.park_gnss()` already does; if no sentence was seen this session also send
`E2 02 07 .. 00` (P0.13 low) just before the power-off frame. The same applies to
`power_off_now()` when the receiver was switched to another rate.

### HS4. nRF link diagnostics reach nobody; boot keys hang on the reason format

Verified:

- `main.py:161` builds `NrfLink(uart, app.tel, hal.clock, hal.clock, None)` and `main.py:173`
  builds `AntManager(..., None)`: both logs are `None`. "nRF reports loader mode", "no power-on
  reason after 16 tries", every `rejected ...` line and the identity line are dropped on the
  device. `last_diag`, `loader_seen`, `handshake_gave_up` and `rejects` have no reader in
  `src/c706` outside `nrf.py`; no page shows the link phase. The spec asks that a loader
  indication "raises a diagnostic" (§9, ESP order 2); today ANT just stays closed.
- `parse_reason()` (`nrf.py:377-385`) accepts one exact layout (type 04, 8 bytes, `p[2:4] = 0`,
  `p[4] = p[7] = FF`, reason 4/5/6). That layout comes from offline analysis and one C606
  capture. If the wire differs in a padding byte, `alive` never becomes true, and then:
  `_boot_key` (`hal/device.py:284`) ignores B and E (no REPL or self-test from the keys), ANT
  never opens, `power._link_live()` is false so F0 counts as stale. Keys, battery and the panel
  reset still work, so the unit looks healthy.
- The self-test report has frame kinds and counts but not `link.rejects`, `link.mode` or
  `handshake_tries` (`diag/steps.py:256-367`); c706.md promises "rejected frames".

Fix: pass a rate-limited log (console and a crash-log note for loader, give-up and the first
rejects of each kind); show phase, reason, version and `last_diag` on the status page; put
`rejects`, `mode`, `handshake_tries`, `exchanges` into the self-test data; let the boot keys use
the first received frame instead of `alive`. Consider accepting a reason frame with odd padding
(counted in `reserved_odd`) instead of refusing the whole link over a reserved byte.

### HS5. Battery numbers do not match the stock gauge; the trend tests cannot fire

Spec §6: the gauge table runs 0 % = 3000 mV, 25 % = 3547, 50 % = 3811, 75 % = 4007,
100 % = 4320 mV, and full forces 4335 mV: a 4.35 V cell. The reported voltage is a filtered
value: above 3284 mV it moves at most about -0.04 / +0.2 mV per one-second sample, below it
-0.1 / +0.2; it never decreases in charge states 0 and 2 (raw F0 0) and never increases in
state 1. The stock ESP powers off at 1-5 %.

Verified in code:

- `power.py:74-81`: `CRIT_MV = 3400` is the primary trigger; the percentage is used only when
  no voltage arrives. 3400 mV lies between the table's 0 % and 25 % points; by straight
  interpolation about 18 %, less on a real curve (the points in between were not extracted).
  The unit is likely to announce "Battery empty" and power off well above 5 % on screen,
  possibly before the 5 % banner.
- `power.py:90-94`: `TREND_MV = 15` over 120 s. The filter can fall at most about 5 mV in that
  window, so `tr > -TREND_MV` in `supply()` (`power.py:402`) and `defer_critical()`
  (`power.py:470`) is always true. "Confirmed charger" reduces to fresh raw 0 and 4100 mV or
  more (about 80 % on this cell), and with a USB host the critical shutdown is deferred down to
  the 3300 mV floor whatever the cell does.
- `sim/nrf_emu.py:126-133`: the emulator's curve is 5 % = 3500 mV, 100 % = 4180 mV and follows
  the percentage without the filter. In the simulator 3400 mV is 2.5 %, so the banners come
  before the shutdown; on the device the order is likely reversed. Driver and emulator share
  the 4.2 V assumption.

Needs hardware: the real curve under load (design/power.md lists the thresholds as guesses).
Fix: until measured, make the gauge percentage the primary criterion (stock's 5 %) with a
voltage floor near the table's low end as the independent protection; drop or re-derive the
trend tests from the filter's limits; give the emulator the spec's table points and slew
limits, so the power tests run against the documented behaviour.

### HS6. Our firmware can erase the vendor's NVS, and the default restore leaves it changed

Verified: `firmware/micropython/ports/esp32/main.c:244-249` (`boardctrl_startup`) calls
`nvs_flash_erase()` when `nvs_flash_init()` returns `ESP_ERR_NVS_NO_FREE_PAGES` or
`ESP_ERR_NVS_NEW_VERSION_FOUND`. The vendor `nvs` partition is 16 KB (`partitions-c706.csv:7`)
and holds the vendor's data. `CONFIG_ESP_PHY_CALIBRATION_AND_DATA_STORAGE=y` and the bond store
write into it in normal operation. `tools/flash.py` and decision 261228-181031-05 promise only
that the tool never touches NVS. bring-up.md, "Going back": the default restore is `ota_0` +
`otadata`; NVS comes back only with `--full`.

Scenario: the vendor NVS has no free page or was written by a newer IDF; our first boot erases
it without a word, and after "going back" the vendor firmware starts with empty settings
(pairing, Wi-Fi, whatever it keeps there). The backup has the data; the documented default
does not restore it. Needs hardware: what `nvs_flash_init` returns on this unit.

Fix: add a patch that does not erase (log, run without NVS, bonds in RAM); record in the
self-test whether `nvs_flash_init` succeeded and how many entries are free; make "going back"
restore `nvs` by default, or say plainly that `--full` is the normal way back.

### HS7. Key A held through power-on opens the power-off prompt

Spec §1 (1.156) and §5: key reports are sent in states 3 and above; the long A that starts the
unit posts event `02`, and the repeats (event 4 every ~240 ms) and the release (5) go to the
UART for as long as the key is down.

Verified: `input.py:78-82` turns the first 4 it sees for a key into HOLD; `app.py:791` and
`822-830` open "Power off?" on A HOLD when no ride is on. Nothing discards holds that began
before the link came up (`hal/device.py:286-289` relies on exactly those repeats for B and E).
`sim/nrf_emu.py:931-937` stops the repeats and swallows the release after a power-on hold
("the booting ESP does not see the release"), so the simulator cannot show the problem.

Scenario: the owner holds A until the screen shows something (our first picture comes several
seconds after the nRF switches the ESP on). The first screen is "Power off? Press A again":
harmless, but the first impression on day one. Needs hardware: boot time against hold time.

Fix: in `NrfLink`, mark keys whose first event after the link comes up is a 4 as "held from
before" and pass nothing for them to normal handlers until their release; keep the raw path
for the boot keys. Make the emulator send the repeats and the release.

## Low

### HS8. `capture nrf` repeats the power-on exchange, with type 1

`src/c706/diag/captures.py:111` sends `E2 02 00 00 00 01 00 00` as `TYPE_QUERY` two seconds
after the rig started, through `link.send()` (not `request_exchange()`). Spec §4: "Do not
treat type 01 as read-only"; §5: both types repeat the exchange. Nothing is open yet, so the
effect is a second teardown, a restarted 8 s guard and a second page 27 (address and name) in
the capture. The first exchange is already captured (the taps are attached before
`rig.start()`). Remove the send, or make it an explicit option.

### HS9. `close_all()` sends one close, the shutdown reports n

Verified by running it: three connected channels, `close_all()` returns 3, one frame
(`17 78 00 00 00 01 00 00`) is written and two stay queued. `_close()` queues each close with
`CLOSE_GAP_MS = 500` (`ant.py:596-598`), `pump()` stops after the first (`ant.py:536-546`), and
`power.shutdown()` (`power.py:707-711`) naps at most 300 ms with no further pump. In state 5
the nRF's own teardown closes the channels after the power-off command, so nothing is lost;
in state 3 (no `04` row) they would stay open. Send one `17 00 .. 01` (type 0 closes all,
spec §8 item 5) instead.

Status (2026-12-30, external review fixes): `power.shutdown()` pumps the manager's queue
until every close is out (finding 30b). The single close-all frame was not used: it is
not verified on the unit.

### HS10. Lost release, lost hold; a false header can drop good frames

Verified by running it: after 4, 4 with the release lost, the next hold arrives as REPEAT
(`input.py:78-86`) and `NrfLink`'s hold handlers do not fire (`nrf.py:920-925`): one
power-off hold of A does nothing. Treat a 4 more than about 600 ms after the previous one as
a new hold, in both places. Related: when a length byte is corrupted into a larger valid
value, `FrameParser._scan` waits for that many bytes (`nrf.py:315-317`); on a quiet link the
250 ms expiry then drops the whole buffer, complete frames behind the false header included
(`nrf.py:263-268`). On expiry skip one byte and rescan instead of clearing.

### HS11. The phase falls back to "guard" after 6.2 days

Verified by running it: `phase` (`nrf.py:549-559`) recomputes the age of `reason_ms` on every
call; `ticks_diff` goes negative after half the tick period (2^29 ms). `ready()` turns false,
the ANT manager tears down and nothing reopens for another 6.2 days. A unit left on a charger
for a week (HS2: it never powers off there) has no ANT sensors on the next ride. Latch
`PHASE_READY` in `_phase` once reached; reset it only in `_on_reason`.

### HS12. Loader handling

- `_mode()` (`nrf.py:796`) rejects a mode reply that is not type 04. That type is known only
  for the application (spec §2); a loader answering with another type is counted as a reject
  and gets up to 16 power-on and GNSS commands. Accept mode 0 for any type: stopping traffic
  is the safe result.
- `send()` (`nrf.py:605`) lets any payload starting with `24` through in loader phase,
  including operation `00`, the handoff request. Nothing sends it today; compare against
  `QUERY_SLAVE_MODE` exactly and refuse `24 00`, `25` and `26` in every phase (spec §4).
- After loader phase nothing asks the mode again (`nrf.py:1008-1009`).

### HS13. The nRF calendar is never set

`NrfLink.set_rtc()` (`nrf.py:667-685`) matches §7 and golden vector 11 and has no caller.
`hal/base.py:76-78` still says the RTC "cannot be written yet" and `diag/steps.py:335` "no RTC
write command is known". The calendar the vendor firmware last set drifts, and once the
retained RAM is lost (flat cell) every report is below the minimum and ignored, so there is
no time of day before a GNSS fix on every start. Set it from a GNSS fix when it is more than
a few seconds off, once per power-on, and add the set to the self-test.

### HS14. Self-test details

- `diag/core.py:128` registers a non-raw key handler, so an event 2 reaches the `keys` step as
  two clicks, although that step is meant to show whether N74 sends 2. Use `raw=True`.
- `diag/steps.py:365` blames a missing sensor stream on the power key; the spec's cause is
  state 3. The step can check `link.reason` and say so.
- `link.rejects` is not in the report (HS4).

### HS15. `tools/flash.py` otadata handling

Checked against the ESP-IDF format: entry layout (`<I20sII`, 32 bytes), CRC
(`crc32(seq, 0xFFFFFFFF)`; `ota_entry(1)` gives `9A 98 43 47`, the bytes of the IDF's
initial otadata as I remember them),
slot rule `(seq - 1) % n`, the new entry in the sector that does not hold the highest valid
one, state `0xFFFFFFFF`, read-back before the reset: all correct. Two details:

- `otadata_selected()` and `otadata_select()` (`flash.py:182-222`) treat an entry with
  `ota_state` INVALID (3) or ABORTED (4) as valid. The bootloader does not
  (`bootloader_common_ota_select_invalid`). On a unit where the vendor's rollback aborted an
  update, the tool would name the wrong slot as running and write over the vendor
  application. Treat those two states as invalid.
- `flash.py:487-492` writes all 8 KB of otadata, so the sector with the vendor's entry is
  erased and rewritten with the same bytes. Write only the 4 KB sector that changes; an
  interrupted write then cannot touch the vendor's entry.

### HS16. Emulator fidelity (`sim/nrf_emu.py`)

Page layouts, both exchange orders, repeated-exchange teardown, F0 on events only, RTC type
05, sensor subtypes and rates and the ANT status rules follow the spec. The framing code it
shares with the driver is checked against the spec's 24 vectors (`tests/test_nrf_golden.py`).
Differences that can hide driver bugs, besides those in HS2, HS5 and HS7:

- `_nrf_reset()` (`401-410`) models the reset after the B+C chord as "back to state 5, ESP
  restarted". The spec's path is an ordinary reset with no retained marker: cold init, state
  1, outputs off, and another long A to start.
- `SCAN_TERMINATOR` (`115-117`) defaults to flag 0. Spec §8: the terminal report goes through
  the serializer that "normally sets flag 1". The driver accepts a zero identity with flag 1
  (`ant.py:832`); make that the default variant or test both.
- The nRF's ten-slot receive queue (the eleventh frame is dropped) is not modelled.
- Event 2 is never produced. `NrfLink._key` turns a 2 into two clicks (`nrf.py:931-935`);
  whether stock sends 1 then 2, or 2 alone, is unknown, so a real 2 could become three clicks.

## Checked, no finding

- Framing: CRC-16/XMODEM, N limits (5..0x84 at run time, separate trace limit), type range,
  resync: match §4. The 24 golden vectors pass.
- Handshake: mode query once, 50 ms, power-on plus GNSS wake each second, back-off, 16 tries;
  a reason is accepted without a mode reply; identity and F0 in either order, each validated
  alone; a second exchange restarts the 8 s guard and tears the ANT bindings down; no retry
  while the ANT manager is busy.
- Power-on, power-off, panel reset (`E2 02 09 .. 02`, then 150 ms) and GNSS wake frames are
  byte-identical to the vectors. `sensor_rate()` (control 08, coupled to the charge limit) has
  no caller, which is right.
- RTC reports (zero-based month, 5-bit day, types 04 and 05, minimum time) and the set frame.
  F1: subtype and exact length, no gyro, raw accelerometer kept; only the barometer values
  have a consumer. Keys: LE16 index, event minus 0x8000; a 5 without a 4 becomes a click.
- F0: raw 0 charging or full, non-zero no charge; a supply counts only when confirmed; the
  critical shutdown never depends on F0 or the USB host alone.
- ANT: 16-bit numbers and transmission type in open, status, scan and storage; 1.156 status 4
  treated as "loss or close" with data age, intentional close and deadline tracked apart; no
  repeated open on a live channel; one binding per type; Di2 01 -> 80. Pages to sensors use
  `type 2 / cmd <type>`, which §8 shows reaching the radio call in emulation (c706.md's "on a
  guess" is out of date).
- HAL against c706.md and spec §11: UART2 TX 42 / RX 41 and UART0 TX 1 / RX 0 at 115200 8N1
  (RX rings 8 KB and 12 KB; the module comment says 6 KB); LCD pins, 20 MHz, byte swap, 4 px
  windows; backlight GPIO10; touch on I2C0 21/12; GPIO43/44 high; eMMC slot 1, 4-bit, CLK 13,
  CMD 14, D0-D3 16/17/18/15, 40 then 20 MHz, never formatted, pull-ups set per pin before the
  lazy card init (`machine_sdcard.c`, `machine_pin.c` read; untested on hardware).
- BLE: 8 connections, 10 controller activities, Secure Connections on, pairing and bonding
  enabled in the port; `config(bond, le_secure, mitm, io=display only)` and the passkey action
  codes match NimBLE; the passkey comes from `os.urandom`. Not checkable off hardware: eight
  live links while scanning, and coexistence with the stock nRF application's own BLE role
  (advertising as `74_<id>` or scanning, depending on a UICR value nobody has read; spec §8).
- Audio: only a read-only I2C probe for the ES8311 at 0x18 on the touch bus (whether the codec
  is on that bus is unknown). GNSS: `$PAIR650,0`, `$PAIR001` acks, `$PAIR732` (marked
  untested), aiding one command at a time; nothing else is sent by default.

## Places where the code assumes what the spec calls unknown

Each is a finding above or already marked unverified in the code.

| Assumption in the code | Spec says | Where |
|---|---|---|
| A reason frame has exactly the analysed layout | offline analysis only | `nrf.py:377-385` (HS4) |
| Reason 4 and 6 need no different handling | 4 = state 3, reduced start, no GNSS rail | `app.py`, `main.py` (HS2) |
| A loader's mode reply is type 04 | type known for the application only | `nrf.py:796` (HS12) |
| Event 2 replaces both clicks | "possible double click", never seen in replay | `nrf.py:931-935` (HS16) |
| 1024 counts per g; Pa and degC x100 | scale unknown; units inferred | `nrf.py:150`, `958-971` (marked) |
| 3400 mV is empty, 4100 mV is full | table 3000..4320 mV, filtered report | `power.py:74-94` (HS5) |
| The nRF stays in state 1 after power-off | teardown rechecks external power | `sim/nrf_emu.py:345-348` (HS2) |
| The receiver is parked at power-off | P0.13 not cleared by the shutdown | `gnss.py:1080-1085` (HS3) |
| The vendor bootloader maps flash above 16 MB | not examined | decision 261228-181031-05 (HS1) |
| The scan ends with flag 0 or a zero identity | terminal payload not established | `ant.py:824-834` (deadline covers it) |
