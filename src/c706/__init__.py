# SPDX-License-Identifier: GPL-3.0-or-later
"""c706: firmware application for the Magene C706 bike computer.

Runs on MicroPython 1.29 (ESP32-S3) and on CPython 3.11+ (simulator, tests).
Subpackages: hal, telemetry, record, devices, ui, nav, maps, phone, net.
Portability helpers live in c706.compat; see docs/design/architecture.md.
"""

VERSION = "0.1.0"
# FIT software version field: version * 100
VERSION_INT = 10
