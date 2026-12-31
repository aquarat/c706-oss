# SPDX-License-Identifier: GPL-3.0-or-later
# MAGENE_C706_QEMU: the MAGENE_C706 board with its console moved to UART1, for
# booting under Espressif's QEMU (docs/design/qemu.md, decision 23). Never
# flash it to a C706. Everything else (flash and PSRAM settings, partition
# table, BLE, frozen code) comes from ../MAGENE_C706, so the image differs from
# the real one only where sdkconfig.qemu and mpconfigboard.h say.
#
# QEMU's ESP32-S3 USB-Serial-JTAG is a register stub (reads 0, writes dropped),
# so the real image's console is invisible there; UART1 is used because UART0
# is the GNSS port (c706.hal.device) and UART2 the nRF port.

set(IDF_TARGET esp32s3)

set(SDKCONFIG_DEFAULTS
    boards/sdkconfig.base
    boards/sdkconfig.ble
    boards/sdkconfig.240mhz
    boards/sdkconfig.spiram_quad
    boards/sdkconfig.spiram_oct
    ${MICROPY_BOARD_DIR}/../MAGENE_C706/sdkconfig.board
    ${MICROPY_BOARD_DIR}/sdkconfig.qemu
)

set(MICROPY_FROZEN_MANIFEST ${MICROPY_BOARD_DIR}/manifest.py)

list(APPEND MICROPY_DEF_BOARD
    MICROPY_HW_BOARD_NAME="Magene C706 QEMU"
)
# (Parentheses in the name came out as an empty string in the banner.)
