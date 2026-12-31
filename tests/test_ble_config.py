# SPDX-License-Identifier: GPL-3.0-or-later
"""BLE connection budget in the board configuration, and in the generated
sdkconfig.h when a firmware build exists (tools/build.sh)."""

import os
import re
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

BOARD = os.path.join(ROOT, "firmware", "boards", "MAGENE_C706", "sdkconfig.board")
GEN = os.path.join(ROOT, "build", "firmware", "config", "sdkconfig.h")

WANT = {"CONFIG_BT_NIMBLE_MAX_CONNECTIONS": 8, "CONFIG_BT_CTRL_BLE_MAX_ACT": 10,
        "CONFIG_BT_NIMBLE_GATT_MAX_PROCS": 8, "CONFIG_BT_NIMBLE_MSYS_1_BLOCK_COUNT": 24}


def test_board_file_budget():
    text = open(BOARD).read()
    for k, v in WANT.items():
        assert re.search(r"^%s=%d$" % (k, v), text, re.M), k
    # connections + scan + advertising fit the controller's activities
    assert WANT["CONFIG_BT_CTRL_BLE_MAX_ACT"] >= WANT["CONFIG_BT_NIMBLE_MAX_CONNECTIONS"] + 2


def test_central_matches_board():
    from c706.ble import central
    assert central.MAX_CONNECTIONS == WANT["CONFIG_BT_NIMBLE_MAX_CONNECTIONS"]


def test_generated_sdkconfig():
    if not os.path.exists(GEN) or os.path.getmtime(GEN) < os.path.getmtime(BOARD):
        pytest.skip("no firmware build newer than sdkconfig.board (tools/build.sh)")
    text = open(GEN).read()
    for k, v in WANT.items():
        assert re.search(r"^#define %s %d$" % (k, v), text, re.M), k
    # esp_nimble_cfg.h reads the old name; the IDF keeps it as an alias
    assert re.search(r"^#define CONFIG_NIMBLE_MAX_CONNECTIONS CONFIG_BT_NIMBLE_MAX_CONNECTIONS$", text, re.M)
