# SPDX-License-Identifier: GPL-3.0-or-later
"""Sensors over both radios.

    manager    SensorManager (app.sensors): paired list, search, pair, rename,
               forget, wheel size, calibration, BLE reconnect with backoff
    arbiter    one source per telemetry channel (priorities across radios)
    store      sensors.json version 2 (ANT+ and BLE; reads version 1)
    ant_bridge ANT+ glue over c706.devices.ant.AntManager

Design: docs/design/ble.md, "Sensor manager".
"""
