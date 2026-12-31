# Agent brief: prepare the C706 ESP32-S3 image

Implement the compatibility fixes below and deliver an **app-only image for the
owner’s Magene C706** (32 MiB flash, 8 MiB PSRAM). Keep the stock Nordic
companion. Target N74 **1.156** from the device’s cached product record;
retain 1.142 as a regression profile. Factory N73 1.967 occupies OTA0.
Prepare for the unused OTA1 slot. **Stop before installation.** No device
access, flash writes, Nordic updater, eFuse changes or staging files on eMMC.

Work in `c706-micropython-oss`. Follow `AGENTS.md`. Start with
[the specification, §9](c706-companion-spec.md#9-reimplementation-and-validation):
cover every row of “Changes needed in the existing model”, using §§4–8
for wire formats and version differences. Priorities:

1. **Power safety first.** In `src/c706/power.py`, separate F0 (`0` charging/full,
   `1` no charge), freshness, USB host and confirmed supply. Preserve ride
   saving and orderly shutdown on sustained low voltage. Test both values,
   stale/missing reports and a charger without a USB host. Update logs and UI.
2. **UART and sensors.** Keep one reader. Validate reason and identity separately;
   tolerate reordered replies. Bound retries, preserve the 8 s ANT guard and
   avoid repeating the power handshake during active links. Stop application
   traffic on loader indication. Fix subtype lengths, XYZ/OTP separation, RTC
   month conventions, double-click, hold and release. Flag unverified readings.
3. **ANT+.** Bind full 16-bit IDs and transmission type. Handle data before
   status, scan deadlines and status 4 for both loss and closure in 1.156.
   Back off on loss, respect deliberate closes and never merge same-type
   sensors. Regression-test AXS buttons/batteries and Quarq calibration.
4. **Simulator and tests.** Match `sim/nrf_emu.py` to stock timings, state 3/5,
   padding, charging transitions and handshake teardown. Add §9 golden frames,
   split/corrupt input, restart and reconnect tests. Update affected docs.

Run `tools/test.sh`, `tools/qemu.sh build` and `tools/qemu.sh selftest`.
Then build the **hardware** image with `tools/build.sh` in the pinned container.
Run `python3 tools/flash.py check --image firmware/out/c706-micropython.bin`.
Keep vendor binaries, captures and credentials outside the repository.

Return the `.bin` path, size, SHA-256, source revision and local changes, test
results, and any remaining blockers. Include a short first-boot and rollback
checklist using [bring-up](../hardware/bring-up.md). Identify what still needs
physical testing, especially power, AXS, Quarq, radar and BLE coexistence.
Report the image as a hardware trial candidate until verified on this unit.
