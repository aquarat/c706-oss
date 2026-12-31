# SPDX-License-Identifier: GPL-3.0-or-later
"""sensors.json: paired sensors of both radios.

`<root>/c706/config/sensors.json`, written atomically. Version 2:

    {"version": 2, "imported": true, "sensors": [
      {"type": 120, "num": 6898, "trans": 1,                       <- ANT+ (as version 1)
       "radio": "ant", "kind": "hr", "name": "Chest strap", "wheel_mm": 0},
      {"radio": "ble", "addr": "c7:06:b1:e0:00:02", "addr_type": 1,  <- BLE
       "kind": "power", "name": "QUARQ DZero 1A2B", "wheel_mm": 0,
       "info": {"manufacturer": "...", "model": "...", "serial": "...", "fw_rev": "..."}}
    ]}

Compatibility: version 1 files (ANT+ only: type/num/trans) load unchanged and
are written back as version 2 on the next change. ANT+ entries keep their
version 1 keys, and BLE entries have no integer "type", so
c706.devices.ant.AntManager.load() (and older firmware) still read the ANT+
part and skip the rest. `name` is only stored when renamed; `wheel_mm` 0 or
missing means the rider profile's wheel size.

ANT+ identity: `num` is the full 16-bit device number and `trans` the
transmission type, as scan results (F3, `p[3] | p[4] << 8`) and the vendor
list ("6898-1") give them. No code path ever stored a number taken from a
status low byte (the old status path only made unsaved records), so there is
nothing to migrate; a stored number below 256 is a real number and is kept.
Several ANT+ entries of one type may be stored: the first is the active one
(c706.devices.ant). Entries with a type, number or transmission type out of
range are left out on load (they cannot be opened).
"""

import json

from c706 import compat

VERSION = 2
MAX_BLE = 12


def path(root):
    return compat.join(root, "c706/config/sensors.json")


def load(root):
    """-> (imported flag or None when there is no file, [ant entries], [ble entries])."""
    if root is None:
        return None, [], []
    text = compat.read_text(path(root))
    if text is None:
        return None, [], []
    try:
        doc = json.loads(text)
    except ValueError:
        return None, [], []
    if not isinstance(doc, dict):
        return None, [], []
    ant = []
    ble = []
    lst = doc.get("sensors")
    if isinstance(lst, list):
        for e in lst:
            if not isinstance(e, dict):
                continue
            if isinstance(e.get("type"), int):
                if _valid_ant(e):
                    ant.append(e)
            elif e.get("radio") == "ble" and isinstance(e.get("addr"), str) and len(ble) < MAX_BLE:
                if _valid_addr(e["addr"]):
                    ble.append(e)
    return bool(doc.get("imported", True)), ant, ble


def _valid_ant(e):
    """type 1..255, the full 16-bit device number, transmission type 0..255
    (missing = 1, as version 1 files). Entries outside that cannot be opened
    and are left out."""
    t = e.get("type")
    n = e.get("num")
    tr = e.get("trans", 1)
    if not (isinstance(n, int) and isinstance(tr, int)):
        return False
    return 0 < t <= 0xFF and 0 <= n <= 0xFFFF and 0 <= tr <= 0xFF


def _valid_addr(s):
    parts = s.split(":")
    if len(parts) != 6:
        return False
    for p in parts:
        if len(p) != 2:
            return False
        try:
            int(p, 16)
        except ValueError:
            return False
    return True


def save(root, imported, entries):
    if root is None:
        return False
    doc = {"version": VERSION, "imported": bool(imported), "sensors": entries}
    try:
        compat.makedirs(compat.join(root, "c706/config"))
        compat.atomic_write(path(root), json.dumps(doc))
    except OSError:
        return False
    return True
