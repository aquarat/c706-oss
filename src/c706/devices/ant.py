# SPDX-License-Identifier: GPL-3.0-or-later
"""ANT+ sensors through the nRF: channels, scanning, pairing, sensors.json.

Ported from c606-oss main/ant.c, main/sensor_list.c and the pairing flow in
main/menu.c / main/main.c (GPL-3.0-or-later, c606-oss authors), modified for
the C706 MicroPython firmware. Channel rules revised for the stock C706 nRF
application N74 1.156 from the companion spec (docs/research/
c706-companion-spec.md §4, §8; offline analysis of N74 1.156, 2026-12-28),
unverified on hardware.

The nRF is only the radio. ESP32 -> nRF (type 2):
    cmd 0x01  17 <type> <num lo> <num hi> <trans> 00 19 00   open (19 00: padding)
    cmd 0x01  17 <type> 00 00 00 01 00 00                    close (type 0: all)
    cmd 0x10  E1 02 <sel> <T lo> <T hi> FF 00 00             scan T s (0 = stop);
              sel 00 wildcard, 80 secondary network, 22 shifting, else a type
    cmd <type> <8 page bytes>                                page to the sensor
nRF -> ESP32:
    cmd 0x01  17 <type> <num lo> <num hi> <trans> <st> FF FF   status: 3 tracking;
              1.156: 4 = tracking lost (search) OR channel closed;
              1.142: 4 = tracking lost, 5 = channel closed
    cmd 0x10  F3 03 <type> <num LE16> <trans> <rssi> <flag>    scan result
              (flag 1; type 01 reported as 80; number 0 and trans 6 skipped
              by stock); flag 0 or an all-zero identity ends the scan
    cmd <type> <8 raw ANT bytes>                               data, no device number

Channel rules (spec §8 "Host interactions"):
  - nothing is sent unless the link is ready: NrfLink.ready() when the link
    has it (phase "ready"), else NrfLink.ant_ready() (8 s after the nRF
    answered); nothing at all while NrfLink.phase is "loader";
  - a power-on exchange closes every channel on the nRF: every binding expires
    (teardown) and wanted channels are opened again once the link is ready;
  - one live binding per device type (data frames carry no device number).
    Several paired sensors of one type: the active one owns the channel, the
    others are "standby" (shown as not connected); never merged;
  - full 16-bit device numbers (p[2] | p[3] << 8) and the transmission type,
    never an identity from a low byte; a status for another identity is
    ignored (counted);
  - data may arrive before status 3: once the open is sent, data for that
    type belongs to the binding being opened (provisional until 3);
  - status 3 while tracking is not a fresh sample; status 4 with fresh data
    (sample age <= LOST_MS) is a report, not a loss; requested closure,
    sample age and a bounded search deadline are tracked separately: an
    intentional close never reopens, a closed or failed channel reopens after
    a backoff (1, 2, 5, 10, 30, 60 s), a search that sees nothing before its
    deadline counts as closed;
  - close commands in re-pair, forget, activate and close_all() only.

Pairing interface (for the UI), all non-blocking:
    ant.ready()                       ANT commands allowed (else scan/pair wait)
    ant.scan(seconds=30, selector=0) -> bool   False before ready()
    ant.stop_scan()
    ant.scanning, ant.scan_done       scan state (scan_end: "terminator",
                                      "status", "deadline", "stop", "teardown")
    ant.scan_results                  list of ScanResult, strongest first
    ant.pair(dev_type, num, trans) -> bool   (or ant.pair_result(result))
    ant.forget(dev_type, num=None, trans=None) -> bool
    ant.activate(dev_type, num, trans) -> bool  give the channel to another
                                      paired sensor of the same type
    ant.close_all() -> int            intentional close of every open channel
    ant.sensor_list()                 list of Sensor (paired first)
    Sensor: .dev_type .num .trans .paired .active .state .label .name
            .pages .age_ms(now) .decoder (battery, manufacturer, ...)
    ant.set_wheel_mm(mm)              wheel circumference for sensors without their own
    ant.set_wheel_mm(mm, type, num, trans)  one sensor's own circumference (0: the above)
    ant.wheel_of(sensor)              the circumference that sensor's decoder uses
    ant.add_shift_handler(cb)         cb(front, rear, front_changed, rear_changed)
    ant.counts                        dropped / ignored frames by reason

Log lines (decision 261230-182600-166): every change of a sensor's state is
logged (open after pairing or a teardown, connected, lost, closed). A
channel whose search ends without the sensor, again and again, logs the
first end and then one line an hour with the number left out
(c706.logfold); the reopen that follows each end is not logged. A sensor
left at home therefore costs about two lines an hour, not two a minute.

Device type 20 (light electric vehicle, an e-bike) is handled like the
other types. The stock nRF application opens a fixed list of types and 20
is not on it (docs/hardware/c706.md, "ANT+ channel plan"): the open is then
never answered, the sensor stays "searching", and one log line says so.

Hooks for a manager above this one (c706.sensors, one list over ANT+ and BLE):
    ant.set_publisher(fn)             fn(sensor, ch, value, prio) gets every decoder
                                      value instead of the built-in priority rule
                                      (`wheel_revs_delta` unaccumulated); None restores it
    ant.set_saver(fn)                 fn() -> bool writes sensors.json instead of
                                      save()'s version-1 file; None restores it
"""

import asyncio
import json

from c706 import compat
from c706.compat import const, ticks_diff
from c706.devices import ant_profiles as prof
from c706.logfold import Fold
from c706.devices import nrf

SUB_CHANNEL = const(0x17)
SUB_SCAN = const(0xF3)
SUB_SCAN_REQ = const(0xE1)
SEARCH_TIMEOUT_S = const(0x19)     # sent as R does; stock does not read bytes 6-7
MAX_SENSORS = const(8)
MAX_RESULTS = const(16)
MAX_TXQ = const(24)
LOST_MS = const(3000)              # sample age above which a status 4 means a loss
SILENT_MS = const(10000)           # connected without data this long: a loss
OPEN_WAIT_MS = const(30000)        # open sent, no status 3 or data: counts as closed
LOSS_SEARCH_MS = const(30000)      # after a loss, wait this long for the nRF's own search
CONNECT_GAP_MS = const(50)
CLOSE_GAP_MS = const(500)
PRIO_HOLD_MS = const(3000)
CAL_HOLD_MS = const(15000)         # one calibration request in flight per meter
SCAN_MIN_S = const(5)              # stock clamps the scan duration to at least 5 s
SCAN_STOP_MS = const(1000)         # stock stops the scan at about T + 1 s
SCAN_MARGIN_MS = const(2000)
BACKOFF_S = (1, 2, 5, 10, 30, 60)
MOVING_BACKOFF_S = 3               # reopen delay cap while the bike moves
FAST_TRIES = 6                     # capped reopens per sensor until it is heard again
MOVING_MPS = 1.0                   # speed above which the bike counts as moving

ST_IDLE = "idle"                   # not opened (before start, after teardown, closed by us)
ST_SEARCHING = "searching"         # open sent, or the nRF searches after a loss
ST_CONNECTED = "connected"
ST_TIMEOUT = "timeout"             # channel ended; reopens after the backoff
ST_STANDBY = "standby"             # paired, but another sensor of the type has the channel

PROFILE_156 = "1.156"              # status 4 for loss and for close
PROFILE_142 = "1.142"              # status 4 for loss, 5 for close
DI2_RAW = const(0x01)              # stock reports device type 01 as 80

LABELS = {
    prof.POWER: "Power",
    prof.FE: "Trainer",
    prof.LEV: "E-bike",
    prof.SHIFTING: "Shifting",
    prof.LIGHT: "Light",
    prof.RADAR: "Radar",
    prof.HR: "Heart rate",
    prof.SPD_CAD: "Speed/cadence",
    prof.CADENCE: "Cadence",
    prof.SPEED: "Speed",
    prof.DI2: "Di2",
}

# vendor sensor_list.json DevType index -> ANT+ device type
VENDOR_TYPES = (prof.HR, prof.CADENCE, prof.SPEED, prof.SPD_CAD, prof.POWER,
                prof.FE, prof.RADAR, prof.SHIFTING, prof.LIGHT)

# sensor debug log events (c706.diag.sensorlog EV_*; the same numbers)
EV_OPEN_Q = const(1)
EV_OPEN_TX = const(2)
EV_CLOSE_Q = const(3)
EV_CLOSE_TX = const(4)
EV_CONNECTED = const(5)
EV_DATA_BACK = const(6)
EV_LOST_STATUS = const(7)
EV_LOST_SILENT = const(8)
EV_ENDED_STATUS = const(9)
EV_ENDED_DEADLINE = const(10)
EV_TEARDOWN = const(11)
EV_TX_PAGE = const(12)
EV_SCAN = const(13)
EV_PULLED_IN = const(14)
EV_COUNT = const(32)

COUNT_KEYS = ("early", "stray", "id_mismatch", "dup3", "report4", "bad_status",
              "stale_pages", "tx_refused", "tx_dropped", "scan_bad", "scan_late",
              "scan_ends", "teardowns", "cal_refused")


def is_ant_type(t):
    return t in LABELS


def norm_type(t):
    return prof.DI2 if t == DI2_RAW else t


def valid_id(dev_type, num, trans):
    """An identity worth opening or listing: known type, full number, real trans."""
    return is_ant_type(dev_type) and 0 < num <= 0xFFFF and 0 < trans <= 0xFF


def sensors_path(root):
    return compat.join(root, "c706/config/sensors.json")


def vendor_list_path(root):
    return compat.join(root, "CONFIG/sensor_list.json")


def parse_vendor_list(text):
    """Vendor CONFIG/sensor_list.json -> list of (dev_type, num, trans), ANT only."""
    out = []
    try:
        doc = json.loads(text)
    except ValueError:
        return out
    devs = doc.get("DevInfo") if isinstance(doc, dict) else None
    if not isinstance(devs, list):
        return out
    for d in devs:
        if not isinstance(d, dict):
            continue
        if d.get("ConnType", 0) != 0 or not d.get("Switch", 0):
            continue
        idx = d.get("DevType")
        dev_id = d.get("DevID")
        if not isinstance(idx, int) or idx < 0 or idx >= len(VENDOR_TYPES) or not isinstance(dev_id, str):
            continue
        parts = dev_id.split("-")
        try:
            num = int(parts[0])
            trans = int(parts[1]) if len(parts) > 1 else 1
        except ValueError:
            continue
        if 0 <= num <= 0xFFFF and 0 <= trans <= 0xFF:
            out.append((VENDOR_TYPES[idx], num, trans))
        if len(out) >= MAX_SENSORS:
            break
    return out


class ScanResult:
    def __init__(self, dev_type, num, trans, rssi):
        self.dev_type = dev_type
        self.num = num
        self.trans = trans
        self.rssi = rssi
        self.paired = False

    @property
    def label(self):
        return LABELS.get(self.dev_type, "ANT %d" % self.dev_type)

    @property
    def name(self):
        return "%s %d" % (self.label, self.num)


class Sensor:
    def __init__(self, mgr, dev_type, num, trans, paired=True):
        self.mgr = mgr
        self.dev_type = dev_type
        self.num = num
        self.trans = trans
        self.paired = paired
        self.active = True        # owns the channel of its type (False: standby)
        self.state = ST_IDLE
        self.pages = 0
        self.last_rx_ms = None
        self.want = False         # the channel should be open
        self.bound = False        # open sent (or status 3 seen) in this link epoch
        self.confirmed = False    # status 3 for this binding
        self.closing = False      # close requested, not confirmed
        self.queued = None        # "open" | "close" while one is in the queue
        self.deadline = None      # search deadline (ticks) while ST_SEARCHING
        self.next_open = None     # reopen time (ticks) while ST_TIMEOUT
        self.saw4_ms = None       # a status 4 arrived while data was still fresh
        self.since_ms = None      # became connected (ticks)
        self.fails = 0            # consecutive ended channels (backoff index)
        self.fast = 0             # reopens capped to MOVING_BACKOFF_S since last heard
        self.losses = 0
        self.opens = 0
        self.bind_gen = 0         # +1 per open sent: a calibration answer must match it
        self.cal_ms = None        # calibration request sent (ticks), None when none in flight
        self.cal_gen = None
        self.cal_answers = 0      # calibration answers received through this binding's sensor
        self.quiet = 0            # searches ended in a row without the sensor (log folding)
        self.statuses = 0         # status frames the nRF sent for this sensor's channel
        self.unanswered = False   # logged: the nRF answers no open for this device type
        self.decoder = prof.make_decoder(dev_type, self.out,
                                         mgr.wheel_for(dev_type, num, trans) / 1000.0)
        if self.decoder is not None and hasattr(self.decoder, "on_change"):
            self.decoder.on_change = mgr._shift
        # AXS/Quarq agent: decoder events (AXS buttons, batteries, calibration)
        if self.decoder is not None and hasattr(self.decoder, "on_event"):
            self.decoder.on_event = lambda kind, data, s=self: mgr._event(s, kind, data)

    def out(self, ch, value, prio):
        self.mgr.publish(self, ch, value, prio)

    @property
    def label(self):
        return LABELS.get(self.dev_type, "ANT %d" % self.dev_type)

    @property
    def name(self):
        if self.num:
            return "%s %d" % (self.label, self.num)
        return self.label

    def same_id(self, dev_type, num, trans):
        return self.dev_type == dev_type and self.num == num and self.trans == trans

    def age_ms(self, now):
        if self.last_rx_ms is None:
            return None
        return ticks_diff(now, self.last_rx_ms)

    def fresh(self, now):
        return self.last_rx_ms is not None and ticks_diff(now, self.last_rx_ms) <= LOST_MS

    def to_json(self):
        return {"type": self.dev_type, "num": self.num, "trans": self.trans}


class AntManager:
    def __init__(self, link, tel=None, root=None, clock=None, wheel_mm=2105, log=None,
                 profile=None):
        self.link = link
        self.tel = tel
        self.root = root
        self.clock = clock
        self.log = log
        self.wheel_mm = wheel_mm      # for a sensor without a wheel size of its own
        self._wheels = {}             # (type, num, trans) -> that sensor's own size (finding 19c)
        self._mm_put = wheel_mm       # wheel_mm last put to tel (without a publisher)
        self.profile = profile        # PROFILE_156 / PROFILE_142, None = from the link
        self.sensors = []
        self.nrf_types = []
        self.imported = False
        self.scan_results = []
        self.scanning = False
        self.scan_done = False
        self.scan_end = None
        self.scan_end_raw = None
        self._scan_until = 0
        self._txq = []
        self._next_tx = None
        self._prio = {}
        self._revs_total = 0
        self._shift_cbs = []
        self._event_cbs = []          # AXS/Quarq agent: decoder events
        self.page_tap = None          # AXS/Quarq agent: tap(dev_type, page, now) for captures
        self.slog = None              # sensor debug log (c706.diag.sensorlog) while it is on
        self.loop_lag_max = 0         # run(): longest oversleep of its 50 ms tick (ms)
        self._publisher = None        # set_publisher(): values go there instead of tel
        self._saver = None            # set_saver(): replaces save()
        self.started = False
        self.pages = 0
        self.counts = {}
        for k in COUNT_KEYS:
            self.counts[k] = 0
        self._was_ready = False
        self._epoch = self._link_epoch()
        self._fold = Fold(self._log, self.ticks)   # repeated "channel ended" lines
        link.add_frame_handler(self.handle)
        # NrfLink (nrf agent, 2026-12-28) tells about repeated exchanges and the
        # loader directly; the epoch check in _check_link covers older links
        h = getattr(link, "add_restart_handler", None)
        if h is not None:
            h(self._on_restart)
        h = getattr(link, "add_loader_handler", None)
        if h is not None:
            h(self._on_loader)
        if tel is not None:
            tel.put("wheel_mm", wheel_mm)
        if root is not None:
            self.load()

    # ---- helpers ----------------------------------------------------------

    def ticks(self):
        if self.clock is not None:
            return self.clock.ticks_ms()
        return self.link.ticks()

    def _log(self, msg):
        if self.log is not None:
            self.log("ant: " + msg)

    def _count(self, key, dev_type=0):
        self.counts[key] = self.counts.get(key, 0) + 1
        sl = self.slog
        if sl is not None and key in COUNT_KEYS:
            sl.ant_event(EV_COUNT + COUNT_KEYS.index(key), dev_type, 0)

    def _ev(self, code, dev_type, arg=0):
        sl = self.slog
        if sl is not None:
            sl.ant_event(code, dev_type, arg)

    def nrf_profile(self):
        """PROFILE_156 (default) or PROFILE_142: what status 4 / 5 mean."""
        if self.profile is not None:
            return self.profile
        ident = getattr(self.link, "identity", None)
        if isinstance(ident, dict) and ident.get("version") == PROFILE_142:
            return PROFILE_142
        return PROFILE_156

    def _link_ready(self):
        link = self.link
        if getattr(link, "phase", None) == "loader":
            return False
        r = getattr(link, "ready", None)
        if callable(r):
            return bool(r())
        return bool(link.ant_ready())

    def _link_epoch(self):
        """Changes with every power-on exchange the link has seen."""
        link = self.link
        for name in ("exchange_count", "exchanges", "reason_ms"):
            v = getattr(link, name, None)
            if v is not None:
                return (name, v)
        return ("alive_ms", getattr(link, "alive_ms", None))

    def _check_link(self, now=None):
        """Teardown on a power-on exchange or a link that stops being ready;
        reopen the wanted channels when it is ready again."""
        ep = self._link_epoch()
        ready = self._link_ready()
        if ep != self._epoch:
            self._epoch = ep
            self.teardown("power-on exchange")
            self._was_ready = False
        elif self._was_ready and not ready:
            self.teardown("link not ready")
        if ready and not self._was_ready:
            self._was_ready = True
            self._resume()
        self._was_ready = ready
        return ready

    def _on_restart(self, solicited=True):
        self._epoch = self._link_epoch()
        self.teardown("power-on exchange" if solicited else "nRF restart")
        self._was_ready = False

    def _on_loader(self):
        self.teardown("loader")
        self._was_ready = False

    def ready(self):
        return self._link_ready()

    def busy(self):
        """True while a channel is open or opening, or a scan runs (for
        NrfLink.radio_busy: no power-on exchange while links are live)."""
        if self.scanning:
            return True
        for s in self.sensors:
            if s.bound or s.queued == "open":
                return True
        return False

    def find(self, dev_type):
        """The sensor that owns the channel of dev_type (active), else the first one."""
        first = None
        for s in self.sensors:
            if s.dev_type == dev_type:
                if s.active:
                    return s
                if first is None:
                    first = s
        return first

    def find_id(self, dev_type, num, trans):
        for s in self.sensors:
            if s.paired and s.same_id(dev_type, num, trans):
                return s
        return None

    def same_type(self, dev_type):
        return [s for s in self.sensors if s.dev_type == dev_type]

    def sensor_list(self):
        out = [s for s in self.sensors if s.paired]
        for s in self.sensors:
            if not s.paired:
                out.append(s)
        return out

    def add_shift_handler(self, cb):
        self._shift_cbs.append(cb)

    def _shift(self, front, rear, fc, rc):
        for cb in self._shift_cbs:
            cb(front, rear, fc, rc)

    # ---- AXS/Quarq agent: decoder events, pages to a sensor, raw page tap ---

    def add_event_handler(self, cb):
        """cb(sensor, kind, data) for decoder events: "button" (AXS function
        set, press), "battery_low", "config", "calibration", "auto_zero"."""
        self._event_cbs.append(cb)

    def _event(self, sensor, kind, data):
        if kind == "calibration":
            sensor.cal_answers += 1
            if sensor.cal_ms is None:
                # No request of ours in flight: a meter's own auto zero (a Quarq
                # sends one every few minutes while coasting). Logged and passed
                # on as "auto_calibration" so the UI does not announce it.
                ok, off = data[0], data[1]
                self._log("auto zero %d %s, offset %s"
                          % (sensor.dev_type, "ok" if ok else "failed", off))
                kind = "auto_calibration"
            else:
                sensor.cal_ms = None      # answered: the next request may go
        for cb in self._event_cbs:
            cb(sensor, kind, data)

    def send_page(self, dev_type, page):
        """Queue an 8-byte page to the connected sensor of dev_type. A power
        calibration request (01 AA / 01 AB) is refused while an earlier one
        to the same meter has no answer and is younger than CAL_HOLD_MS."""
        s = self.find(dev_type)
        if s is None or not s.active or s.state != ST_CONNECTED or len(page) != 8:
            return False
        if dev_type == prof.POWER and page[0] == 0x01 and page[1] in (0xAA, 0xAB):
            now = self.ticks()
            if s.cal_ms is not None and ticks_diff(now, s.cal_ms) < CAL_HOLD_MS:
                self._count("cal_refused")
                return False
            s.cal_ms = now
            s.cal_gen = s.bind_gen
        if not self._tx_page(s, page):
            return False
        self.pump()
        return True

    # ---- end of the AXS/Quarq block -----------------------------------------

    def wheel_for(self, dev_type, num, trans):
        return self._wheels.get((dev_type, num, trans)) or self.wheel_mm

    def wheel_of(self, s):
        """Wheel circumference (mm) a sensor's decoder uses: its own, else the
        manager's."""
        return self.wheel_for(s.dev_type, s.num, s.trans)

    def set_wheel_mm(self, mm, dev_type=None, num=None, trans=None):
        """Without a sensor: the size for every sensor that has none of its
        own. With one (dev_type, num, trans): that sensor's own size (0 or
        None: the manager's again), used for its speed and its revolutions
        whether it is active or on standby (external review 261230 finding
        19c: one size used to serve every sensor)."""
        if dev_type is None:
            self.wheel_mm = mm
        else:
            key = (dev_type, num, trans)
            if mm:
                self._wheels[key] = int(mm)
            else:
                self._wheels.pop(key, None)
        for s in self.sensors:
            if s.decoder is not None and (dev_type is None or s.same_id(dev_type, num, trans)):
                s.decoder.wheel_m = self.wheel_of(s) / 1000.0
        if self.tel is not None and self._publisher is None:
            s = self.find(dev_type) if dev_type is not None else None
            if dev_type is None or (s is not None and s.active and
                                    s.same_id(dev_type, num, trans)):
                mm = self.wheel_of(s) if s is not None else self.wheel_mm
                self._mm_put = mm
                self.tel.put("wheel_mm", mm)

    # ---- telemetry with source priority ------------------------------------

    def _accept(self, ch, prio, now):
        e = self._prio.get(ch)
        if e is None:
            self._prio[ch] = [prio, now]
            return True
        if prio >= e[0] or ticks_diff(now, e[1]) > PRIO_HOLD_MS:
            e[0] = prio
            e[1] = now
            return True
        return False

    def set_publisher(self, fn):
        """Send every decoder value to fn(sensor, ch, value, prio) instead of
        the priority rule below (the sensor manager arbitrates across radios).
        `wheel_revs_delta` reaches fn as it is; fn keeps its own total.
        None goes back to the built-in rule."""
        self._publisher = fn

    def set_saver(self, fn):
        """Let fn() write sensors.json whenever this manager would save (pair,
        forget, first-run import); None goes back to save()'s own file."""
        self._saver = fn

    def publish(self, sensor, ch, value, prio):
        if self._publisher is not None:
            self._publisher(sensor, ch, value, prio)
            return
        now = self.ticks()
        if ch == "wheel_revs_delta":
            # one cumulative count for the ride, fed by the best live source
            if value <= 0 or not self._accept("wheel_revs", prio, now):
                return
            mm = self.wheel_of(sensor)
            if mm != self._mm_put and self.tel is not None:
                self._mm_put = mm
                self.tel.put("wheel_mm", mm)      # the size of the sensor counted
            self._revs_total += value
            value = self._revs_total
            ch = "wheel_revs"
        elif not self._accept(ch, prio, now):
            return
        if self.tel is not None:
            self.tel.put(ch, value)

    # ---- transmit queue (only while the link is ready) ---------------------

    def _queue(self, type_, cmd, payload, gap_ms=CONNECT_GAP_MS, s=None, kind=None):
        if len(self._txq) >= MAX_TXQ:
            # make room by dropping the oldest page to a sensor; never a channel command
            for i in range(len(self._txq)):
                if self._txq[i][5] == "page":
                    self._txq.pop(i)
                    self._count("tx_dropped")
                    break
            else:
                self._count("tx_dropped")
                return False
        self._txq.append((type_, cmd, bytes(payload), gap_ms, s, kind))
        return True

    def pump(self, now=None):
        if now is None:
            now = self.ticks()
        if not self._check_link(now):
            return
        while self._txq and (self._next_tx is None or ticks_diff(now, self._next_tx) >= 0):
            type_, cmd, payload, gap, s, kind = self._txq[0]
            if s is not None and kind == "page" and (s.state != ST_CONNECTED or not s.active):
                self._txq.pop(0)          # the sensor went away while this waited
                self._count("tx_dropped")
                continue
            if self.link.send_ant(type_, cmd, payload) is False:
                self._count("tx_refused", s.dev_type if s is not None else 0)
                return                    # the link refused: keep it, try on the next pump
            self._txq.pop(0)
            self._next_tx = compat.ticks_add(now, gap)
            if s is not None:
                self._sent(s, kind, now)
                if kind == "page" and self.slog is not None:
                    self._ev(EV_TX_PAGE, s.dev_type, (payload[0] << 8) | payload[1])
            elif self.slog is not None and cmd == nrf.CMD_SYS and payload[0] == SUB_SCAN_REQ:
                self._ev(EV_SCAN, 0, payload[3] | (payload[4] << 8))

    def _sent(self, s, kind, now):
        if kind == "open":
            s.queued = None
            s.bound = True
            s.confirmed = False
            s.opens += 1
            s.bind_gen += 1
            s.deadline = compat.ticks_add(now, OPEN_WAIT_MS)
            self._ev(EV_OPEN_TX, s.dev_type, s.opens)
        elif kind == "close":
            s.queued = None
            s.bound = False
            self._ev(EV_CLOSE_TX, s.dev_type)

    def _open(self, s):
        if s.queued == "open" or not s.active or not s.paired:
            return
        s.want = True
        if s.bound and s.state in (ST_CONNECTED, ST_SEARCHING):
            return                        # live or searching channel: never open it again
        s.state = ST_SEARCHING
        s.next_open = None
        s.deadline = None
        s.closing = False
        if not s.quiet:
            # the reopen after a search that found nothing is not logged
            # again: the "channel ended" line before it said so
            self._log("open %s %d-%d" % (s.label, s.num, s.trans))
        self._ev(EV_OPEN_Q, s.dev_type, s.fails)
        if self._queue(nrf.TYPE_SET, nrf.CMD_ANT,
                       (SUB_CHANNEL, s.dev_type, s.num & 0xFF, s.num >> 8, s.trans, 0, SEARCH_TIMEOUT_S, 0),
                       CONNECT_GAP_MS, s, "open"):
            s.queued = "open"

    def _close(self, s, state=ST_IDLE):
        """Intentional close: no reopen until something asks for it again."""
        self._log("close %s %d" % (s.label, s.num))
        self._quiet_end(s)
        self._ev(EV_CLOSE_Q, s.dev_type)
        s.want = False
        s.closing = True
        s.confirmed = False
        s.deadline = None
        s.next_open = None
        s.state = state
        if s.queued == "open":
            # the open never went out: drop it, nothing to close on the nRF
            for i in range(len(self._txq)):
                if self._txq[i][4] is s and self._txq[i][5] == "open":
                    self._txq.pop(i)
                    break
            s.queued = None
            s.closing = False
            return
        if self._queue(nrf.TYPE_SET, nrf.CMD_ANT, (SUB_CHANNEL, s.dev_type, 0, 0, 0, 1, 0, 0),
                       CLOSE_GAP_MS, s, "close"):
            s.queued = "close"

    def _tx_page(self, s, page):
        if s.state == ST_CONNECTED:
            return self._queue(nrf.TYPE_SET, s.dev_type, page, CONNECT_GAP_MS, s, "page")
        return False

    def _ended(self, s, now, why):
        """The nRF channel is (or must be assumed) closed without our asking:
        reopen after the backoff."""
        s.bound = False
        s.confirmed = False
        s.deadline = None
        s.fails += 1
        delay = BACKOFF_S[min(s.fails, len(BACKOFF_S)) - 1]
        if delay > MOVING_BACKOFF_S and self._fast_ok(s):
            delay = MOVING_BACKOFF_S
            s.fast += 1
            if s.fast == FAST_TRIES:
                self._log("%s not heard after %d quick searches; back to the normal backoff"
                          % (s.label, FAST_TRIES))
        s.next_open = compat.ticks_add(now, delay * 1000)
        s.state = ST_TIMEOUT
        s.quiet += 1
        self._fold.line(s, "%s channel ended (%s), opening again in %d s" % (s.label, why, delay))
        if not s.statuses and not s.pages and s.opens >= 2 and not s.unanswered:
            # no status and no data after two opens: the nRF does not open
            # this device type (stock N74: a fixed list), or drops the open
            s.unanswered = True
            self._log("%s: the nRF has not answered an open for device type %d"
                      % (s.label, s.dev_type))
        self._ev(EV_ENDED_DEADLINE if why == "search deadline" else EV_ENDED_STATUS,
                 s.dev_type, delay)

    def _moving(self):
        """The bike moves (GNSS or wheel speed): sensors are likely awake, so the
        long backoff for sleeping sensors is capped (first evening on the owner's
        C706: searches end after ~15 s and the backoff reached 30-60 s)."""
        tel = self.tel
        if tel is None:
            return False
        try:
            v = tel.get("speed")
        except Exception:       # noqa: BLE001
            return False
        return v is not None and v > MOVING_MPS

    def _fast_ok(self, s):
        """A reopen may be pulled in to MOVING_BACKOFF_S: the bike moves and the
        sensor has had fewer than FAST_TRIES quick searches since it was last
        heard. An open channel's search can cost the other channels messages
        (owner's ride, 2026-12-29: power showed "--" for a few seconds about
        every 20 s), so a sensor that stays away goes back to the long backoff."""
        return s.fast < FAST_TRIES and self._moving()

    def _quiet_end(self, s):
        """The sensor's state changed (heard, closed, forgotten, teardown):
        its next lines are logged again. -> searches that ended unlogged."""
        s.quiet = 0
        return self._fold.reset(s)

    def _lost(self, s, now, why):
        if self.slog is not None:
            age = s.age_ms(now)
            self._ev(EV_LOST_STATUS if why.startswith("status") else EV_LOST_SILENT,
                     s.dev_type, 0xFFFF if age is None else age)
        s.state = ST_SEARCHING
        s.losses += 1
        s.saw4_ms = None
        s.confirmed = False
        s.deadline = compat.ticks_add(now, LOSS_SEARCH_MS)
        self._log("%s lost (%s)" % (s.label, why))

    def teardown(self, why="teardown"):
        """Every binding expires (power-on exchange, link reset, loader)."""
        self._count("teardowns")
        self._txq = []
        self._next_tx = None
        keep = []
        for s in self.sensors:
            if not s.paired:
                continue                  # a channel we did not open: gone with it
            s.bound = False
            s.confirmed = False
            s.closing = False
            s.queued = None
            s.deadline = None
            s.next_open = None
            s.saw4_ms = None
            s.cal_ms = None
            s.state = ST_IDLE if s.active else ST_STANDBY
            s.quiet = 0
            keep.append(s)
        self.sensors = keep
        self.nrf_types = []
        self._fold.reset_all()
        if self.scanning:
            self._end_scan("teardown")
        self._log("bindings expired (%s)" % why)
        self._ev(EV_TEARDOWN, 0)

    def _resume(self):
        for s in self.sensors:
            if s.paired and s.active and s.want and not s.bound:
                self._open(s)

    # ---- receive ------------------------------------------------------------

    def handle(self, type_, cmd, p):
        n = len(p)
        sl = self.slog
        if sl is not None:
            sl.ant_frame(cmd, p)
        if cmd == nrf.CMD_SYS and n >= 2 and p[0] == SUB_SCAN and p[1] == 3:
            self._scan_result(p)
            return True
        if n < 8:
            return False
        if cmd == nrf.CMD_ANT and p[0] == SUB_CHANNEL:
            self._status(p)
            return True
        if cmd in LABELS:                 # data: cmd is the device type (Di2 arrives as 80)
            self._page(cmd, p)
            return True
        return False

    def _binding(self, dt):
        """The sensor that owns the channel of dt: the active paired one, else
        a record of a channel we did not open."""
        other = None
        for s in self.sensors:
            if s.dev_type != dt:
                continue
            if s.paired and s.active:
                return s
            if not s.paired:
                other = s
        return other

    def _status(self, p):
        dt = norm_type(p[1])
        num = p[2] | (p[3] << 8)
        trans = p[4]
        st = p[5]
        now = self.ticks()
        if not self._check_link(now):
            self._count("early", dt)      # before ready: the exchange is closing channels
            return
        if dt == 0:
            if self.scanning and st in (4, 5):
                self._end_scan("status")
            return
        if st not in (3, 4, 5) or not is_ant_type(dt):
            self._count("bad_status", dt)
            return
        if dt not in self.nrf_types and len(self.nrf_types) < MAX_SENSORS:
            self.nrf_types.append(dt)
        s = self._binding(dt)
        if s is None:
            if st == 3 and num and len(self.sensors) < MAX_SENSORS and not self.same_type(dt):
                # a channel the nRF reports tracking that we did not open
                s = Sensor(self, dt, num, trans, paired=False)
                s.bound = True
                s.confirmed = True
                s.state = ST_CONNECTED
                self.sensors.append(s)
            else:
                self._count("stray", dt)
            return
        if not self._id_match(s, num, trans, st):
            self._count("id_mismatch", dt)
            return
        s.statuses += 1
        if st == 3:
            self._status3(s, num, trans, now)
            return
        self._status45(s, st, now)

    def _id_match(self, s, num, trans, st):
        if s.num == 0:
            return True                   # wildcard binding
        if num == 0:
            return st != 3                # a close report without identity
        if num != s.num:
            return False
        return not (s.trans and trans and trans != s.trans)

    def _status3(self, s, num, trans, now):
        if s.closing:
            return
        if not s.bound:
            if not (s.paired and s.active and s.num) or s.state == ST_TIMEOUT:
                self._count("stray", s.dev_type)
                return
            # tracking reported for our full identity after ready: adopt, do not
            # reopen (tick() treats it as lost when no data follows)
            s.bound = True
        if s.confirmed and s.state == ST_CONNECTED:
            self._count("dup3", s.dev_type)   # e.g. an open while tracking: not a fresh sample
            return
        if s.num == 0 and num and trans:
            s.num = num                   # wildcard open: learn the full identity
            s.trans = trans
            self._log("%s is %d-%d" % (s.label, num, trans))
            if s.paired:
                self.save()
        s.confirmed = True
        if s.state != ST_CONNECTED:
            s.since_ms = now
        s.state = ST_CONNECTED
        s.deadline = None
        s.next_open = None
        s.fails = 0
        s.fast = 0
        s.saw4_ms = None
        self._connected_line(s)
        self._ev(EV_CONNECTED, s.dev_type)

    def _connected_line(self, s):
        n = s.quiet
        self._quiet_end(s)
        if n > 1:
            self._log("%s connected (after %d searches that ended without it)" % (s.label, n))
        else:
            self._log("%s connected" % s.label)

    def _status45(self, s, st, now):
        p156 = self.nrf_profile() == PROFILE_156
        closed = st == 5 or p156          # what this report may mean
        if s.closing:
            if closed:
                s.closing = False
                s.bound = False
            return                        # 1.142: a 4 here is a search report
        if not s.bound:
            self._count("stray", s.dev_type)
            return
        if s.state == ST_CONNECTED:
            if st == 4 and s.fresh(now):
                s.saw4_ms = now           # data still flows: a report, not a loss
                self._count("report4", s.dev_type)
                return
            if st == 5:
                self._ended(s, now, "closed")
            else:
                self._lost(s, now, "status 4")
            return
        if s.state == ST_SEARCHING:
            if s.fresh(now):
                return
            if closed:
                self._ended(s, now, "status %d" % st)
            # 1.142 status 4: still searching; the deadline decides

    def _page(self, dev_type, p):
        now = self.ticks()
        self.pages += 1
        if not self._check_link(now):
            self._count("early", dev_type)
            return
        s = self._binding(dev_type)
        if s is None:
            if len(self.sensors) >= MAX_SENSORS:
                self._count("stray", dev_type)
                return
            # data from a channel we did not open: decoded, identity unknown
            s = Sensor(self, dev_type, 0, 0, paired=False)
            s.bound = True
            s.state = ST_CONNECTED
            self.sensors.append(s)
        elif not s.bound or s.closing:
            self._count("stale_pages", dev_type)   # no live binding: not this sensor's data
            return
        if len(p) > 8:
            p = p[:8]
        s.pages += 1
        s.last_rx_ms = now
        if s.state != ST_CONNECTED:
            # provisional binding: data before status 3 (or back after a loss)
            self._ev(EV_DATA_BACK, dev_type)
            s.state = ST_CONNECTED
            s.since_ms = now
            s.deadline = None
            s.fails = 0
            s.fast = 0
            s.saw4_ms = None
            if s.quiet:
                self._connected_line(s)   # heard again before any status 3
        if self.page_tap is not None:    # AXS/Quarq agent: raw page capture
            self.page_tap(dev_type, p, now)
        if s.decoder is not None:
            s.decoder.page(p, now)

    def _scan_result(self, p):
        if len(p) < 8:
            self._scan_terminal(p)        # a short end marker
            return
        flag = p[7]
        dt = norm_type(p[2])
        num = p[3] | (p[4] << 8)
        trans = p[5]
        if flag == 0 or (p[2] == 0 and num == 0):
            self._scan_terminal(p)
            return
        if flag != 1:
            self._count("scan_bad")
            return
        if not self.scanning:
            self._count("scan_late")
            return
        if not valid_id(dt, num, trans) or trans == 6:
            self._count("scan_bad")
            return
        rssi = p[6] - 256 if p[6] & 0x80 else p[6]
        for r in self.scan_results:
            if r.dev_type == dt and r.num == num and r.trans == trans:
                r.rssi = rssi
                self._sort_results()
                return
        if len(self.scan_results) >= MAX_RESULTS:
            return
        r = ScanResult(dt, num, trans, rssi)
        r.paired = self.find_id(dt, num, trans) is not None
        self.scan_results.append(r)
        self._sort_results()
        self._log("found %s rssi %d" % (r.name, rssi))

    def _scan_terminal(self, p):
        self.scan_end_raw = bytes(p)
        self._count("scan_ends")
        if self.scanning:
            self._end_scan("terminator")

    def _sort_results(self):
        self.scan_results.sort(key=lambda r: -r.rssi)

    def _end_scan(self, how):
        self.scanning = False
        self.scan_done = True
        self.scan_end = how

    # ---- pairing interface ----------------------------------------------------

    def scan(self, seconds=30, selector=0):
        """Discovery for `seconds` (at least 5, as stock clamps it). selector:
        0 wildcard, 0x80 secondary network, 0x22 shifting, else a device type."""
        if not self._check_link():
            return False
        seconds = max(SCAN_MIN_S, min(int(seconds), 0xFFFF))
        self.scan_results = []
        self.scanning = True
        self.scan_done = False
        self.scan_end = None
        self._scan_until = compat.ticks_add(self.ticks(), seconds * 1000 + SCAN_STOP_MS + SCAN_MARGIN_MS)
        self._queue(nrf.TYPE_SET, nrf.CMD_SYS,
                    (SUB_SCAN_REQ, 0x02, selector & 0xFF, seconds & 0xFF, seconds >> 8, 0xFF, 0, 0))
        self.pump()
        return True

    def _send_stop(self):
        self._queue(nrf.TYPE_SET, nrf.CMD_SYS, (SUB_SCAN_REQ, 0x02, 0x00, 0, 0, 0xFF, 0, 0))
        self.pump()

    def stop_scan(self):
        if self.scanning:
            self._send_stop()
            self._end_scan("stop")

    def pair_result(self, r):
        return self.pair(r.dev_type, r.num, r.trans)

    def pair(self, dev_type, num, trans):
        """Pair (and open) a sensor; replaces the active sensor of the same
        device type (other paired ones of the type stay on standby)."""
        if not is_ant_type(dev_type) or not 0 <= num <= 0xFFFF or not 0 <= trans <= 0xFF:
            return False
        if self.scanning:
            self.stop_scan()
        known = self.find_id(dev_type, num, trans)
        if known is not None:
            if not known.active:
                return self.activate(dev_type, num, trans)
            if not (known.bound and known.state == ST_CONNECTED):
                self._open(known)
                self.pump()
            return True
        old = None
        for s in self.sensors:
            if s.dev_type == dev_type and s.active:
                old = s
        if old is None and len([s for s in self.sensors if s.paired]) >= MAX_SENSORS:
            return False
        if old is not None:
            # vendor re-pair order: close the old channel before opening the new one
            if old.bound or old.queued:
                self._close(old)
            self.sensors.remove(old)
            self._quiet_end(old)
        s = Sensor(self, dev_type, num, trans, paired=True)
        self.sensors.append(s)
        self._open(s)
        self.save()
        self.pump()
        return True

    def activate(self, dev_type, num, trans):
        """Give the channel of dev_type to the paired sensor num/trans; the one
        that had it goes to standby (closed on purpose, not reopened)."""
        s = self.find_id(dev_type, num, trans)
        if s is None:
            return False
        if s.active:
            return True
        want = False
        for o in self.sensors:
            if o.dev_type == dev_type and o.active and o is not s:
                want = want or o.want
                if o.paired:
                    if o.bound or o.queued:
                        self._close(o, ST_STANDBY)
                    o.state = ST_STANDBY
                    o.active = False
                    o.want = False
                else:
                    self.sensors.remove(o)
        s.active = True
        s.state = ST_IDLE
        # the active one first: it keeps the channel after a restart
        self.sensors.remove(s)
        self.sensors.insert(0, s)
        if want or self.started:
            self._open(s)
        self.save()
        self.pump()
        return True

    def forget(self, dev_type, num=None, trans=None):
        """Forget a paired sensor (the active one of dev_type when num is None).
        A standby sensor of the type then gets the channel."""
        if num is None:
            s = self.find(dev_type)
        else:
            s = None
            for x in self.sensors:
                if x.dev_type == dev_type and x.num == num and (trans is None or x.trans == trans):
                    s = x
                    break
        if s is None:
            return False
        was_active = s.active
        want = s.want or self.started
        if s.bound or s.queued:
            self._close(s)
        self.sensors.remove(s)
        self._quiet_end(s)
        if was_active:
            for o in self.sensors:
                if o.paired and o.dev_type == dev_type:
                    o.active = True
                    o.state = ST_IDLE
                    if want:
                        self._open(o)
                    break
        self.save()
        self.pump()
        return True

    def pending(self):
        """Frames still queued for the link (pump() sends them, spaced)."""
        return len(self._txq)

    def close_all(self):
        """Close every channel on purpose (shutdown): nothing reopens. -> count.
        The first close goes out here; the rest follow as pump() is called."""
        n = 0
        for s in self.sensors:
            if s.bound or s.queued == "open":
                self._close(s, ST_IDLE if s.active else ST_STANDBY)
                n += 1
            s.want = False
        self.pump()
        return n

    # ---- persistence ------------------------------------------------------------

    def _add_loaded(self, t, n, tr):
        if not is_ant_type(t) or not 0 <= n <= 0xFFFF or not 0 <= tr <= 0xFF:
            return
        if self.find_id(t, n, tr) is not None or len(self.sensors) >= MAX_SENSORS:
            return
        s = Sensor(self, t, n, tr, paired=True)
        if self.same_type(t):
            s.active = False              # one channel per type: the first one wins
            s.state = ST_STANDBY
        self.sensors.append(s)

    def load(self):
        """sensors.json, or on first run the vendor's CONFIG/sensor_list.json."""
        text = compat.read_text(sensors_path(self.root))
        doc = None
        if text is not None:
            try:
                doc = json.loads(text)
            except ValueError:
                doc = None
        if isinstance(doc, dict):
            self.imported = bool(doc.get("imported", True))
            lst = doc.get("sensors")
            if isinstance(lst, list):
                for e in lst:
                    if not isinstance(e, dict):
                        continue
                    t = e.get("type")
                    n = e.get("num")
                    tr = e.get("trans", 1)
                    if isinstance(t, int) and isinstance(n, int) and isinstance(tr, int):
                        self._add_loaded(t, n, tr)
            return
        vtext = compat.read_text(vendor_list_path(self.root))
        if vtext is not None:
            for t, n, tr in parse_vendor_list(vtext):
                self._add_loaded(t, n, tr)
            self._log("imported %d sensors from the vendor list" % len(self.sensors))
        self.imported = True
        self.save()

    def save(self):
        if self._saver is not None:
            return self._saver()
        if self.root is None:
            return False
        doc = {"version": 1, "imported": self.imported,
               "sensors": [s.to_json() for s in self.sensors if s.paired]}
        path = sensors_path(self.root)
        try:
            compat.makedirs(compat.join(self.root, "c706/config"))
            compat.atomic_write(path, json.dumps(doc))
        except OSError:
            self._log("cannot write " + path)
            return False
        return True

    # ---- task ---------------------------------------------------------------------

    def start(self):
        """Open the active paired sensors (call once, when ready()); c606-oss
        connect_paired_sensors. A channel already reported tracking for the
        full identity in this link epoch is kept, not opened again."""
        self.started = True
        for s in self.sensors:
            if not s.paired:
                continue
            if not s.active:
                s.state = ST_STANDBY
                continue
            s.want = True
            if s.bound and s.state == ST_CONNECTED:
                self._log("tracking %s" % s.label)
            elif s.queued != "open" and s.state != ST_TIMEOUT:
                self._open(s)
        self.pump()

    def tick(self, now=None):
        """About once a second: deadlines, reopen backoff, decoder requests, scan deadline."""
        if now is None:
            now = self.ticks()
        ready = self._check_link(now)
        if self.scanning and ticks_diff(now, self._scan_until) > 0:
            self._end_scan("deadline")
            if ready:
                self._send_stop()
        moving = self._moving()
        for s in self.sensors:
            if (moving and s.fast < FAST_TRIES and s.state == ST_TIMEOUT and s.next_open is not None
                    and ticks_diff(s.next_open, now) > MOVING_BACKOFF_S * 1000):
                s.next_open = compat.ticks_add(now, MOVING_BACKOFF_S * 1000)   # riding now
                self._ev(EV_PULLED_IN, s.dev_type, MOVING_BACKOFF_S)
            if s.state == ST_CONNECTED:
                ref = s.last_rx_ms if s.last_rx_ms is not None else s.since_ms
                age = ticks_diff(now, ref) if ref is not None else 0
                if age > SILENT_MS or (s.saw4_ms is not None and age > LOST_MS):
                    if s.paired:
                        self._lost(s, now, "no data for %d ms" % age)
                    else:
                        s.state = ST_IDLE     # a channel we did not open went quiet
                    continue
            elif s.state == ST_SEARCHING and s.deadline is not None and ticks_diff(now, s.deadline) > 0:
                self._ended(s, now, "search deadline")
            elif (s.state == ST_TIMEOUT and s.want and s.next_open is not None
                  and ticks_diff(now, s.next_open) >= 0 and ready):
                self._open(s)
            if s.cal_ms is not None and ticks_diff(now, s.cal_ms) >= CAL_HOLD_MS:
                s.cal_ms = None
            d = s.decoder
            if d is not None and s.state == ST_CONNECTED and s.active:
                d.tick(now, lambda page, s=s: self._tx_page(s, page))
        self.pump(now)

    async def run(self):
        while not self._check_link():
            await asyncio.sleep(0.1)
        if not self.started:
            self.start()
        last = self.ticks()
        prev = last
        while True:
            await asyncio.sleep(0.05)
            now = self.ticks()
            lag = ticks_diff(now, prev) - 50
            prev = now
            if lag > self.loop_lag_max:
                self.loop_lag_max = lag
            self.pump(now)
            if ticks_diff(now, last) >= 1000:
                last = now
                self.tick(now)
