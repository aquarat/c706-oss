# SPDX-License-Identifier: GPL-3.0-or-later
"""SRAM AXS components seen in BLE advertisements (battery, serial), passive.

AXS gears and controller buttons reach a head unit over ANT+ (device type 34,
c706.devices.axs). Over BLE, SRAM publishes nothing; reading gears needs an
encrypted proprietary bond started by holding the derailleur's AXS button
(reverse-engineered by others, not implemented here). What is readable
without connecting is the battery in the advertisement, which an awake
component sends for a few minutes (packs) or seconds (coin cells), and only
while no phone app holds a connection.

Layouts (REVERSE-ENGINEERED by others, untested by us; see
docs/research/sram-axs-quarq.md), offsets counted after the company id /
after the 16-bit service UUID:
  manufacturer data, company 0x0933, 12 bytes (longer forms append bytes):
    [2..3] firmware, [7..8] battery mV LE, [11] battery % (0xFF on coin cells)
  service data 0xFE51, 9 bytes:
    [2..5] component serial LE32 (the number in the name "SRAM <serial>"),
    [8] bit 7 set on battery-pack components (derailleurs, dropper)

parse(advert) works on c706.ble.adv.Advert (fields .name, .manufacturer
[(company, bytes)], .service_data [(uuid, bytes)]).
"""

SRAM_COMPANY = 0x0933
SRAM_SERVICE = 0xFE51

MFR_MIN_LEN = 12
MFR_MV = 7
MFR_PCT = 11
SVC_SERIAL = 2
SVC_CLASS = 8


def is_axs(advert):
    for cid, _ in advert.manufacturer:
        if cid == SRAM_COMPANY:
            return True
    for u, _ in advert.service_data:
        if u == SRAM_SERVICE:
            return True
    n = advert.name
    return bool(n) and n.startswith("SRAM ")


def parse(advert):
    """dict(serial, name, mv, pct, pack) of an AXS advert, or None."""
    if not is_axs(advert):
        return None
    out = {"serial": None, "name": advert.name, "mv": None, "pct": None, "pack": None}
    for cid, d in advert.manufacturer:
        if cid != SRAM_COMPANY or len(d) < MFR_MIN_LEN:
            continue
        mv = d[MFR_MV] | (d[MFR_MV + 1] << 8)
        if 1000 <= mv <= 16000:
            out["mv"] = mv
        if d[MFR_PCT] <= 100:
            out["pct"] = d[MFR_PCT]
        break
    for u, d in advert.service_data:
        if u != SRAM_SERVICE or len(d) < SVC_CLASS + 1:
            continue
        out["serial"] = d[SVC_SERIAL] | (d[SVC_SERIAL + 1] << 8) | (d[SVC_SERIAL + 2] << 16) | (d[SVC_SERIAL + 3] << 24)
        out["pack"] = bool(d[SVC_CLASS] & 0x80)
        break
    return out
