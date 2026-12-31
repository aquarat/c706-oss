# SPDX-License-Identifier: GPL-3.0-or-later
"""The link protocol over BLE GATT (docs/design/link-protocol.md, 1.1), on the
peripheral layer c706.ble.peripheral (docs/design/ble.md, "Peripheral role").

    g = setup(app)          before peripheral.start(), i.e. in
                            c706.main.register_phone_services() ahead of
                            c706.phone.link.setup(); keeps app.link_gatt

One session per phone connection. Writes to `ctrl` / `bulk` arrive in the
peripheral's pump task and go to the session's inbox; one task per
connection handles them in order. A notification refused for lack of
buffers (NimBLE ENOMEM: notify() returns False while the link is up) is
retried every RETRY_MS for up to RETRY_FOR_MS. The `status` characteristic's
value is the status map, refreshed at every event and every STATUS_S.
Upload chunks on `bulk` are paced by the device's acks (route.put's window);
a client that ignores them finds `bulk` frames past INBOX_MAX dropped, which
its upload then sees as a gap.
"""

import asyncio

from c706.link import cbor
from c706.link import frames as F

FLAG_READ = 0x0002
FLAG_WRITE_NO_RESPONSE = 0x0004
FLAG_WRITE = 0x0008
FLAG_NOTIFY = 0x0010
FLAG_READ_ENCRYPTED = 0x0200
FLAG_WRITE_ENCRYPTED = 0x1000

CTRL_FLAGS = FLAG_WRITE | FLAG_WRITE_NO_RESPONSE | FLAG_NOTIFY | FLAG_WRITE_ENCRYPTED
BULK_FLAGS = FLAG_WRITE_NO_RESPONSE | FLAG_NOTIFY | FLAG_WRITE_ENCRYPTED
STATUS_FLAGS = FLAG_READ | FLAG_NOTIFY | FLAG_READ_ENCRYPTED
CHARS = ((F.CTRL_UUID, CTRL_FLAGS, F.BLE_MAX_FRAME),
         (F.BULK_UUID, BULK_FLAGS, F.BLE_MAX_FRAME),
         (F.STATUS_UUID, STATUS_FLAGS, 128))

RETRY_MS = 5
INBOX_MAX = 64           # queued frames per connection before bulk frames are dropped
RETRY_FOR_MS = 2000
STATUS_S = 30


class BleTransport:
    kind = "ble"

    def __init__(self, gatt, conn, encrypted, bonded):
        self.g = gatt
        self.conn = conn
        self.secure = bool(encrypted)
        self.bonded = bool(bonded)
        self.retries = 0

    @property
    def max_frame(self):
        m = self.g.per.mtu(self.conn) - 3
        return m if m < F.BLE_MAX_FRAME else F.BLE_MAX_FRAME

    async def send(self, chan, data):
        g = self.g
        h = g.handles[chan - 1]
        waited = 0
        while True:
            if g.per.connection(self.conn) is None:
                return False
            try:
                if g.per.notify(self.conn, h, data):
                    return True
            except ValueError:
                return False          # larger than the MTU: a bug or an MTU drop
            if waited >= RETRY_FOR_MS:
                return False
            self.retries += 1
            await asyncio.sleep(RETRY_MS / 1000)
            waited += RETRY_MS


class _Link:
    def __init__(self, gatt, conn, encrypted, bonded):
        self.t = BleTransport(gatt, conn, encrypted, bonded)
        self.s = gatt.engine.session(self.t)
        self.inbox = []
        self.dropped = 0
        self.ev = asyncio.Event()
        self.task = asyncio.create_task(self.run())

    def feed(self, chan, data):
        if chan == F.CH_BULK and len(self.inbox) >= INBOX_MAX:
            self.dropped += 1
            return
        self.inbox.append((chan, data))
        self.ev.set()

    async def run(self):
        while True:
            while not self.inbox:
                self.ev.clear()
                await self.ev.wait()
            chan, data = self.inbox.pop(0)
            await self.s.handle(chan, data)

    def close(self):
        self.s.close()
        self.task.cancel()


class LinkGatt:
    def __init__(self, engine, per):
        self.engine = engine
        self.per = per
        self.handles = tuple(per.register(F.SERVICE_UUID, CHARS))
        self.links = {}
        per.on_write(self.handles[0], self._on_ctrl)
        per.on_write(self.handles[1], self._on_bulk)
        per.add_listener(self)
        prev = getattr(engine, "on_event", None)

        def on_event(evt):
            self.refresh()
            if prev is not None:
                prev(evt)
        engine.on_event = on_event

    # ---- peripheral listener ------------------------------------------------

    def on_connect(self, conn, encrypted, bonded):
        old = self.links.pop(conn, None)
        if old is not None:
            old.close()
        try:
            self.links[conn] = _Link(self, conn, encrypted, bonded)
        except RuntimeError:          # no running loop (tests without one)
            pass
        self.refresh()

    def on_encrypted(self, conn, bonded):
        ln = self.links.get(conn)
        if ln is not None:
            ln.t.secure = True
            ln.t.bonded = bool(bonded)

    def on_disconnect(self, conn):
        ln = self.links.pop(conn, None)
        if ln is not None:
            ln.close()

    # ---- writes ---------------------------------------------------------------

    def _link(self, conn):
        ln = self.links.get(conn)
        if ln is None:
            c = self.per.connection(conn)
            if c is None:
                return None
            enc = c.get("encrypted") if isinstance(c, dict) else getattr(c, "encrypted", False)
            bon = c.get("bonded") if isinstance(c, dict) else getattr(c, "bonded", False)
            self.on_connect(conn, enc, bon)
            ln = self.links.get(conn)
        return ln

    def _on_ctrl(self, conn, data):
        ln = self._link(conn)
        if ln is not None:
            ln.feed(F.CH_CTRL, bytes(data))

    def _on_bulk(self, conn, data):
        ln = self._link(conn)
        if ln is not None:
            ln.feed(F.CH_BULK, bytes(data))

    # ---- status value ---------------------------------------------------------

    def refresh(self):
        try:
            self.per.write(self.handles[2], cbor.encode(self.engine.status()))
        except (OSError, AttributeError, ValueError):
            pass

    async def status_task(self):
        while True:
            self.refresh()
            await asyncio.sleep(STATUS_S)


def setup(app, per=None, dev_key=False):
    """Register the link service on the peripheral and keep app.link_gatt."""
    from c706.link.device import engine_for
    if per is None:
        from c706.ble import peripheral as P
        per = P.get()
    g = LinkGatt(engine_for(app, dev_key), per)
    try:
        app.link_gatt = g
    except AttributeError:
        pass
    return g
