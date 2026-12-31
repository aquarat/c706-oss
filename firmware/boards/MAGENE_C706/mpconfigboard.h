// SPDX-License-Identifier: GPL-3.0-or-later
// MicroPython board configuration for the Magene C706.

#ifndef MICROPY_HW_BOARD_NAME
#define MICROPY_HW_BOARD_NAME               "Magene C706"
#endif
#define MICROPY_HW_MCU_NAME                 "ESP32-S3"

// REPL and console on the S3's USB-Serial-JTAG only (USB-C, VID:PID 303a:1001).
// TinyUSB would take the shared USB PHY away from USB-Serial-JTAG on every boot,
// which loses esptool's reset into the ROM loader (c606-oss survey, "The PHY mux
// trap"; rowing-computer: TinyUSB CDC never enumerated there). The UART REPL is
// off: UART0's default pins (GPIO43/44) have another role on the C706, and the
// GNSS uses UART0 on GPIO1/0.
#define MICROPY_HW_ENABLE_USBDEV            (0)
#define MICROPY_HW_USB_CDC                  (0)
#define MICROPY_HW_ENABLE_UART_REPL         (0)

// Used only if TinyUSB is enabled later (e.g. USB mass storage of the eMMC).
// The USB-Serial-JTAG descriptors are fixed in silicon and cannot be changed.
#define MICROPY_HW_USB_MANUFACTURER_STRING  "c706-micropython-oss"
#define MICROPY_HW_USB_PRODUCT_FS_STRING    "C706"

// Default I2C0 pins = the touch controller's bus (AXS15231 at 0x3B), from
// docs/hardware/c706.md.
#define MICROPY_HW_I2C0_SCL                 (12)
#define MICROPY_HW_I2C0_SDA                 (21)

// Start-up hook: MicroPython's boardctrl_startup() erases the whole nvs
// partition when nvs_flash_init() reports no free pages or a newer format. On
// the C706 that partition is the vendor firmware's (its configuration blob
// included), so c706_board_startup() never erases it: on those errors it
// records the code (c706sys.nvs_status()) and starts without NVS (BLE bonds
// then live in RAM only). Review 261228-reliability-review-2 R12.
#define MICROPY_BOARD_STARTUP               c706_board_startup
void c706_board_startup(void);

// Soft reset (Ctrl-D, machine.soft_reset(), the app ending): stop the c7map
// core-0 raster worker before the heap is swept (patch 0003, decision
// 261230-003452-106; c706sys/mod_c706sys.c).
#define MICROPY_BOARD_END_SOFT_RESET        c706_board_end_soft_reset
void c706_board_end_soft_reset(void);

// ... and once more when the other Python threads are deleted, before the
// heap is swept: a route search slice that such a thread posted is waited
// for and forgotten (patch 0004, independent review 261230 finding c-1).
#define MICROPY_BOARD_SOFT_RESET_THREADS_ENDED  c706_board_soft_reset_threads_ended
void c706_board_soft_reset_threads_ended(void);
