# SPDX-License-Identifier: GPL-3.0-or-later
"""One list of paired sensors over ANT+ (c706.devices.ant) and BLE (hal.ble).

    sm = SensorManager(tel, root, clock, profile)   # cheap: reads sensors.json only
    sm.attach_ant(app.ant); sm.attach_ble(hal.ble)  # or let run() find them on the app
    await sm.run()                                  # reconnects, ticks clients

Interface for the UI (docs/design/ui.md "Sensors", extended; docs/design/ble.md):
    sm.paired() -> [dict]       id, kind, label, name, radio ("ANT+" | "BLE"), state
                                ("connected" | "connecting" | "searching" | "lost" |
                                "standby"), battery (% or None), battery_text, rssi
    sm.scan(on) / sm.searching  search both radios
    sm.found() -> [dict]        id, kind, label, name, radio, rssi (strongest first,
                                paired ones left out)
    sm.pair(id) -> bool         sm.forget(id) -> bool       sm.rename(id, name)
    sm.activate(id) -> bool     ANT+: give the type's channel to this sensor
    sm.set_wheel_mm(id, mm)     0 = rider profile's wheel size
    sm.can_calibrate(id); await sm.calibrate(id) -> (ok, offset or None, text)
    sm.detail(id) -> [(label, text)]   sm.sensor(id) -> Sensor   sm.summary() -> dict
    sm.power_source() -> Sensor        the connected meter `power` comes from (zero offset)
    sm.can_type(id); sm.set_ride_type(id, key or None)
                                the ride type a ride gets while this sensor is live
                                (an e-bike's sensor always has one; c706.telemetry.ridetype)
    sm.ride_votes() -> [(id, type key, moving)]   for the ride type selector
    sm.fit_devices() -> [dict]         paired sensors for FIT device_info (c706.record)

Ids: "ant:<type>:<num>:<trans>" for ANT+ (search results and paired; the
full 16-bit device number and the transmission type), and
"ble:aa:bb:cc:dd:ee:ff" for BLE.

ANT+: the stock nRF has one channel per device type and its data frames carry
no device number, so of several paired ANT+ sensors of one type only the
active one can connect; the others are "standby" (detail row "Channel": the
sensor that has it). sm.activate(id) switches; nothing is merged.

BLE reconnect: while any paired BLE sensor is not connected, a passive scan
runs: continuous for 30 s after boot, a lost link or wake_reconnect() (the
sensor list and detail screens call it; pages that need a kind may), then at
10 % duty to 5.5 min, then a 3 s window every minute. An advertisement from
a missing sensor starts one connect at a time, unless its backoff (1, 2, 5,
10, 30, 60 s after consecutive failures) has not run out. Sensor links ask
for 150-250 ms connection intervals (HR, CSC) or 100-150 ms (power). Setup per connection: MTU exchange,
discovery, a client per profile (c706.ble.client registry), battery,
device information (first time only). Several sensors of one kind may be
paired (one power meter per bike): whichever is present connects; the
arbiter picks one source per channel (c706.sensors.arbiter): between an
ANT+ and a BLE source of the same kind the ANT+ one, the BLE one when it is
the only one or the ANT+ one has been silent for 3 s (decision
261230-182300-163).
"""

import asyncio

from c706 import compat
from c706.compat import const, ticks_diff
from c706.ble import adv as advmod
from c706.ble import client as bclient
from c706.sensors import ant_bridge, store
from c706.sensors.arbiter import Arbiter
from c706.telemetry import ridetype

ST_CONNECTED = "connected"
ST_CONNECTING = "connecting"
ST_SEARCHING = "searching"
ST_LOST = "lost"
ST_STANDBY = "standby"     # ANT+: another paired sensor of the type has the channel

BACKOFF_S = (1, 2, 5, 10, 30, 60)
CONNECT_MS = const(6000)
# reconnect scan while a paired BLE sensor is missing (battery review M1):
# continuous for RC_CONT_MS after boot, a lost link or a wake_reconnect(),
# then 10 % duty until RC_SLOW_MS, then a RC_BURST_MS window (50 %) every
# RC_PERIOD_MS (about 2.5 % on average)
RC_CONT_MS = const(30000)
RC_SLOW_MS = const(330000)
RC_PERIOD_MS = const(60000)
RC_BURST_MS = const(3000)
SCAN_CONT = (100000, 100000)
SCAN_SLOW = (300000, 30000)
SCAN_BURST = (100000, 50000)
# connection interval (min, max) in us per sensor kind (battery review M2):
# HR and CSC notify at 1-2 Hz, power at 1-4 Hz; other kinds keep the stack's
# default (30-50 ms)
CONN_INTERVAL_US = {"hr": (150000, 250000), "csc": (150000, 250000),
                    "speed": (150000, 250000), "cadence": (150000, 250000),
                    "power": (100000, 150000)}
ANT_SCAN_S = const(30)
OPTIONAL_PROFILES = ("c706.ble.axs", "c706.ble.quarq")

LABELS = {"hr": "Heart rate", "power": "Power", "csc": "Speed/cadence", "cadence": "Cadence",
          "speed": "Speed", "shifting": "Shifting", "di2": "Di2", "radar": "Radar",
          "light": "Light", "trainer": "Trainer", "ebike": "E-bike"}
# kinds that sit on one bike and can say what kind of ride it is
TYPED_KINDS = ("ebike", "power", "csc", "speed", "cadence", "trainer")

_loaded_optional = False


def load_optional_profiles():
    """Import the AXS / Quarq modules when they exist, so they register()."""
    global _loaded_optional
    if _loaded_optional:
        return
    _loaded_optional = True
    for name in OPTIONAL_PROFILES:
        try:
            __import__(name)
        except ImportError:
            pass


LOW_PCT = 20       # also what an AXS component reporting "low" maps to (c706.devices.axs)


def low_battery(s):
    """A sensor's battery is low: at or under LOW_PCT %, or reported low / critical."""
    if s.battery is not None and s.battery <= LOW_PCT:
        return True
    t = s.battery_text
    return bool(t) and t.lower() in ("low", "critical")


def _component_batteries(decoder):
    """Per-component batteries of an AXS decoder (c706.devices.axs.Battery), sorted."""
    bats = getattr(decoder, "batteries", None)
    if not bats:
        return []
    return [bats[k] for k in sorted(bats)]


def _ebike_rows(d):
    """Detail rows of an e-bike's decoder (c706.devices.ant_profiles.LightEV)."""
    rows = []
    t = d.mode_text()
    if t is not None:
        rows.append(("Assist", t))
    if d.assist_pct is not None:
        rows.append(("Motor share", "%d %%" % d.assist_pct))
    if d.range_km is not None:
        rows.append(("Range", "%d km" % d.range_km))
    if d.speed is not None:
        rows.append(("Speed", "%.1f km/h" % (d.speed * 3.6)))
    if d.odo_m is not None:
        rows.append(("Odometer", "%d km" % (d.odo_m // 1000)))
    if d.volts is not None:
        rows.append(("Bike battery voltage", "%.1f V" % d.volts))
    if d.cycles is not None:
        rows.append(("Charge cycles", "%d" % d.cycles))
    if d.wh_km is not None:
        rows.append(("Consumption", "%.1f Wh/km" % d.wh_km))
    if d.empty:
        rows.append(("Bike battery", "Empty warning"))
    if d.error:
        rows.append(("Error", d.error_text()))
    return rows


def kind_label(kind):
    p = bclient.profile(kind)
    if p is not None:
        return p.label
    return LABELS.get(kind, kind)


class Sensor:
    """A paired sensor of either radio."""

    def __init__(self, radio, kind, sid):
        self.radio = radio          # "ant" | "ble"
        self.kind = kind
        self.id = sid
        self.src = sid              # arbiter source
        self.name = None            # given by the rider (rename)
        self.default_name = None
        self.wheel_mm = 0
        self.ride_type = None       # ridetype key a ride gets while this sensor is live
        self.info = {}
        self.state = ST_SEARCHING
        self.battery = None
        self.battery_text = None
        self.rssi = None
        self.connects = 0
        self.fails = 0
        self.next_try = None
        self.since = None           # ms of the last state change
        # ANT+
        self.dev_type = None
        self.num = None
        self.trans = None
        self.ant = None             # c706.devices.ant.Sensor
        # BLE
        self.addr = None
        self.addr_type = None
        self.conn = None
        self.clients = []
        self.bat_client = None
        self.task = None

    @property
    def label(self):
        return kind_label(self.kind)

    @property
    def display_name(self):
        if self.name:
            return self.name
        if self.default_name:
            return self.default_name
        if self.addr is not None:
            return "%s %02X%02X" % (self.label, self.addr[4], self.addr[5])
        if self.num is not None:
            return "%s %d" % (self.label, self.num)
        return self.label

    def radio_text(self):
        return "BLE" if self.radio == "ble" else "ANT+"

    def as_dict(self):
        return {"id": self.id, "kind": self.kind, "label": self.label, "name": self.display_name,
                "radio": self.radio_text(), "state": self.state, "battery": self.battery,
                "battery_text": self.battery_text, "rssi": self.rssi}

    def to_json(self):
        if self.radio == "ant":
            e = {"type": self.dev_type, "num": self.num, "trans": self.trans, "radio": "ant",
                 "kind": self.kind}
        else:
            e = {"radio": "ble", "addr": advmod.addr_str(self.addr), "addr_type": self.addr_type,
                 "kind": self.kind}
            if self.default_name:
                e["adv_name"] = self.default_name
            if self.info:
                e["info"] = self.info
        if self.name:
            e["name"] = self.name
        if self.wheel_mm:
            e["wheel_mm"] = self.wheel_mm
        if self.ride_type:
            e["ride_type"] = self.ride_type
        return e

    def client(self, kind):
        for c in self.clients:
            if c.kind == kind:
                return c
        return None


def ble_id(key):
    return "ble:" + key


def ant_id(dev_type, num, trans):
    return "ant:%d:%d:%d" % (dev_type, num, trans)


class SensorManager:
    def __init__(self, tel=None, root=None, clock=None, profile=None, ant=None, ble=None, log=None):
        self.tel = tel
        self.root = root
        self.clock = clock
        self.profile = profile
        self.log = log
        self.ant = None
        self.ble = None
        self.app = None
        self.arb = Arbiter(tel, self.ticks)
        self.ble_sensors = []
        self.ant_sensors = []        # unified records mirroring ant's paired sensors
        self._ant_meta = {}          # ant_id (full identity) -> json entry (names, wheel sizes)
        self._ant_raw = []           # ANT+ entries kept while no AntManager is attached
        self.searching = False
        self._found = {}             # key -> (Advert, Profile)
        self._reconnect_scan = False
        self._rc_duty = None         # duty of the running reconnect scan, None = off
        self._rc_wake = None         # ticks of the last wake_reconnect() (None = at the first update)
        self._ble_checked = False
        self._last_tick = None
        self._typed = False          # a paired sensor carries a ride type
        self.imported = None
        self.saves = 0
        load_optional_profiles()
        self.load()
        if ant is not None:
            self.attach_ant(ant)
        if ble is not None:
            self.attach_ble(ble)

    # ---- helpers ------------------------------------------------------------

    def ticks(self):
        if self.clock is not None:
            return self.clock.ticks_ms()
        return compat.ticks_ms()

    def _log(self, msg):
        if self.log is not None:
            self.log("sensors: " + msg)

    def profile_wheel_mm(self):
        if self.profile is not None:
            try:
                return int(self.profile.wheel_mm)
            except (AttributeError, TypeError, ValueError):
                pass
        return 2105

    def wheel_of(self, s):
        return s.wheel_mm or self.profile_wheel_mm()

    def _set_state(self, s, st):
        if s.state != st:
            s.state = st
            s.since = self.ticks()

    # ---- persistence ----------------------------------------------------------

    def load(self):
        imported, ant, ble = store.load(self.root)
        self.imported = imported
        self._ant_raw = ant
        for e in ant:
            self._ant_meta[ant_id(e["type"], e["num"], e.get("trans", 1))] = e
        for e in ble:
            try:
                addr = advmod.addr_bytes(e["addr"])
            except ValueError:
                continue
            key = advmod.addr_str(addr)
            if self._ble_by_key(key) is not None:
                continue
            s = Sensor("ble", e.get("kind") or "sensor", ble_id(key))
            s.addr = addr
            s.addr_type = e.get("addr_type", 0) if isinstance(e.get("addr_type"), int) else 0
            s.name = e.get("name") if isinstance(e.get("name"), str) else None
            s.default_name = e.get("adv_name") if isinstance(e.get("adv_name"), str) else None
            w = e.get("wheel_mm")
            s.wheel_mm = int(w) if isinstance(w, int) and 1000 <= w <= 3000 else 0
            info = e.get("info")
            s.info = info if isinstance(info, dict) else {}
            rt = e.get("ride_type")
            if ridetype.valid(rt):
                s.ride_type = rt
                self.arb.watch(s.src)
                self._typed = True
            self.ble_sensors.append(s)

    def save(self):
        """Write sensors.json with both radios (also replaces AntManager.save)."""
        entries = []
        if self.ant is not None:
            self.imported = True if self.imported is None else self.imported
            if getattr(self.ant, "imported", None) is not None:
                self.imported = bool(self.ant.imported) or bool(self.imported)
            for a in self.ant.sensors:
                if not a.paired:
                    continue
                e = a.to_json()
                meta = self._ant_meta.get(ant_id(a.dev_type, a.num, a.trans))
                e["radio"] = "ant"
                e["kind"] = ant_bridge.kind(a.dev_type)
                if meta is not None:
                    if meta.get("name"):
                        e["name"] = meta["name"]
                    if meta.get("wheel_mm"):
                        e["wheel_mm"] = meta["wheel_mm"]
                    if meta.get("ride_type"):
                        e["ride_type"] = meta["ride_type"]
                entries.append(e)
        else:
            entries.extend(self._ant_raw)
        for s in self.ble_sensors:
            entries.append(s.to_json())
        self.saves += 1
        return store.save(self.root, True if self.imported is None else self.imported, entries)

    # ---- collaborators -----------------------------------------------------------

    def attach_ant(self, ant):
        if ant is None or ant is self.ant:
            return
        self.ant = ant
        ant_bridge.hook(ant, self.arb.put, self.save, self.arb.set_wheel_mm)
        for meta in self._ant_meta.values():
            w = meta.get("wheel_mm")
            if isinstance(w, int) and 1000 <= w <= 3000:
                # that sensor's own size; the arbiter hears it from the
                # sensor that sends revolutions (finding 19c)
                ant.set_wheel_mm(w, meta["type"], meta["num"], meta["trans"])
        self._sync_ant()

    def attach_ble(self, ble):
        if ble is None or ble is self.ble:
            return
        self.ble = ble

    def attach_app(self, app):
        """Find the radios on the app / HAL: app.ant (main.start_devices sets
        it after App()) and hal.ble (c706.hal.device / sim.hal_sim create it)."""
        self.app = app
        if self.ant is None and getattr(app, "ant", None) is not None:
            self.attach_ant(app.ant)
        if self.ble is None and not self._ble_checked:
            self._ble_checked = True
            self.attach_ble(getattr(app.hal, "ble", None))

    # ---- ANT+ mirror -------------------------------------------------------------

    def _sync_ant(self):
        ant = self.ant
        if ant is None:
            return
        keep = []
        for a in ant.sensors:
            if not a.paired:
                continue
            sid = ant_id(a.dev_type, a.num, a.trans)
            s = None
            for x in self.ant_sensors:
                if x.id == sid:
                    s = x
                    break
            if s is None:
                s = Sensor("ant", ant_bridge.kind(a.dev_type), sid)
                s.src = ant_bridge.src(a.dev_type)
                s.dev_type = a.dev_type
                s.num = a.num
                s.trans = a.trans
                meta = self._ant_meta.get(sid)
                if meta is not None:
                    s.name = meta.get("name") if isinstance(meta.get("name"), str) else None
                    w = meta.get("wheel_mm")
                    s.wheel_mm = w if isinstance(w, int) else 0
                    rt = meta.get("ride_type")
                    s.ride_type = rt if ridetype.valid(rt) else None
                if s.kind == "ebike" and s.ride_type is None:
                    # an e-bike's own sensor always says what the ride is;
                    # the rider picks which of the two when pairing it
                    s.ride_type = ridetype.ebike_for(getattr(self.profile, "ride_type", None))
                    self._meta_of(s)["ride_type"] = s.ride_type
                if s.ride_type:
                    self.arb.watch(s.src)
                    self._typed = True
            s.ant = a
            s.default_name = a.name
            self._set_state(s, ant_bridge.state(a))
            if s.state == ST_STANDBY:
                s.battery, s.battery_text = None, None
            else:
                s.battery, s.battery_text = ant_bridge.battery(a)
            for r in ant.scan_results:
                if r.dev_type == a.dev_type and r.num == a.num and r.trans == a.trans:
                    s.rssi = r.rssi
            keep.append(s)
        self.ant_sensors = keep

    # ---- lists for the UI -------------------------------------------------------

    def all(self):
        self._sync_ant()
        return self.ant_sensors + self.ble_sensors

    def paired(self):
        # the sensor list is on screen: the rider wants missing sensors back now
        self.wake_reconnect()
        return [s.as_dict() for s in self.all()]

    def sensor(self, sid):
        for s in self.all():
            if s.id == sid:
                return s
        return None

    def summary(self):
        """For the status bar (c706.ui.statusbar): counts (paired, connected,
        missing), kinds connected, and per paired sensor {"id", "name", "kind",
        "state", "low"} (low: battery at or under LOW_PCT %, or reported low /
        critical; id and name let banners name the sensor)."""
        lst = self.all()
        up = [s for s in lst if s.state == ST_CONNECTED]
        return {"paired": len(lst), "connected": len(up), "missing": len(lst) - len(up),
                "kinds": [s.kind for s in up],
                "sensors": [{"id": s.id, "name": s.display_name, "kind": s.kind,
                             "state": s.state, "low": low_battery(s)} for s in lst]}

    def power_source(self):
        """The connected power meter whose values `power` shows: the arbiter's
        owner of the channel. With no fresh owner (no values for 3 s), an ANT+
        meter before a BLE one. None when no power meter is connected.
        "Zero offset" acts on this one (c706.ui.remote_menu, c706.ble.quarq)."""
        meters = [s for s in self.all() if s.kind == "power" and s.state == ST_CONNECTED]
        owner = self.arb.owner("power")
        for s in meters:
            if s.src == owner:
                return s
        for s in meters:
            if s.radio == "ant":
                return s
        return meters[0] if meters else None

    def fit_devices(self):
        """The connected sensors for FIT device_info messages (c706.record.recorder):
        dicts with "id", "radio" ("ant" | "ble"), "kind", "name", "ant_type",
        "ant_num", "ant_trans", "manufacturer", "product", "serial", "sw", "hw"
        (ANT+: the ints of common pages 0x50 / 0x51; BLE: the device information
        strings), "battery_pct", "battery_v", "battery_status" (ANT+ status 1..7).
        An AXS groupset adds one entry per component battery ("<id>/<key>")."""
        out = []
        for s in self.all():
            if s.state != ST_CONNECTED:
                continue
            e = {"id": s.id, "radio": s.radio, "kind": s.kind, "name": s.display_name,
                 "ant_type": s.dev_type, "ant_num": s.num, "ant_trans": s.trans,
                 "manufacturer": None, "product": None, "serial": None, "sw": None, "hw": None,
                 "battery_pct": s.battery, "battery_v": None, "battery_status": None}
            d = s.ant.decoder if s.ant is not None else None
            if d is not None:
                e["manufacturer"] = d.manufacturer
                e["product"] = d.model
                e["serial"] = d.serial
                e["sw"] = d.sw_rev
                e["hw"] = d.hw_rev
                e["battery_v"] = d.batt_v
                e["battery_status"] = d.batt_status
            elif s.radio == "ble":
                i = s.info
                e["manufacturer"] = i.get("manufacturer")
                e["product"] = i.get("model")
                e["serial"] = i.get("serial")
                e["sw"] = i.get("fw_rev") or i.get("sw_rev")
                e["hw"] = i.get("hw_rev")
            out.append(e)
            comps = _component_batteries(d)
            if comps:
                # the groupset entry: lowest %; volts and status are per component
                e["battery_v"] = None
                e["battery_status"] = None
            for b in comps:
                c = {}
                for k in e:
                    c[k] = e[k]
                c["id"] = "%s/%s" % (s.id, b.key)
                c["name"] = b.name
                c["battery_pct"] = b.pct
                c["battery_v"] = b.volts
                c["battery_status"] = b.status
                info = getattr(d, "components", {}).get(b.cid)
                if info:
                    c["manufacturer"] = info.get("manufacturer", c["manufacturer"])
                    c["product"] = info.get("model", c["product"])
                    c["serial"] = info.get("serial")
                    c["sw"] = info.get("sw_rev")
                    c["hw"] = info.get("hw_rev")
                out.append(c)
        return out

    def cps_connection(self):
        """Connection of a connected BLE power meter, or None (used by
        c706.ble.quarq / c706.ui.remote_menu for the zero offset)."""
        for s in self.ble_sensors:
            if s.kind == "power" and s.conn is not None and s.state == ST_CONNECTED:
                return s.conn
        return None

    def connected_kinds(self):
        return [s.kind for s in self.all() if s.state == ST_CONNECTED]

    def _ble_by_key(self, key):
        for s in self.ble_sensors:
            if advmod.addr_str(s.addr) == key:
                return s
        return None

    # ---- search and pairing -----------------------------------------------------------

    def scan(self, on=True):
        if on:
            if not self.searching:
                self._found = {}
            self.searching = True
            if self.ble is not None:
                try:
                    self.ble.scan_start("search", self._on_search, active=True, fast=True)
                except OSError as e:
                    self._log("BLE search failed %r" % (e,))
            if self.ant is not None and not self.ant.scanning:
                self.ant.scan(ANT_SCAN_S)
        else:
            self.searching = False
            if self.ble is not None:
                self.ble.scan_stop("search")
            if self.ant is not None and self.ant.scanning:
                self.ant.stop_scan()
        return True

    def _on_search(self, a):
        p = bclient.classify(a)
        if p is None or not a.connectable:
            return
        self._found[a.key] = (a, p)

    def found(self):
        out = []
        for key, (a, p) in self._found.items():
            if self._ble_by_key(key) is not None:
                continue
            out.append({"id": ble_id(key), "kind": p.kind, "label": p.label,
                        "name": a.name or ("%s %02X%02X" % (p.label, a.addr[4], a.addr[5])),
                        "radio": "BLE", "rssi": a.rssi})
        if self.ant is not None:
            for r in self.ant.scan_results:
                if r.paired:
                    continue
                k = ant_bridge.kind(r.dev_type)
                out.append({"id": ant_id(r.dev_type, r.num, r.trans), "kind": k,
                            "label": kind_label(k), "name": r.name, "radio": "ANT+", "rssi": r.rssi})
        out.sort(key=lambda d: -(d["rssi"] if d["rssi"] is not None else -999))
        return out

    def pair(self, sid):
        if sid.startswith("ant:"):
            if self.ant is None:
                return False
            try:
                _, t, n, tr = sid.split(":")
                ok = self.ant.pair(int(t), int(n), int(tr))
            except ValueError:
                return False
            if ok:
                self._sync_ant()
                x = self.sensor(sid)
                if x is not None and x.ride_type:
                    self.save()          # an e-bike's type, set when its record was made
            return ok
        if not sid.startswith("ble:"):
            return False
        key = sid[4:]
        if self._ble_by_key(key) is not None:
            return True
        f = self._found.get(key)
        if f is None or len(self.ble_sensors) >= store.MAX_BLE:
            return False
        a, p = f
        s = Sensor("ble", p.kind, sid)
        s.addr = a.addr
        s.addr_type = a.addr_type
        s.default_name = a.name
        s.rssi = a.rssi
        s.next_try = None
        self.ble_sensors.append(s)
        self.save()
        self._log("paired %s %s" % (s.label, key))
        self._try_connect(s, self.ticks())
        return True

    def forget(self, sid):
        s = self.sensor(sid)
        if s is None:
            return False
        if s.radio == "ant":
            if s.state != ST_STANDBY:
                self.arb.forget(s.src)
            self._ant_meta.pop(s.id, None)
            ok = self.ant.forget(s.dev_type, s.num, s.trans) if self.ant is not None else False
            self._sync_ant()
            self._retype()
            return ok
        self.arb.forget(s.src)
        self.ble_sensors.remove(s)
        self._retype()
        if s.task is not None:
            s.task.cancel()
            s.task = None
        if s.conn is not None and s.conn.connected:
            asyncio.create_task(s.conn.disconnect(why="sensor forgotten"))
        s.conn = None
        if self.ble is not None:
            self.ble.secrets.forget(s.addr)
        self.save()
        return True

    def _meta_of(self, s):
        meta = self._ant_meta.get(s.id)
        if meta is None:
            meta = {"type": s.dev_type, "num": s.num, "trans": s.trans}
            self._ant_meta[s.id] = meta
        return meta

    def activate(self, sid):
        """ANT+: give the nRF's channel for this sensor's type to it; the
        sensor that had it goes to standby."""
        s = self.sensor(sid)
        if s is None or s.radio != "ant" or self.ant is None:
            return False
        ok = self.ant.activate(s.dev_type, s.num, s.trans)
        self._sync_ant()
        return ok

    def _channel_owner(self, s):
        """The paired ANT+ sensor that has s's channel (s on standby), or None."""
        if self.ant is None or s.radio != "ant":
            return None
        a = self.ant.find(s.dev_type)
        if a is None or a is s.ant:
            return None
        for x in self.ant_sensors:
            if x.ant is a:
                return x
        return None

    def rename(self, sid, name):
        s = self.sensor(sid)
        if s is None:
            return False
        name = (name or "").strip()[:24] or None
        s.name = name
        if s.radio == "ant":
            self._meta_of(s)["name"] = name
        self.save()
        return True

    def set_wheel_mm(self, sid, mm):
        s = self.sensor(sid)
        if s is None:
            return False
        mm = int(mm) if mm else 0
        if mm and not 1000 <= mm <= 3000:
            return False
        s.wheel_mm = mm
        eff = self.wheel_of(s)
        if s.radio == "ant":
            self._meta_of(s)["wheel_mm"] = mm
            if self.ant is not None:
                self.ant.set_wheel_mm(eff, s.dev_type, s.num, s.trans)
            a = getattr(s, "ant", None)
            if a is not None and a.active:
                # the source "ant:<type>" is the active sensor of the type; a
                # standby one's size waits until it sends (finding 19c)
                self.arb.set_wheel_mm(s.src, eff)
        else:
            for c in s.clients:
                c.set_wheel_mm(eff)
            self.arb.set_wheel_mm(s.src, eff)
        self.save()
        return True

    def can_type(self, sid):
        """True for a sensor that sits on one bike (not a heart-rate strap,
        a radar or a light): it can carry a ride type."""
        s = self.sensor(sid)
        return s is not None and s.kind in TYPED_KINDS

    def set_ride_type(self, sid, key):
        """The ride type a ride gets while this sensor is live (a ridetype
        key), or None / "" for none. An e-bike's sensor keeps one of the two
        e-bike types."""
        s = self.sensor(sid)
        if s is None or s.kind not in TYPED_KINDS:
            return False
        key = key or None
        if key is not None and not ridetype.valid(key):
            return False
        if s.kind == "ebike" and key not in ridetype.EBIKE:
            return False
        s.ride_type = key
        if s.radio == "ant":
            self._meta_of(s)["ride_type"] = key
        self._retype()
        self.save()
        return True

    def _retype(self):
        """Tell the arbiter which sources to watch for signs of riding."""
        typed = {}
        for s in self.ant_sensors + self.ble_sensors:
            if s.ride_type:
                typed[s.src] = True
        for s in self.ant_sensors + self.ble_sensors:
            self.arb.watch(s.src, s.src in typed)
        self._typed = bool(typed)

    def ride_votes(self):
        """[(sensor id, ride type key, moving)] for every paired sensor that
        carries a ride type, is connected and is being heard (ANT+: a page in
        the last 3 s). moving: its own data showed the bike being ridden in
        the last 3 s (Arbiter.moved). Only paired sensors are ever listed: a
        broadcast the rider did not pair cannot change a ride."""
        if not self._typed:
            return ()
        out = []
        for s in self.all():
            if not s.ride_type or s.state != ST_CONNECTED:
                continue
            a = s.ant
            if a is not None and not a.fresh(self.ant.ticks()):
                continue
            out.append((s.id, s.ride_type, self.arb.moved(s.src)))
        return out

    def has_wheel(self, sid):
        s = self.sensor(sid)
        if s is None:
            return False
        return s.kind in ("csc", "speed", "power")

    def can_calibrate(self, sid):
        s = self.sensor(sid)
        if s is None or s.kind != "power":
            return False
        if s.radio == "ant":
            return ant_bridge.can_calibrate(self.ant, s.dev_type)
        c = s.client("power")
        return c is not None and c.can_calibrate()

    async def calibrate(self, sid):
        s = self.sensor(sid)
        if s is None or s.state != ST_CONNECTED:
            return False, None, "Not connected"
        if s.radio == "ant":
            return await ant_bridge.calibrate(self.ant, s.dev_type)
        c = s.client("power")
        if c is None:
            return False, None, "Not a power meter"
        return await c.calibrate()

    def detail(self, sid):
        """Rows for the sensor detail screen."""
        self.wake_reconnect()
        s = self.sensor(sid)
        if s is None:
            return []
        rows = [("Type", s.label), ("Radio", s.radio_text()), ("State", compat.cap(s.state))]
        if s.battery is not None:
            rows.append(("Battery", "%d %%" % s.battery))
        elif s.battery_text:
            rows.append(("Battery", compat.cap(s.battery_text)))
        if s.rssi is not None:
            rows.append(("Signal", "%d dBm" % s.rssi))
        if s.radio == "ble":
            rows.append(("Address", advmod.addr_str(s.addr)))
            for k, lab in (("manufacturer", "Maker"), ("model", "Model"), ("serial", "Serial"),
                           ("fw_rev", "Firmware")):
                if s.info.get(k):
                    rows.append((lab, s.info[k]))
            for c in s.clients:
                for r in c.status():
                    rows.append(r)
        else:
            rows.append(("Device number", "%d" % s.num))
            if s.state == ST_STANDBY:
                o = self._channel_owner(s)
                rows.append(("Channel", "Used by " + (o.display_name if o is not None else "another sensor")))
            d = s.ant.decoder if s.ant is not None else None
            if d is not None and d.manufacturer is not None:
                rows.append(("Maker id", "%d" % d.manufacturer))
            if d is not None and getattr(d, "batt_v", None) is not None:
                rows.append(("Battery voltage", "%.2f V" % d.batt_v))
            if s.kind == "ebike" and d is not None:
                for r in _ebike_rows(d):
                    rows.append(r)
            if getattr(s.ant, "unanswered", False):
                rows.append(("Radio", "No answer to the open request"))
        if self.has_wheel(sid):
            rows.append(("Wheel", "%d mm" % self.wheel_of(s) + ("" if s.wheel_mm else " (profile)")))
        return rows

    # ---- BLE links ---------------------------------------------------------------

    def _missing(self):
        return [s for s in self.ble_sensors if s.conn is None]

    def wake_reconnect(self, kind=None):
        """Scan continuously again for missing BLE sensors (a lost link, the
        sensor menu, or a page that needs `kind`)."""
        if kind is not None and not [s for s in self._missing() if s.kind == kind]:
            return
        self._rc_wake = self.ticks()

    def _reconnect_duty(self, now):
        if self._rc_wake is None:
            self._rc_wake = now
        el = ticks_diff(now, self._rc_wake)
        if el < 0:
            self._rc_wake = now
            el = 0
        if el < RC_CONT_MS:
            return SCAN_CONT
        if el < RC_SLOW_MS:
            return SCAN_SLOW
        if el >= RC_SLOW_MS + RC_PERIOD_MS:
            # keep the counter small: move the reference on by whole periods
            n = (el - RC_SLOW_MS) // RC_PERIOD_MS
            self._rc_wake = compat.ticks_add(self._rc_wake, n * RC_PERIOD_MS)
            el -= n * RC_PERIOD_MS
        return SCAN_BURST if el - RC_SLOW_MS < RC_BURST_MS else None

    def _update_reconnect_scan(self, now=None):
        if self.ble is None:
            return
        if now is None:
            now = self.ticks()
        duty = self._reconnect_duty(now) if self._missing() else None
        if duty == self._rc_duty:
            return
        if duty is None:
            self.ble.scan_stop("reconnect")
            self._reconnect_scan = False
        else:
            self.ble.scan_start("reconnect", self._on_reconnect_adv, active=False, fast=duty)
            self._reconnect_scan = True
        self._rc_duty = duty

    def _on_reconnect_adv(self, a):
        s = self._ble_by_key(a.key)
        if s is None:
            return
        s.rssi = a.rssi
        if s.addr_type != a.addr_type:
            s.addr_type = a.addr_type
        self._try_connect(s, self.ticks())

    def _connecting(self):
        for s in self.ble_sensors:
            if s.task is not None:
                return True
        return False

    def _try_connect(self, s, now):
        if self.ble is None or s.conn is not None or s.task is not None:
            return False
        if s.next_try is not None and ticks_diff(now, s.next_try) < 0:
            return False
        if self._connecting():
            return False
        if len(self.ble.conns) >= self.ble.max_connections:
            return False
        self._set_state(s, ST_CONNECTING)
        s.task = asyncio.create_task(self._connect(s))
        return True

    async def _connect(self, s):
        conn = None
        try:
            iv = CONN_INTERVAL_US.get(s.kind)
            if iv is not None:
                conn = await self.ble.connect(s.addr_type, s.addr, CONNECT_MS, iv[0], iv[1])
            else:
                conn = await self.ble.connect(s.addr_type, s.addr, CONNECT_MS)
            s.conn = conn
            conn.on_disconnect.append(lambda c, s=s: self._lost(s, c))
            try:
                await conn.exchange_mtu()
            except OSError:
                pass
            gatt = await conn.discover()
            mm = self.wheel_of(s)

            def out(ch, value, prio, s=s):
                self.arb.put(s.src, ch, value, prio)

            clients = bclient.make_clients(conn, gatt, out, mm, self.log)
            ok = []
            for c in clients:
                c.sensor = s
                c.manager = self
                try:
                    if await c.setup():
                        ok.append(c)
                except OSError as e:
                    self._log("%s setup %s failed %r" % (s.display_name, c.kind, e))
            if not ok and clients:
                raise OSError(5)
            s.clients = ok
            self.arb.set_wheel_mm(s.src, mm)
            if s.kind in (None, "sensor") and ok:
                s.kind = ok[0].kind
            bat_ch = None
            p = bclient.profile(s.kind)
            if p is not None:
                bat_ch = p.bat_channel
            if ok and ok[0].bat_channel:
                bat_ch = ok[0].bat_channel

            def level(v, s=s, ch=bat_ch):
                s.battery = v
                if ch:
                    self.arb.put(s.src, ch, v, 0)

            b = bclient.Battery(conn, gatt, level)
            if await b.setup():
                s.bat_client = b
            if not s.info:
                s.info = await bclient.read_info(conn, gatt)
                if s.info:
                    self.save()
            if not conn.connected:
                raise OSError(107)
            s.fails = 0
            s.connects += 1
            if conn.rssi is not None:
                s.rssi = conn.rssi
            self._set_state(s, ST_CONNECTED)
            self._log("%s connected" % s.display_name)
        except OSError as e:
            s.fails += 1
            delay = BACKOFF_S[min(s.fails, len(BACKOFF_S)) - 1]
            s.next_try = compat.ticks_add(self.ticks(), delay * 1000)
            self._log("%s connect failed %r, retry in %d s" % (s.display_name, e, delay))
            s.clients = []
            if conn is not None and conn.connected:
                try:
                    await conn.disconnect(why="sensor setup failed: %r" % (e,))
                except OSError:
                    pass
            s.conn = None
            self._set_state(s, ST_LOST if s.connects else ST_SEARCHING)
        finally:
            s.task = None
        self._connect_seen(self.ticks())

    def _lost(self, s, c):
        if s.conn is not c:
            return
        s.conn = None
        s.clients = []
        s.bat_client = None
        if s.task is None:
            self._set_state(s, ST_LOST)
            s.next_try = compat.ticks_add(self.ticks(), 1000)
        self.wake_reconnect()                # fast reconnect after a drop
        self._log("%s lost" % s.display_name)

    # ---- task -------------------------------------------------------------------

    def tick(self, now=None):
        """About once a second: client ticks, ANT+ mirror, search upkeep."""
        if now is None:
            now = self.ticks()
        for s in self.ble_sensors:
            if s.conn is not None and s.state == ST_CONNECTED:
                for c in s.clients:
                    c.tick(now)
        self._sync_ant()
        if self.searching and self.ant is not None and not self.ant.scanning:
            self.ant.scan(ANT_SCAN_S)
        self._connect_seen(now)

    def _connect_seen(self, now):
        """Connect a missing sensor advertised in the last 5 s (its scan result
        is kept), rather than wait for its next advertisement."""
        if self.ble is None:
            return
        for s in self._missing():
            if s.task is None and (s.next_try is None or ticks_diff(now, s.next_try) >= 0):
                a = self.ble.adverts.get(s.addr)
                if a is not None and a.seen_ms is not None and ticks_diff(now, a.seen_ms) < 5000:
                    if self._try_connect(s, now):
                        return

    async def run(self, app=None):
        """The manager's task (main.py starts it with the others). Phone GATT
        services must be registered on hal.ble before this runs: the first
        scan makes register_services() refuse (EBUSY)."""
        if app is not None:
            self.attach_app(app)
        if self.ble is not None:
            try:
                self.ble.start()
            except OSError as e:
                self._log("BLE start failed %r" % (e,))
                self.ble = None
        last = self.ticks()
        while True:
            await asyncio.sleep(0.25)
            if app is not None and self.ant is None:
                self.attach_app(app)
            now = self.ticks()
            self._update_reconnect_scan()
            if ticks_diff(now, last) >= 1000:
                last = now
                self.tick(now)
