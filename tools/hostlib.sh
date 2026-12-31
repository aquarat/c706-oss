#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Build the c706gfx C core for the host: build/host/libc706gfx.so
# (gcc -O2 -fPIC -Wall -Wextra -std=c99), used by the simulator and the tests
# through ctypes (sim/hostmods/_c7lib.py; override the path with C706_GFXLIB).
#
#   tools/hostlib.sh            normal build
#   tools/hostlib.sh --san      AddressSanitizer + UBSan build in build/host-san/
#                               (run Python with LD_PRELOAD=$(gcc -print-file-name=libasan.so)
#                               and C706_GFXLIB=build/host-san/libc706gfx.so)
#   tools/hostlib.sh --container   build inside the build container (no host gcc)
#
# Extra make variables can follow, e.g. CFLAGS=-Werror.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
HOST_MK="$ROOT/firmware/cmodules/c706gfx/host"

args=()
container=0
for a in "$@"; do
    case "$a" in
        --san) args+=(SAN=1) ;;
        --container) container=1 ;;
        -h|--help) sed -n '3,15p' "$0"; exit 0 ;;
        *) args+=("$a") ;;
    esac
done

if [ "$container" = 0 ] && ! command -v "${CC:-gcc}" >/dev/null 2>&1; then
    echo "hostlib: no host C compiler, using the build container"
    container=1
fi

if [ "$container" = 1 ]; then
    # Same image as the firmware build; make runs there with this Makefile.
    exec "$ROOT/tools/build.sh" -f "$HOST_MK/Makefile" "${args[@]}"
fi

exec make -s -C "$HOST_MK" "${args[@]}"
