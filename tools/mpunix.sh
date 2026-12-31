#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Build the MicroPython unix port from the same pinned checkout as the firmware
# (firmware/Makefile `unix`), in the build container, and put the binary at
# build/mpunix/micropython. It is the gate that src/c706 really runs on
# MicroPython (CPython-green code once boot-looped the rowing computer).
#
# The binary is built like the device where it matters for Python code:
# single-precision floats (MICROPY_FLOAT_IMPL_FLOAT, as on the ESP32) and the
# c706gfx C core + bindings as the built-in `gfx` / `c7map` modules
# (firmware/cmodules/c706gfx/host/mpunix). No FFI. Note: there is no native or
# viper emitter for arm64, so @micropython.native/viper code is not exercised
# on arm64 hosts.
#
#   tools/mpunix.sh                 build in the container
#   tools/mpunix.sh --native        build with the host's gcc/make (CI test job)
#   tools/mpunix.sh MPUNIX_GFX=0    without the c706gfx module
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

native=0
args=()
for a in "$@"; do
    case "$a" in
        --native) native=1 ;;
        -h|--help) sed -n '3,19p' "$0"; exit 0 ;;
        *) args+=("$a") ;;
    esac
done

jobs=${C706_BUILD_JOBS:-$(nproc 2>/dev/null || echo 4)}

if [ "$native" = 1 ]; then
    make -C "$ROOT/firmware" -j"$jobs" unix "${args[@]}"
else
    C706_BUILD_JOBS=$jobs "$ROOT/tools/build.sh" unix "${args[@]}"
fi

"$ROOT/build/mpunix/micropython" -c "import sys; print('mpunix:', sys.implementation.name, sys.version, sys.platform)"
