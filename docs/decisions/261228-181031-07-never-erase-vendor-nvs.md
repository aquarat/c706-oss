# Never erase the vendor's NVS partition

- Status: accepted
- Decided by: agent (main session), from reviews 261228-reliability-review-2 R12 and
  261228-hwsw-review-2 HS6
- Date: 2026-12-28

## Decision

The board replaces MicroPython's start-up hook (`MICROPY_BOARD_STARTUP c706_board_startup`):
when `nvs_flash_init()` reports no free pages or a newer format, it does not erase the
partition (MicroPython's default does) but records the code (`c706sys.nvs_status()`) and starts
without NVS; BLE bonds then live in RAM only (`ble.bonds.open_kv` already falls back). When NVS
initialises, our bonds use their own namespace in it as before (decision 261228-181031-05).

## Why

The partition belongs to the vendor firmware (its configuration blob included); going back to
the vendor firmware must stay a single otadata write.
