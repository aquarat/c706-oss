# SPDX-License-Identifier: GPL-3.0-or-later
# Frozen Python for the Magene C706 image. There is no filesystem in flash, so
# everything the device runs is frozen here.
#
# Not included: $(PORT_DIR)/boards/manifest.py, because its _boot.py mounts a
# flash "vfs" partition (absent on the C706) and it pulls in packages we do not
# use (umqtt, dht, neopixel, ...).

# Port modules we keep: machine.py (Counter/Encoder on top of the C machine
# module). Not _boot.py / flashbdev.py / inisetup.py (flash filesystem).
freeze("$(PORT_DIR)/modules", ("machine.py", "espnow.py"))

# Boot: our _boot.py (no flash VFS), main.py -> c706_boot.start().
freeze("modules", ("_boot.py", "main.py", "c706_boot.py"))

include("$(MPY_DIR)/extmod/asyncio")

# Networking helpers the app may use (requests, mip, ntptime, webrepl).
require("bundle-networking")

# BLE: phone link (AMS/ANCS) and BLE sensors.
require("aioble")

# The app package, all of it (src/c706/**.py).
package("c706", base_path="../../../src")
