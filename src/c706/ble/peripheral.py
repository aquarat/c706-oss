# SPDX-License-Identifier: GPL-3.0-or-later
"""The BLE peripheral role for the phone link, on the same Central (radio,
IRQ handler, pump task) as the sensors. Contract: docs/design/ble.md,
"Peripheral role"; decisions 261228-002415-17 (one dispatcher),
261228-133019-31 (Service Changed) and 261228-133020-31 (advertising).

Module API (other modules call these; they act on one instance):

    handles = register(service_uuid, [(uuid, flags[, max_len]), ...])
    on_write(handle, fn)            fn(conn_handle, data) in the pump task
    notify(conn_handle, handle, data) -> bool
    indicate(conn_handle, handle, data) -> bool
    write(handle, data) / read(handle)
    mtu(conn_handle) -> int
    add_listener(obj) / remove_listener(obj)
    connections() / connection(conn_handle) / started()
    install(obj) / reset() / get()

register() hands out handles before the stack has them: NimBLE registers
every service in one gatts_register_services call (start()), and refuses
once scanning has begun. The handles returned are the ones NimBLE assigns in
this build (GAP service 1..5, GATT service 6..13, ours from 14, a CCCD after
every notify / indicate characteristic); start() maps them to the handles
the stack really returned, so a different layout (another IDF config) only
changes the map, not the callers.

IRQ side: a write by the phone is copied (gatts_read) in the IRQ and queued
to the pump as ("call", ...), so every write is delivered in order, never
in the IRQ. MicroPython 1.29 neither reports CCCD writes nor persists CCCDs;
notify() and indicate() pass the data explicitly, which NimBLE sends
whatever the CCCD holds (ble_gattc_notify_custom).

FakePeripheral has the same API without a radio, for unit tests of
services (docs/design/ble.md lists its test hooks).
"""

from c706 import compat
from c706.compat import const
from c706.ble import uuids

# characteristic flags (MicroPython bluetooth FLAG_* values = NimBLE's)
FLAG_BROADCAST = const(0x0001)
FLAG_READ = const(0x0002)
FLAG_WRITE_NO_RESPONSE = const(0x0004)
FLAG_WRITE = const(0x0008)
FLAG_NOTIFY = const(0x0010)
FLAG_INDICATE = const(0x0020)
FLAG_AUTHENTICATED_SIGNED_WRITE = const(0x0040)
FLAG_AUX_WRITE = const(0x0100)
FLAG_READ_ENCRYPTED = const(0x0200)
FLAG_READ_AUTHENTICATED = const(0x0400)
FLAG_READ_AUTHORIZED = const(0x0800)
FLAG_WRITE_ENCRYPTED = const(0x1000)
FLAG_WRITE_AUTHENTICATED = const(0x2000)
FLAG_WRITE_AUTHORIZED = const(0x4000)

_IRQ_GATTS_WRITE = const(3)
_IRQ_GATTS_READ_REQUEST = const(4)
_IRQ_GATTS_INDICATE_DONE = const(20)

DEFAULT_LEN = const(244)         # value buffer of a characteristic (MTU 247 - 3)
FIRST_HANDLE = const(14)         # first handle after NimBLE's GAP (1..5) and GATT (6..13) services
SC_OFFSET = const(8)             # Service Changed value = first value handle of ours - 8
SC_HANDLE = const(8)             # ... when we register no service of our own
DEFAULT_MTU = const(23)

# Apple Media Service, Apple Notification Center Service (solicited in advertising)
AMS_SERVICE = "89d3502b-0f36-433a-8ef4-c502ad55f8dc"
ANCS_SERVICE = "7905f431-b5ce-4e99-a40f-4b1e122d00d0"

AD_FLAGS = const(0x01)
AD_UUID128_ALL = const(0x07)
AD_NAME_SHORT = const(0x08)
AD_NAME = const(0x09)
AD_SOLICIT128 = const(0x15)
AD_APPEARANCE = const(0x19)
APPEARANCE_CYCLING_COMPUTER = const(0x0481)
ADV_MAX = const(31)
ADV_LOG_MS = const(30000)        # advertising failures are logged at most this often


def _sig_hash(s):
    """FNV-1a, 32 bits, as 8 hex digits (the GATT table signature)."""
    h = 0x811C9DC5
    for ch in s:
        h ^= ord(ch) & 0xFF
        h = (h * 0x01000193) & 0xFFFFFFFF
    return "%08x" % h


def _norm_chars(chars):
    out = []
    for c in chars:
        if len(c) >= 3:
            out.append((uuids.canon(c[0]), int(c[1]), int(c[2])))
        else:
            out.append((uuids.canon(c[0]), int(c[1]), DEFAULT_LEN))
    return out


def _svc_size(chars):
    n = 1
    for u, f, ml in chars:
        n += 2
        if f & (FLAG_NOTIFY | FLAG_INDICATE):
            n += 1
    return n


def signature(services):
    """Stable text signature of a service list [(uuid, chars, handles)]."""
    parts = []
    for u, chars, hs in services:
        parts.append(uuids.text(u))
        for cu, f, ml in chars:
            parts.append("%s:%x:%d" % (uuids.text(cu), f, ml))
    return _sig_hash("|".join(parts))


# ---- advertising payloads -------------------------------------------------


def ad(t, payload):
    return bytes((len(payload) + 1, t)) + bytes(payload)


def build_adv(name, items, appearance=APPEARANCE_CYCLING_COMPUTER, flags=0x06):
    """(adv, rsp) legacy payloads (31 bytes each). items: [(ad_type, uuid)]
    128-bit UUID structures (18 bytes each); the first goes into the
    advertisement with flags, appearance and the name, the second into the
    scan response with the name. Two 128-bit UUIDs do not fit into one
    31-byte packet, so at most two items are used."""
    adv = bytearray()
    if flags is not None:
        adv.extend(ad(AD_FLAGS, bytes((flags,))))
    rsp = bytearray()
    if len(items) > 0:
        adv.extend(ad(items[0][0], uuids.to_le(items[0][1])))
    if appearance is not None:
        adv.extend(ad(AD_APPEARANCE, bytes((appearance & 0xFF, appearance >> 8))))
    if len(items) > 1:
        rsp.extend(ad(items[1][0], uuids.to_le(items[1][1])))
    nb = name.encode()
    for buf in (adv, rsp):
        room = ADV_MAX - len(buf) - 2
        if room >= len(nb):
            buf.extend(ad(AD_NAME, nb))
        elif room >= 3:
            buf.extend(ad(AD_NAME_SHORT, nb[:room]))
    return bytes(adv), bytes(rsp)


def adv_faces(name, app_service=None, pairing=False):
    """The advertising payloads the phone link cycles through.

    While pairing: ANCS solicitation (the iOS Bluetooth settings list
    accessories that solicit it) in the advertisement and AMS in the scan
    response, then the companion service in the advertisement (the app scans
    for it) with AMS in the response. Otherwise (a bonded phone reconnects
    by address): the companion service only, or AMS when there is none."""
    sol = [(AD_SOLICIT128, ANCS_SERVICE), (AD_SOLICIT128, AMS_SERVICE)]
    if app_service is None:
        if pairing:
            return [build_adv(name, sol), build_adv(name, [sol[1], sol[0]])]
        return [build_adv(name, [sol[1], sol[0]])]
    app = (AD_UUID128_ALL, app_service)
    if pairing:
        return [build_adv(name, sol), build_adv(name, [app, sol[1]])]
    return [build_adv(name, [app, sol[1]])]


# ---- the peripheral -------------------------------------------------------


class _Base:
    """Registration and listener bookkeeping shared by both implementations."""

    def __init__(self):
        self.services = []          # [(uuid, chars, logical handles)]
        self._next = FIRST_HANDLE
        self._started = False
        self._writes = {}           # logical handle -> fn(conn, data)
        self.listeners = []
        self.flags = {}             # logical handle -> flags
        self.max_len = {}

    def register(self, service_uuid, chars):
        u = uuids.canon(service_uuid)
        ch = _norm_chars(chars)
        for su, sc, hs in self.services:
            if su == u:
                if sc == ch:
                    return hs        # the same definition again (a soft reboot)
                raise ValueError("service %s registered twice" % uuids.text(u))
        if self._started:
            raise RuntimeError("register() after start(): NimBLE registers all services at once")
        hs = []
        h = self._next + 1
        for cu, f, ml in ch:
            hs.append(h + 1)
            self.flags[h + 1] = f
            self.max_len[h + 1] = ml
            h += 2
            if f & (FLAG_NOTIFY | FLAG_INDICATE):
                h += 1
        self._next += _svc_size(ch)
        hs = tuple(hs)
        self.services.append((u, ch, hs))
        return hs

    def on_write(self, handle, fn):
        if fn is None:
            self._writes.pop(handle, None)
        else:
            self._writes[handle] = fn

    def add_listener(self, obj):
        if obj not in self.listeners:
            self.listeners.append(obj)

    def remove_listener(self, obj):
        if obj in self.listeners:
            self.listeners.remove(obj)

    def _tell(self, name, *args):
        for o in list(self.listeners):
            f = getattr(o, name, None)
            if f is not None:
                try:
                    f(*args)
                except Exception as e:      # noqa: BLE001 - one listener must not stop the rest
                    self._log("listener %s.%s: %r" % (type(o).__name__, name, e))

    def _deliver(self, conn_handle, handle, data):
        fn = self._writes.get(handle)
        if fn is not None:
            fn(conn_handle, data)

    def _log(self, msg):
        log = getattr(self, "log", None)
        if log is not None:
            log("peripheral: " + msg)

    def started(self):
        return self._started

    def signature(self):
        return signature(self.services)

    def app_service(self):
        """The first registered 128-bit service (advertised for the app)."""
        for u, ch, hs in self.services:
            if isinstance(u, str):
                return u
        return None


class Peripheral(_Base):
    """The phone link's peripheral role on a c706.ble.central.Central."""

    def __init__(self, log=None):
        _Base.__init__(self)
        self.log = log
        self.ble = None
        self._map = {}              # logical -> stack handle
        self._rmap = {}
        self.conns = {}             # conn handle -> Connection (role 'peripheral')
        self.ind_pending = {}       # conn handle -> unconfirmed indications
        self.sc_handle = SC_HANDLE
        self.writes = 0
        self.dropped_writes = 0
        self.adv = None             # (interval_us, adv, rsp) while advertising
        self.adv_starts = 0         # gap_advertise calls that succeeded
        self.adv_failures = 0       # ... that failed (total)
        self.adv_fail_run = 0       # failures since the last success
        self.adv_error = None
        self._adv_fail_ms = None    # when the last failure was logged

    def start(self, ble):
        """Register every service on `ble` (one gatts_register_services) and
        take the peripheral hooks of the Central. Again with the same Central:
        nothing; with another (simulator reboot): registers there."""
        if self._started and ble is self.ble:
            return True
        self.ble = ble
        self.conns = {}
        self.ind_pending = {}
        self._map = {}
        self._rmap = {}
        if self.services:
            defs = []
            for u, ch, hs in self.services:
                defs.append((ble.uuid(u), tuple((ble.uuid(cu), f) for cu, f, ml in ch)))
            real = ble.register_services(tuple(defs))
            for i in range(len(self.services)):
                hs = self.services[i][2]
                rs = real[i]
                for j in range(len(hs)):
                    self._map[hs[j]] = rs[j]
                    self._rmap[rs[j]] = hs[j]
            for u, ch, hs in self.services:
                for j in range(len(hs)):
                    try:
                        ble.radio.gatts_set_buffer(self._map[hs[j]], ch[j][2], False)
                    except (OSError, AttributeError, TypeError, ValueError) as e:
                        self._log("set_buffer %d: %r" % (hs[j], e))
            self.sc_handle = self._map[self.services[0][2][0]] - SC_OFFSET
            if self._map[self.services[0][2][0]] != self.services[0][2][0]:
                self._log("stack handles differ from the expected layout (mapped)")
        ble.peripheral_irq = self._irq
        ble.on_incoming = self._incoming
        ble.on_encrypted = self._encrypted
        self._started = True
        return True

    # ---- IRQ (NimBLE task on the device) ----------------------------------

    def _irq(self, event, data):
        if event == _IRQ_GATTS_WRITE:
            ch, attr = data[0], data[1]
            lh = self._rmap.get(attr)
            if lh is None or lh not in self._writes:
                return None
            try:
                d = bytes(self.ble.radio.gatts_read(attr))
            except OSError:
                self.dropped_writes += 1
                return None
            self.writes += 1
            self.ble._queue(("call", self._deliver, (ch, lh, d)))
        elif event == _IRQ_GATTS_READ_REQUEST:
            return 0
        elif event == _IRQ_GATTS_INDICATE_DONE:
            ch = data[0]
            n = self.ind_pending.get(ch, 0)
            if n > 0:
                self.ind_pending[ch] = n - 1
        return None

    # ---- pump side ----------------------------------------------------------

    def _bonded(self, conn):
        s = self.ble.secrets
        f = getattr(s, "has_peer", None)
        return bool(f(conn.addr)) if f is not None else False

    def _incoming(self, conn):
        self.conns[conn.handle] = conn
        conn.on_disconnect.append(self._lost)
        self._tell("on_connect", conn.handle, conn.encrypted, conn.bonded or self._bonded(conn))

    def _encrypted(self, conn):
        if conn.role != "peripheral" or conn.handle not in self.conns:
            return
        if conn.encrypted:
            self._tell("on_encrypted", conn.handle, conn.bonded)

    def _lost(self, conn):
        # only this connection: a stale one's late disconnect must not end a
        # newer link that reuses its handle
        if self.conns.get(conn.handle) is conn:
            self.conns.pop(conn.handle)
            self.ind_pending.pop(conn.handle, None)
            self._tell("on_disconnect", conn.handle)

    # ---- API ------------------------------------------------------------------

    def connection(self, conn_handle):
        c = self.conns.get(conn_handle)
        return c if c is not None and c.connected else None

    def connections(self):
        return [h for h in self.conns if self.conns[h].connected]

    def mtu(self, conn_handle):
        c = self.conns.get(conn_handle)
        return c.mtu if c is not None else DEFAULT_MTU

    def _send(self, conn_handle, handle, data, indicate):
        c = self.connection(conn_handle)
        if c is None:
            return False
        data = bytes(data)
        if len(data) > c.mtu - 3:
            raise ValueError("%d bytes exceed MTU %d - 3" % (len(data), c.mtu))
        real = self._map.get(handle, handle)
        r = self.ble.radio
        try:
            if indicate:
                r.gatts_indicate(conn_handle, real, data)
                self.ind_pending[conn_handle] = self.ind_pending.get(conn_handle, 0) + 1
            else:
                r.gatts_notify(conn_handle, real, data)
        except OSError:
            return False          # ENOMEM (mbufs), ENOTCONN, EBUSY
        return True

    def notify(self, conn_handle, handle, data):
        return self._send(conn_handle, handle, data, False)

    def indicate(self, conn_handle, handle, data):
        return self._send(conn_handle, handle, data, True)

    def indications_pending(self, conn_handle):
        return self.ind_pending.get(conn_handle, 0)

    def write(self, handle, data):
        self.ble.radio.gatts_write(self._map.get(handle, handle), bytes(data))

    def read(self, handle):
        return bytes(self.ble.radio.gatts_read(self._map.get(handle, handle)))

    def service_changed(self, conn_handle):
        """Service Changed indication over the whole range (0x0001..0xFFFF)
        on NimBLE's own characteristic (gatts_indicate with data reaches any
        handle); True when sent."""
        c = self.connection(conn_handle)
        if c is None:
            return False
        try:
            self.ble.radio.gatts_indicate(conn_handle, self.sc_handle, b"\x01\x00\xff\xff")
        except OSError:
            return False
        return True

    # ---- advertising ----------------------------------------------------------

    def advertise(self, interval_us, adv, rsp):
        """Connectable advertising (gap_advertise restarts with new data).
        A failure is counted and logged at most every ADV_LOG_MS."""
        try:
            self.ble.advertise(interval_us, adv, rsp, True)
        except OSError as e:
            self.adv_failures += 1
            self.adv_fail_run += 1
            self.adv_error = e
            now = compat.ticks_ms()
            if self._adv_fail_ms is None or compat.ticks_diff(now, self._adv_fail_ms) >= ADV_LOG_MS:
                self._adv_fail_ms = now
                self._log("advertising failed: %r (%d in a row, %d in all)"
                          % (e, self.adv_fail_run, self.adv_failures))
            return False
        if self.adv_fail_run:
            self._log("advertising started after %d failures" % self.adv_fail_run)
            self.adv_fail_run = 0
            self._adv_fail_ms = None
        self.adv_starts += 1
        self.adv = (interval_us, adv, rsp)
        return True

    def stop_advertising(self):
        if self.adv is None:
            return
        self.adv = None
        try:
            self.ble.advertise(None)
        except (OSError, TypeError):
            pass


class FakePeripheral(_Base):
    """Peripheral API without a radio: services under test drive it."""

    def __init__(self):
        _Base.__init__(self)
        self.links = {}             # conn handle -> {"mtu", "encrypted", "bonded"}
        self.values = {}
        self.sent = []              # (conn, handle, bytes, "n" | "i")
        self.congested = False
        self._h = 0
        self.log = None
        self.adv = None
        self.adv_starts = 0
        self.adv_failures = 0
        self.sc_sent = []

    def start(self, ble=None):
        self._started = True
        return True

    def connect(self, encrypted=False, bonded=False, mtu=185):
        h = self._h
        self._h += 1
        self.links[h] = {"mtu": mtu, "encrypted": encrypted, "bonded": bonded}
        self._tell("on_connect", h, encrypted, bonded)
        return h

    def encrypt(self, conn_handle, bonded=True):
        ln = self.links[conn_handle]
        ln["encrypted"] = True
        ln["bonded"] = bonded
        self._tell("on_encrypted", conn_handle, bonded)

    def disconnect(self, conn_handle):
        if self.links.pop(conn_handle, None) is not None:
            self._tell("on_disconnect", conn_handle)

    def set_mtu(self, conn_handle, mtu):
        self.links[conn_handle]["mtu"] = mtu

    def phone_write(self, conn_handle, handle, data):
        data = bytes(data)[:self.max_len.get(handle, DEFAULT_LEN)]
        self.values[handle] = data
        self._deliver(conn_handle, handle, data)

    def connection(self, conn_handle):
        return self.links.get(conn_handle)

    def connections(self):
        return list(self.links.keys())

    def mtu(self, conn_handle):
        ln = self.links.get(conn_handle)
        return ln["mtu"] if ln is not None else DEFAULT_MTU

    def _send(self, conn_handle, handle, data, kind):
        ln = self.links.get(conn_handle)
        if ln is None or self.congested:
            return False
        data = bytes(data)
        if len(data) > ln["mtu"] - 3:
            raise ValueError("%d bytes exceed MTU %d - 3" % (len(data), ln["mtu"]))
        self.sent.append((conn_handle, handle, data, kind))
        return True

    def notify(self, conn_handle, handle, data):
        return self._send(conn_handle, handle, data, "n")

    def indicate(self, conn_handle, handle, data):
        return self._send(conn_handle, handle, data, "i")

    def indications_pending(self, conn_handle):
        return 0

    def write(self, handle, data):
        self.values[handle] = bytes(data)

    def read(self, handle):
        return self.values.get(handle, b"")

    def service_changed(self, conn_handle):
        self.sc_sent.append(conn_handle)
        return conn_handle in self.links

    def advertise(self, interval_us, adv, rsp):
        self.adv = (interval_us, adv, rsp)
        self.adv_starts += 1
        return True

    def stop_advertising(self):
        self.adv = None


# ---- module-level API -------------------------------------------------------

_inst = None


def get():
    global _inst
    if _inst is None:
        _inst = Peripheral()
    return _inst


def install(obj):
    global _inst
    _inst = obj
    return obj


def reset():
    """A fresh instance (tests; a simulator reboot re-imports the module)."""
    return install(Peripheral())


def bind(ble):
    """Called first in c706.main.register_phone_services(): the instance
    belongs to this Central from now on; one left from another Central (a
    test or simulator run that reused this module) is replaced by a fresh
    one, so its services and listeners do not leak into this boot."""
    p = get()
    if isinstance(p, Peripheral):
        b = getattr(p, "_bound", None)
        if (b is not None and b is not ble) or (p.started() and p.ble is not ble):
            p = reset()
        p._bound = ble
    return p


def register(service_uuid, chars):
    return get().register(service_uuid, chars)


def on_write(handle, fn):
    get().on_write(handle, fn)


def notify(conn_handle, handle, data):
    return get().notify(conn_handle, handle, data)


def indicate(conn_handle, handle, data):
    return get().indicate(conn_handle, handle, data)


def indications_pending(conn_handle):
    return get().indications_pending(conn_handle)


def write(handle, data):
    get().write(handle, data)


def read(handle):
    return get().read(handle)


def mtu(conn_handle):
    return get().mtu(conn_handle)


def add_listener(obj):
    get().add_listener(obj)


def remove_listener(obj):
    get().remove_listener(obj)


def connections():
    return get().connections()


def connection(conn_handle):
    return get().connection(conn_handle)


def started():
    return get().started()


def start(ble, log=None):
    p = get()
    if log is not None and getattr(p, "log", None) is None:
        p.log = log
    return p.start(ble)
