# SPDX-License-Identifier: GPL-3.0-or-later
#
# Firmware build for the Magene C706 (MicroPython esp32 port, board MAGENE_C706).
#
# Runs INSIDE the build container, where ESP-IDF's environment is active:
#   tools/build.sh                 -> make -C firmware firmware   (in podman)
#   tools/build.sh unix            -> MicroPython unix port, build/mpunix/micropython
#   CI: the job container is the pinned IDF image; it runs make directly.
#
# Targets:
#   fetch      check out MicroPython $(MPY_TAG) at $(MPY_COMMIT) into firmware/micropython/
#              (gitignored) with only the submodules the esp32 and unix ports need
#   patch      apply firmware/patches/*.patch, copy the partition table and the
#              component lockfile into the checkout (idempotent)
#   firmware   fetch + patch + idf.py build + image check + artifacts (default)
#   artifacts  firmware/out/: c706-micropython.bin, .sha256, .elf, build-info.json
#   unix       MicroPython unix port (float32 like the ESP32, with the c706gfx core),
#              binary at build/mpunix/micropython
#   info       print the pinned versions
#   clean      idf.py fullclean of the firmware build directory
#
# Options:
#   GFX_EXCLUDE="mod_lcd.c core/x.c"  leave these c706gfx files out (temporary,
#                                     to check the rest when one does not compile)
#   C706GFX=0                         leave the whole c706gfx module out
#   MPUNIX_GFX=0                      unix port without the c706gfx module
#
# Version rules: the ESP-IDF version must be one MicroPython $(MPY_TAG) supports
# (ports/esp32/README.md); bumping MicroPython, ESP-IDF or the image digest needs
# a decision record (docs/decisions/), and docs/design/build.md updated.

SHELL := /bin/bash
.DEFAULT_GOAL := firmware
# The phony steps below run in the order listed; -j only reaches sub-makes
# (mpy-cross, the unix port). idf.py/ninja has its own parallelism.
.NOTPARALLEL:

FW_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
TOP := $(abspath $(FW_DIR)/..)

# --- pinned versions -------------------------------------------------------
MPY_URL ?= https://github.com/micropython/micropython.git
MPY_TAG := v1.29.0
MPY_COMMIT := 0fd6c573ea815774668bbb16b8e197c8822368b2
IDF_REQUIRED := v5.4.2
# --------------------------------------------------------------------------

MPY_DIR := $(FW_DIR)/micropython
PORT_DIR := $(MPY_DIR)/ports/esp32
BOARD := MAGENE_C706
BOARD_DIR := $(FW_DIR)/boards/$(BOARD)
BUILD ?= $(TOP)/build/firmware
OUT ?= $(FW_DIR)/out
USER_C_MODULES := $(FW_DIR)/cmodules/micropython.cmake
PART_CSV := $(BOARD_DIR)/partitions-c706.csv
LOCKFILE := $(FW_DIR)/patches/dependencies.lock.esp32s3
PYTHON ?= python3

# Submodules: esp32 needs berkeley-db (btree) and micropython-lib (aioble,
# asyncio extras, bundle-networking); the unix port also needs mbedtls.
SUBMODULES := lib/berkeley-db-1.xx lib/micropython-lib lib/mbedtls

GFX_EXCLUDE ?=
C706GFX ?= 1
empty :=
space := $(empty) $(empty)
GFX_EXCLUDE_CMAKE := $(subst $(space),;,$(strip $(GFX_EXCLUDE)))
ifeq ($(C706GFX),0)
C706GFX_CMAKE := OFF
else
C706GFX_CMAKE := ON
endif

MPUNIX_OUT ?= $(TOP)/build/mpunix
MPUNIX_GFX ?= 1
# The unix port rescans for qstrs only in files newer than its last scan, so a
# C file that joins the user-module set (new, or no longer excluded) would be
# missed and the frozen qstrs would clash. Each set of c706gfx sources
# therefore gets its own object directory, named by a hash of the set.
GFX_DIR := $(FW_DIR)/cmodules/c706gfx
MPUNIX_GFX_SRC := $(if $(filter 0,$(MPUNIX_GFX)),none,$(filter-out \
	$(GFX_DIR)/mod_lcd.c $(addprefix $(GFX_DIR)/,$(GFX_EXCLUDE)),\
	$(sort $(wildcard $(GFX_DIR)/core/*.c $(GFX_DIR)/mod_*.c))))
MPUNIX_SET := $(shell echo "$(MPUNIX_GFX_SRC)" | sha256sum | cut -c1-10)
MPUNIX_BUILD ?= $(TOP)/build/mpunix-obj-$(MPUNIX_SET)
MPUNIX_FLAGS := VARIANT=standard BUILD=$(MPUNIX_BUILD) MICROPY_PY_FFI=0 \
	CFLAGS_EXTRA="-DMICROPY_FLOAT_IMPL=MICROPY_FLOAT_IMPL_FLOAT"
ifneq ($(MPUNIX_GFX),0)
MPUNIX_FLAGS += USER_C_MODULES=$(FW_DIR)/cmodules/c706gfx/host/mpunix \
	C706GFX_EXCLUDE="$(strip $(GFX_EXCLUDE))"
endif

# Board files that feed sdkconfig: IDF only applies SDKCONFIG_DEFAULTS when no
# sdkconfig exists, so a newer input moves the generated one aside.
SDKCONFIG_INPUTS := $(BOARD_DIR)/sdkconfig.board $(BOARD_DIR)/mpconfigboard.cmake \
	$(wildcard $(PORT_DIR)/boards/sdkconfig.*)

IDFPY := idf.py -C $(PORT_DIR) -B $(BUILD) \
	-D MICROPY_BOARD=$(BOARD) -D MICROPY_BOARD_DIR=$(BOARD_DIR) \
	-D USER_C_MODULES=$(USER_C_MODULES) \
	-D C706GFX=$(C706GFX_CMAKE) '-D C706GFX_EXCLUDE=$(GFX_EXCLUDE_CMAKE)'

.PHONY: all firmware fetch patch check-idf sdkconfig-fresh idf-build image-check \
	artifacts unix info clean

all: firmware

firmware: check-idf fetch patch sdkconfig-fresh idf-build image-check artifacts

check-idf:
	@if [ -z "$$IDF_PATH" ]; then \
	  echo "IDF_PATH is not set: run this inside the build container (tools/build.sh)"; exit 1; fi
	@v=$$(idf.py --version 2>/dev/null | sed -n 's/^ESP-IDF //p'); \
	if [ "$$v" != "$(IDF_REQUIRED)" ]; then \
	  echo "ESP-IDF is '$$v', this tree pins $(IDF_REQUIRED) (firmware/Dockerfile)"; exit 1; fi

fetch:
	@if [ ! -d $(MPY_DIR)/.git ]; then git init -q $(MPY_DIR); fi
	@if ! git -C $(MPY_DIR) rev-parse -q --verify refs/tags/$(MPY_TAG) >/dev/null; then \
	  echo "fetch MicroPython $(MPY_TAG)"; \
	  git -C $(MPY_DIR) fetch -q --depth 1 $(MPY_URL) tag $(MPY_TAG); fi
	@t=$$(git -C $(MPY_DIR) rev-parse $(MPY_TAG)^{commit}); \
	if [ "$$t" != "$(MPY_COMMIT)" ]; then \
	  echo "tag $(MPY_TAG) is $$t, expected $(MPY_COMMIT): refusing"; exit 1; fi
	@if [ "$$(git -C $(MPY_DIR) rev-parse HEAD 2>/dev/null)" != "$(MPY_COMMIT)" ]; then \
	  git -C $(MPY_DIR) -c advice.detachedHead=false checkout -q -f $(MPY_COMMIT); fi
	git -C $(MPY_DIR) submodule update --init --depth 1 $(SUBMODULES)

patch:
	@cd $(MPY_DIR) && for p in $(FW_DIR)/patches/*.patch; do \
	  if git apply --reverse --check "$$p" 2>/dev/null; then echo "patch $$(basename $$p): already applied"; \
	  else echo "patch $$(basename $$p)"; git apply "$$p" || exit 1; fi; done
	@grep -q 'stdin_ringbuf_array\[8192\]' $(PORT_DIR)/mphalport.c || { echo "stdin ring buffer patch missing"; exit 1; }
	@grep -q 'MICROPY_BOARD_END_SOFT_RESET()' $(PORT_DIR)/main.c && \
	  grep -q 'MICROPY_BOARD_SOFT_RESET_THREADS_ENDED()' $(PORT_DIR)/main.c || \
	  { echo "soft-reset hook patches (0003, 0004) missing"; exit 1; }
	@cmp -s $(PART_CSV) $(PORT_DIR)/partitions-c706.csv || cp $(PART_CSV) $(PORT_DIR)/partitions-c706.csv
	@if [ -f $(LOCKFILE) ]; then cmp -s $(LOCKFILE) $(PORT_DIR)/lockfiles/dependencies.lock.esp32s3 || \
	  cp $(LOCKFILE) $(PORT_DIR)/lockfiles/dependencies.lock.esp32s3; fi

sdkconfig-fresh:
	@if [ -f $(BUILD)/sdkconfig ]; then for f in $(SDKCONFIG_INPUTS); do \
	  if [ "$$f" -nt $(BUILD)/sdkconfig ]; then echo "$$f is newer: regenerating sdkconfig"; \
	  mv -f $(BUILD)/sdkconfig $(BUILD)/sdkconfig.stale; break; fi; done; fi

idf-build:
	$(IDFPY) build

image-check:
	$(PYTHON) $(TOP)/tools/flash.py check --image $(BUILD)/micropython.bin --partitions $(PART_CSV)

artifacts:
	@mkdir -p $(OUT)
	cp $(BUILD)/micropython.bin $(OUT)/c706-micropython.bin
	cp $(BUILD)/micropython.elf $(OUT)/c706-micropython.elf
	cd $(OUT) && sha256sum c706-micropython.bin > c706-micropython.bin.sha256
	$(PYTHON) $(TOP)/tools/flash.py check --image $(OUT)/c706-micropython.bin --partitions $(PART_CSV) \
	  --info-out $(OUT)/build-info.json \
	  --meta micropython=$(MPY_TAG) --meta micropython_commit=$(MPY_COMMIT) \
	  --meta "micropython_describe=$$(git -C $(MPY_DIR) describe --tags --dirty --always)" \
	  --meta "esp_idf=$$(idf.py --version | sed -n 's/^ESP-IDF //p')" \
	  --meta "source=$$(git -C $(TOP) describe --tags --always --dirty 2>/dev/null || echo unknown)" \
	  --meta "gfx_exclude=$(GFX_EXCLUDE)" --meta c706gfx=$(C706GFX_CMAKE)
	@echo "artifacts in $(OUT)"

unix: fetch
	$(MAKE) -C $(MPY_DIR)/mpy-cross USER_C_MODULES= FROZEN_MANIFEST=
	$(MAKE) -C $(MPY_DIR)/ports/unix $(MPUNIX_FLAGS)
	@mkdir -p $(MPUNIX_OUT)
	cp $(MPUNIX_BUILD)/micropython $(MPUNIX_OUT)/micropython
	@echo "unix port: $(MPUNIX_OUT)/micropython"

info:
	@echo "MicroPython $(MPY_TAG) $(MPY_COMMIT)"
	@echo "ESP-IDF     $(IDF_REQUIRED)"
	@echo "board       $(BOARD_DIR)"
	@echo "build       $(BUILD)"

clean:
	$(IDFPY) fullclean
