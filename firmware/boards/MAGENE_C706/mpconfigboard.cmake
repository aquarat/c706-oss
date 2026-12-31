# SPDX-License-Identifier: GPL-3.0-or-later
# MicroPython board definition for the Magene C706 (ESP32-S3, 32 MB DIO flash,
# 8 MB octal PSRAM). Based on ESP32_GENERIC_S3 with the SPIRAM_OCT variant, minus
# its QIO flash fragment: the vendor bootloader's header says DIO 80 MHz.

set(IDF_TARGET esp32s3)

# Later files win. sdkconfig.spiram_quad is what turns PSRAM on (and sets
# 80 MHz); sdkconfig.spiram_oct then switches the mode to octal. Both are needed,
# in this order, as in ESP32_GENERIC_S3's SPIRAM_OCT variant. Our board file goes
# last so it overrides sdkconfig.base (4 MB flash, app rollback on).
set(SDKCONFIG_DEFAULTS
    boards/sdkconfig.base
    boards/sdkconfig.ble
    boards/sdkconfig.240mhz
    boards/sdkconfig.spiram_quad
    boards/sdkconfig.spiram_oct
    ${MICROPY_BOARD_DIR}/sdkconfig.board
)

set(MICROPY_FROZEN_MANIFEST ${MICROPY_BOARD_DIR}/manifest.py)

list(APPEND MICROPY_DEF_BOARD
    MICROPY_HW_BOARD_NAME="Magene C706"
)
