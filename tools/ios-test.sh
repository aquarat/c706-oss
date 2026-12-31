#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Run the iOS app's Swift package tests on Linux, in the official Swift
# container (pinned by digest). The app target itself needs Xcode and builds
# only on the macOS CI runner; everything under ios/Packages/ builds and tests
# here.
#
#   tools/ios-test.sh                 all packages
#   tools/ios-test.sh C706Protocol    one package (C706Protocol, C706Transport,
#                                     Integrations, C706Sync, C706Rides)
#   tools/ios-test.sh --shell         a shell in the container
#
# The link integration test (C706TransportTests.SimLinkTests) talks to the
# desktop simulator's TCP link. Set C706_SIM_LINK=host:port to point it at a
# running simulator; with C706_SIM_START=1 this script starts one itself
# (needs the simulator's link option, see docs/design/ios-app.md). Without
# either, that test skips.
#
# Environment: C706_ENGINE (podman|docker, default podman), C706_SWIFT_MEM
# (container memory cap, default 6g), C706_SWIFT_IMAGE (override the image).
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
ENGINE=${C706_ENGINE:-podman}
MEM=${C706_SWIFT_MEM:-6g}
# docker.io/library/swift:6.2 (6.2.4, Ubuntu 24.04), the multi-arch index
# (linux/arm64 and linux/amd64).
IMAGE=${C706_SWIFT_IMAGE:-docker.io/library/swift@sha256:0c3cb5ee1d26d362bed002529027e9eda5389bd67319a2bb0734ede78be6e122}
PACKAGES=(C706Protocol C706Transport Integrations C706Sync C706Rides)

if [ "${1:-}" = "-h" ] || [ "${1:-}" = "--help" ]; then
    sed -n '3,21p' "$0"
    exit 0
fi

if [ $# -gt 0 ] && [ "$1" != "--shell" ]; then
    PACKAGES=("$@")
fi

RUN=("$ENGINE" run --rm --memory "$MEM" --network host
    -v "$ROOT:$ROOT:z" -w "$ROOT" -e HOME=/tmp -e SWIFT_BACKTRACE=enable=no
    -e "C706_REPO=$ROOT" -e "C706_SIM_LINK=${C706_SIM_LINK:-}")
if [ "$ENGINE" = podman ]; then
    RUN+=(--userns=keep-id)
else
    RUN+=(--user "$(id -u):$(id -g)")
fi

mkdir -p "$ROOT/build/ios-test"

if [ "${1:-}" = "--shell" ]; then
    exec "${RUN[@]}" -it "$IMAGE" bash
fi

SIM_PID=
cleanup() {
    if [ -n "$SIM_PID" ]; then kill "$SIM_PID" 2>/dev/null || true; fi
}
trap cleanup EXIT

if [ "${C706_SIM_START:-0}" = 1 ] && [ -z "${C706_SIM_LINK:-}" ]; then
    # A simulator with its own workdir, seeded with the two finished rides of
    # the link test vectors, serving the link on a free port.
    PORT=${C706_SIM_PORT:-17060}
    PY=${PYTHON:-$ROOT/.venv/bin/python}
    SIMWORK="$ROOT/build/ios-test/simwork"
    mkdir -p "$SIMWORK/sd/c706/rides"
    "$PY" - "$ROOT/tests/fixtures/link/vectors.json" "$SIMWORK/sd/c706/rides" <<'EOF'
import binascii, json, os, sys
v = json.load(open(sys.argv[1]))
for e in v["crc32"]:
    name = e.get("file")
    if name and name.endswith(".fit"):
        with open(os.path.join(sys.argv[2], name), "wb") as f:
            f.write(binascii.unhexlify(e["hex"]))
EOF
    (cd "$ROOT" && exec "$PY" -m sim.run --workdir "$SIMWORK" --port 0 --link-port "$PORT") \
        > "$ROOT/build/ios-test/sim.log" 2>&1 &
    SIM_PID=$!
    for _ in $(seq 1 100); do
        if grep -q "companion link: tcp" "$ROOT/build/ios-test/sim.log" 2>/dev/null; then break; fi
        sleep 0.2
    done
    if ! grep -q "companion link: tcp" "$ROOT/build/ios-test/sim.log"; then
        echo "the simulator did not start its link; see build/ios-test/sim.log"
        exit 1
    fi
    RUN+=(-e "C706_SIM_LINK=127.0.0.1:$PORT")
fi

status=0
for pkg in "${PACKAGES[@]}"; do
    echo "== swift test: $pkg"
    if ! "${RUN[@]}" "$IMAGE" swift test \
        --package-path "$ROOT/ios/Packages/$pkg" \
        --scratch-path "$ROOT/build/ios-test/$pkg"; then
        status=1
    fi
done
exit $status
