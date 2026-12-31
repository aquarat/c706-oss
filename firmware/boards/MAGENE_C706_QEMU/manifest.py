# SPDX-License-Identifier: GPL-3.0-or-later
# Frozen Python for MAGENE_C706_QEMU: the same set as ../MAGENE_C706/manifest.py
# (tests/test_qemu_board.py checks they agree). That manifest names its files
# through $(BOARD_DIR), which points here in this build, so it cannot be
# included as it is; paths here are relative to this file.

freeze("$(PORT_DIR)/modules", ("machine.py", "espnow.py"))

freeze("../MAGENE_C706/modules", ("_boot.py", "main.py", "c706_boot.py"))

include("$(MPY_DIR)/extmod/asyncio")

require("bundle-networking")

require("aioble")

package("c706", base_path="../../../src")
