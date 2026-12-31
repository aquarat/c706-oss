#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-or-later
#
# The test gate, in order:
#   1. host build of the C core (tools/hostlib.sh -> build/host/libc706gfx.so)
#   2. the MicroPython unix port (build/mpunix/micropython, from
#      tools/mpunix.sh), built when it is missing: before pytest, because
#      tests in step 3 run scripts under it and skip without it (a clean
#      checkout used to skip 31 tests that way)
#   3. pytest on tests/ (CPython, simulator HAL, host C core)
#   4. the MicroPython gate: every module of src/c706 imported under the real
#      MicroPython unix port, plus the MicroPython-runnable tests in tests/mpy/
#      (tests/test_build_mpunix.py, with C706_REQUIRE_MPUNIX=1 so a missing
#      binary fails instead of skipping)
#
#   tools/test.sh               all four; builds build/mpunix/micropython if missing
#   tools/test.sh --no-mpy      skip steps 2 and 4 (no container available);
#                               tests that need the binary skip unless it is there
#   tools/test.sh --san         step 1 with sanitizers as well
#   tools/test.sh -- ARGS       extra pytest arguments for step 3
#
# Environment: PYTHON (default .venv/bin/python, else python3), MICROPYTHON
# (path of the unix-port binary), C706_MPUNIX_NATIVE=1 (build the unix port with
# the host toolchain instead of the container, as CI does).
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
cd "$ROOT"

PY=${PYTHON:-}
if [ -z "$PY" ]; then
    if [ -x "$ROOT/.venv/bin/python" ]; then PY="$ROOT/.venv/bin/python"; else PY=python3; fi
fi

mpy=1
san=0
pytest_args=()
while [ $# -gt 0 ]; do
    case "$1" in
        --no-mpy) mpy=0 ;;
        --san) san=1 ;;
        --) shift; pytest_args=("$@"); break ;;
        -h|--help) sed -n '3,25p' "$0"; exit 0 ;;
        *) echo "unknown option $1"; exit 2 ;;
    esac
    shift
done

echo "== host C library"
"$ROOT/tools/hostlib.sh"
if [ "$san" = 1 ]; then
    "$ROOT/tools/hostlib.sh" --san
fi

MP=${MICROPYTHON:-$ROOT/build/mpunix/micropython}
if [ "$mpy" = 1 ]; then
    echo "== MicroPython unix port"
    if [ ! -x "$MP" ]; then
        echo "no $MP: building it"
        if [ "${C706_MPUNIX_NATIVE:-0}" = 1 ]; then
            "$ROOT/tools/mpunix.sh" --native
        else
            "$ROOT/tools/mpunix.sh"
        fi
    fi
    # the tests that run scripts under the unix port look here
    export C706_MPUNIX="$MP"
fi

echo "== pytest (CPython)"
"$PY" -m pytest "$ROOT/tests" -q --ignore="$ROOT/tests/test_build_mpunix.py" "${pytest_args[@]}"

if [ "$mpy" = 0 ]; then
    echo "== MicroPython gate skipped (--no-mpy)"
    exit 0
fi

echo "== MicroPython gate"
MICROPYTHON="$MP" C706_REQUIRE_MPUNIX=1 "$PY" -m pytest "$ROOT/tests/test_build_mpunix.py" -q
