#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Run firmware/Makefile targets in the pinned build container.
#
#   tools/build.sh                     firmware (fetch, patch, build, check, artifacts)
#   tools/build.sh unix                MicroPython unix port -> build/mpunix/micropython
#   tools/build.sh fetch               only check out MicroPython
#   tools/build.sh firmware GFX_EXCLUDE=mod_lcd.c   any make targets / variables
#   tools/build.sh --shell             interactive shell in the container
#
# The image is built from firmware/Dockerfile (FROM the ESP-IDF image pinned by
# digest) and tagged with a hash of the Dockerfile, so it is rebuilt when the
# Dockerfile changes. The container runs as the invoking user
# (--userns=keep-id), so every file it writes belongs to you.
#
# Already inside an ESP-IDF environment (IDF_PATH set, e.g. CI's job container)?
# Then make runs directly, without podman.
#
# Environment: C706_ENGINE (podman|docker, default podman), C706_BUILD_MEM
# (container memory cap, default 8g), C706_BUILD_JOBS (parallel jobs).
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

if [ -n "${IDF_PATH:-}" ] && [ "${1:-}" != "--shell" ]; then
    exec make -C "$ROOT/firmware" "$@"
fi

ENGINE=${C706_ENGINE:-podman}
MEM=${C706_BUILD_MEM:-8g}
DOCKERFILE="$ROOT/firmware/Dockerfile"
TAG=$(sha256sum "$DOCKERFILE" | cut -c1-12)
IMAGE="localhost/c706-build:$TAG"

if ! "$ENGINE" image inspect "$IMAGE" >/dev/null 2>&1; then
    echo "building $IMAGE from firmware/Dockerfile"
    "$ENGINE" build -t "$IMAGE" -f "$DOCKERFILE" "$ROOT/firmware"
fi

TTY=()
if [ -t 0 ] && [ -t 1 ]; then TTY=(-it); fi

RUN=("$ENGINE" run --rm "${TTY[@]}" --memory "$MEM"
    -v "$ROOT:$ROOT:z" -w "$ROOT"
    -e HOME=/tmp -e IDF_CCACHE_ENABLE=1 -e "CCACHE_DIR=$ROOT/build/ccache"
    -e "IDF_COMPONENT_CACHE_PATH=$ROOT/build/idf-component-cache")
if [ "$ENGINE" = podman ]; then
    RUN+=(--userns=keep-id)
else
    RUN+=(--user "$(id -u):$(id -g)")
fi
if [ -n "${C706_BUILD_JOBS:-}" ]; then
    RUN+=(-e "MAKEFLAGS=-j$C706_BUILD_JOBS" -e "CMAKE_BUILD_PARALLEL_LEVEL=$C706_BUILD_JOBS")
fi

mkdir -p "$ROOT/build/ccache" "$ROOT/build/idf-component-cache"

if [ "${1:-}" = "--shell" ]; then
    exec "${RUN[@]}" "$IMAGE" bash
fi
exec "${RUN[@]}" "$IMAGE" make -C "$ROOT/firmware" "$@"
