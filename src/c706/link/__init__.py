# SPDX-License-Identifier: GPL-3.0-or-later
"""The phone and desktop link: one protocol engine over BLE GATT and TCP.

Contract: docs/design/link-protocol.md; vectors: tests/fixtures/link/.

    cbor      the CBOR subset
    frames    constants, bulk chunk and TCP record layouts
    auth      HMAC-SHA256 challenge-response, minted keys
    store     finished rides, the synced flag and metadata cache (index.json)
    engine    Engine (per device) and Session (per connection): ops, transfers
    device    AppDevice (the running app), Standalone (a storage root only)
    tcp       asyncio TCP server
    gatt      glue to the BLE peripheral layer (c706.ble.peripheral)
"""
