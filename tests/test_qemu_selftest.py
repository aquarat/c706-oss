# SPDX-License-Identifier: GPL-3.0-or-later
"""Boot the MAGENE_C706_QEMU image in QEMU and run the self-check
(tools/qemu.py selftest). Takes about 35 s, so it runs only with
C706_QEMU_TEST=1 and when QEMU, the flash image and a container engine (or
the IDF environment, in CI) are there; otherwise it is skipped.

    tools/qemu.sh fetch && tools/qemu.sh build
    C706_QEMU_TEST=1 .venv/bin/python -m pytest tests/test_qemu_selftest.py -q
"""

import json
import os
import shutil
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BUILD = os.path.join(ROOT, "build", "qemu")
QEMU_BIN = os.environ.get("C706_QEMU") or os.path.join(
    BUILD, "tool", "qemu", "bin", "qemu-system-xtensa")
IMAGE = os.path.join(BUILD, "qemu", "flash-16mb.bin")


def _why_not():
    if os.environ.get("C706_QEMU_TEST") != "1":
        return "set C706_QEMU_TEST=1 to boot the image in QEMU (about 35 s)"
    if not os.path.exists(QEMU_BIN):
        return "no QEMU (tools/qemu.sh fetch)"
    if not os.path.exists(IMAGE):
        return "no QEMU flash image (tools/qemu.sh build)"
    if not os.environ.get("IDF_PATH") and not shutil.which(os.environ.get("C706_ENGINE", "podman")):
        return "no container engine"
    return None


pytestmark = pytest.mark.skipif(_why_not() is not None, reason=str(_why_not()))


def _run(tmp_path, *args):
    report = tmp_path / "report.json"
    r = subprocess.run([sys.executable, os.path.join(ROOT, "tools", "qemu.py")] + list(args) +
                       ["--report", str(report)], capture_output=True, text=True, timeout=900)
    with open(report) as f:
        return r, json.load(f)


def test_selftest_passes(tmp_path):
    r, rep = _run(tmp_path, "selftest", "--boot-seconds", "20")
    assert r.returncode == 0, r.stdout + r.stderr
    assert rep["boot"]["ok"] and rep["boot"]["panics"] == 0
    for name in ("imports", "memory", "gfx", "mount", "storage", "settings", "map_tiles", "wifi"):
        assert rep["checks"][name]["ok"], (name, rep["checks"][name])
    assert rep["checks"]["gfx"]["sha256"] == rep["checks"]["gfx"]["host_sha256"]


def test_without_card_no_panic_and_no_endless_restarts(tmp_path):
    """Either the app runs without its eMMC, or c706_boot's policy stops the
    restarts in the REPL after at most three starts."""
    r, rep = _run(tmp_path, "boot", "--no-sd", "--boot-seconds", "60")
    b = rep["boot"]
    assert r.returncode == 0, r.stdout
    assert b["panics"] == 0 and b["starts"] <= 3, r.stdout
