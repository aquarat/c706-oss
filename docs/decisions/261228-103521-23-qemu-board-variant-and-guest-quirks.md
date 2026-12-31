# Boot checks in Espressif's QEMU: board variant with a UART console, gdb workarounds

- Status: accepted
- Decided by: agent (QEMU emulation)
- Date: 2026-12-28

## Context

We want to catch problems that otherwise show only on silicon (boot chain, PSRAM, frozen
imports, start-up policy, eMMC mount) before a C706 is on the bench. Espressif's QEMU fork
(`esp-develop-9.2.2-20261109`) emulates the ESP32-S3 with octal PSRAM, SDMMC, three UARTs and
the timer groups, but:

- flash images may only be 2, 4, 8 or 16 MB (the C706 has 32 MB);
- USB-Serial-JTAG is a register stub, so the real image's console (decision
  261227-232029-10) cannot be seen;
- there is no SAR ADC, no Bluetooth radio, no LCD_CAM and no I2C controller, and the task
  watchdog never fires.

## Decision

1. QEMU `esp-develop-9.2.2-20261109`, pinned by release name and SHA-256 per host architecture
   in `tools/qemu.sh`, downloaded into `build/qemu/tool/` and run in the build container.
2. A board variant `MAGENE_C706_QEMU` (`firmware/boards/MAGENE_C706_QEMU/`): the MAGENE_C706
   sdkconfig fragments, header and frozen set, plus only the console and REPL on UART1. Never
   flashed. UART1 because UART0 is the GNSS port and UART2 the nRF port in `c706.hal.device`,
   so the device HAL runs unchanged.
3. Flash images for QEMU only: our bootloader, `firmware/qemu/partitions-qemu.csv` (the vendor
   table with ota_1 cut to fit 16 MB), the app at ota_0, header flash size set to 16 MB by
   `esptool merge_bin`. The app keeps its 32 MB setting; it boots because the IDF compares the
   detected chip against the bootloader header.
4. What QEMU lacks is handled from outside the guest, through QEMU's gdbstub
   (`firmware/qemu/quirks.gdb`), not by changing the image: the ADC calibration constructor
   returns at once, `nimble_port_init()` returns -1 (BLE activation fails with OSError) and
   `esp_lcd_new_i80_bus()` returns ESP_ERR_NOT_SUPPORTED (lcd.init() raises OSError).
5. The self-check talks to the image over the raw REPL and compares pixels with the host
   library (`tools/qemu.py`); a separate workflow `.forgejo/workflows/qemu.yml`, not part of
   `ci.yml`.

## Why

A separate board keeps the real build output byte for byte unchanged (no edits to
`MAGENE_C706` or `firmware/Makefile`; the variant is built through `firmware/qemu/Makefile`,
which includes the main Makefile with overrides). Failing a missing peripheral's driver call
models what the app would see if that part failed on a device, which is the behaviour worth
testing, where patching QEMU would cost far more. The real `MAGENE_C706` image can still be
booted (`tools/qemu.sh run --real`), only without a visible console.

## Consequences

- Nothing about USB-Serial-JTAG, the LCD, touch (I2C), BLE, the ADC, watchdogs or timing is
  tested in QEMU; those remain hardware checks.
- QEMU's flash chip is 16 MB, so `esp.flash_size()` reads 16 MB there.
- A newer QEMU release or ESP-IDF needs the gdb workarounds rechecked (symbol names).
