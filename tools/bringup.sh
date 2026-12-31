#!/bin/sh
# SPDX-License-Identifier: GPL-3.0-or-later
# Runs tools/bringup.py with the repository's virtualenv (esptool, pyserial).
# Usage: tools/bringup.sh <command> [args]   (tools/bringup.sh --help)
# First time: python3 -m venv .venv && .venv/bin/pip install esptool pytest pillow
here=$(cd "$(dirname "$0")" && pwd)
py="$here/../.venv/bin/python"
if [ ! -x "$py" ]; then
    py=python3
fi
exec "$py" "$here/bringup.py" "$@"
