# SPDX-License-Identifier: GPL-3.0-or-later
"""hal.ble: the BLE central (and later peripheral) layer over MicroPython's
`bluetooth` IRQ API. Interface: docs/design/ble.md, "hal.ble".

One `Central` wraps one radio object with the API of `bluetooth.BLE` (irq,
active, config, gap_scan, gap_connect, gap_disconnect, gap_pair,
gap_passkey, gattc_*, gatts_register_services, gap_advertise). On the C706
the radio is `bluetooth.BLE()` (NimBLE); in the simulator it is
`sim.ble_emu.Radio`, which emulates peripherals at the GATT byte level. So
this file, the profile parsers and the sensor manager run unchanged in both.

Why the raw IRQ API and not aioble (decision 261228-002415-17): one IRQ
handler serves the central role (sensors) and the later peripheral role
(phone) on the same stack; notifications go into one bounded queue instead of
aioble's one-deep per-characteristic deque, which drops all but the newest;
discovery is serialised the way MicroPython's NimBLE binding needs it (one
characteristic discovery at a time across all connections); bond keys are
kept in one store (c706.ble.bonds moves it to internal flash once the phone
link is set up). The peripheral role is c706.ble.peripheral on this Central.

Rules this layer enforces (from the rowing computer, docs/research):
  - one GAP procedure at a time: scans pause while a connect runs (`_gap`);
  - radio calls that fail with ENOMEM / EBUSY / EALREADY are retried for 2 s;
  - GATT service registration only before any central activity (EBUSY after);
  - writes longer than MTU - 3 are refused (the 1.29 binding has no long
    write; NimBLE would fail or truncate them).

IRQ handlers run on the NimBLE host task on the device (sync events): they
only copy data and queue it. Everything else, including every callback into
user code, runs in the pump task (`start()`), in asyncio context.
"""

import asyncio
import json

from c706 import compat
from c706.compat import const, ticks_diff
from c706.ble import adv as advmod
from c706.ble import uuids

try:
    import binascii
except ImportError:      # pragma: no cover
    import ubinascii as binascii

# MicroPython bluetooth IRQ event codes (extmod/modbluetooth.h)
_IRQ_CENTRAL_CONNECT = const(1)
_IRQ_CENTRAL_DISCONNECT = const(2)
_IRQ_GATTS_WRITE = const(3)
_IRQ_GATTS_READ_REQUEST = const(4)
_IRQ_SCAN_RESULT = const(5)
_IRQ_SCAN_DONE = const(6)
_IRQ_PERIPHERAL_CONNECT = const(7)
_IRQ_PERIPHERAL_DISCONNECT = const(8)
_IRQ_GATTC_SERVICE_RESULT = const(9)
_IRQ_GATTC_SERVICE_DONE = const(10)
_IRQ_GATTC_CHARACTERISTIC_RESULT = const(11)
_IRQ_GATTC_CHARACTERISTIC_DONE = const(12)
_IRQ_GATTC_DESCRIPTOR_RESULT = const(13)
_IRQ_GATTC_DESCRIPTOR_DONE = const(14)
_IRQ_GATTC_READ_RESULT = const(15)
_IRQ_GATTC_READ_DONE = const(16)
_IRQ_GATTC_WRITE_DONE = const(17)
_IRQ_GATTC_NOTIFY = const(18)
_IRQ_GATTC_INDICATE = const(19)
_IRQ_GATTS_INDICATE_DONE = const(20)
_IRQ_MTU_EXCHANGED = const(21)
_IRQ_CONNECTION_UPDATE = const(27)
_IRQ_ENCRYPTION_UPDATE = const(28)
_IRQ_GET_SECRET = const(29)
_IRQ_SET_SECRET = const(30)
_IRQ_PASSKEY_ACTION = const(31)

# characteristic properties
PROP_BROADCAST = const(0x01)
PROP_READ = const(0x02)
PROP_WRITE_NR = const(0x04)
PROP_WRITE = const(0x08)
PROP_NOTIFY = const(0x10)
PROP_INDICATE = const(0x20)

# pairing IO capabilities (bluetooth.BLE.config(io=...))
IO_DISPLAY_ONLY = const(0)
IO_DISPLAY_YESNO = const(1)
IO_KEYBOARD_ONLY = const(2)
IO_NONE = const(3)
IO_KEYBOARD_DISPLAY = const(4)

# passkey actions (_IRQ_PASSKEY_ACTION)
PASSKEY_INPUT = const(2)
PASSKEY_DISPLAY = const(3)
PASSKEY_NUMCMP = const(4)

# errno values used here (MicroPython and Linux agree)
EIO = const(5)
ENOMEM = const(12)
EBUSY = const(16)
EINVAL = const(22)
EOPNOTSUPP = const(95)
ENOTCONN = const(107)
ETIMEDOUT = const(110)
EALREADY = const(114)

DEFAULT_MTU = const(23)
PREFERRED_MTU = const(247)       # 244-byte payloads; iOS asks for 185
MAX_CONNECTIONS = const(8)       # sdkconfig.board CONFIG_BT_NIMBLE_MAX_CONNECTIONS
MAX_ADVERTS = const(48)          # advertisers remembered while scanning
QUEUE_MAX = const(64)            # deferred IRQ events waiting for the pump
ADV_RING = const(32)             # raw scan results waiting for the pump (IRQ copies, pump parses)
ADV_MAX = const(31)              # legacy advertising payload
_ADVRING = ("advring",)          # queue marker (a constant: nothing allocated in the IRQ)
_CFAIL = ("cfail",)
AUDIT_MS = const(30000)          # liveness probe of each link at most this often
AUDIT_AGE_MS = const(10000)      # links younger than this are not probed
RETRY_MS = const(2000)

# scan duty (interval, window) in microseconds
SCAN_FAST = (100000, 50000)      # search screen: 50 %
SCAN_SLOW = (300000, 30000)      # background reconnect: 10 %
SCAN_CONT = (100000, 100000)     # reconnect just after boot or a lost link: continuous

_FLAG = getattr(asyncio, "ThreadSafeFlag", None)


class Flag:
    """asyncio.ThreadSafeFlag on MicroPython (set from the NimBLE task), an
    auto-clearing asyncio.Event on CPython (the simulator's radio runs on the loop)."""

    def __init__(self):
        if _FLAG is not None:
            self._f = _FLAG()
            self._e = None
        else:
            self._f = None
            self._e = asyncio.Event()

    def set(self):
        if self._f is not None:
            self._f.set()
        else:
            self._e.set()

    async def wait(self):
        if self._f is not None:
            await self._f.wait()
        else:
            await self._e.wait()
            self._e.clear()


async def wait_ms(flag, ms):
    """Wait for a Flag; True if it was set, False on timeout."""
    try:
        await asyncio.wait_for(flag.wait(), ms / 1000)
        return True
    except asyncio.TimeoutError:
        return False


class GattError(OSError):
    """A GATT procedure finished with an ATT / host error status."""

    def __init__(self, status, what=""):
        super().__init__(EIO)
        self.status = status
        self.what = what

    def __str__(self):
        return "GATT %s failed, status %d" % (self.what, self.status)


def _errno(e):
    a = getattr(e, "errno", None)
    if a is None and e.args:
        a = e.args[0]
    return a


class Service:
    def __init__(self, uuid, start, end):
        self.uuid = uuid
        self.start = start
        self.end = end
        self.chars = []

    def char(self, uuid):
        u = uuids.canon(uuid)
        for c in self.chars:
            if c.uuid == u:
                return c
        return None

    def __repr__(self):
        return "Service(%s %d..%d)" % (uuids.text(self.uuid), self.start, self.end)


class Characteristic:
    def __init__(self, service, uuid, value_handle, end_handle, props):
        self.service = service
        self.uuid = uuid
        self.value_handle = value_handle
        self.end_handle = end_handle
        self.props = props
        self.cccd = None          # handle of 0x2902 once descriptors are known

    def can(self, prop):
        return bool(self.props & prop)

    def __repr__(self):
        return "Char(%s h%d p%02x)" % (uuids.text(self.uuid), self.value_handle, self.props)


class Gatt:
    """The discovered table of one connection."""

    def __init__(self, services):
        self.services = services

    def service(self, uuid):
        u = uuids.canon(uuid)
        for s in self.services:
            if s.uuid == u:
                return s
        return None

    def char(self, svc_uuid, char_uuid):
        s = self.service(svc_uuid)
        return s.char(char_uuid) if s is not None else None

    def has(self, svc_uuid):
        return self.service(svc_uuid) is not None


class _Op:
    def __init__(self, kind, handle=None):
        self.kind = kind
        self.handle = handle
        self.results = []
        self.data = None
        self.status = None
        self.flag = Flag()


class Connection:
    """One link. role 'central': we connected to a peripheral (sensors);
    'peripheral': a central (the phone) connected to us. GATT client calls
    work in both roles (AMS/ANCS are GATT servers on the phone)."""

    def __init__(self, central, handle, addr_type, addr, role="central"):
        self.central = central
        self.handle = handle
        self.addr_type = addr_type
        self.addr = bytes(addr)
        self.key = advmod.addr_str(self.addr)
        self.role = role
        self.connected = True
        self.mtu = DEFAULT_MTU
        self.encrypted = False
        self.authenticated = False
        self.bonded = False
        self.key_size = 0
        self.interval_ms = None
        self.latency = None
        self.sup_timeout_ms = None
        a = central.adverts.get(self.addr)
        self.rssi = a.rssi if a is not None else None   # last advertised RSSI
        self.gatt = None
        self.on_disconnect = []       # callables(conn)
        self.up_ms = compat.ticks_ms()
        self.closing = None           # why we asked for the disconnect (our side), or None
        self.down = None              # why the link ended, set when it does
        self.reason = None            # HCI reason when the binding reports one (1.29 does not)
        self.probe_ms = self.up_ms    # last liveness probe (Central.probe)
        self._handlers = {}           # value handle -> callable(data)
        self._ind_handlers = {}
        self._op = None
        self._lock = asyncio.Lock()
        self._mtu_flag = Flag()
        self._enc_flag = Flag()
        self.rx = 0                   # notifications / indications received

    def __repr__(self):
        return "Connection(%s h%d %s)" % (self.key, self.handle, "up" if self.connected else "down")

    # ---- procedures ----------------------------------------------------------

    async def _run(self, kind, fn, args, timeout_ms, handle=None, glock=False):
        if not self.connected:
            raise OSError(ENOTCONN)
        if glock:
            # the 1.29 NimBLE binding runs one discovery at a time across all links
            async with self.central._disc:
                return await self._run1(kind, fn, args, timeout_ms, handle)
        return await self._run1(kind, fn, args, timeout_ms, handle)

    async def _run1(self, kind, fn, args, timeout_ms, handle):
        async with self._lock:
            if not self.connected:
                raise OSError(ENOTCONN)
            op = _Op(kind, handle)
            self._op = op
            try:
                await self.central._call(fn, *args)
                ok = await wait_ms(op.flag, timeout_ms)
                if not self.connected:
                    raise OSError(ENOTCONN)
                if not ok:
                    raise OSError(ETIMEDOUT)
                if op.status:
                    raise GattError(op.status, kind)
                return op
            finally:
                self._op = None

    async def services(self, uuid=None, timeout_ms=4000):
        r = self.central.radio
        args = (self.handle,) if uuid is None else (self.handle, self.central.uuid(uuid))
        op = await self._run("services", r.gattc_discover_services, args, timeout_ms, glock=True)
        return [Service(u, s, e) for (s, e, u) in op.results]

    async def characteristics(self, svc, uuid=None, timeout_ms=4000):
        r = self.central.radio
        args = (self.handle, svc.start, svc.end)
        if uuid is not None:
            args = args + (self.central.uuid(uuid),)
        op = await self._run("chars", r.gattc_discover_characteristics, args, timeout_ms, glock=True)
        out = []
        for (end, vh, props, u) in op.results:
            out.append(Characteristic(svc, u, vh, end, props))
        return out

    async def descriptors(self, char, timeout_ms=4000):
        """[(handle, uuid)] between the value handle and the characteristic's end."""
        if char.end_handle <= char.value_handle:
            return []
        r = self.central.radio
        args = (self.handle, char.value_handle + 1, char.end_handle)
        op = await self._run("dscs", r.gattc_discover_descriptors, args, timeout_ms, glock=True)
        return list(op.results)

    async def discover(self, timeout_ms=4000, services=None):
        """Whole table: services (or only `services`), their characteristics and
        the CCCD of every notify / indicate characteristic. Sets self.gatt."""
        svcs = await self.services(timeout_ms=timeout_ms)
        if services is not None:
            want = [uuids.canon(u) for u in services]
            svcs = [s for s in svcs if s.uuid in want]
        for s in svcs:
            s.chars = await self.characteristics(s, timeout_ms=timeout_ms)
            for ch in s.chars:
                if ch.props & (PROP_NOTIFY | PROP_INDICATE):
                    for h, u in await self.descriptors(ch, timeout_ms):
                        if u == uuids.CCCD:
                            ch.cccd = h
                            break
        self.gatt = Gatt(svcs)
        return self.gatt

    async def read(self, char, timeout_ms=3000):
        h = char.value_handle if isinstance(char, Characteristic) else char
        r = self.central.radio
        op = await self._run("read", r.gattc_read, (self.handle, h), timeout_ms, handle=h)
        return op.data if op.data is not None else b""

    async def write(self, char, data, response=True, timeout_ms=3000):
        """Write a value. response=True waits for the write response (and raises
        GattError on an ATT error); False is write-without-response (may be
        dropped by the peer under load). Longer than MTU - 3: ValueError."""
        h = char.value_handle if isinstance(char, Characteristic) else char
        data = bytes(data)
        if len(data) > self.mtu - 3:
            raise ValueError("write of %d bytes exceeds MTU %d - 3 (no long writes)" % (len(data), self.mtu))
        r = self.central.radio
        if not response:
            if not self.connected:
                raise OSError(ENOTCONN)
            async with self._lock:
                await self.central._call(r.gattc_write, self.handle, h, data, 0)
            return
        await self._run("write", r.gattc_write, (self.handle, h, data, 1), timeout_ms, handle=h)

    def on_value(self, char, cb, indicate=False):
        """Route notifications (or indications) of a value handle to cb(data)
        without touching the CCCD. cb None removes it."""
        h = char.value_handle if isinstance(char, Characteristic) else char
        d = self._ind_handlers if indicate else self._handlers
        if cb is None:
            d.pop(h, None)
        else:
            d[h] = cb

    async def subscribe(self, char, cb, indicate=False, timeout_ms=3000):
        """Write the CCCD (1 notify, 2 indicate) and route values to cb(data)."""
        self.on_value(char, cb, indicate)
        sl = self.central.slog
        if sl is not None and isinstance(char, Characteristic):
            sl.text("ble subscribe h%d vh%d %s" % (self.handle, char.value_handle, char.uuid))
        cccd = char.cccd if char.cccd is not None else char.value_handle + 1
        await self.write(cccd, b"\x02\x00" if indicate else b"\x01\x00", True, timeout_ms)

    async def unsubscribe(self, char, timeout_ms=3000):
        self.on_value(char, None, False)
        self.on_value(char, None, True)
        cccd = char.cccd if char.cccd is not None else char.value_handle + 1
        if self.connected:
            await self.write(cccd, b"\x00\x00", True, timeout_ms)

    async def exchange_mtu(self, timeout_ms=4000):
        """Ask for the preferred MTU (Central.mtu). Returns the MTU in force;
        stays 23 when the exchange times out (callers must cope)."""
        if not self.connected:
            raise OSError(ENOTCONN)
        t0 = compat.ticks_ms()
        while True:
            try:
                self.central.radio.gattc_exchange_mtu(self.handle)
                break
            except OSError as e:
                n = _errno(e)
                if n == EALREADY:
                    return self.mtu       # exchanged already (NimBLE: by either side)
                if n not in (ENOMEM, EBUSY) or ticks_diff(compat.ticks_ms(), t0) > RETRY_MS:
                    raise
            await asyncio.sleep(0.02)
        await wait_ms(self._mtu_flag, timeout_ms)
        return self.mtu

    async def pair(self, timeout_ms=20000):
        """Start pairing / encryption (bonding as configured on the Central).
        True when the link is encrypted afterwards."""
        if not self.connected:
            raise OSError(ENOTCONN)
        if self.encrypted:
            return True
        # not Central._call: a retry after the phone encrypted by itself would
        # send another security request on an encrypted link
        t0 = compat.ticks_ms()
        while True:
            try:
                self.central.radio.gap_pair(self.handle)
                break
            except OSError as e:
                if (_errno(e) not in (ENOMEM, EBUSY, EALREADY) or self.encrypted
                        or not self.connected or ticks_diff(compat.ticks_ms(), t0) > RETRY_MS):
                    if self.encrypted:
                        return True
                    raise
            await asyncio.sleep(0.02)
        await wait_ms(self._enc_flag, timeout_ms)
        return self.encrypted

    async def disconnect(self, timeout_ms=2000, why=None):
        """Drop the link; `why` goes into the log line when it is down."""
        if not self.connected:
            return
        if self.closing is None:
            self.closing = why or "local"
        try:
            self.central.radio.gap_disconnect(self.handle)
        except OSError:
            pass
        t0 = compat.ticks_ms()
        while self.connected and ticks_diff(compat.ticks_ms(), t0) < timeout_ms:
            await asyncio.sleep(0.02)

    # ---- IRQ side ----------------------------------------------------------

    def up_s(self):
        return ticks_diff(compat.ticks_ms(), self.up_ms) // 1000

    def describe_down(self):
        """Who ended the link and why, for the log."""
        if self.down is not None:
            w = self.down
        elif self.closing is not None:
            w = "by us: " + self.closing
        else:
            w = "by the peer or link loss"
        if self.reason is not None:
            w += ", reason 0x%02x" % self.reason
        return w

    def _lost(self):
        self.connected = False
        op = self._op
        if op is not None:
            op.status = -1
            op.flag.set()
        self._mtu_flag.set()
        self._enc_flag.set()


class _Pending:
    def __init__(self, addr_type, addr):
        self.addr_type = addr_type
        self.addr = addr
        self.conn = None
        self.failed = False
        self.flag = Flag()


class SecretStore:
    """Bond keys from NimBLE (_IRQ_SET_SECRET / _IRQ_GET_SECRET), kept in RAM
    and saved as JSON (hex) by the pump task, never from the IRQ."""

    def __init__(self, path=None):
        self.path = path
        self.items = []          # [sec_type, key bytes, value bytes]
        self.dirty = False
        self.load()

    def load(self):
        if self.path is None:
            return
        text = compat.read_text(self.path)
        if text is None:
            return
        try:
            doc = json.loads(text)
            for t, k, v in doc.get("secrets", []):
                self.items.append([int(t), binascii.unhexlify(k), binascii.unhexlify(v)])
        except (ValueError, TypeError, AttributeError):
            self.items = []

    def save(self):
        self.dirty = False
        if self.path is None:
            return False
        doc = {"version": 1, "secrets": [[t, binascii.hexlify(k).decode(), binascii.hexlify(v).decode()]
                                         for t, k, v in self.items]}
        try:
            compat.atomic_write(self.path, json.dumps(doc))
        except OSError:
            return False
        return True

    def get(self, sec_type, index, key):
        if key is None:
            i = 0
            for t, k, v in self.items:
                if t == sec_type:
                    if i == index:
                        return v
                    i += 1
            return None
        key = bytes(key)
        for t, k, v in self.items:
            if t == sec_type and k == key:
                return v
        return None

    def set(self, sec_type, key, value):
        key = bytes(key)
        for i in range(len(self.items)):
            e = self.items[i]
            if e[0] == sec_type and e[1] == key:
                if value is None:
                    self.items.pop(i)
                else:
                    e[2] = bytes(value)
                self.dirty = True
                return True
        if value is None:
            return False
        self.items.append([sec_type, key, bytes(value)])
        self.dirty = True
        return True

    def forget(self, addr):
        """Drop every secret whose key holds this address (either byte order)."""
        a = bytes(addr)
        ra = bytes(a[5 - i] for i in range(6))
        keep = [e for e in self.items if a not in e[1] and ra not in e[1]]
        n = len(self.items) - len(keep)
        if n:
            self.items = keep
            self.dirty = True
        return n


class Central:
    """hal.ble. See docs/design/ble.md for the API."""

    def __init__(self, radio, uuid_cls=None, secrets_path=None, log=None,
                 max_connections=MAX_CONNECTIONS, mtu=PREFERRED_MTU):
        self.radio = radio
        self._UUID = uuid_cls
        self.log = log
        self.max_connections = max_connections
        self.mtu = mtu
        self.conns = {}               # handle -> Connection
        self.adverts = {}             # address bytes -> Advert
        self.secrets = SecretStore(secrets_path)
        self.peripheral_irq = None    # fn(event, data) for GATT server events
        self.on_incoming = None       # fn(conn) when a central (phone) connects
        self.on_encrypted = None      # fn(conn) after every encryption update (pump task)
        self.passkey_handler = None   # fn(conn, action, passkey) -> value or None
        self.reserve = 0              # links kept free for incoming (phone) connections
        self.central_used = False
        self.is_active = False
        self.error = None             # the OSError of the last failed radio start
        self.scanning = False
        self.dropped = 0              # queued events dropped (queue full)
        self.events = 0
        self.slog = None              # sensor debug log (c706.diag.sensorlog) while it is on
        self._owners = {}             # scan owner -> [cb, services, names, active, duty]
        self._scan_args = None
        self._stops = 0
        self._paused = 0
        self._pending = None
        self._q = []
        self._qflag = Flag()
        self._task = None
        self._gap = asyncio.Lock()
        self._disc = asyncio.Lock()
        # scan results: the IRQ copies address, type, RSSI and payload into
        # these preallocated slots (single producer, single consumer: the IRQ
        # only moves _rw, the pump only moves _rr); the pump parses them
        self._ring_addr = [bytearray(6) for _ in range(ADV_RING)]
        self._ring_data = [bytearray(ADV_MAX) for _ in range(ADV_RING)]
        self._ring_meta = [bytearray(4) for _ in range(ADV_RING)]  # addr type, adv type, rssi+128, length
        self._rw = 0
        self._rr = 0
        self._ring_queued = False
        self.adv_dropped = 0          # scan results dropped (ring full)
        self.irq_errors = 0           # exceptions caught in the IRQ handler
        self.irq_error = None
        self._irq_logged = 0
        self.ghosts = 0               # links the stack no longer had (probe, handle reuse)
        self.orphans = 0              # incoming links we never saw connect (disconnected)
        self.secret_misses = 0        # bond key lookups NimBLE made that we could not answer
        self._miss_key = None
        self._miss_logged = 0
        self.conn_failed = 0          # incoming connections that failed to complete

    # ---- helpers ------------------------------------------------------------

    def _log(self, msg):
        if self.log is not None:
            self.log("ble: " + msg)

    def uuid(self, u):
        """Canonical UUID -> the radio's UUID object."""
        u = uuids.canon(u)
        return self._UUID(u) if self._UUID is not None else u

    async def _call(self, fn, *args):
        t0 = compat.ticks_ms()
        while True:
            try:
                return fn(*args)
            except OSError as e:
                if _errno(e) not in (ENOMEM, EBUSY, EALREADY) or ticks_diff(compat.ticks_ms(), t0) > RETRY_MS:
                    raise
            await asyncio.sleep(0.02)

    def connections(self):
        return list(self.conns.values())

    def find(self, addr):
        a = bytes(addr)
        for c in self.conns.values():
            if c.addr == a:
                return c
        return None

    # ---- life cycle ---------------------------------------------------------

    def active(self, on=None):
        if on is None:
            return self.is_active
        if on and not self.is_active:
            self.radio.irq(self._irq)
            try:
                self.radio.active(True)
            except OSError as e:
                # no controller (QEMU), a failed controller start: BLE stays
                # off and the rest of the app runs; callers check the result
                self.error = e
                self._log("radio start failed: %r" % (e,))
                return False
            self.error = None
            try:
                self.radio.config(mtu=self.mtu)
            except (OSError, ValueError, TypeError):
                pass
            self.is_active = True
        elif not on and self.is_active:
            self.radio.active(False)
            self.is_active = False
            self.scanning = False
            for c in list(self.conns.values()):
                c._lost()
            self.conns = {}
        return self.is_active

    def configure_security(self, bond=True, le_secure=True, mitm=False, io=IO_NONE):
        """Pairing parameters for later pair() calls and incoming requests.
        False when the radio cannot start or refuses them."""
        if not self.active(True):
            return False
        try:
            self.radio.config(bond=bond, le_secure=le_secure, mitm=mitm, io=io)
            return True
        except (OSError, ValueError, TypeError):
            return False

    def start(self):
        """Power the radio and start the pump task (needs a running loop)."""
        self.active(True)
        if self._task is None:
            self._task = asyncio.create_task(self._pump())
        return self._task

    def stop(self):
        if self._task is not None:
            self._task.cancel()
            self._task = None

    # ---- peripheral role (c706.ble.peripheral drives these) ------------------

    def register_services(self, services):
        """gatts_register_services, allowed only before any central activity:
        NimBLE refuses (EBUSY) while a scan or connection is live, which
        boot-looped the rowing computer."""
        if self.central_used or self.conns or self.scanning:
            raise OSError(EBUSY)
        if not self.active(True):
            raise OSError(EIO)
        return self.radio.gatts_register_services(services)

    def advertise(self, interval_us, adv_data=None, resp_data=None, connectable=True):
        """gap_advertise; None stops. resp_data and connectable are keyword-only
        in MicroPython's binding."""
        if not self.active(True):
            if interval_us is None:
                return None
            raise OSError(EIO)
        if interval_us is None:
            return self.radio.gap_advertise(None)
        return self.radio.gap_advertise(interval_us, adv_data, resp_data=resp_data,
                                        connectable=connectable)

    # ---- scanning -----------------------------------------------------------

    def scan_start(self, owner, cb, services=None, names=None, active=True, fast=True):
        """Start (or update) a scan for `owner`. cb(advert) runs in the pump task
        for every result matching the filters (any of `services`, or a name
        starting with any of `names`); at most once per advertiser per pump run.
        Several owners can scan at once; the radio uses the fastest duty asked.
        `fast`: True, False or an (interval_us, window_us) duty; calling again
        with another duty changes it."""
        self.start()
        svcs = [uuids.canon(u) for u in services] if services else None
        self._owners[owner] = [cb, svcs, names, active, fast]
        self._apply_scan()

    def scan_stop(self, owner):
        if self._owners.pop(owner, None) is not None:
            self._apply_scan()

    def scan_owners(self):
        return list(self._owners.keys())

    def _want_scan(self):
        """(interval, window, active) for the radio: the highest duty any
        owner asked for. An owner's `fast` is True (SCAN_FAST), False
        (SCAN_SLOW) or an (interval_us, window_us) pair."""
        if not self._owners or self._paused:
            return None
        act = False
        best = None
        for o in self._owners.values():
            act = act or o[3]
            d = o[4]
            if d is True:
                d = SCAN_FAST
            elif not d:
                d = SCAN_SLOW
            if best is None or d[1] * best[0] > best[1] * d[0]:
                best = d
        return (best[0], best[1], act)

    def _apply_scan(self):
        if not self.is_active:
            return
        want = self._want_scan()
        if want == self._scan_args and self.scanning == (want is not None):
            return
        if self.scanning:
            self._stops += 1
            try:
                self.radio.gap_scan(None)
            except OSError:
                self._stops -= 1
            self.scanning = False
        self._scan_args = None
        if want is not None:
            try:
                self.radio.gap_scan(0, want[0], want[1], want[2])
                self.scanning = True
                self._scan_args = want
                self.central_used = True
            except OSError as e:
                self._log("scan start failed %r" % (e,))

    # ---- connecting ---------------------------------------------------------

    async def connect(self, addr_type, addr, timeout_ms=8000, min_interval_us=None,
                      max_interval_us=None):
        """Connect to a peripheral (direct connection; the stack scans for the
        address for timeout_ms). Returns the Connection; OSError(ETIMEDOUT) when
        the device was not found, OSError(ENOMEM) when no link is free."""
        self.start()
        addr = bytes(addr)
        c = self.find(addr)
        if c is not None:
            return c
        if len(self.conns) >= self.max_connections - self._reserved():
            raise OSError(ENOMEM)
        async with self._gap:
            c = self.find(addr)
            if c is not None:
                return c
            self.central_used = True
            self._paused += 1
            self._apply_scan()
            p = _Pending(addr_type, addr)
            self._pending = p
            try:
                args = [addr_type, addr, timeout_ms]
                if min_interval_us is not None:
                    args.append(min_interval_us)
                    args.append(max_interval_us if max_interval_us is not None else min_interval_us)
                await self._call(self.radio.gap_connect, *args)
                ok = await wait_ms(p.flag, timeout_ms + 1000)
                if p.conn is None:
                    if not ok:
                        try:
                            self.radio.gap_connect(None)
                        except OSError:
                            pass
                    raise OSError(ETIMEDOUT)
                c = p.conn
                return c
            finally:
                self._pending = None
                self._paused -= 1
                self._apply_scan()

    def _reserved(self):
        """Links held back from connect() for incoming connections: `reserve`
        minus the incoming links already up (the phone counts once)."""
        n = self.reserve
        for c in self.conns.values():
            if c.role == "peripheral":
                n -= 1
        return n if n > 0 else 0

    def links_free(self):
        """Links connect() may still open (the sensor budget)."""
        n = self.max_connections - self._reserved() - len(self.conns)
        return n if n > 0 else 0

    async def disconnect_all(self):
        for c in list(self.conns.values()):
            await c.disconnect(why="all links closed")

    # ---- link consistency ------------------------------------------------------

    def probe(self, conn):
        """Does the stack still have this link? True / False / None (cannot
        tell). gattc_exchange_mtu answers ENOTCONN for a handle NimBLE does not
        know and EALREADY once the MTU was exchanged in either direction (the
        phone link exchanges it in its first second), so on a live link it
        sends nothing; on a link that never exchanged it starts the exchange,
        which does no harm."""
        if not self.is_active:
            return None
        conn.probe_ms = compat.ticks_ms()
        try:
            self.radio.gattc_exchange_mtu(conn.handle)
        except OSError as e:
            n = _errno(e)
            if n == ENOTCONN:
                return False
            if n == EALREADY:
                return True
            return None
        except (AttributeError, TypeError, ValueError):
            return None
        return True

    def drop_ghost(self, conn, why):
        """Forget a link the stack no longer has: its listeners hear a
        disconnect as usual (through the pump)."""
        if self.conns.get(conn.handle) is conn:
            self.conns.pop(conn.handle)
        if not conn.connected:
            return False
        conn.down = why
        conn._lost()
        self.ghosts += 1
        self._queue(("disc", conn))
        return True

    def audit(self, now=None):
        """Probe each link older than AUDIT_AGE_MS at most every AUDIT_MS and
        drop the ones the stack no longer has. Returns the number dropped."""
        if now is None:
            now = compat.ticks_ms()
        n = 0
        for c in list(self.conns.values()):
            if (ticks_diff(now, c.up_ms) < AUDIT_AGE_MS
                    or ticks_diff(now, c.probe_ms) < AUDIT_MS):
                continue
            if self.probe(c) is False:
                if self.drop_ghost(c, "gone from the stack (probe)"):
                    n += 1
        return n

    # ---- pump ---------------------------------------------------------------

    def _queue(self, ev):
        """Append an event for the pump. Full queue: the oldest notification
        goes, else the oldest scan result (its advertiser is queued again by
        the next one); link events (connect, disconnect, encryption, passkey,
        writes, the scan-ring marker) are never dropped, so the queue may
        pass QUEUE_MAX by the few of them a burst brings."""
        q = self._q
        if len(q) >= QUEUE_MAX:
            k = ev[0]
            drop = -1
            for i in range(len(q)):
                if q[i][0] == "n":
                    drop = i
                    break
            if drop < 0:
                for i in range(len(q)):
                    if q[i][0] == "adv":
                        drop = i
                        break
            if drop >= 0:
                old = q.pop(drop)
                if old[0] == "adv":
                    old[1]._queued = False
                self.dropped += 1
            elif k == "n" or k == "adv":
                if k == "adv":
                    ev[1]._queued = False
                self.dropped += 1
                return
        q.append(ev)
        self._qflag.set()

    async def _pump(self):
        while True:
            await self._qflag.wait()
            n = 0
            while self._q:
                ev = self._q.pop(0)
                try:
                    self._dispatch(ev)
                except Exception as e:      # a bad callback must not stop BLE
                    self._log("callback error %r" % (e,))
                n += 1
                if n % 8 == 0:
                    await asyncio.sleep(0)
            if self.secrets.dirty:
                self.secrets.save()
            self._report()

    def _report(self):
        """Log what the IRQ handler counted (it never logs itself)."""
        if self.irq_errors != self._irq_logged:
            self._irq_logged = self.irq_errors
            self._log("IRQ handler error %r (%d so far; the event was skipped)"
                      % (self.irq_error, self.irq_errors))
        if self.secret_misses != self._miss_logged:
            self._miss_logged = self.secret_misses
            k = self._miss_key
            a = advmod.addr_str(bytes(k[6 - i] for i in range(6))) if k is not None and len(k) >= 7 else "?"
            self._log("no bond keys for %s: encryption with it fails (keys lost on one side?)" % a)
    def _dispatch(self, ev):
        k = ev[0]
        if k == "n":
            c = ev[1]
            cb = (c._ind_handlers if ev[4] else c._handlers).get(ev[2])
            if cb is None and ev[4]:
                cb = c._handlers.get(ev[2])
            sl = self.slog
            if sl is not None and c.role != "peripheral":
                sl.ble(c.handle, ev[2], ev[3])
            if cb is not None:
                cb(ev[3])
        elif k == "advring":
            self._drain_adverts()
        elif k == "adv":
            a = ev[1]
            a._queued = False
            for o in list(self._owners.values()):
                if a.matches(o[1], o[2]):
                    o[0](a)
        elif k == "disc":
            c = ev[1]
            self._log("h%d %s %s down after %d s, %s"
                      % (c.handle, c.key, "phone" if c.role == "peripheral" else "sensor",
                         c.up_s(), c.describe_down()))
            for cb in list(c.on_disconnect):
                cb(c)
        elif k == "in":
            if self.on_incoming is not None:
                self.on_incoming(ev[1])
        elif k == "enc":
            if self.on_encrypted is not None:
                self.on_encrypted(ev[1])
        elif k == "call":
            # deferred work queued from an IRQ handler (c706.ble.peripheral)
            ev[1](*ev[2])
        elif k == "stray":
            c = self.conns.get(ev[1])
            if c is not None and c.connected:
                c.closing = "connect() had given up"
            self._log("h%d: connection completed after connect() gave up; disconnecting" % ev[1])
            try:
                self.radio.gap_disconnect(ev[1])
            except OSError:
                pass
        elif k == "orphan":
            ch = ev[1]
            if ch not in self.conns:
                self.orphans += 1
                self._log("h%d: events for a link never reported as connected; disconnecting" % ch)
                try:
                    self.radio.gap_disconnect(ch)
                except OSError:
                    pass
        elif k == "cfail":
            self._log("an incoming connection failed to complete")
        elif k == "rescan":
            self._apply_scan()
        elif k == "pk":
            c, action, passkey = ev[1], ev[2], ev[3]
            val = None
            if self.passkey_handler is not None:
                val = self.passkey_handler(c, action, passkey)
            elif action == PASSKEY_NUMCMP:
                val = 1
            if val is not None:
                try:
                    self.radio.gap_passkey(c.handle, action, val)
                except OSError:
                    pass

    # ---- IRQ ----------------------------------------------------------------

    def _irq(self, event, data):
        """The radio's IRQ handler. It never raises: MicroPython disables a
        BLE IRQ handler that raises, after which no connect, disconnect, scan
        result or key request would ever reach the app again (bond keys
        unanswered: every encrypted reconnect fails)."""
        try:
            return self._irq1(event, data)
        except Exception as e:      # noqa: BLE001 - see above
            self.irq_errors += 1
            self.irq_error = e
            self._qflag.set()       # the pump logs it
            return None

    def _irq1(self, event, data):
        self.events += 1
        if event == _IRQ_GATTC_NOTIFY or event == _IRQ_GATTC_INDICATE:
            ch, vh, d = data
            c = self.conns.get(ch)
            if c is not None:
                c.rx += 1
                self._queue(("n", c, vh, bytes(d), event == _IRQ_GATTC_INDICATE))
        elif event == _IRQ_SCAN_RESULT:
            self._adv_irq(data)
        elif event == _IRQ_SCAN_DONE:
            if self._stops > 0:
                self._stops -= 1
            else:
                self.scanning = False
                self._scan_args = None
                if self._owners and not self._paused:
                    self._queue(("rescan",))
        elif event == _IRQ_GATTC_SERVICE_RESULT:
            ch, start, end, u = data
            op = self._op_for(ch, "services")
            if op is not None:
                op.results.append((start, end, uuids.canon(u)))
        elif event == _IRQ_GATTC_CHARACTERISTIC_RESULT:
            ch, end, vh, props, u = data
            op = self._op_for(ch, "chars")
            if op is not None:
                op.results.append((end, vh, props, uuids.canon(u)))
        elif event == _IRQ_GATTC_DESCRIPTOR_RESULT:
            ch, h, u = data
            op = self._op_for(ch, "dscs")
            if op is not None:
                op.results.append((h, uuids.canon(u)))
        elif event in (_IRQ_GATTC_SERVICE_DONE, _IRQ_GATTC_CHARACTERISTIC_DONE, _IRQ_GATTC_DESCRIPTOR_DONE):
            ch, status = data
            kind = "services" if event == _IRQ_GATTC_SERVICE_DONE else (
                "chars" if event == _IRQ_GATTC_CHARACTERISTIC_DONE else "dscs")
            op = self._op_for(ch, kind)
            if op is not None:
                op.status = status
                op.flag.set()
        elif event == _IRQ_GATTC_READ_RESULT:
            ch, vh, d = data
            op = self._op_for(ch, "read")
            if op is not None and op.handle == vh:
                op.data = bytes(d) if op.data is None else op.data + bytes(d)
        elif event == _IRQ_GATTC_READ_DONE or event == _IRQ_GATTC_WRITE_DONE:
            ch, vh, status = data
            op = self._op_for(ch, "read" if event == _IRQ_GATTC_READ_DONE else "write")
            if op is not None and op.handle == vh:
                op.status = status
                op.flag.set()
        elif event == _IRQ_PERIPHERAL_CONNECT:
            ch, at, addr = data
            self._connected(ch, at, bytes(addr))
        elif event == _IRQ_PERIPHERAL_DISCONNECT:
            self._disconnected(data[0], bytes(data[2]), data[3] if len(data) > 3 else None)
        elif event == _IRQ_MTU_EXCHANGED:
            ch, mtu = data
            c = self.conns.get(ch)
            if c is not None:
                c.mtu = mtu
                c._mtu_flag.set()
            else:
                self._orphan(ch)
                if self.peripheral_irq is not None:
                    return self.peripheral_irq(event, data)
        elif event == _IRQ_CONNECTION_UPDATE:
            ch, itvl, lat, sup, status = data
            c = self.conns.get(ch)
            if c is not None and not status:
                c.interval_ms = itvl * 1.25
                c.latency = lat
                c.sup_timeout_ms = sup * 10
            elif c is None:
                self._orphan(ch)
        elif event == _IRQ_ENCRYPTION_UPDATE:
            ch, enc, auth, bonded, ksize = data
            c = self.conns.get(ch)
            if c is None:
                self._orphan(ch)
            else:
                c.encrypted = bool(enc)
                c.authenticated = bool(auth)
                c.bonded = bool(bonded)
                c.key_size = ksize
                c._enc_flag.set()
                if self.on_encrypted is not None:
                    self._queue(("enc", c))
        elif event == _IRQ_GET_SECRET:
            st, index, key = data
            if key is None:
                return self.secrets.get(st, index, None)
            k = bytes(key)
            v = self.secrets.get(st, index, k)
            if v is None and st == 2:
                # NimBLE asked for a peer's keys (an encrypted reconnect) and we
                # have none: the peer will fail to encrypt and drop the link
                self.secret_misses += 1
                self._miss_key = k
                self._qflag.set()
            return v
        elif event == _IRQ_SET_SECRET:
            st, key, value = data
            r = self.secrets.set(st, bytes(key), None if value is None else bytes(value))
            if r:
                self._qflag.set()       # the pump saves the store
            return r
        elif event == _IRQ_PASSKEY_ACTION:
            ch, action, passkey = data
            c = self.conns.get(ch)
            if c is not None:
                self._queue(("pk", c, action, passkey))
        elif event == _IRQ_CENTRAL_CONNECT:
            ch, at, addr = data
            self._replace(ch)
            c = Connection(self, ch, at, bytes(addr), role="peripheral")
            self.conns[ch] = c
            self._queue(("in", c))
            if self.peripheral_irq is not None:
                self.peripheral_irq(event, data)
        elif event == _IRQ_CENTRAL_DISCONNECT:
            ch, at, addr = data[0], data[1], data[2]
            if at == 0xFF and ch not in self.conns:
                # MicroPython reports a connection that failed to complete
                # (connect event with an error status) this way
                self.conn_failed += 1
                self._queue(_CFAIL)
            else:
                self._disconnected(ch, bytes(addr), data[3] if len(data) > 3 else None)
            if self.peripheral_irq is not None:
                self.peripheral_irq(event, data)
        elif self.peripheral_irq is not None:
            return self.peripheral_irq(event, data)
        return None

    def _op_for(self, ch, kind):
        c = self.conns.get(ch)
        if c is None:
            return None
        op = c._op
        if op is None or op.kind != kind:
            return None
        return op

    def _adv_irq(self, data):
        """IRQ side of a scan result: copy it into the ring, allocating
        nothing (performance review M4); a waiting result of the same
        advertiser and type is overwritten (phones advertise many times a
        second). Parsing happens in the pump (_drain_adverts)."""
        at, addr, adv_type, rssi, d = data
        if not self._owners:
            return
        rw = self._rw
        rr = self._rr
        ra = self._ring_addr
        rm = self._ring_meta
        slot = -1
        i = rr                        # the pump moves _rr on before it copies a slot
        while i < rw:
            s = i % ADV_RING
            b = ra[s]
            if (rm[s][1] == adv_type and b[0] == addr[0] and b[1] == addr[1] and b[2] == addr[2]
                    and b[3] == addr[3] and b[4] == addr[4] and b[5] == addr[5]):
                slot = s
                break
            i += 1
        new = slot < 0
        if new:
            if rw - rr >= ADV_RING:
                self.adv_dropped += 1
                return
            slot = rw % ADV_RING
            b = ra[slot]
            for j in range(6):
                b[j] = addr[j]
        n = len(d)
        if n > ADV_MAX:
            n = ADV_MAX
        buf = self._ring_data[slot]
        for j in range(n):
            buf[j] = d[j]
        m = rm[slot]
        m[0] = at & 0xFF
        m[1] = adv_type & 0xFF
        m[2] = rssi & 0xFF
        m[3] = n
        if new:
            self._rw = rw + 1
        if not self._ring_queued:
            self._ring_queued = True
            self._queue(_ADVRING)

    def _drain_adverts(self):
        """Pump side: parse the waiting scan results into Adverts."""
        self._ring_queued = False
        while self._rr < self._rw:
            s = self._rr % ADV_RING
            # move on first: the IRQ then neither merges into nor reuses this
            # slot while it is copied (reuse needs a full ring of new results)
            self._rr += 1
            m = self._ring_meta[s]
            addr = bytes(self._ring_addr[s])
            d = bytes(self._ring_data[s][:m[3]])
            at = m[0]
            adv_type = m[1]
            rssi = m[2] - 256 if m[2] > 127 else m[2]
            self._scan_result(at, addr, adv_type, rssi, d)

    def _scan_result(self, at, addr, adv_type, rssi, d):
        a = self.adverts.get(addr)
        now = compat.ticks_ms()
        if a is None:
            if len(self.adverts) >= MAX_ADVERTS:
                self._evict(now)
            a = advmod.Advert(at, addr)
            self.adverts[addr] = a
        a.update(adv_type, d, rssi, now)
        if not a._queued and self._owners:
            a._queued = True
            self._queue(("adv", a))

    def _evict(self, now):
        oldest = None
        age = -1
        for k, a in self.adverts.items():
            if a._queued:
                continue
            t = ticks_diff(now, a.seen_ms) if a.seen_ms is not None else 1 << 29
            if t > age:
                age = t
                oldest = k
        if oldest is not None:
            del self.adverts[oldest]

    def _replace(self, ch):
        """A new connection on a handle we still hold: the stack reuses a
        handle only after that link ended, so ours is stale (its disconnect
        never came, e.g. NimBLE's connection re-attempt path in ESP-IDF
        swallows it). End it for its listeners first (IRQ side)."""
        old = self.conns.pop(ch, None)
        if old is not None:
            old._lost()
            if old.down is None:
                old.down = "stale: handle reused by a new connection"
            self.ghosts += 1
            self._queue(("disc", old))

    def _orphan(self, ch):
        """An event for a handle we never saw connect (IRQ side)."""
        p = self._pending
        if p is not None and p.conn is None:
            return            # a connect() in progress: let it settle
        self._queue(("orphan", ch))

    def _connected(self, ch, at, addr):
        p = self._pending
        self._replace(ch)
        c = Connection(self, ch, at, addr)
        self.conns[ch] = c
        if p is not None and p.addr == addr and p.conn is None:
            p.conn = c
            p.flag.set()
        else:
            # a connection completing after its connect() gave up: drop it
            self._queue(("stray", ch))

    def _disconnected(self, ch, addr, reason=None):
        c = self.conns.pop(ch, None)
        if c is not None:
            c.reason = reason
            c._lost()
            self._queue(("disc", c))
            return
        p = self._pending
        if p is not None and p.addr == addr:
            p.failed = True
            p.flag.set()
