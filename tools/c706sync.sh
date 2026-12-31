#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# Rides off the C706 (or the simulator) and up to Strava: python tools/c706sync.py
# with the project's virtualenv. All arguments go to c706sync.py, e.g.
#
#   tools/c706sync.sh list                          rides on the simulator (127.0.0.1:7060)
#   tools/c706sync.sh pull --out ~/rides            fetch new rides, acknowledge them
#   tools/c706sync.sh pull --serial /dev/ttyACM0 --out ~/rides     over USB (raw REPL)
#   tools/c706sync.sh strava auth --creds ~/.config/c706/strava.json
#   tools/c706sync.sh strava upload --dir ~/rides
#
# Environment: PYTHON (default .venv/bin/python, else python3), C706_STRAVA_CREDS,
# C706_LINK_KEY_FILE. docs/design/sync.md.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

PY=${PYTHON:-}
if [ -z "$PY" ]; then
    if [ -x "$ROOT/.venv/bin/python" ]; then PY="$ROOT/.venv/bin/python"; else PY=python3; fi
fi

exec "$PY" "$ROOT/tools/c706sync.py" "$@"
