# SPDX-License-Identifier: GPL-3.0-or-later
#
# c706gfx as a user C module of the MicroPython UNIX port (make-based), for the
# MicroPython gate (tools/mpunix.sh). firmware/Makefile `unix` passes this
# directory as USER_C_MODULES. Same sources as the firmware, minus the
# device-only bindings (mod_lcd.c drives the ESP32's LCD peripheral).
#
# The objects of these files land under build/mpunix-obj/<absolute path>/,
# because the sources live outside this module directory.

#
# C706GFX_EXCLUDE (space-separated, e.g. "mod_c7map.c core/c7map.c") leaves
# files out; firmware/Makefile sets it from GFX_EXCLUDE.

C706GFX_DIR := $(abspath $(USERMOD_DIR)/../..)
C706GFX_SKIP := $(C706GFX_DIR)/mod_lcd.c $(addprefix $(C706GFX_DIR)/,$(C706GFX_EXCLUDE))

SRC_USERMOD_C += $(filter-out $(C706GFX_SKIP),$(sort $(wildcard $(C706GFX_DIR)/core/*.c)))
SRC_USERMOD_C += $(filter-out $(C706GFX_SKIP),$(sort $(wildcard $(C706GFX_DIR)/mod_*.c)))
CFLAGS_USERMOD += -I$(C706GFX_DIR) -I$(C706GFX_DIR)/core
