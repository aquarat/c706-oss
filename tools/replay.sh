#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Real-ride replay, soak and fault injection (docs/design/replay.md).
#   tools/replay.sh rides --data DIR --out DIR      the owner's rides (data kept outside the repo)
#   tools/replay.sh scenario NAME --out DIR         a synthetic ride with its faults
#   tools/replay.sh soak --hours 24 --out DIR       the long soak
#   tools/replay.sh --help                          every command
# Builds the host C library first (the app draws with it).
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
PY=${PYTHON:-}
if [ -z "$PY" ]; then
    if [ -x "$ROOT/.venv/bin/python" ]; then PY="$ROOT/.venv/bin/python"; else PY=python3; fi
fi
"$ROOT/tools/hostlib.sh" >/dev/null
exec "$PY" "$ROOT/tools/replay.py" "$@"
