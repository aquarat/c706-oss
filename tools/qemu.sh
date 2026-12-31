#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Boot the C706 firmware in Espressif's QEMU (docs/design/qemu.md).
#
#   tools/qemu.sh fetch                  download the pinned QEMU release -> build/qemu/tool/
#   tools/qemu.sh build [--real]         build the image and its 16 MB QEMU flash image
#                                        (MAGENE_C706_QEMU; --real: MAGENE_C706 unchanged)
#   tools/qemu.sh run [--real] [--seconds N] [--no-sd] [--probe-after N] [--console file]
#                                        boot it; console (UART1) on this terminal
#                                        (Ctrl-A x quits), logs in build/qemu/run-<board>/
#   tools/qemu.sh selftest [ARGS]        tools/qemu.py selftest: boot, watch start-up,
#                                        then the self-check over the raw REPL
#   tools/qemu.sh check                  exit 0 when QEMU and the container engine are usable
#
# QEMU and gdb run in the build container (localhost/c706-build:<hash>, from
# firmware/Dockerfile; the QEMU binary is mounted in from build/qemu/tool/).
# Inside a job container with IDF_PATH set (CI), they run directly.
#
# Environment: C706_ENGINE (podman|docker), C706_QEMU (path to a
# qemu-system-xtensa to use instead of the pinned download).
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

# Pinned QEMU: esp-develop-9.2.2-20261109 (first release whose ESP32-S3 model
# has octal PSRAM, DIO flash reads and SDMMC working together).
QEMU_REL=esp-develop-9.2.2-20261109
QEMU_VER=esp_develop_9.2.2_20261109
declare -A QEMU_SHA=(
    [aarch64]=dad4a8f44b5649b1f110963d479a77edb0ad2484cde79403e3a19c50efdd5281
    [x86_64]=fbc3bffa9fa71192847969a627a584aabe2e86d85bed4902a096ff06c2b8a815
)
TOOL_DIR="$ROOT/build/qemu/tool"
QEMU_BIN=${C706_QEMU:-$TOOL_DIR/qemu/bin/qemu-system-xtensa}

ENGINE=${C706_ENGINE:-podman}
DOCKERFILE="$ROOT/firmware/Dockerfile"
IMAGE="localhost/c706-build:$(sha256sum "$DOCKERFILE" | cut -c1-12)"

die() { echo "qemu.sh: $*" >&2; exit 1; }

fetch() {
    if [ -x "$QEMU_BIN" ]; then return 0; fi
    local arch; arch=$(uname -m)
    [ "$arch" = arm64 ] && arch=aarch64
    local sha=${QEMU_SHA[$arch]:-}
    [ -n "$sha" ] || die "no pinned QEMU build for $arch"
    local name="qemu-xtensa-softmmu-${QEMU_VER}-${arch}-linux-gnu.tar.xz"
    local url="https://github.com/espressif/qemu/releases/download/${QEMU_REL}/${name}"
    mkdir -p "$TOOL_DIR"
    echo "downloading $url"
    curl -sSfL -o "$TOOL_DIR/$name.part" "$url"
    echo "$sha  $TOOL_DIR/$name.part" | sha256sum -c --quiet - || die "checksum mismatch for $name"
    tar -xJf "$TOOL_DIR/$name.part" -C "$TOOL_DIR"
    mv -f "$TOOL_DIR/$name.part" "$TOOL_DIR/$name"
    [ -x "$QEMU_BIN" ] || die "$QEMU_BIN missing after unpacking"
}

ensure_image() {
    if [ -n "${IDF_PATH:-}" ]; then return 0; fi
    command -v "$ENGINE" >/dev/null || die "$ENGINE not found"
    if ! "$ENGINE" image inspect "$IMAGE" >/dev/null 2>&1; then
        "$ENGINE" build -t "$IMAGE" -f "$DOCKERFILE" "$ROOT/firmware"
    fi
}

# Run a command in the build container (or directly inside CI's IDF container).
in_container() {
    if [ -n "${IDF_PATH:-}" ]; then "$@"; return; fi
    local tty=()
    if [ -t 0 ] && [ -t 1 ]; then tty=(-it); else tty=(-i); fi
    local user=(--userns=keep-id)
    [ "$ENGINE" = podman ] || user=(--user "$(id -u):$(id -g)")
    # bypass the image's entrypoint, which prints to stdout (the console stream)
    "$ENGINE" run --rm "${tty[@]}" "${user[@]}" -e HOME=/tmp \
        -v "$ROOT:$ROOT:z" -w "$ROOT" --entrypoint /bin/bash "$IMAGE" \
        -c 'source "${IDF_PATH:-/opt/esp/idf}/export.sh" >/dev/null 2>&1; exec "$@"' bash "$@"
}

board_args() {
    BOARD_SUB=qemu QBOARD=MAGENE_C706_QEMU
    REST=()
    while [ $# -gt 0 ]; do
        case "$1" in
            --real) BOARD_SUB=real QBOARD=MAGENE_C706; shift ;;
            *) REST+=("$1"); shift ;;
        esac
    done
}

cmd=${1:-}
[ $# -gt 0 ] && shift
case "$cmd" in
    fetch)
        fetch ;;
    check)
        [ -x "$QEMU_BIN" ] || die "no QEMU at $QEMU_BIN (tools/qemu.sh fetch)"
        ensure_image
        in_container "$QEMU_BIN" --version >/dev/null ;;
    build)
        board_args "$@"
        exec "$ROOT/tools/build.sh" -f qemu/Makefile qemu-firmware "QBOARD=$QBOARD" "${REST[@]}" ;;
    run)
        board_args "$@"
        fetch
        ensure_image
        B="$ROOT/build/qemu/$BOARD_SUB"
        [ -f "$B/flash-16mb.bin" ] || die "no $B/flash-16mb.bin (tools/qemu.sh build${BOARD_SUB/qemu/})"
        OUT="$ROOT/build/qemu/run-$BOARD_SUB"
        mkdir -p "$OUT"
        SD=(--sd "$OUT/sd.img")
        ARGS=()
        for a in "${REST[@]}"; do
            if [ "$a" = --no-sd ]; then SD=(); else ARGS+=("$a"); fi
        done
        if [ ${#SD[@]} -gt 0 ] && [ ! -f "$OUT/sd.img" ]; then
            # a FAT32 card with the test map pack; kept between runs (delete it for a fresh one)
            python3 "$ROOT/firmware/qemu/mkfat.py" "$OUT/sd.img" \
                --file "c706/maps/oakham.c7m=$ROOT/tests/data/maps/oakham.c7m"
        fi
        CON=stdio
        if [ -t 0 ] && [ -t 1 ]; then CON=tty; fi
        in_container "$ROOT/firmware/qemu/run.sh" --qemu "$QEMU_BIN" \
            --image "$B/flash-16mb.bin" --elf "$B/micropython.elf" --out "$OUT" \
            --console "$CON" "${SD[@]}" "${ARGS[@]}" ;;
    selftest)
        fetch
        ensure_image
        PY="$ROOT/.venv/bin/python"
        [ -x "$PY" ] || PY=python3
        exec "$PY" "$ROOT/tools/qemu.py" selftest "$@" ;;
    *)
        sed -n '4,20p' "$0"
        exit 2 ;;
esac
