# Board MAGENE_C706: DIO 80 MHz 32 MB, octal PSRAM, USB-Serial-JTAG console, rollback off

- Status: accepted
- Decided by: agent (build/CI)
- Date: 2026-12-27

## Decision

- Flash DIO / 80 MHz / 32 MB to match the vendor image header (byte 3 = `0x5f`); never QIO.
  The image check in `tools/flash.py check` refuses anything else.
- 8 MB octal PSRAM at 80 MHz (`sdkconfig.spiram_quad` then `sdkconfig.spiram_oct`).
- Vendor partition table (`partitions-c706.csv`), used only to size-check the app against
  ota_0 (0xEA6000); we flash only ota_0.
- REPL and console on USB-Serial-JTAG only; TinyUSB device, USB CDC and the UART REPL off.
- 64-byte data cache lines with a 64 KB data cache (LCD DMA from PSRAM).
- BLE (NimBLE, GAP name "C706") and Wi-Fi on.
- `CONFIG_BOOTLOADER_APP_ROLLBACK_ENABLE=n` (MicroPython's base turns it on).

## Why

The flash and PSRAM settings are the ones c606-oss boots with on a C706. TinyUSB would move
the shared USB PHY off USB-Serial-JTAG and lose esptool's reset into the ROM loader. Rollback
is a bootloader feature; we run the vendor's bootloader with otadata erased and have no OTA
path yet, so the app-side setting would only change what `esp_ota_set_boot_partition` writes.

## Consequences

When OTA lands, revisit rollback with a new record (it needs `mark_app_valid` after a real
milestone, and the vendor bootloader's rollback support is unknown). USB mass storage of the
eMMC would need TinyUSB turned on at run time and the PHY mux put back before any reset.
