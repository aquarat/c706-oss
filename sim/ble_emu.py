# SPDX-License-Identifier: GPL-3.0-or-later
"""Emulated BLE radio and peripherals at the GATT byte level.

`Radio` has the methods and IRQ events of MicroPython's `bluetooth.BLE` that
c706.ble.central uses (irq, active, config, gap_scan, gap_connect,
gap_disconnect, gap_pair, gap_passkey, gattc_discover_services /
_characteristics / _descriptors, gattc_read, gattc_write,
gattc_exchange_mtu, gatts_register_services, gap_advertise). The app's own
Central, profile parsers and sensor manager run on top of it unchanged, as
the nRF emulator does for the ANT+ path. Payloads are the real bytes: the
peripherals build advertising data, attribute tables and measurement values
with the formats of the Bluetooth profiles.

Behaviour copied from the MicroPython 1.29 NimBLE binding: gap_scan while
scanning raises EALREADY; gap_scan(None) reports SCAN_DONE at once;
gap_connect stops a running scan; a connect that times out reports
PERIPHERAL_DISCONNECT with handle 0xFFFF; only one characteristic discovery
may run at a time across all links (EBUSY otherwise); notifications need the
CCCD written; MTU is min(ours, theirs).

Peripherals (driven by `source()`, a dict with hr, power, cadence, speed
like sim.tape.TapePlayer.sample()):
  HrStrap       0x180D (8-bit HR, contact, RR intervals) + battery + device info, 1 Hz
  PowerMeter    0x1818 (power, balance 48/52 left reference, crank and wheel
                revolutions, accumulated energy; feature; location; control
                point with offset compensation and crank length) + battery +
                device info, 2 Hz
  CscSensor     0x1816 (wheel and crank, 1/1024 s; silent while standing) +
                battery + device info, 1 Hz
`dropped = True` takes a peripheral away (link lost after the supervision
timeout, no advertising) until it is set back.

This file keeps to the MicroPython language subset so tests/mpy can run the
whole pairing flow under the unix port too.
"""

import asyncio
import math

from c706.ble import adv as advmod
from c706.ble import cps, csc, hrs, uuids

_IRQ_CENTRAL_CONNECT = 1
_IRQ_CENTRAL_DISCONNECT = 2
_IRQ_GATTS_WRITE = 3
_IRQ_GATTS_INDICATE_DONE = 20
_IRQ_GET_SECRET = 29
_IRQ_PASSKEY_ACTION = 31
_IRQ_SCAN_RESULT = 5
_IRQ_SCAN_DONE = 6
_IRQ_PERIPHERAL_CONNECT = 7
_IRQ_PERIPHERAL_DISCONNECT = 8
_IRQ_GATTC_SERVICE_RESULT = 9
_IRQ_GATTC_SERVICE_DONE = 10
_IRQ_GATTC_CHARACTERISTIC_RESULT = 11
_IRQ_GATTC_CHARACTERISTIC_DONE = 12
_IRQ_GATTC_DESCRIPTOR_RESULT = 13
_IRQ_GATTC_DESCRIPTOR_DONE = 14
_IRQ_GATTC_READ_RESULT = 15
_IRQ_GATTC_READ_DONE = 16
_IRQ_GATTC_WRITE_DONE = 17
_IRQ_GATTC_NOTIFY = 18
_IRQ_GATTC_INDICATE = 19
_IRQ_MTU_EXCHANGED = 21
_IRQ_CONNECTION_UPDATE = 27
_IRQ_ENCRYPTION_UPDATE = 28
_IRQ_SET_SECRET = 30

EALREADY = 114
EBUSY = 16
ENOMEM = 12
EINVAL = 22
ENOTCONN = 107

ATT_READ_NOT_PERMITTED = 0x02
ATT_WRITE_NOT_PERMITTED = 0x03
ATT_INVALID_HANDLE = 0x01
ATT_CCCD_IMPROPER = 0xFD
ATT_INSUFFICIENT_ENC = 0x0F

# our GATT server's layout as NimBLE builds it in this firmware: GAP service
# 1..5, GATT service 6..13 (Service Changed value at 8), registered services
# from 14 (c706.ble.peripheral.FIRST_HANDLE / SC_HANDLE)
SERVER_FIRST = 14
SC_HANDLE = 8
SERVER_BUF = 20                 # MicroPython's default value buffer (writes cut to it)

P_READ = 0x02
P_WRITE_NR = 0x04
P_WRITE = 0x08
P_NOTIFY = 0x10
P_INDICATE = 0x20

ATT_DELAY_S = 0.015          # one ATT round trip (connection interval)
SUPERVISION_S = 2.0          # link loss detected this long after a sensor vanished


class Char:
    def __init__(self, uuid, props, value=b"", on_write=None):
        self.uuid = uuids.canon(uuid)
        self.props = props
        self.value = bytes(value)
        self.on_write = on_write       # fn(link, data) -> ATT status (0 ok)
        self.value_handle = 0
        self.decl_handle = 0
        self.cccd_handle = 0
        self.end_handle = 0


class Service:
    def __init__(self, uuid, chars):
        self.uuid = uuids.canon(uuid)
        self.chars = chars
        self.start = 0
        self.end = 0


class Peripheral:
    kind = "sensor"
    adv_interval_s = 0.2

    def __init__(self, name, addr, services, adv_services=(), appearance=None, addr_type=1,
                 rssi=-62, mtu=247, pairing=False):
        self.name = name
        self.addr = advmod.addr_bytes(addr) if isinstance(addr, str) else bytes(addr)
        self.addr_type = addr_type
        self.services = services
        self.rssi = rssi
        self.mtu = mtu
        self.pairing = pairing
        self.dropped = False
        self.accept_connect = True     # False: advertises, but connections fail
        self.link = None
        self.connects = 0
        self.adv = advmod.build(name=None, services=adv_services, appearance=appearance)
        self.rsp = advmod.build(name=name, flags=None)
        self._layout()
        self.source = None

    def _layout(self):
        h = 1
        for s in self.services:
            s.start = h
            h += 1
            for c in s.chars:
                c.decl_handle = h
                c.value_handle = h + 1
                h += 2
                if c.props & (P_NOTIFY | P_INDICATE):
                    c.cccd_handle = h
                    h += 1
                c.end_handle = h - 1
            s.end = h - 1
        self.handles = {}
        for s in self.services:
            for c in s.chars:
                self.handles[c.value_handle] = c

    def char(self, u):
        u = uuids.canon(u)
        for s in self.services:
            for c in s.chars:
                if c.uuid == u:
                    return c
        return None

    def present(self):
        return not self.dropped

    def sample(self):
        if self.source is None:
            return {}
        return self.source() or {}

    # hooks for subclasses
    def connected(self, link):
        pass

    def disconnected(self):
        pass

    async def run(self, link):
        """Notification loop while connected."""
        while True:
            await asyncio.sleep(1.0)


class Link:
    def __init__(self, radio, handle, per):
        self.radio = radio
        self.handle = handle
        self.per = per
        self.mtu = 23
        self.cccd = {}               # value handle -> 0/1/2
        self.task = None
        self.alive = True
        self.encrypted = False
        self.incoming = False        # the peer connected to us (the phone)
        self.mtu_done = False        # MTU exchanged (either side): NimBLE answers EALREADY after

    def notify(self, char, data):
        """Send a notification or indication if the client enabled it."""
        if not self.alive:
            return False
        mode = self.cccd.get(char.value_handle, 0)
        if not mode:
            return False
        ev = _IRQ_GATTC_INDICATE if mode & 2 else _IRQ_GATTC_NOTIFY
        self.radio.notifications += 1
        self.radio._emit(ev, (self.handle, char.value_handle, bytes(data)[:self.mtu - 3]))
        return True


def _u16(v):
    return bytes((v & 0xFF, (v >> 8) & 0xFF))


def battery_service(level=88):
    return Service(uuids.BATTERY, [Char(uuids.BATTERY_LEVEL, P_READ | P_NOTIFY, bytes((level,)))])


def info_service(manufacturer, model, serial, fw="1.0.0"):
    return Service(uuids.DEVICE_INFO, [
        Char(uuids.MANUFACTURER_NAME, P_READ, manufacturer.encode()),
        Char(uuids.MODEL_NUMBER, P_READ, model.encode()),
        Char(uuids.SERIAL_NUMBER, P_READ, serial.encode()),
        Char(uuids.FIRMWARE_REV, P_READ, fw.encode()),
    ])


class _Revs:
    """Cumulative revolutions and the time of the last whole one (as on the wire)."""

    def __init__(self):
        self.phase = 0.0
        self.count = 0
        self.event_t = 0.0

    def advance(self, t0, t1, rate_hz):
        if rate_hz <= 0 or t1 <= t0:
            return
        p0 = self.phase
        p1 = p0 + rate_hz * (t1 - t0)
        k = math.floor(p1)
        if k > math.floor(p0):
            self.event_t = t0 + (k - p0) / rate_hz
            self.count += int(k - math.floor(p0))
        self.phase = p1


class HrStrap(Peripheral):
    kind = "hr"

    def __init__(self, name="HRM-Dual 4E21", addr="c7:06:b1:e0:00:01"):
        self.meas = Char(uuids.HR_MEASUREMENT, P_NOTIFY)
        self.bat = battery_service(87)
        svcs = [Service(uuids.HEART_RATE, [self.meas, Char(uuids.BODY_SENSOR_LOCATION, P_READ, b"\x01")]),
                self.bat, info_service("Emulated", "HRM-Dual", "4E21")]
        Peripheral.__init__(self, name, addr, svcs, adv_services=(uuids.HEART_RATE,),
                            appearance=0x0341, rssi=-58)
        self.beat_phase = 0.0

    async def run(self, link):
        t = 0.0
        while True:
            await asyncio.sleep(1.0)
            t += 1.0
            s = self.sample()
            hr = s.get("hr")
            if hr is None or hr <= 0:
                continue
            hr = int(round(hr))
            rr = []
            self.beat_phase += hr / 60.0
            period = int(round(1024 * 60.0 / hr))
            while self.beat_phase >= 1.0 and len(rr) < 3:
                self.beat_phase -= 1.0
                rr.append(period)
            if self.beat_phase >= 1.0:
                self.beat_phase = self.beat_phase % 1.0
            link.notify(self.meas, hrs.build(hr, contact=True, rr_1024=rr))


class PowerMeter(Peripheral):
    kind = "power"
    period_s = 0.5

    def __init__(self, name="QUARQ DZero 1A2B", addr="c7:06:b1:e0:00:02", wheel_m=2.105,
                 balance_left=48.0, offset=-25):
        self.meas = Char(uuids.CP_MEASUREMENT, P_NOTIFY)
        feat = (1 << 0) | (1 << 2) | (1 << 3) | (1 << 7) | (1 << 9) | (1 << 12)
        self.feature = Char(uuids.CP_FEATURE, P_READ, bytes((feat & 0xFF, (feat >> 8) & 0xFF, 0, 0)))
        self.cp = Char(uuids.CP_CONTROL_POINT, P_WRITE | P_INDICATE, b"", self._cp_write)
        self.bat = battery_service(64)
        svcs = [Service(uuids.CYCLING_POWER, [self.meas, self.feature,
                                              Char(uuids.SENSOR_LOCATION, P_READ, b"\x0f"), self.cp]),
                self.bat, info_service("Emulated", "DZero", "1A2B")]
        Peripheral.__init__(self, name, addr, svcs, adv_services=(uuids.CYCLING_POWER,),
                            appearance=0x0484, rssi=-66)
        self.wheel_m = wheel_m
        self.balance_left = balance_left
        self.offset = offset
        self.crank_len_half_mm = 345
        self.crank = _Revs()
        self.wheel = _Revs()
        self.energy_j = 0.0
        self.t = 0.0
        self.calibrations = 0

    def _cp_write(self, link, data):
        if not link.cccd.get(self.cp.value_handle, 0) & 2:
            return ATT_CCCD_IMPROPER
        op = data[0] if data else 0
        if op == cps.OP_START_OFFSET_COMP:
            self.calibrations += 1
            o = self.offset & 0xFFFF
            resp = cps.cp_response(op, cps.R_SUCCESS, bytes((o & 0xFF, o >> 8)))
            delay = 1.5
        elif op == cps.OP_REQ_CRANK_LENGTH:
            resp = cps.cp_response(op, cps.R_SUCCESS, _u16(self.crank_len_half_mm))
            delay = 0.05
        elif op == cps.OP_SET_CRANK_LENGTH and len(data) >= 3:
            self.crank_len_half_mm = data[1] | (data[2] << 8)
            resp = cps.cp_response(op, cps.R_SUCCESS)
            delay = 0.05
        else:
            resp = cps.cp_response(op, cps.R_NOT_SUPPORTED)
            delay = 0.05
        link.radio._later(delay, lambda: link.notify(self.cp, resp))
        return 0

    async def run(self, link):
        while True:
            await asyncio.sleep(self.period_s)
            t0 = self.t
            self.t += self.period_s
            s = self.sample()
            p = s.get("power")
            if p is None:
                continue
            cad = s.get("cadence") or 0.0
            spd = s.get("speed") or 0.0
            self.crank.advance(t0, self.t, cad / 60.0)
            self.wheel.advance(t0, self.t, spd / self.wheel_m)
            self.energy_j += max(0.0, p) * self.period_s
            data = cps.build_measurement(
                int(round(p)), balance=self.balance_left, balance_left=True,
                wheel=(self.wheel.count, int(self.wheel.event_t * 2048) & 0xFFFF),
                crank=(self.crank.count & 0xFFFF, int(self.crank.event_t * 1024) & 0xFFFF),
                energy_kj=int(self.energy_j / 1000) & 0xFFFF)
            link.notify(self.meas, data)


class CscSensor(Peripheral):
    kind = "csc"

    def __init__(self, name="Speed-Cadence 2B3C", addr="c7:06:b1:e0:00:03", wheel_m=2.105):
        self.meas = Char(uuids.CSC_MEASUREMENT, P_NOTIFY)
        self.bat = battery_service(93)
        svcs = [Service(uuids.CSC, [self.meas, Char(uuids.CSC_FEATURE, P_READ, b"\x03\x00"),
                                    Char(uuids.SENSOR_LOCATION, P_READ, b"\x0c")]),
                self.bat, info_service("Emulated", "SC", "2B3C")]
        Peripheral.__init__(self, name, addr, svcs, adv_services=(uuids.CSC,), appearance=0x0485,
                            rssi=-71)
        self.wheel_m = wheel_m
        self.crank = _Revs()
        self.wheel = _Revs()
        self.t = 0.0

    async def run(self, link):
        while True:
            await asyncio.sleep(1.0)
            t0 = self.t
            self.t += 1.0
            s = self.sample()
            cad = s.get("cadence") or 0.0
            spd = s.get("speed") or 0.0
            if s.get("speed") is None and s.get("cadence") is None:
                continue
            self.crank.advance(t0, self.t, cad / 60.0)
            self.wheel.advance(t0, self.t, spd / self.wheel_m)
            if cad <= 0 and spd <= 0:
                continue          # real sensors go quiet while standing
            link.notify(self.meas, csc.build(
                wheel=(self.wheel.count, int(self.wheel.event_t * 1024) & 0xFFFF),
                crank=(self.crank.count & 0xFFFF, int(self.crank.event_t * 1024) & 0xFFFF)))


def _busy(task):
    return task is not None and not task.done()


class Radio:
    """bluetooth.BLE stand-in over emulated peripherals."""

    def __init__(self, peripherals=(), log=None, max_connections=8):
        self.peripherals = list(peripherals)
        self.log = log
        self.max_connections = max_connections
        self._irq = None
        self._active = False
        self.mtu = 23
        self.cfg = {}
        self.links = {}
        self._next = 0
        self._scan_task = None
        self._scan = None
        self._connect_task = None
        self._char_disc = False
        self.services_registered = None
        self.advertising = None
        self.scans = 0
        self.notifications = 0
        self.connect_attempts = 0
        self.scan_on_s = 0.0          # seconds a scan was running
        self.scan_rx_s = 0.0          # seconds the receiver listened (scan time x duty)
        self.conn_events = 0.0        # connection events (one per interval per link)
        self.handles = "next"         # "next": new handles count up; "lowest": the lowest free
                                      # one is reused, as many controllers do
        self.adv_errors = 0           # the next n gap_advertise calls fail (OSError adv_errno)
        self.adv_errno = EBUSY
        self.adverts_started = 0
        self._last_adv = None
        self._tasks = []

    def _log(self, msg):
        if self.log is not None:
            self.log("ble-emu: " + msg)

    def _emit(self, event, data):
        if self._irq is not None and self._active:
            return self._irq(event, data)
        return None

    def _spawn(self, coro):
        t = asyncio.create_task(coro)
        self._tasks.append(t)
        if len(self._tasks) > 64:
            self._tasks = [x for x in self._tasks if not x.done()]
        return t

    def _later(self, delay_s, fn):
        async def go():
            await asyncio.sleep(delay_s)
            fn()
        self._spawn(go())

    def add(self, per):
        self.peripherals.append(per)
        return per

    def find(self, kind):
        for p in self.peripherals:
            if p.kind == kind:
                return p
        return None

    # ---- bluetooth.BLE API ---------------------------------------------------

    def irq(self, fn):
        if self._irq is not None and fn is not self._irq:
            self.reboot()
        self._irq = fn

    def reboot(self):
        """The ESP was reset: the stack starts empty; peers notice the lost link
        and advertise again."""
        for t in (self._scan_task, self._connect_task):
            if t is not None:
                t.cancel()
        self._scan_task = None
        self._scan = None
        self._connect_task = None
        self._char_disc = False
        for h in list(self.links.keys()):
            self._drop(h, emit=False)

    def active(self, on=None):
        if on is None:
            return self._active
        self._active = bool(on)
        if not on:
            for h in list(self.links.keys()):
                self._drop(h, emit=False)
        return self._active

    def config(self, *args, **kw):
        if args:
            k = args[0]
            if k == "mac":
                return (0, b"\xc7\x06\x00\x00\x00\x00")
            if k == "mtu":
                return self.mtu
            return self.cfg.get(k)
        for k in kw:
            if k == "mtu":
                self.mtu = kw[k]
            self.cfg[k] = kw[k]
        return None

    def gap_scan(self, duration_ms, interval_us=1280000, window_us=11250, active=False):
        if duration_ms is None:
            if self._scan_task is not None:
                self._scan_task.cancel()
                self._scan_task = None
                self._scan = None
                self._emit(_IRQ_SCAN_DONE, ())
            return
        if _busy(self._scan_task):
            raise OSError(EALREADY)
        self.scans += 1
        self._scan = (duration_ms, interval_us, window_us, active)
        self._scan_task = self._spawn(self._scan_run(duration_ms, window_us / interval_us, active))

    async def _scan_run(self, duration_ms, duty, active):
        acc = {}
        t = 0.0
        step = 0.1
        while duration_ms == 0 or t * 1000 < duration_ms:
            await asyncio.sleep(step)
            t += step
            self.scan_on_s += step
            self.scan_rx_s += step * duty        # receiver time (battery accounting)
            for p in self.peripherals:
                if not p.present() or p.link is not None or not getattr(p, "advertises", True):
                    continue
                # each advertising event is caught with the scan duty's probability
                a = acc.get(p, 0.0) + duty * step / p.adv_interval_s
                if a >= 1.0:
                    a -= 1.0
                    self._emit(_IRQ_SCAN_RESULT, (p.addr_type, p.addr, 0, p.rssi, p.adv))
                    if active and p.rsp:
                        self._emit(_IRQ_SCAN_RESULT, (p.addr_type, p.addr, 4, p.rssi, p.rsp))
                acc[p] = a
        self._scan_task = None
        self._scan = None
        self._emit(_IRQ_SCAN_DONE, ())

    def gap_connect(self, addr_type, addr=None, scan_duration_ms=2000, min_us=None, max_us=None):
        if addr_type is None:
            if self._connect_task is not None:
                self._connect_task.cancel()
                self._connect_task = None
            return True
        if _busy(self._connect_task):
            raise OSError(EALREADY)
        if len(self.links) >= self.max_connections:
            raise OSError(ENOMEM)
        if _busy(self._scan_task):
            self.gap_scan(None)
        self.connect_attempts += 1
        # the interval the link gets: the requested maximum, else NimBLE's
        # default (30-50 ms; 30 ms here), in 1.25 ms units
        itvl = int((max_us if max_us else min_us) / 1250) if (min_us or max_us) else 24
        self._connect_task = self._spawn(self._connect_run(addr_type, bytes(addr), scan_duration_ms,
                                                           itvl))

    async def _connect_run(self, addr_type, addr, duration_ms, itvl=24):
        t = 0.0
        while t * 1000 < duration_ms:
            for p in self.peripherals:
                if p.addr == addr and p.present() and p.link is None:
                    await asyncio.sleep(p.adv_interval_s / 2 + 0.03)
                    if not p.present():
                        break
                    self._connect_task = None
                    if not p.accept_connect:
                        # connection establishment failed (peer busy with another central)
                        self._emit(_IRQ_PERIPHERAL_DISCONNECT, (0xFFFF, 0xFF, addr))
                        return
                    self._open(p, itvl)
                    return
            await asyncio.sleep(0.05)
            t += 0.05
        self._connect_task = None
        self._emit(_IRQ_PERIPHERAL_DISCONNECT, (0xFFFF, 0xFF, addr))

    def _new_handle(self):
        if self.handles == "lowest":
            h = 0
            while h in self.links:
                h += 1
            return h
        h = self._next
        self._next += 1
        return h

    def _open(self, p, itvl=24):
        h = self._new_handle()
        link = Link(self, h, p)
        link.itvl = itvl
        self.links[h] = link
        p.link = link
        p.connects += 1
        p.connected(link)
        self._emit(_IRQ_PERIPHERAL_CONNECT, (h, p.addr_type, p.addr))
        self._emit(_IRQ_CONNECTION_UPDATE, (h, itvl, 0, 400, 0))
        link.task = self._spawn(self._link_run(link))

    async def _link_run(self, link):
        p = link.per
        runner = self._spawn(p.run(link))
        try:
            while link.alive:
                await asyncio.sleep(0.25)
                self.conn_events += 0.25 * 800.0 / link.itvl
                if not p.present():
                    await asyncio.sleep(SUPERVISION_S)
                    if link.alive:
                        self._drop(link.handle)
                    return
        finally:
            runner.cancel()

    def _drop(self, h, emit=True):
        link = self.links.pop(h, None)
        if link is None:
            return
        link.alive = False
        p = link.per
        p.link = None
        p.disconnected()
        if link.task is not None:
            try:
                link.task.cancel()
            except RuntimeError:
                pass             # called from the link task itself (MicroPython refuses)
        if emit:
            ev = _IRQ_CENTRAL_DISCONNECT if link.incoming else _IRQ_PERIPHERAL_DISCONNECT
            self._emit(ev, (h, p.addr_type, p.addr))

    def gap_disconnect(self, h):
        if h not in self.links:
            return False
        self._later(ATT_DELAY_S, lambda: self._drop(h))
        return True

    def _link(self, h):
        link = self.links.get(h)
        if link is None:
            raise OSError(ENOTCONN)
        return link

    def gattc_discover_services(self, h, uuid=None):
        link = self._link(h)
        u = None if uuid is None else uuids.canon(uuid)

        def done():
            if not link.alive:
                return
            for s in link.per.services:
                if u is None or s.uuid == u:
                    self._emit(_IRQ_GATTC_SERVICE_RESULT, (h, s.start, s.end, uuids.to_le(s.uuid)))
            self._emit(_IRQ_GATTC_SERVICE_DONE, (h, 0))
        self._later(ATT_DELAY_S * 2, done)

    def gattc_discover_characteristics(self, h, start, end, uuid=None):
        link = self._link(h)
        if self._char_disc:
            raise OSError(EBUSY)
        self._char_disc = True
        u = None if uuid is None else uuids.canon(uuid)

        def done():
            self._char_disc = False
            if not link.alive:
                return
            for s in link.per.services:
                for c in s.chars:
                    if start <= c.decl_handle <= end and (u is None or c.uuid == u):
                        self._emit(_IRQ_GATTC_CHARACTERISTIC_RESULT,
                                   (h, min(c.end_handle, end), c.value_handle, c.props, uuids.to_le(c.uuid)))
            self._emit(_IRQ_GATTC_CHARACTERISTIC_DONE, (h, 0))
        self._later(ATT_DELAY_S * 2, done)

    def gattc_discover_descriptors(self, h, start, end):
        link = self._link(h)

        def done():
            if not link.alive:
                return
            for s in link.per.services:
                for c in s.chars:
                    if c.cccd_handle and start <= c.cccd_handle <= end:
                        self._emit(_IRQ_GATTC_DESCRIPTOR_RESULT, (h, c.cccd_handle, uuids.to_le(uuids.CCCD)))
            self._emit(_IRQ_GATTC_DESCRIPTOR_DONE, (h, 0))
        self._later(ATT_DELAY_S, done)

    def gattc_read(self, h, vh):
        link = self._link(h)

        def done():
            if not link.alive:
                return
            c = link.per.handles.get(vh)
            if c is None:
                self._emit(_IRQ_GATTC_READ_DONE, (h, vh, ATT_INVALID_HANDLE))
                return
            if not c.props & P_READ:
                self._emit(_IRQ_GATTC_READ_DONE, (h, vh, ATT_READ_NOT_PERMITTED))
                return
            if getattr(c, "secure", False) and not link.encrypted:
                self._emit(_IRQ_GATTC_READ_DONE, (h, vh, ATT_INSUFFICIENT_ENC))
                return
            if getattr(c, "on_read", None) is not None:
                c.value = bytes(c.on_read(link))
            self._emit(_IRQ_GATTC_READ_RESULT, (h, vh, c.value[:link.mtu - 1]))
            self._emit(_IRQ_GATTC_READ_DONE, (h, vh, 0))
        self._later(ATT_DELAY_S, done)

    def gattc_write(self, h, vh, data, mode=0):
        link = self._link(h)
        data = bytes(data)
        if len(data) > link.mtu - 3:
            raise OSError(EINVAL)

        def done():
            if not link.alive:
                return
            st = self._write(link, vh, data)
            if mode == 1:
                self._emit(_IRQ_GATTC_WRITE_DONE, (h, vh, st))
        self._later(ATT_DELAY_S, done)

    def _write(self, link, vh, data):
        p = link.per
        for s in p.services:
            for c in s.chars:
                if c.cccd_handle == vh:
                    if getattr(c, "secure", False) and not link.encrypted:
                        return ATT_INSUFFICIENT_ENC
                    link.cccd[c.value_handle] = data[0] if data else 0
                    return 0
        c = p.handles.get(vh)
        if c is None:
            return ATT_INVALID_HANDLE
        if not c.props & (P_WRITE | P_WRITE_NR):
            return ATT_WRITE_NOT_PERMITTED
        if getattr(c, "secure", False) and not link.encrypted:
            return ATT_INSUFFICIENT_ENC
        if c.on_write is not None:
            return c.on_write(link, data) or 0
        c.value = data
        return 0

    def gattc_exchange_mtu(self, h):
        link = self._link(h)
        if link.mtu_done:
            raise OSError(EALREADY)      # NimBLE: an MTU was exchanged on this link already
        link.mtu_done = True

        def done():
            if link.alive:
                link.mtu = min(self.mtu, link.per.mtu)
                self._emit(_IRQ_MTU_EXCHANGED, (h, link.mtu))
        self._later(ATT_DELAY_S, done)

    def gap_pair(self, h):
        link = self._link(h)
        hook = getattr(link.per, "security_request", None)
        if hook is not None:
            # the peer decides (sim/phone_emu.py: bond restore or passkey pairing)
            self._later(ATT_DELAY_S, lambda: hook(link))
            return

        def done():
            if not link.alive:
                return
            if link.per.pairing:
                link.encrypted = True
                if self.cfg.get("bond"):
                    self._emit(_IRQ_SET_SECRET, (2, b"\x01" + bytes(link.per.addr), b"\x00" * 16))
                self._emit(_IRQ_ENCRYPTION_UPDATE, (h, 1, 0, 1 if self.cfg.get("bond") else 0, 16))
            else:
                self._emit(_IRQ_ENCRYPTION_UPDATE, (h, 0, 0, 0, 0))
        self._later(0.2, done)

    def gap_passkey(self, h, action, value):
        link = self._link(h)
        hook = getattr(link.per, "passkey_given", None)
        if hook is not None:
            self._later(ATT_DELAY_S, lambda: hook(link, action, value))
        return None

    # ---- GATT server (the peripheral role) ---------------------------------

    def gatts_register_services(self, services):
        """NimBLE's layout: our services from SERVER_FIRST, declaration +
        value per characteristic, a CCCD after notify / indicate ones, then
        the characteristic's own descriptors. Returns the value (and
        descriptor) handles per service, as MicroPython does."""
        if self._scan_task is not None or self.links:
            raise OSError(EBUSY)
        self.services_registered = services
        self.server = {}             # handle -> bytearray value
        self.server_buf = {}         # handle -> value buffer size
        self.server_flags = {}
        self.server_tx = []          # (conn, handle, bytes, "n" | "i")
        self.sc_handle = SC_HANDLE
        h = SERVER_FIRST
        out = []
        for s in services:
            h += 1                       # service declaration
            hs = []
            for ch in s[1]:
                flags = ch[1]
                h += 2                   # declaration, value
                vh = h - 1
                hs.append(vh)
                self.server[vh] = b""
                self.server_buf[vh] = SERVER_BUF
                self.server_flags[vh] = flags
                if flags & (P_NOTIFY | P_INDICATE):
                    h += 1
                for d in (ch[2] if len(ch) > 2 else ()):
                    hs.append(h)
                    self.server[h] = b""
                    self.server_buf[h] = SERVER_BUF
                    h += 1
            out.append(tuple(hs))
        return tuple(out)

    def gatts_read(self, vh):
        if vh not in getattr(self, "server", {}):
            raise OSError(EINVAL)
        return self.server[vh]

    def gatts_write(self, vh, data, send_update=False):
        if vh not in getattr(self, "server", {}):
            raise OSError(EINVAL)
        self.server[vh] = bytes(data)

    def gatts_set_buffer(self, vh, size, append=False):
        if vh not in getattr(self, "server", {}):
            raise OSError(EINVAL)
        self.server_buf[vh] = size

    def _server_send(self, h, vh, data, kind):
        link = self.links.get(h)
        if link is None or not link.incoming:
            raise OSError(ENOTCONN)
        if getattr(self, "congested", False):
            raise OSError(ENOMEM)
        if data is None:
            data = self.server.get(vh, b"")
        data = bytes(data)[:link.mtu - 3]
        self.server_tx.append((h, vh, data, kind))
        hook = getattr(link.per, "on_server_value", None)
        if hook is not None:
            self._later(ATT_DELAY_S, lambda: hook(link, vh, data, kind))
        if kind == "i":
            self._later(ATT_DELAY_S * 2, lambda: self._emit(_IRQ_GATTS_INDICATE_DONE, (h, vh, 0)))

    def gatts_notify(self, h, vh, data=None):
        if not hasattr(self, "server_tx"):
            self.server_tx = []
        self._server_send(h, vh, data, "n")

    def gatts_indicate(self, h, vh, data=None):
        if not hasattr(self, "server_tx"):
            self.server_tx = []
        self._server_send(h, vh, data, "i")

    def peer_write(self, link, vh, data):
        """A connected central (the phone) writes our characteristic: the value
        is cut to its buffer (MicroPython's default 20 bytes unless
        gatts_set_buffer) and _IRQ_GATTS_WRITE follows."""
        if vh not in getattr(self, "server", {}):
            return ATT_INVALID_HANDLE
        f = self.server_flags.get(vh, 0)
        if f & 0x1000 and not link.encrypted:          # FLAG_WRITE_ENCRYPTED
            return ATT_INSUFFICIENT_ENC
        self.server[vh] = bytes(data)[:self.server_buf.get(vh, SERVER_BUF)]
        self._emit(_IRQ_GATTS_WRITE, (link.handle, vh))
        return 0

    def gap_advertise(self, interval_us, adv_data=None, resp_data=None, connectable=True):
        if interval_us is None:
            self.advertising = None
            return
        if self.adv_errors > 0:
            self.adv_errors -= 1
            raise OSError(self.adv_errno)
        if connectable and len(self.links) >= self.max_connections:
            raise OSError(ENOMEM)        # NimBLE: no connection left for a central
        self.advertising = (interval_us, adv_data, resp_data, connectable)
        self._last_adv = self.advertising
        self.adverts_started += 1
        for p in self.peripherals:
            f = getattr(p, "on_advertising", None)
            if f is not None:
                f(self)

    def accept(self, per, itvl=24, misreport=False):
        """A central (the phone) connects to us; needs connectable advertising,
        which stops (as NimBLE's legacy advertising does). Returns the Link.
        misreport: the link comes up but the host hears what MicroPython
        reports for a connect event with an error status (a CENTRAL_DISCONNECT
        with address type 0xFF), as when ESP-IDF's NimBLE posts the connect
        after a failed remote-features read."""
        if self.advertising is None or not self.advertising[3] or not self._active:
            return None
        if len(self.links) >= self.max_connections:
            return None
        self.advertising = None
        h = self._new_handle()
        link = Link(self, h, per)
        link.itvl = itvl
        link.incoming = True
        self.links[h] = link
        per.link = link
        per.connects += 1
        per.connected(link)
        if misreport:
            self._emit(_IRQ_CENTRAL_DISCONNECT, (h, 0xFF, b"\x00" * 6))
        else:
            self._emit(_IRQ_CENTRAL_CONNECT, (h, per.addr_type, per.addr))
            self._emit(_IRQ_CONNECTION_UPDATE, (h, itvl, 0, 400, 0))
        link.task = self._spawn(self._link_run(link))
        return link

    # ---- stack faults seen on NimBLE (tests) --------------------------------------

    def lose(self, h, readvertise=False):
        """The stack ends a link without telling the host: ESP-IDF's NimBLE
        connection re-attempt path deletes a peripheral-role link that failed
        with 0x3E and posts no disconnect; with readvertise it restarts the
        last advertising itself, with empty advertising data (it re-applies
        fields MicroPython never set)."""
        link = self.links.pop(h, None)
        if link is None:
            return False
        link.alive = False
        p = link.per
        p.link = None
        p.disconnected()
        if link.task is not None:
            link.task.cancel()
        if readvertise and self._last_adv is not None:
            a = self._last_adv
            self.advertising = (a[0], b"", a[2], a[3])
            for x in self.peripherals:
                f = getattr(x, "on_advertising", None)
                if f is not None:
                    f(self)
        return True

    def stop_advertising_silently(self):
        """Advertising ends with no event to the host (a host reset, or a
        connection the host never handled; MicroPython drops ADV_COMPLETE)."""
        self.advertising = None

    # ---- simulator controls ---------------------------------------------------

    def drop(self, kind, dropped=True):
        n = 0
        for p in self.peripherals:
            if p.kind == kind or kind == "all":
                p.dropped = dropped
                n += 1
        return n

    def status(self):
        out = []
        for p in self.peripherals:
            out.append({"kind": p.kind, "name": p.name, "addr": advmod.addr_str(p.addr),
                        "connected": p.link is not None, "dropped": p.dropped,
                        "connects": p.connects})
        return {"peripherals": out, "links": len(self.links), "scanning": self._scan_task is not None,
                "notifications": self.notifications, "scan_on_s": round(self.scan_on_s, 1),
                "scan_rx_s": round(self.scan_rx_s, 1), "conn_events": int(self.conn_events),
                "intervals_ms": [l.itvl * 1.25 for l in self.links.values()]}


def default_peripherals(source=None, kinds=("hr", "power", "csc")):
    out = []
    for k in kinds:
        if k == "hr":
            p = HrStrap()
        elif k == "power":
            p = PowerMeter()
        elif k == "csc":
            p = CscSensor()
        else:
            continue
        p.source = source
        out.append(p)
    return out


def attach(simulator, kinds=("hr", "power", "csc")):
    """Add emulated sensors driven by the tape to a sim.world.Simulator's BLE
    radio (the one under hal.ble, sim.hal_sim.SimHal.radio()); kinds already
    there are not added twice. Sets and returns simulator.ble_radio.
    sim.world.Simulator calls this itself (ble_sensors=...)."""
    radio = simulator.hal.radio()
    want = []
    have = [p.kind for p in radio.peripherals]
    for k in kinds:
        if k not in have and k not in want:
            want.append(k)
    for p in default_peripherals(simulator.player.sample, want):
        radio.add(p)
    simulator.ble_radio = radio
    return radio
