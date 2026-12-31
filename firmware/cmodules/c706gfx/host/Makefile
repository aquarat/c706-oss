# SPDX-License-Identifier: GPL-3.0-or-later
#
# Host build of the c706gfx C core as a shared library for the simulator and
# the tests (ctypes, sim/hostmods/_c7lib.py). Builds every ../core/*.c, so a new
# core file needs no edit here. The MicroPython bindings (mod_*.c) are not part
# of the host library.
#
#   make -C firmware/cmodules/c706gfx/host            -> build/host/libc706gfx.so
#   make -C firmware/cmodules/c706gfx/host SAN=1      -> build/host-san/libc706gfx.so
#                                                        (AddressSanitizer + UBSan)
# tools/hostlib.sh wraps this.

HOST_DIR := $(abspath $(dir $(lastword $(MAKEFILE_LIST))))
GFX_DIR := $(abspath $(HOST_DIR)/..)
TOP := $(abspath $(GFX_DIR)/../../..)

CC ?= gcc
SAN ?= 0
CORE_SRC := $(sort $(wildcard $(GFX_DIR)/core/*.c))
CORE_HDR := $(wildcard $(GFX_DIR)/core/*.h)

CFLAGS_BASE := -fPIC -Wall -Wextra -std=c99 -I$(GFX_DIR)/core
ifeq ($(SAN),1)
OUT_DIR ?= $(TOP)/build/host-san
CFLAGS_OPT := -O1 -g -fno-omit-frame-pointer -fsanitize=address,undefined -fno-sanitize-recover=undefined
LDFLAGS_SAN := -fsanitize=address,undefined
else
OUT_DIR ?= $(TOP)/build/host
CFLAGS_OPT := -O2
LDFLAGS_SAN :=
endif

OBJ_DIR := $(OUT_DIR)/obj
OBJS := $(patsubst $(GFX_DIR)/core/%.c,$(OBJ_DIR)/%.o,$(CORE_SRC))
LIB := $(OUT_DIR)/libc706gfx.so

.PHONY: all clean-objs list
all: $(LIB)

$(LIB): $(OBJS)
	@if [ -z "$(OBJS)" ]; then echo "no C sources in $(GFX_DIR)/core"; exit 1; fi
	$(CC) -shared $(LDFLAGS_SAN) $(LDFLAGS) -o $@ $(OBJS) -lm

$(OBJ_DIR)/%.o: $(GFX_DIR)/core/%.c $(CORE_HDR) $(HOST_DIR)/Makefile
	@mkdir -p $(OBJ_DIR)
	$(CC) $(CFLAGS_BASE) $(CFLAGS_OPT) $(CFLAGS) -c -o $@ $<

list:
	@echo $(CORE_SRC)
