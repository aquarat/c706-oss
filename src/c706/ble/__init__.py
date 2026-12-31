# SPDX-License-Identifier: GPL-3.0-or-later
"""Bluetooth Low Energy: the hal.ble layer and the sensor profiles.

    central   Central (hal.ble), Connection, Gatt, Service, Characteristic,
              GattError; over MicroPython's `bluetooth` IRQ API (the HAL
              creates it: c706.hal.device.make_ble, sim.hal_sim.SimHal.ble)
    adv       advertising data parser (Advert), addr_str / addr_bytes
    uuids     canonical UUIDs (int or 128-bit string) and assigned numbers
    revs      wheel / crank revolution counters with rollover and stop detection
    client    profile client base, Battery, read_info(), make_clients()
    hrs       Heart Rate 0x180D        cps   Cycling Power 0x1818
    csc       Cycling Speed and Cadence 0x1816
    axs*, quarq*   SRAM AXS and Quarq specifics (separate owner)

Design and API: docs/design/ble.md.
"""
