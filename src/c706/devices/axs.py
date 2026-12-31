# SPDX-License-Identifier: GPL-3.0-or-later
"""SRAM AXS (and any ANT+ Shifting Rev 2 system) on ANT+ device type 34.

Extends c706.devices.ant_profiles.Shifting (page 1 gears, ported from
c606-oss shifting.c) with the pages of the ANT+ Shifting profile that carry
what the head unit needs beyond gears:

  0x01 shift system status  [1] shift count, [2] trim seq (low nibble),
                            [3] rear bits 0-4 / front bits 5-7 (0-based, all
                            ones = unknown), [4] totals, [5] invalid inboard
                            (low) / outboard (high) rear shifts, [6] the same
                            front, [7] shift failures rear (low) / front (high)
  0x02 events (API >= 1)    [1] event count, [2..6] the five newest events,
                            newest first: bits 0-3 function set id (1..8),
                            bits 4-5 press (0 single, 1 double, 2 long,
                            3 system; id 15 + system = configuration changed)
  0x03 function set config  one nibble per set (set 1 = [1] low nibble ...
                            set 8 = [4] high nibble): bit 1 single, bit 2
                            double, bit 3 long enabled
  0x04 trim index           [1] seq, [2] / [3] outboard-most rear / front,
                            [4] / [5] current rear / front
  0x05 API level            [1] 0 leader / 1 follower, [2..5] level LE32
  0x4E / 0x4F               multi-component manufacturer / product info:
                            [2] of 0x4E, [1] of 0x4F: bits 0-3 component
                            count, bits 4-7 component id
  0x52 battery              [2] bits 0-3 battery count, 4-7 component id,
                            [6] 1/256 V, [7] bits 0-3 coarse V (15 none),
                            bits 4-6 status

The AXS controller buttons a rider assigns to "ANT+ Function n" in the SRAM
AXS app arrive as page 0x02 events with function set id n.

Evidence (docs/research/sram-axs-quarq.md): page 1 and 0x52 are decoded by
the Magene vendor firmware (c606-oss RE); pages 2..5 and 0x4E/0x4F follow
open decoders that paraphrase the ANT+ Shifting Rev 2 profile (RadiANT,
openant-go); nobody has published an on-air capture of page 2 from an AXS
groupset, so the event layout is UNVERIFIED until we capture one. The tables
below are the only place to change when a capture disagrees.

Telemetry: gears / gear_counts as Shifting, with teeth from the configured
drivetrain (set_drivetrain); bat_shift (% of the weakest component, from its
status), bat_axs_<key> (% per component), shift_batteries (tuple of
(key, name, pct, volts, status text)), shift_failures (rear, front).
Events to on_event(kind, data): "button" (function set id, press type),
"battery_low" (key, name, status), "config" (None).
"""

from c706 import compat
from c706.compat import const, ticks_diff
from c706.devices import ant_profiles as prof

# component id (page 0x52 / 0x4E / 0x4F / request descriptor) -> (key, name)
COMPONENTS = {
    0: ("system", "Shifting system"),
    1: ("fd", "Front derailleur"),
    2: ("rd", "Rear derailleur"),
    3: ("left", "Left shifter"),
    4: ("right", "Right shifter"),
    5: ("shifter", "Shifter"),
    6: ("ext_left", "Left extension shifter"),
    7: ("ext_right", "Right extension shifter"),
    8: ("ext", "Extension shifter"),
    9: ("ext2_left", "Left extension shifter 2"),
    10: ("ext2_right", "Right extension shifter 2"),
    11: ("ext2", "Extension shifter 2"),
    15: ("unknown", "Component"),
}

# page 0x02 press type -> controls press
PRESS_TYPES = {0: "single", 1: "double", 2: "long"}
PRESS_SYSTEM = const(3)
FS_CONFIG_CHANGED = const(15)
MAX_FUNCTION_SET = const(8)

# battery status (ANT+ common page 82) -> rough percentage. The profile
# carries a voltage but no capacity curve for SRAM's packs and coin cells, so
# the status the component computes itself is the better guide.
STATUS_PCT = {1: 100, 2: 80, 3: 50, 4: 20, 5: 5}
LOW_STATUS = const(4)

REQ_PERIOD_MS = const(60000)    # ask each known component for its battery once a minute
REQ_GAP_MS = const(3000)        # one request every 3 s while there are components to ask
SILENT_MS = const(10000)
PROBE_COMPONENTS = (2, 1, 3, 4)  # RD, FD, left, right: asked once after connecting

PAGE_STATUS = const(0x01)
PAGE_EVENTS = const(0x02)
PAGE_FSCONFIG = const(0x03)
PAGE_TRIM = const(0x04)
PAGE_API = const(0x05)
PAGE_MC_MANUF = const(0x4E)
PAGE_MC_PRODUCT = const(0x4F)
PAGE_REQUEST = const(0x46)
PAGE_BATTERY = const(0x52)

# drivetrain teeth for the gears channel, smallest chainring first, largest
# sprocket first (page 1 index 0 = smallest chainring / largest sprocket)
_drivetrain = {"front": (), "rear": ()}


def set_drivetrain(front, rear):
    """Teeth lists (chainrings small -> large, sprockets large -> small)."""
    _drivetrain["front"] = tuple(int(t) for t in front if 0 < int(t) < 100)
    _drivetrain["rear"] = tuple(int(t) for t in rear if 0 < int(t) < 100)


def drivetrain():
    return _drivetrain["front"], _drivetrain["rear"]


def teeth(front_idx, rear_idx):
    """1-based gears -> (front teeth, rear teeth), 0 when unknown."""
    f, r = _drivetrain["front"], _drivetrain["rear"]
    ft = f[front_idx - 1] if 0 < front_idx <= len(f) else 0
    rt = r[rear_idx - 1] if 0 < rear_idx <= len(r) else 0
    return ft, rt


# Common SRAM drivetrains (teeth: chainrings small -> large, sprockets large -> small)
CHAINRINGS = (
    ("none", "Not set", ()),
    ("50-37", "50/37", (37, 50)),
    ("48-35", "48/35", (35, 48)),
    ("46-33", "46/33", (33, 46)),
    ("43-30", "43/30", (30, 43)),
    ("40", "1x 40", (40,)),
    ("42", "1x 42", (42,)),
    ("44", "1x 44", (44,)),
    ("34", "1x 34 (MTB)", (34,)),
)
CASSETTES = (
    ("none", "Not set", ()),
    ("10-28", "10-28 (12)", (28, 24, 21, 19, 17, 16, 15, 14, 13, 12, 11, 10)),
    ("10-30", "10-30 (12)", (30, 27, 24, 21, 19, 17, 15, 14, 13, 12, 11, 10)),
    ("10-33", "10-33 (12)", (33, 28, 24, 21, 19, 17, 15, 14, 13, 12, 11, 10)),
    ("10-36", "10-36 (12)", (36, 32, 28, 24, 21, 19, 17, 15, 13, 12, 11, 10)),
    ("10-44", "10-44 XPLR (12)", (44, 38, 32, 28, 24, 21, 19, 17, 15, 13, 11, 10)),
    ("10-52", "10-52 Eagle (12)", (52, 42, 36, 32, 28, 24, 21, 18, 16, 14, 12, 10)),
)


def drivetrain_path(root):
    return compat.join(root, "c706/config/drivetrain.json")


def _preset(table, key):
    for e in table:
        if e[0] == key:
            return e[2]
    return ()


def load_drivetrain(root):
    """Read drivetrain.json ({"chainrings": key, "cassette": key}) and apply it."""
    import json
    keys = {"chainrings": "none", "cassette": "none"}
    if root is not None:
        text = compat.read_text(drivetrain_path(root))
        if text is not None:
            try:
                d = json.loads(text)
            except ValueError:
                d = None
            if isinstance(d, dict):
                for k in keys:
                    if isinstance(d.get(k), str):
                        keys[k] = d[k]
    set_drivetrain(_preset(CHAINRINGS, keys["chainrings"]), _preset(CASSETTES, keys["cassette"]))
    _drivetrain["keys"] = keys
    return keys


def save_drivetrain(root, chainrings=None, cassette=None):
    import json
    keys = _drivetrain.get("keys") or {"chainrings": "none", "cassette": "none"}
    if chainrings is not None:
        keys["chainrings"] = chainrings
    if cassette is not None:
        keys["cassette"] = cassette
    _drivetrain["keys"] = keys
    set_drivetrain(_preset(CHAINRINGS, keys["chainrings"]), _preset(CASSETTES, keys["cassette"]))
    if root is None:
        return False
    try:
        compat.makedirs(compat.join(root, "c706/config"))
        compat.atomic_write(drivetrain_path(root), json.dumps(keys))
    except OSError:
        return False
    return True


def drivetrain_keys():
    return _drivetrain.get("keys") or {"chainrings": "none", "cassette": "none"}


def define_channels(tel):
    """Battery channels never go stale (pages 0x52 come about once a minute)."""
    for cid in COMPONENTS:
        tel.define("bat_axs_" + COMPONENTS[cid][0], 0)
    tel.define("shift_batteries", 0)
    tel.define("shift_failures", 0)


def component(cid):
    return COMPONENTS.get(cid, ("c%d" % cid, "Component %d" % cid))


def button_id(fs):
    return "axs:f%d" % fs


def button_label(fs):
    return "Function %d" % fs       # the SRAM AXS app calls it "ANT+ Function n"


def request_page(page, descriptor=0xFF, times=4):
    """ANT+ common page 70: ask the shifting system to send `page` (for one component)."""
    return bytes((PAGE_REQUEST, 0xFF, 0xFF, descriptor & 0xFF, 0xFF, times & 0x7F, page, 0x01))


class Battery:
    def __init__(self, cid):
        self.cid = cid
        self.key, self.name = component(cid)
        self.volts = None
        self.status = None
        self.count = None
        self.warned = 0
        self.seen_ms = None

    @property
    def pct(self):
        return STATUS_PCT.get(self.status)

    def text(self):
        return prof.BATT_STATUS[self.status] if self.status is not None else "--"


class AxsShifting(prof.Shifting):
    """Device type 34 with the Rev 2 pages; one per paired shifting system."""

    kind = "shifting"

    def __init__(self, out, wheel_m=2.105):
        prof.Shifting.__init__(self, out, wheel_m)
        self.on_event = None          # cb(kind, data); set by the ANT manager
        self.batteries = {}           # component id -> Battery
        self.components = {}          # component id -> dict(manufacturer, model, serial, sw_rev, hw_rev)
        self.api_level = None
        self.follower = None
        self.fs_config = {}           # function set -> (single, double, long) enabled
        self.trim = None              # (rear, front, rear max, front max)
        self.invalid_shifts = (0, 0, 0, 0)   # rear inboard, rear outboard, front inboard, front outboard
        self.failures = (0, 0)        # rear, front
        self.events = 0               # button events decoded
        self.page_counts = {}         # page number -> pages seen (for the capture screen)
        self.unknown_last = None      # last page with a number we do not decode (bytes)
        self._evt_cnt = None
        self._last_rx = None
        self._req_ms = None
        self._req_next = 0            # index into the request rotation
        self._req_due = None
        self._probe = list(PROBE_COMPONENTS)

    # ---- receive -----------------------------------------------------------

    def data(self, p, now):
        pg = p[0]
        self._last_rx = now
        self.page_counts[pg] = self.page_counts.get(pg, 0) + 1
        if pg == PAGE_STATUS:
            self._status(p)
            self._status_extra(p)
        elif pg == PAGE_EVENTS:
            self._events(p)
        elif pg == PAGE_BATTERY:
            self._battery(p)
            self._battery_axs(p, now)
        elif pg == PAGE_FSCONFIG:
            self._fsconfig(p)
        elif pg == PAGE_TRIM:
            self.trim = (p[4], p[5], p[2], p[3])
        elif pg == PAGE_API:
            self.follower = p[1] == 1
            self.api_level = p[2] | (p[3] << 8) | (p[4] << 16) | (p[5] << 24)
        elif pg == PAGE_MC_MANUF:
            c = self._comp(p[2] >> 4)
            c["hw_rev"] = p[3]
            c["manufacturer"] = p[4] | (p[5] << 8)
            c["model"] = p[6] | (p[7] << 8)
        elif pg == PAGE_MC_PRODUCT:
            c = self._comp(p[1] >> 4)
            c["sw_rev"] = p[3] if p[2] == 0xFF else p[3] * 100 + p[2]
            c["serial"] = p[4] | (p[5] << 8) | (p[6] << 16) | (p[7] << 24)
        elif pg == 0x50 or pg == 0x51:
            self.common(p)
        else:
            self.unknown_last = bytes(p)

    def update_gears(self, front, rear):
        # as Shifting, plus teeth from the configured drivetrain
        first = not self.valid
        rc = bool(rear) and self.rear != rear
        fc = bool(front) and self.front != front
        if rear:
            self.rear = rear
        if front:
            self.front = front
        if not rear and not front:
            return
        self.valid = True
        ft, rt = teeth(self.front, self.rear)
        self.out("gears", (front, rear, ft if front else 0, rt if rear else 0), 0)
        if self.front_total or self.rear_total:
            self.out("gear_counts", (self.front_total, self.rear_total), 0)
        if rc or fc:
            if not first:
                self.shifts += 1
            if self.on_change is not None:
                self.on_change(front, rear, fc, rc)

    def _status_extra(self, p):
        self.invalid_shifts = (p[5] & 0x0F, p[5] >> 4, p[6] & 0x0F, p[6] >> 4)
        f = (p[7] & 0x0F, p[7] >> 4)
        if f != self.failures:
            self.failures = f
            self.out("shift_failures", f, 0)

    def _events(self, p):
        cnt = p[1]
        last = self._evt_cnt
        self._evt_cnt = cnt
        if last is None:
            return                     # what is in the page now happened before we listened
        n = (cnt - last) & 0xFF
        if n == 0:
            return
        if n > 5:
            n = 5                      # more than the page holds: the oldest are lost
        for i in range(n - 1, -1, -1):  # oldest first
            b = p[2 + i]
            fs = b & 0x0F
            kind = (b >> 4) & 0x03
            if kind == PRESS_SYSTEM:
                if fs == FS_CONFIG_CHANGED:
                    self._emit("config", None)
                continue
            if fs < 1 or fs > MAX_FUNCTION_SET or b & 0xC0:
                continue
            self.events += 1
            self._emit("button", (fs, PRESS_TYPES[kind]))

    def _fsconfig(self, p):
        for fs in range(1, MAX_FUNCTION_SET + 1):
            b = p[1 + (fs - 1) // 2]
            nib = b & 0x0F if fs % 2 else b >> 4
            if nib == 0x0F:
                continue               # all ones: not used / unknown
            self.fs_config[fs] = (bool(nib & 2), bool(nib & 4), bool(nib & 8))

    def _comp(self, cid):
        c = self.components.get(cid)
        if c is None:
            c = {}
            self.components[cid] = c
        return c

    def _battery_axs(self, p, now):
        cid = p[2] >> 4
        b = self.batteries.get(cid)
        if b is None:
            b = Battery(cid)
            self.batteries[cid] = b
        coarse = p[7] & 0x0F
        b.volts = None if coarse == 0x0F or p[6] == 0xFF else coarse + p[6] / 256.0
        st = (p[7] >> 4) & 0x07
        b.status = st if 1 <= st <= 5 else None
        b.count = p[2] & 0x0F
        b.seen_ms = now
        if b.pct is not None:
            self.out("bat_axs_" + b.key, b.pct, 0)
        worst = None
        lst = []
        for k in sorted(self.batteries):
            x = self.batteries[k]
            lst.append((x.key, x.name, x.pct, x.volts, x.text()))
            if x.pct is not None and (worst is None or x.pct < worst):
                worst = x.pct
        if worst is not None:
            self.batt_pct = worst
            self.out("bat_shift", worst, 0)
        self.out("shift_batteries", tuple(lst), 0)
        if b.status is not None and b.status >= LOW_STATUS and b.status > b.warned:
            b.warned = b.status
            self._emit("battery_low", (b.key, b.name, b.text()))

    def _emit(self, kind, data):
        if self.on_event is not None:
            self.on_event(kind, data)

    # ---- transmit: battery of every component, one request at a time -------

    def tick(self, now, tx):
        if self._last_rx is None or ticks_diff(now, self._last_rx) > SILENT_MS:
            return
        if self._req_due is not None and ticks_diff(now, self._req_due) < 0:
            return
        if self._probe:
            # first round: ask the usual components (derailleurs, shifters)
            cid = self._probe.pop(0)
            self._req_due = compat.ticks_add(now, REQ_GAP_MS)
            tx(request_page(PAGE_BATTERY, cid))
            return
        ids = sorted(self.batteries)
        for cid in self.components:
            if cid not in ids:
                ids.append(cid)
        if not ids:
            return
        if self._req_next >= len(ids):
            self._req_next = 0
            self._req_due = compat.ticks_add(now, REQ_PERIOD_MS)
            return
        cid = ids[self._req_next]
        self._req_next += 1
        self._req_due = compat.ticks_add(now, REQ_GAP_MS)
        self._req_ms = now
        tx(request_page(PAGE_BATTERY, cid))

    def status_rows(self):
        """(label, value) rows for the AXS screen."""
        rows = []
        if self.valid:
            rows.append(("Gears", "%s / %s" % (_gear_text(self.front, self.front_total),
                                              _gear_text(self.rear, self.rear_total))))
        if self.api_level is not None:
            rows.append(("Profile API level", "%d" % self.api_level))
        if self.trim is not None:
            rows.append(("Trim (rear / front)", "%d / %d" % (self.trim[0], self.trim[1])))
        rows.append(("Shifts", "%d" % self.shifts))
        if self.failures[0] or self.failures[1]:
            rows.append(("Shift failures (r / f)", "%d / %d" % self.failures))
        for cid in sorted(self.batteries):
            b = self.batteries[cid]
            v = b.text()
            if b.volts is not None:
                v += "  %.2f V" % b.volts
            rows.append((b.name, v))
        for fs in sorted(self.fs_config):
            c = self.fs_config[fs]
            t = []
            if c[0]:
                t.append("single")
            if c[1]:
                t.append("double")
            if c[2]:
                t.append("long")
            rows.append((button_label(fs), ", ".join(t) if t else "off"))
        return rows


def _gear_text(i, n):
    if not i:
        return "--"
    if n:
        return "%d/%d" % (i, n)
    return "%d" % i
