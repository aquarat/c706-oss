# SPDX-License-Identifier: GPL-3.0-or-later
#
# Firmware builds and flash images for Espressif's QEMU (docs/design/qemu.md).
# Runs in the build container through tools/qemu.sh, which calls
#   tools/build.sh -f qemu/Makefile <target> [QBOARD=MAGENE_C706]
#
# It includes ../Makefile with BOARD, BUILD, OUT and PART_CSV overridden here,
# not on the make command line: command-line variables reach every sub-make
# (MAKEFLAGS), and the port's mpy-cross sub-make would then build into our
# BUILD directory and fail.
#
#   QBOARD=MAGENE_C706_QEMU (default)  console and REPL on UART1, build/qemu/qemu/
#   QBOARD=MAGENE_C706                 the real board, unchanged, build/qemu/real/
#
# Targets (besides those of ../Makefile):
#   qemu-firmware  firmware + qemu-image
#   qemu-image     <BUILD>/flash-16mb.bin: our bootloader at 0x0, the QEMU
#                  partition table at 0x8000, otadata left erased, the app at
#                  ota_0 (0x20000); 16 MB, header flash size set to 16 MB

QEMU_MK_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
QBOARD ?= MAGENE_C706_QEMU

ifeq ($(QBOARD),MAGENE_C706)
QEMU_SUB := real
else ifeq ($(QBOARD),MAGENE_C706_QEMU)
QEMU_SUB := qemu
else
$(error QBOARD must be MAGENE_C706 or MAGENE_C706_QEMU)
endif

override BOARD := $(QBOARD)
override BUILD := $(abspath $(QEMU_MK_DIR)/../..)/build/qemu/$(QEMU_SUB)
override OUT := $(BUILD)/out
# Both boards size-check against the vendor table; ../Makefile copies it into
# the shared MicroPython checkout under one name, so it must stay the same file.
override PART_CSV := $(abspath $(QEMU_MK_DIR)/..)/boards/MAGENE_C706/partitions-c706.csv
# The QEMU board takes sdkconfig.board from MAGENE_C706: a change there must
# regenerate this build's sdkconfig too (../Makefile, sdkconfig-fresh).
override SDKCONFIG_INPUTS = $(wildcard $(FW_DIR)/boards/MAGENE_C706/sdkconfig.board \
	$(FW_DIR)/boards/MAGENE_C706/mpconfigboard.cmake $(BOARD_DIR)/sdkconfig.qemu \
	$(BOARD_DIR)/mpconfigboard.cmake $(PORT_DIR)/boards/sdkconfig.*)

include $(QEMU_MK_DIR)/../Makefile

QEMU_CSV := $(QEMU_MK_DIR)/partitions-qemu.csv
QEMU_IMG := $(BUILD)/flash-16mb.bin

.PHONY: qemu-firmware qemu-image

qemu-firmware: firmware qemu-image

qemu-image:
	$(PYTHON) $$IDF_PATH/components/partition_table/gen_esp32part.py --flash-size 16MB \
	  $(QEMU_CSV) $(BUILD)/partitions-qemu.bin
	esptool.py --chip esp32s3 merge_bin -o $(QEMU_IMG) --flash_mode dio --flash_freq 80m \
	  --flash_size 16MB --fill-flash-size 16MB \
	  0x0 $(BUILD)/bootloader/bootloader.bin \
	  0x8000 $(BUILD)/partitions-qemu.bin \
	  0x20000 $(BUILD)/micropython.bin
	@echo "QEMU flash image: $(QEMU_IMG)"
