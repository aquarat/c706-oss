#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Run the desktop simulator: builds the host C library first
# (tools/hostlib.sh -> build/host/libc706gfx.so), then python -m sim.run with
# the project's virtualenv. All arguments go to sim.run, e.g.
#
#   tools/sim.sh                                  browser UI on http://127.0.0.1:8000/
#   tools/sim.sh --tape ride.fit --speed 10 --port 8001
#   tools/sim.sh --headless --duration 300 --screenshot-every 60 --out /tmp/shots
#   tools/sim.sh --help
#
# Environment: PYTHON (default .venv/bin/python, else python3), SIM_NO_BUILD=1
# skips the library build.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"

PY=${PYTHON:-}
if [ -z "$PY" ]; then
    if [ -x "$ROOT/.venv/bin/python" ]; then PY="$ROOT/.venv/bin/python"; else PY=python3; fi
fi

if [ "${SIM_NO_BUILD:-0}" != 1 ] && [ -x "$ROOT/tools/hostlib.sh" ]; then
    "$ROOT/tools/hostlib.sh"
fi

exec "$PY" -m sim.run "$@"
