# First hardware trial risk: review round 2 (2026-12-28)

Scope: everything that decides whether flashing this firmware onto the owner's only C706 is safe
and can be undone with the case closed. Read: the brief (`docs/research/c706-esp32-brief.md`),
companion spec §§1-6, 9-11, `tools/flash.py`, `tools/bringup.py`, `tools/bringup_repl.py`,
`docs/hardware/bring-up.md` (as of 22:08; it was edited during this review), `c706_boot.py`,
`src/c706/devices/nrf.py`, `hal/device.py`, `power.py`, `main.py`, `diag/`, the board config, the
built `build/firmware/sdkconfig`, MicroPython's `ports/esp32/main.c` and the IDF 5.4.2 sources in
the pinned build image. Ran `tests/test_build_flash.py` (22 passed) and one check of
`flash.otadata_selected`. No device, no builds. The crash-log code is in progress and was only
read for what it writes and where. `nrf.py`, `hal/device.py` and `bring-up.md` changed while I
read them; line numbers are as of 22:16 and the function names are given where it matters.

## Verdict

No-go until the two blockers are fixed; both are small. After that the trial is a reasonable
risk: I found no code path that sends the nRF a loader handoff, an update page or a diagnostic
acknowledgment, nothing that burns eFuses or writes the bootloader or partition table, and the
console configuration keeps the ROM loader reachable while the ESP is awake and powered. The
largest open question is not in our code: the image now sits across the 16 MB flash boundary,
which no one has run on this hardware (F3).

Findings: 2 blockers, 3 high, 9 medium, 6 low.

## Blockers

### F1. Rollback rewrites a 15 MB slot before the 8 KB that matters (blocker)

Evidence, verified in code: `tools/bringup.py:274-277` (`RESTORE_SETS["ota"] = ("ota_0",
"otadata")`), `:296-307` (plan written in that order); `tools/flash.py:510` (app slot first,
`otadata` last), `:526-527` (a record without an app slot is refused). Decision
261228-181031-05 and `bring-up.md:77-78` promise "a single `otadata` write". No command does
that.

What goes wrong: the firmware misbehaves and the owner runs the documented default,
`tools/bringup.sh restore -p PORT`. Its first act is to erase and rewrite all 15,360,000 bytes of
`ota_0`, the vendor application that was never touched and is the reason rollback is cheap. If
that write is interrupted (cable knock, laptop sleep, or the nRF cutting ESP power in state 3,
F4), the vendor slot is half erased and `otadata` still selects our image. The unit is then one
more failed write away from having no working application. `flash.py restore` is better (it
rewrites `ota_1`, and an interrupted write there makes the IDF bootloader fall back to `ota_0`),
but it still does 15 MB of work first and has no read-back.

Fix: make the default restore write only `otadata` from the verified backup, read it back, check
`otadata_selected()` equals the manifest's value, then reset. Keep the `ota_0` rewrite behind an
explicit flag, and in every mode write `otadata` first. Until then use the `flash.py restore`
form (rollback sequence below), not `bringup.sh restore`.

### F2. The crash-loop power-off can leave the ESP in deep sleep with no wake source (blocker)

Evidence, verified in code: `c706_boot.py:193-204` (`power_off()`: power-off frame, 2 s, then
`machine.deepsleep()` with no time), reached from `_tick` at `:140-144` after 10 minutes in the
crash-loop REPL without a USB host. `c706sys.usb_host()` is `usb_serial_jtag_is_connected()`
(`mod_c706sys.c:137-138`), which is false for a wall charger and for a sleeping laptop.
`bring-up.md:332-334` says esptool reaches the ROM loader "either way ... at any time".

What goes wrong: the app fails three times on the first evening and the unit is left on a
charger or a laptop that goes to sleep. After 10 minutes the boot code sends the power-off
frame. If the nRF does not cut power (the link has never run on this unit: wrong framing, nRF in
state 2 after a chord, any link fault), the ESP enters deep sleep forever. USB-Serial-JTAG is off
in deep sleep, so the port disappears and esptool cannot connect. Getting out needs the nRF to
power-cycle the ESP: unplug and replug in state 3, or the B+C chord then long A in state 5 (spec
§5, unverified on hardware), or waiting for the battery to run flat. This is the only place where
our own code makes the ESP unreachable over USB, and it is on the path taken when both the app
and the nRF link are broken.

Fix: never sleep without a wake source. Use a timed deep sleep (for example 30 minutes, then the
normal boot and REPL window again), or stay in the REPL when the power-off frame had no effect.
Correct `bring-up.md:332-334`: the ROM loader is reachable only while the ESP is powered and
awake; say how to wake it (long A, plug in, chord).

## High

### F3. The image crosses the 16 MB flash boundary; nothing has run there (high)

Evidence, verified: `firmware/out/build-info.json` (`size` 2,852,000, `partition_offset`
15,532,032 = 0xED0000): bytes from image offset 0x130000 on (1,606,816 bytes, 56 %) lie above
0x1000000. `sdkconfig.board:13` and `docs/research/c606-oss-survey.md:80-81` still say "`ota_0`
lies below 16 MB, so no 32-bit addressing is needed"; decision 261228-181031-05 says "an ESP-IDF
application runs from either slot" without addressing this. `build/firmware/sdkconfig:435-437,
2494`: `BOOTLOADER_FLASH_NEEDS_32BIT_ADDR_QUAD_FLASH=y`, `IDF_EXPERIMENTAL_FEATURES` unset, so
`BOOTLOADER_CACHE_32BIT_ADDR_QUAD_FLASH` ("allows the CPU to access 32-bit-address flash beyond
16M range", IDF `bootloader/Kconfig.projbuild:109-116`) is off. In IDF 5.4.2 that option only
adds a call in the bootloader (`bootloader_flash_config_esp32s3.c:296-297`), so our application
depends entirely on the vendor bootloader having put the cache into 4-byte addressing. The vendor
application (11,061,520 bytes at 0x20000, spec §1) ends near 0xAAC900 and `ota_1` was erased, so
this unit has never executed from above 16 MB. The c606-oss precedent is `ota_0` only.

What can happen on first boot (needs hardware):
1. The vendor bootloader cannot read above 16 MB: the image hash fails, an IDF bootloader then
   tries `ota_0`, and the vendor firmware comes up as if nothing was flashed. Harmless.
2. It maps correctly and the firmware runs.
3. It maps, and something in our start-up or a later flash write disturbs the cache setup: a
   panic at an arbitrary point, possibly before Python, where the three-failure count does not
   apply (it is written at `c706_boot.py:273`). A panic is a CPU reset in the IDF, so the USB
   port should stay up and esptool should still connect.
4. This is also the first esptool write above 16 MB on this unit (the spec only read there). If
   the stub's write or erase wrapped to the low 16 MB it would destroy the bootloader, table and
   the start of `ota_0`. `flash.py:487-497` resets without checking. `--no-stub` (`flash.py:558`)
   must not be used for this write: the ROM loader has no 4-byte addressing (not verified here).

Fix: in `flash.py`, after writing the slot and before writing `otadata`, read back the first
0x20000 bytes and the head of the other app slot and compare with what was read before the
write; stop without a reset if they changed and print the `--everything` restore. Have `check`
print that the image crosses 16 MB. Correct the three stale statements. Put the outcomes above in
`bring-up.md` so outcome 1 is recognised. Not a blocker: every outcome leaves the ROM loader and
the verified backup.

### F4. Power-on reason 4 (nRF state 3) is ignored; unplugging then cuts power mid-write (high)

Evidence, verified in code: `nrf.py:98-101` defines the reasons; the only reader of
`link.reason` is the self-test (`diag/steps.py:296-297`). Spec §5 table (`3 / 09 -> 1`: stop
UART, output shutdown), §6 ("State 3 reacts to either `09` by shutting down outputs"), §9 replay.
`bring-up.md:84-91` (power off, then hold A, "Leave the USB cable connected"), `:148-150` ("you
may unplug the USB cable during a capture"), `:156` (unplug for 20 s).

What goes wrong: the natural way to start the day is to plug the switched-off unit into the
laptop. The nRF is then in state 3 and stays there through the flash. Our app runs its full UI
with reason 4, mounts the eMMC and writes. The first unplug (the capture steps ask for it) makes
the nRF cut ESP power at once: no shutdown sequence, the capture file is truncated, and a FAT
write may be torn. The same happens with the cable in if the charge state turns to "no charge"
(spec §6). The stock ESP formats the card when its mount fails with FatFs result 13 or 2 (spec
§11); a torn write near the volume's first sectors is the one way we could contribute to that.
In state 3 the spec's pin sequences start neither the full sensors nor the GNSS rail, so
self-test results would mislead. "Power off" with a cable in is expected to restart the ESP in
state 3 (the teardown rechecks external power), so step 3 as written does not reach state 5.

Fix: procedure first: do the whole day in state 5 (cable out, long A, vendor UI up, then plug
in), and require power-on reason 6 (the self-test's `nrf_power_on_reason`; the app does not
print it, F20) before any capture or unplug. Code: on reason 4 show a notice ("started by the
charger: unplugging switches the unit off"), do not start a ride, and keep eMMC writes to a
minimum. Correct `bring-up.md` steps 3 and 6.

Status 2026-12-30 (external review 30a): built: the ride file is synced every 2 s while the
last power-on reason is 4 (power.md, "Charger start"). The refusal of a ride proposed above
**is not built, by the owner's decision** (261230-135200-144: charging while riding stays
possible). A notice on reason 4 is not built either.

### F5. Step 0 tells the owner to use a vendor USB disk mode the spec could not find (high)

Evidence: `bring-up.md:37-42`. Spec §11: the only callers of the stock USB mass-storage init are
in factory handling; plugged in normally the unit shows only USB Serial/JTAG; "Avoid the factory
controls". Spec §2: the factory menu can start the update path for nodes 73 and 74.

What goes wrong: the owner plugs in, sees no disk, and goes looking through vendor menus for the
mode the document names. The factory menu is the one place from which the stock firmware can
start an nRF update, which is the only unrecoverable failure in this project. On this unit
`APP/` was empty at the snapshot, so it should find no file, but the document should not point
there. Meanwhile nothing copies the rides: our tools pull only `c706/diag` and `c706/logs`
(`bringup.py:49`).

Fix: replace step 0 with: sync rides to the phone with the vendor app; do not open the vendor
factory or update menus; treat the eMMC as not backed up. Optionally add a read-only pull of
`FITS/` and `CONFIG/` through our raw REPL after the storage step passes.

## Medium

### F6. `otadata` entries marked invalid or aborted are read as valid (medium)

Evidence, verified by running it: `flash.py:182-198` ignores `ota_state`. With sector 0 = seq 1
(valid) and sector 1 = seq 2 (aborted), `otadata_selected()` returns `ota_1`; the IDF bootloader
skips that entry and boots `ota_0`. `--slot other` (`:423-426`) would then install over the
running vendor application. Not the case on this unit per spec §1 (OTA0 selected, OTA1 erased),
so it bites only after a failed vendor update. Fix: treat state 3 and 4 as not selectable, as the
bootloader does; refuse to write a slot that holds an application image unless told to; have
`bringup.py flash` pass `--slot ota_1` for this unit.

### F7. `restore` uses the newest backup, which can be one taken after flashing (medium)

Evidence, verified in code: `bringup.py:191-199` (newest verifying `vendor-*` directory),
`:281-283`. A second `tools/bringup.sh backup` after our firmware is installed is also named
`vendor-<stamp>`; its `otadata` selects our slot. `restore` then reports "vendor firmware
restored" and the unit still boots ours. Fix: record in the manifest whether `otadata` selects a
slot whose image is the vendor's; refuse such a backup for `restore` unless named with
`--backup`; prefer the oldest.

### F8. Three writers touch the vendor `nvs`; the flash-time backup does not include it (medium)

Evidence, verified in code: MicroPython erases the whole NVS partition when `nvs_flash_init()`
reports no free pages or a newer version (`ports/esp32/main.c:244-249`); the PHY stores
calibration there when BLE starts (`sdkconfig:1346`); bond keys go to namespace `c706ble`
(`ble/bonds.py:40-78`). `flash.py:463` backs up only the slot and `otadata` at flash time; the
full backup may be older (spec §10 warns against reusing it after stock use). Scenario: the
vendor firmware loses its Wi-Fi list or device blob; `restore --full` brings back an older NVS.
Fix: add `nvs`, `phy_init` and `coredump` (84 KB together) to the flash-time backup, and replace
the erase path through `MICROPY_BOARD_STARTUP` with init-without-erase plus a console warning.

### F9. The watchdog is armed after the HAL is up; a hang before that never resets (medium)

Evidence, verified in code: `main.py:575-587` arms it after `_start_hal()`; `device.build()`, the
crash-log open, `App()`, BLE registration and the panel bring-up run before (`main.py:614-621`).
A hang there (eMMC, panel, a loop without an await) leaves the unit frozen with the failure count
at 1, so the three-failure REPL never comes. Ctrl-C works for a Python loop and esptool for a C
hang, but on battery the unit stays on until it is flat (keys do not power off without the app).
Fix: arm the watchdog in `c706_boot.start()` before importing the app, with a start-up budget.

### F10. The first boot runs the whole app before anything is checked (medium)

Evidence, verified in code: `flash.py:497` resets; `c706_boot.py:56, 269` gives a 1 s Ctrl-C
window that no tool uses after a flash; `bringup.py:324-347` can only interrupt an app that is
already running; `diag/devhal.py:27-45` builds every part whatever `--steps` says. So the first
contact mounts the eMMC and writes to it, runs the nRF exchange, starts BLE (NVS write) and
drives the panel, in one go. Fix: an option on `bringup.py flash` that sends Ctrl-C for a few
seconds after the reset so the first boot stops in the REPL, and a self-test mode that builds
only the parts its steps need (`system` alone first, then `storage`, then `nrf`).

### F11. GPIO43/44 are driven high by default, unlike the build proven on a C706 (medium)

Evidence: `hal/device.py:57, 198-201, 258-262`, `diag/devhal.py:27-28`; `c706.md:35, 46-48`
(c606-oss does not drive them on the C706 and its panel works; the vendor does only on a
hardware-variant flag). Scenario: on this board revision the pins are wired to something that
drives them; two push-pull outputs then fight for as long as the firmware runs. Needs hardware or
a schematic to rule out. Fix: default `aux_high=False`, as verified hardware does; turn it on
only if the panel stays dark.

### F12. Read-only tool commands leave the ESP in the loader; no reset command (medium)

Evidence, verified in code: every esptool call uses `--after no_reset` (`flash.py:278-284`); only
`flash` and `restore` reset (`:295-296`). `backup` (`bringup.py:236-239`), `flash.py info`,
`--dry-run` and `crashlog --flash` (`bringup.py:594-601`) end with the ESP in the ROM loader.
The screen freezes, the vendor firmware is not running, and in state 5 key A does not power off
(the nRF only forwards it). An owner who stops after the backup may think the unit is dead and
its battery drains. Fix: reset at the end of those commands, add a `reset` subcommand, and say
so in the document. `bring-up.md:127-128` (added today) has the esptool line that does it.

### F13. `NrfLink.send()` has no deny-list for the nRF's dangerous pages (medium)

Evidence, verified in code: `nrf.py:614-628`. In loader phase it passes anything starting with
`24`, which includes the handoff `24 00`. Nothing in the tree sends `01/24` op 0, `01/25`,
`01/26` or `E2 02 00` value 3 (grep of `src/`, `firmware/boards`, `c706sys`; ANT pages use only
whitelisted device types, `ant.py:135-136, 602, 905`), so this is a guard, not a live fault. A
REPL session or a later feature is one line away from the only unrecoverable command. Fix:
refuse in `send()`, always: cmd `01` page `24` unless op is `01`, pages `25` and `26`, and
`E2 02 00` values other than 0 and 1; count and log refusals; test it.

### F20. The app gives the nRF link no logger, so the first boot says nothing about it (medium)

Evidence, verified in code: `main.py:161` (`NrfLink(uart, app.tel, hal.clock, hal.clock, None)`),
`:173-174` and `:187` (ANT and GNSS the same). `link.last_diag`, `loader_seen` and
`handshake_gave_up` are read by nothing outside `nrf.py`. `docs/design/devices.md:401` expects
"power-on reason 6" in the log. Scenario: on the first boot the nRF answers with reason 4, or
reports loader mode, or rejects our frames; the console shows only `nrf: no answer in 1500 ms`
when it is completely silent, and nothing otherwise. The owner cannot tell state 3 from state 5
(F4) without the self-test. Fix: pass `_log` to `NrfLink` (its messages are already
rate-limited), and put loader mode and a given-up handshake on the screen and in the crash log.

## Low

- **F14. Stale `ota_0` wording.** `bringup.py:710` asks "write c706-micropython to ota_0?" and
  `:748` says "write the firmware to ota_0"; `sdkconfig.board:26-27, 44-46` and decision
  261227-232029-10 say we flash `ota_0` with `otadata` erased. On the day the prompt reads as if
  the vendor slot is about to be overwritten.
- **F15. Backup time.** `bring-up.md:55` and `bringup.py:706` say minutes. Spec §10 measured about
  11 KiB/s with the default stub (about 50 minutes per 32 MB read) and 151 s with stub 2. The tool
  does not select stub 2; `--esptool` can carry the option. Say which is expected so a slow read
  is not aborted.
- **F16. `tools/bringup.sh repl`** (`bring-up.md:280`) does not exist (`bringup.py:811-814`). Use
  miniterm.
- **F17. GPIO0 is the GNSS line and a boot strap** (`c606-oss-survey.md:131`). A full chip reset
  (esptool's final reset, an RTC watchdog) while the receiver is sending may sample it low and
  leave the ESP waiting in the ROM loader: blank unit, port present. Needs hardware; the answer
  is to reset again.
- **F18. A REPL that is not a crash loop never powers off** (`c706_boot.py:163-174`: Ctrl-C,
  REPL request, app exit after a power-off the nRF did not honour). Battery review M5 is fixed
  only for the crash-loop case.
- **F19. Image provenance.** `build-info.json` says `source` `88374bb-dirty`, built 21:52 while
  the crash-log code was changing. Neither tool checks the image against
  `c706-micropython.bin.sha256`. Rebuild from a clean commit and compare the hash by hand.

## Checked and found sound (verified in code, not on hardware)

- nRF traffic at start is the mode query `24 01 FF FF 00 FF FF FF` (spec golden vector 1), the
  power-on request, GNSS wake and panel reset; the handshake stops after a reason and is capped at
  16 tries. `E2 02 08` (which also gates the charge limit) is never sent. Charging, wake and
  power stay with the stock nRF; our power-off is the vendor frame.
- Console: USB Serial/JTAG only, TinyUSB off, no UART console (`sdkconfig:1491-1496`,
  `mpconfigboard.h:15-17`); no pin code touches GPIO19/20; DFS 80-240 without light sleep.
- No secure boot, flash encryption, eFuse or OTA calls in the build or the app. `otadata` gets
  state "undefined", which a rollback-enabled bootloader accepts without marking.
- The backup gate works as described: two agreeing reads, manifest, device match before writing,
  `otadata` read-back before the reset; 22 tests pass against the fake flash.
- eMMC: never formatted; path constants are all under `c706/` plus one read of
  `CONFIG/sensor_list.json`; Wi-Fi config is RAM only; the GNSS baud rate is not changed on the
  receiver.
- The "vfs" partition MicroPython registers past `ota_1` (`main.c:255-276`) is RAM only; our
  frozen `_boot.py` never mounts or formats it.

## Needs hardware to confirm

F3 outcomes 1-4; F4 (state 3 behaviour, what "Power off" does with a cable in); F11; F17;
whether the B+C chord then long A works on this unit (the only keys-only way out of a hung ESP in
state 5); that esptool can connect during a panic loop; the real esptool path of `flash.py` and
`bringup.py` (only the fake flash has run; esptool is not installed in this host's `.venv`).

## Go/no-go checklist for the owner

1. F1 and F2 are fixed, or you accept using only the rollback sequence below and never leaving
   a failing unit unattended off a USB host.
2. Image rebuilt from a clean commit; `sha256sum firmware/out/c706-micropython.bin` equals the
   `.sha256` file; `python3 tools/flash.py check --image firmware/out/c706-micropython.bin` passes;
   the matching `.elf` is kept.
3. `.venv/bin/python -m esptool version` works on the computer you will use; it will not sleep
   during the session; the cable goes straight into it.
4. `tools/bringup.sh selftest --sim` runs, so the flow is familiar.
5. Rides are synced with the vendor app. You have not opened the vendor factory or update menus.
6. Battery above half. Unit started with a long press of A with the cable out, vendor ride pages
   showing (not the charging screen), no ride recording, idle for 30 s. Then plug in.
7. You know the ways to wake or reset it: long A; plug in; B+C about 5 s then long A; the
   manual's both bottom keys for 20 s.
8. A second copy of `backups/vendor-<stamp>/` exists off the computer before step 5 below.

## First-boot sequence

1. `.venv/bin/python tools/flash.py info -p PORT`. Expect the table in `c706.md` and "otadata
   selects: ota_0" or "nothing". The screen freezes after this and after the backup (F12).
2. `tools/bringup.sh backup -p PORT`, then `tools/bringup.sh verify-backup`. In `manifest.json`
   check `otadata_selected`, that `apps.ota_0` is the vendor build and `apps.ota_1` is not an
   image. Copy the directory elsewhere.
3. `tools/bringup.sh flash -p PORT --dry-run`. It must print "vendor application runs from ota_0:
   installing into ota_1" and "will write ... to ota_1 @ 0xed0000 ...; ota_0 (running now) is not
   touched". Stop on anything else.
4. `tools/bringup.sh flash -p PORT`, then at once
   `.venv/bin/python -m serial.tools.miniterm PORT 115200`.
5. Read the outcome:
   - `c706: starting app in 1000 ms; Ctrl-C for the REPL`, then `storage: eMMC at /sd, 40 MHz`,
     no `nrf: no answer in 1500 ms`, and a picture on the screen: go on. The app prints nothing
     else about the nRF (F20).
   - Vendor boot text (`SPI_FAST_FLASH_BOOT`, `C706`, `AppDevInit`): the bootloader refused our
     slot (F3 outcome 1). Run the rollback so `otadata` is as before, and report.
   - Repeating panic text or resets: save 30 lines, roll back.
   - Nothing at all: reset once with `.venv/bin/python -m esptool --chip esp32s3 -p PORT chip_id`
     (F17), then decide.
   - `c706: app failed 3 times; REPL`: type `import c706_boot; c706_boot.stay()` so it does not
     power off (F2), then `tools/bringup.sh crashlog --flash -p PORT` or read the traceback.
6. Close miniterm. `tools/bringup.sh selftest -p PORT --steps system,storage,nrf --no-ask`. Go on
   only if storage mounts, the vendor folders are listed, the nRF version is 1.156 and
   `nrf_power_on_reason` in the report is 6. If it is 4 the nRF is in state 3: do not unplug;
   finish with the cable in or roll back, and redo the day from checklist item 6.
7. `tools/bringup.sh selftest -p PORT`, then the captures in `bring-up.md`, staying in state 5.
8. Before putting it down: power off from the app with the cable out, or roll back.

## Rollback sequence

1. Wake it if the port is missing: long A, or plug in, or the chord.
2. `.venv/bin/python tools/flash.py restore -p PORT --from
   backups/vendor-<stamp>/flashpy/backup-<stamp>.json`. It rewrites `ota_1` as it was (erased) and
   then the original `otadata`; the vendor slot is not written, and after an interrupted run an
   IDF bootloader falls back to `ota_0` once our image is damaged (not verified on the vendor's
   build). Run it again if it stops part-way.
3. Watch for the vendor boot text and the vendor UI. Check rides, sensors, charging, power off
   and on.
4. If the vendor firmware complains about settings or Wi-Fi: `tools/bringup.sh restore -p PORT
   --full` (this rewrites `ota_0` too; keep the cable still and the unit in state 5).
5. Only if the bootloader or table is damaged (ROM prints an invalid header, or `flash.py info`
   finds no table): `tools/bringup.sh restore -p PORT --everything --yes-everything`.
6. `tools/bringup.sh restore -p PORT` without flags is the last choice until F1 is fixed.

## Earlier findings

Battery review H3 (GNSS parked at power-off) and H4 (auto-off, low-voltage shutdown) are in the
code (`power.py:674-755`, `:472-546`). M5 is open for the non-crash REPL (F18). The reset-chord
wording in `bring-up.md` was corrected during this review (B+C then long A; `:87-90`, `:157`);
`c706.md:25` still carries the c606-oss "hold all keys" row next to the spec row, which is
intended.
