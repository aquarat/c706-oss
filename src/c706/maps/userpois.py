# SPDX-License-Identifier: GPL-3.0-or-later
"""The rider's own POIs (decision 261229-172445-73): points created in the
companion app (managed there later) and kept on the device in one file,
drawn on the map by the label pass as symbols with their names.

<root>/c706/pois.json, written atomically:

    {"version": 1, "pois": [
      {"lat": 526700000, "lon": -7300000, "name": "Cake stop", "kind": 4},
      ...]}

lat / lon: 1e-7 degree integers; name: at most NAME_MAX characters (longer
is cut); kind: FIT course_point type as in the .c7r WPTS section (0
generic, 3 water, 4 food, 39 toilet, ...); optional "id" (string, the app's)
is kept as it is. At most MAX_POIS; entries that do not validate are
dropped. Uploads: PUT /api/pois over the Wi-Fi hotspot (the whole list).

Runs on MicroPython 1.29 and CPython 3.11+.
"""

import json

from c706 import compat

VERSION = 1
MAX_POIS = 500
NAME_MAX = 40
PATH = "c706/pois.json"


def path(root):
    return compat.join(root, PATH)


def _int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def validate(doc):
    """The cleaned list of POI dicts of a pois.json document; ValueError
    when it is not a version-1 document."""
    if not isinstance(doc, dict) or doc.get("version") != VERSION:
        raise ValueError("not a version 1 POI file")
    pois = doc.get("pois")
    if not isinstance(pois, list):
        raise ValueError("pois must be a list")
    out = []
    for p in pois:
        if len(out) >= MAX_POIS:
            break
        if not isinstance(p, dict):
            continue
        la = p.get("lat")
        lo = p.get("lon")
        if not _int(la) or not _int(lo) or not -900000000 <= la <= 900000000 or \
                not -1800000000 <= lo <= 1800000000:
            continue
        name = p.get("name")
        name = name[:NAME_MAX] if isinstance(name, str) else ""
        k = p.get("kind")
        q = {"lat": la, "lon": lo, "name": name, "kind": k if _int(k) and 0 <= k < 256 else 0}
        i = p.get("id")
        if isinstance(i, str) and len(i) <= 64:
            q["id"] = i
        out.append(q)
    return out


def load(root):
    """The saved POIs ([] without storage, file or a valid document)."""
    if root is None:
        return []
    # read_text: after a power cut inside a save, what the save left
    # (compat.atomic_write is not one step on FAT)
    try:
        return validate(json.loads(compat.read_text(path(root)) or "null"))
    except (OSError, ValueError):
        return []


def save(root, pois):
    compat.makedirs(compat.join(root, "c706"))
    compat.atomic_write(path(root), json.dumps({"version": VERSION, "pois": pois}))


def marks(pois):
    """c706.maps.marks.Marks of the POIs (None when there are none)."""
    if not pois:
        return None
    from c706.maps.marks import Marks
    m = Marks(MAX_POIS)
    for p in pois:
        m.add(p["lat"], p["lon"], p["kind"], p["name"])
    return m
