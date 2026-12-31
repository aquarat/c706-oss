# SPDX-License-Identifier: GPL-3.0-or-later
"""The phone link: advertising, pairing, bonds, AMS media and the track
popup on hal.ble's peripheral role. docs/design/ble.md ("Peripheral role",
"Bonding") and docs/design/media.md.

    tasks = link.setup(app, hal)    from c706.main.register_phone_services(),
                                    before the sensor task; sets app.phone and
                                    app.media (AmsMedia); returns coroutines
    app.phone.pair_start() / pair_cancel()      the "Pair phone" window
    app.phone.forget()                          drop every phone bond
    app.phone.state()  'off' | 'idle' | 'pairing' | 'waiting' | 'connecting' | 'connected'
    app.phone.rows() -> [(label, text)]         for the menu and the status page

Pairing (decision 261228-133017-31): LE Secure Connections, bonding, MITM with
the C706 as DisplayOnly: the iPhone asks for the six digits the C706 shows.
New bonds are accepted only while the "Pair phone" window is open; a
pairing request outside it is refused (no passkey is given) and the link
dropped, with a banner that says where to start pairing.

Advertising: none without a bond (nothing to reconnect to); while pairing,
fast (20 ms) with the ANCS / AMS solicitations and the companion service
in turn; with a bonded phone and no link, fast for 30 s after start or a
lost link, then 417.5 ms (Apple's recommended steps) until it reconnects.
NimBLE stops advertising when the phone connects.

Recovery (docs/design/ble.md "Phone link recovery", decision
261229-150311-63): advertising is issued again every ADV_REFRESH_MS while it
is wanted, because NimBLE can stop it without telling us (a connection that
ended before we saw it, a host reset; MicroPython drops ADV_COMPLETE). Every
CHECK_MS the link is checked against the stack: a phone link that ended
without its disconnect event, is no longer in hal.ble's table, or is gone
from the stack (Central.audit probes) is cleared and advertising resumes;
a second central is refused only after a probe shows the first is still
there. Every connect, disconnect (with who ended it), advertising change
and failure is logged.
"""

import asyncio

from c706 import compat
from c706.ble import central as C
from c706.ble import peripheral as P
from c706.ble import adv as advmod
from c706.ble.bonds import BondStore, open_kv
from c706.logfold import Fold

NAME = "C706"
PAIR_WINDOW_MS = 120000
ADV_FAST_US = 20000
ADV_SLOW_US = 417500
FAST_MS = 30000
FACE_MS = 2000
ADV_REFRESH_MS = 10000           # gap_advertise again this often while advertising is wanted
ADV_RETRY_MS = 1000              # after a failed gap_advertise
CHECK_MS = 2000                  # link consistency check
ENC_GRACE_MS = 5000              # beyond the session's own encryption timeout
ORPHAN_MS = 10000                # an incoming link nobody took is dropped after this
TICK_S = 0.1
SECURE_DELAY_S = 0.3             # after connect, before the security request
PAIR_TIMEOUT_MS = 60000          # typing six digits on the phone
RESUME_TIMEOUT_MS = 10000        # a bonded phone restoring encryption
FOLD_FREE = 4                    # link lines of one kind logged per hour before they are counted
FOLD_KEYS = 24
GAP_SERVICE = 0x1800
GAP_NAME = 0x2A00


class PhoneLink:
    def __init__(self, app, ble, per, store, media, clock=None, log=None):
        self.app = app
        self.ble = ble
        self.per = per
        self.store = store
        self.media = media
        self.clock = clock
        self.log = log
        self.conn = None              # Connection of the phone link
        self.pairing_until = None     # ticks when the pairing window closes
        self.passkey = None
        self.pair_result = None       # None | 'ok' | 'failed' | 'cancelled' | 'timeout'
        self.fast_until = None
        self._face = 0
        self._face_t = 0
        self._adv_key = None
        self._adv_t = 0               # ticks of the last successful gap_advertise
        self._adv_retry = None        # no new attempt before these ticks (after a failure)
        self._adv_kind = None         # what the log last said about advertising
        self._check_t = 0
        self._session_task = None
        self.recoveries = 0           # links cleared by the consistency check
        self.disconnects = 0
        self.refused = 0
        self.sessions = 0
        self.sc_sent = 0
        self.last_error = None
        self.nowplaying = None
        self.listeners = []           # objects with on_pair_event(kind) (the pairing screen)
        # more GATT clients of the phone on the same encrypted link (ANCS later):
        # objects with async attach(conn) and detach(), run after the media client
        self.clients = []
        self._tasks = []
        self.enabled = True
        # a phone that comes and goes writes the same three lines each time:
        # the first FOLD_FREE of a kind in an hour are logged, the rest are
        # counted and summed up in the next one (decision 261230-182600-166).
        # A link that differs (not bonded, not encrypted, another reason for
        # its end) is another kind and is logged.
        self._fold = Fold(self._log, self._ticks, free=FOLD_FREE)

    # ---- helpers ---------------------------------------------------------------

    def _ticks(self):
        return self.clock.ticks_ms() if self.clock is not None else compat.ticks_ms()

    def _log(self, msg):
        if self.log is not None:
            self.log("phone: " + msg)

    def _spawn(self, coro):
        t = asyncio.create_task(coro)
        self._tasks = [x for x in self._tasks if not x.done()]
        self._tasks.append(t)
        return t

    def _event(self, kind):
        for o in list(self.listeners):
            f = getattr(o, "on_pair_event", None)
            if f is not None:
                f(kind)

    def bonded(self):
        return bool(self.store.phones) or bool(self.store.peer_addrs())

    def pairing(self):
        if self.pairing_until is None:
            return False
        return compat.ticks_diff(self.pairing_until, self._ticks()) > 0

    def state(self):
        if not self.enabled:
            return "off"
        c = self.conn
        if c is not None and c.connected:
            return "connected" if self.media.state.connected or c.encrypted else "connecting"
        if self.pairing():
            return "pairing"
        if self.bonded():
            return "waiting"
        return "idle"

    # ---- peripheral listener -------------------------------------------------------

    def _adv_stopped(self):
        """NimBLE stopped advertising (a central connected)."""
        self.per.adv = None
        self._adv_key = None
        self._adv_kind = None

    def on_connect(self, h, encrypted, bonded):
        self._adv_stopped()           # whatever happens next, the stack stopped advertising
        c = self.per.connection(h)
        if c is None:
            # connected and gone again before the pump got to it
            self._log("connection h%d ended before it was set up" % h)
            return
        old = self.conn
        if old is not None and old.connected and old is not c:
            probe = getattr(self.ble, "probe", None)
            alive = probe(old) if probe is not None else None
            if alive is False:
                # the stack lost the old link without telling us: take the new one
                self.recoveries += 1
                self._log("link h%d was gone from the stack; taking h%d" % (old.handle, h))
                drop = getattr(self.ble, "drop_ghost", None)
                if drop is not None:
                    drop(old, "gone from the stack (a new connection came)")
                self.on_disconnect(old.handle)
            else:
                # one phone link at a time
                self._log("second central h%d %s refused (link h%d up %d s)"
                          % (h, c.key, old.handle, _up_s(old)))
                self._spawn(c.disconnect(why="second central"))
                return
        self.conn = c
        self.sessions += 1
        self._fold_line("up%d%d" % (bool(bonded), bool(encrypted)),
                        "connected h%d %s (bonded %s, encrypted %s)" % (h, c.key, bonded, encrypted))
        self._session_task = self._spawn(self._session(c, bonded))

    def on_encrypted(self, h, bonded):
        c = self.conn
        if c is None or c.handle != h:
            return
        if bonded:
            new = self.store.phone(c.key) is None
            self.store.add_phone(c.key)
            if self.pairing() and (new or self.passkey is not None):
                self.pairing_until = None
                self.passkey = None
                self.pair_result = "ok"
                self._event("paired")
                self._note("Phone paired", "Media controls are on")

    def on_disconnect(self, h):
        c = self.conn
        if c is None or c.handle != h:
            return
        self.conn = None
        self.disconnects += 1
        self.media.detach()
        for cl in list(self.clients):
            cl.detach()
        self.fast_until = compat.ticks_add(self._ticks(), FAST_MS)
        self._adv_key = None
        if self.passkey is not None:
            self.passkey = None
            self._event("failed")
        f = getattr(c, "describe_down", None)
        why = f() if f is not None else "?"
        enc = bool(getattr(c, "encrypted", False))
        self._fold_line("down%d%s" % (enc, why),
                        "disconnected h%d after %d s (%s; encrypted %s)" % (h, _up_s(c), why, enc))

    # ---- the session on one link ---------------------------------------------------

    async def _session(self, c, bonded):
        await asyncio.sleep(SECURE_DELAY_S)
        if not c.connected:
            return
        if not c.encrypted:
            t = PAIR_TIMEOUT_MS if self.pairing() else RESUME_TIMEOUT_MS
            try:
                ok = await c.pair(timeout_ms=t)
            except OSError as e:
                self._log("security request: %r" % (e,))
                ok = False
            if not ok:
                if c.connected:
                    why = "not encrypted after %d s" % (t // 1000)
                    self._log(why + "; disconnecting")
                    await c.disconnect(why=why)
                return
        if c.mtu <= C.DEFAULT_MTU:
            await asyncio.sleep(1.0)          # iOS exchanges the MTU itself, usually at once
            if c.connected and c.mtu <= C.DEFAULT_MTU:
                try:
                    await c.exchange_mtu()
                except OSError:
                    pass
        if not c.connected:
            return
        self._service_changed(c)
        p = self.store.phone(c.key)
        if p is not None and not p.get("name"):
            name = await self._read_name(c)
            if name:
                self.store.add_phone(c.key, name)
        if c.connected:
            await self.media.attach(c)
        for cl in list(self.clients):
            if not c.connected:
                break
            try:
                await cl.attach(c)
            except OSError as e:
                self._log("client %s: %r" % (type(cl).__name__, e))

    def _service_changed(self, c):
        if c.key in self.store.sc_pending:
            if self.per.service_changed(c.handle):
                self.store.sc_pending.remove(c.key)
                self.store.dirty = True
                self.sc_sent += 1
                self._log("service changed sent")

    async def _read_name(self, c):
        try:
            svcs = await c.services(GAP_SERVICE)
            if not svcs:
                return None
            chars = await c.characteristics(svcs[0], GAP_NAME)
            if not chars:
                return None
            data = await c.read(chars[0])
        except OSError:
            return None
        from c706.phone.ams import decode_text
        return decode_text(data)[:32]

    # ---- pairing --------------------------------------------------------------------

    def passkey_action(self, conn, action, passkey):
        """Central.passkey_handler: the value for gap_passkey, or None."""
        if conn.role != "peripheral":
            return 1 if action == C.PASSKEY_NUMCMP else None
        if not self.pairing():
            self.refused += 1
            self._log("pairing refused (window closed)")
            self._note("Phone pairing refused", "Start it with Menu > Phone > Pair phone")
            self._spawn(conn.disconnect(why="pairing outside the pairing window"))
            return None
        if action == C.PASSKEY_DISPLAY:
            self.passkey = _random_passkey()
            self._event("passkey")
            return self.passkey
        if action == C.PASSKEY_NUMCMP:
            return 1
        return None

    def pair_start(self):
        """Open the pairing window (advertise, accept one new bond)."""
        self.pairing_until = compat.ticks_add(self._ticks(), PAIR_WINDOW_MS)
        self.passkey = None
        self.pair_result = None
        self._adv_key = None
        self.ble.start()
        self._event("open")
        return True

    def pair_cancel(self, result="cancelled"):
        if self.pairing_until is None:
            return
        self.pairing_until = None
        self.passkey = None
        self.pair_result = result
        self._adv_key = None
        self._event(result)

    def pair_seconds_left(self):
        if self.pairing_until is None:
            return 0
        d = compat.ticks_diff(self.pairing_until, self._ticks())
        return d // 1000 if d > 0 else 0

    # ---- forget -----------------------------------------------------------------

    def sensor_addrs(self):
        out = []
        sm = getattr(self.app, "sensors", None)
        for s in getattr(sm, "ble_sensors", ()) or ():
            a = getattr(s, "addr", None)
            if a:
                out.append(advmod.addr_str(a) if not isinstance(a, str) else a)
        return out

    def forget(self):
        n = self.store.forget_phones(keep=self.sensor_addrs())
        self.store.save()
        self.pair_cancel()
        c = self.conn
        if c is not None and c.connected:
            self._spawn(c.disconnect(why="phones forgotten"))
        self.fast_until = None
        self._adv_key = None
        self._log("forgot phones (%d keys)" % n)
        return n

    # ---- advertising ---------------------------------------------------------------

    def _want_adv(self, now):
        """(interval_us, faces) or None."""
        if not self.enabled:
            return None
        c = self.conn
        if c is not None and c.connected:
            return None
        app_svc = self.per.app_service()
        if self.pairing():
            return (ADV_FAST_US, P.adv_faces(NAME, app_svc, True))
        if not self.bonded():
            return None
        fast = self.fast_until is not None and compat.ticks_diff(self.fast_until, now) > 0
        return (ADV_FAST_US if fast else ADV_SLOW_US, P.adv_faces(NAME, app_svc, False))

    def _adv_log(self, kind, why=None):
        if kind != self._adv_kind:
            self._adv_kind = kind
            if kind is None:
                self._fold_line("adv-%s" % why, "advertising off (%s)" % why)
            else:
                self._fold_line("adv+%s" % kind, "advertising %s" % kind)

    def _fold_line(self, key, text):
        fold = self._fold
        if len(fold._k) > FOLD_KEYS:
            fold.reset_all()          # many different reasons: start again
        fold.line(key, text)

    def _why_quiet(self):
        if not self.enabled:
            return "phone link off"
        c = self.conn
        if c is not None and c.connected:
            return "phone connected"
        return "no bonded phone"

    def tick(self, now=None):
        if now is None:
            now = self._ticks()
        if self.pairing_until is not None and not self.pairing():
            self.pair_cancel("timeout")
        if compat.ticks_diff(now, self._check_t) >= CHECK_MS:
            self._check_t = now
            self.check()
        want = self._want_adv(now)
        if want is None:
            if self.per.adv is not None:
                self.per.stop_advertising()
                self._adv_log(None, self._why_quiet())
            self._adv_key = None
            return
        itvl, faces = want
        if self._adv_key is None or self._adv_key[0] != itvl or self._adv_key[2] != len(faces):
            self._face = 0               # a new kind of advertising starts at its first face
            self._face_t = now
        elif len(faces) > 1 and compat.ticks_diff(now, self._face_t) >= FACE_MS:
            self._face = (self._face + 1) % len(faces)
            self._face_t = now
        i = self._face % len(faces)
        key = (itvl, i, len(faces))
        if (key != self._adv_key or self.per.adv is None
                or compat.ticks_diff(now, self._adv_t) >= ADV_REFRESH_MS):
            if self._adv_retry is not None and compat.ticks_diff(now, self._adv_retry) < 0:
                return
            adv, rsp = faces[i]
            if self.per.advertise(itvl, adv, rsp):
                self._adv_key = key
                self._adv_t = now
                self._adv_retry = None
                self._adv_log("for pairing" if self.pairing() else
                              ("fast" if itvl == ADV_FAST_US else "slow"))
            else:
                self._adv_retry = compat.ticks_add(now, ADV_RETRY_MS)

    def check(self):
        """The phone link against the stack (every CHECK_MS): clears a link
        whose disconnect never reached us, drops one the stack no longer has
        (Central.audit probes every link) or that never got encrypted, and
        drops incoming links nobody took. Returns what it did (tests)."""
        did = []
        ble = self.ble
        conns = getattr(ble, "conns", None)
        c = self.conn
        if c is not None:
            if not c.connected:
                self.recoveries += 1
                self._log("link h%d ended without a disconnect event; clearing" % c.handle)
                self.on_disconnect(c.handle)
                did.append("ended")
            elif conns is not None and conns.get(c.handle) is not c:
                self.recoveries += 1
                self._log("link h%d is not in the connection table; clearing" % c.handle)
                if getattr(c, "down", 1) is None:
                    c.down = "not in the connection table"
                lost = getattr(c, "_lost", None)
                if lost is not None:
                    lost()
                else:
                    c.connected = False
                self.on_disconnect(c.handle)
                did.append("missing")
            elif not c.encrypted:
                limit = (PAIR_TIMEOUT_MS if self.pairing() else RESUME_TIMEOUT_MS) + ENC_GRACE_MS
                t = self._session_task
                if _up_ms(c) > limit and (t is None or t.done()) and c.closing is None:
                    self._log("link h%d not encrypted after %d s; disconnecting"
                              % (c.handle, _up_s(c)))
                    self._spawn(c.disconnect(why="not encrypted (check)"))
                    did.append("unencrypted")
        if conns is not None:
            for x in list(conns.values()):
                if (getattr(x, "role", None) == "peripheral" and x is not self.conn and x.connected
                        and x.closing is None and _up_ms(x) > ORPHAN_MS):
                    self._log("incoming link h%d %s is not the phone link; disconnecting"
                              % (x.handle, x.key))
                    self._spawn(x.disconnect(why="incoming link not taken"))
                    did.append("orphan")
        audit = getattr(ble, "audit", None)
        if audit is not None:
            # every link against the stack; what it drops ends the usual way
            try:
                if audit():
                    did.append("audit")
            except Exception as e:      # noqa: BLE001
                self._log("audit: %r" % (e,))
        return did

    def stats(self):
        per = self.per
        return {"sessions": self.sessions, "disconnects": self.disconnects,
                "recoveries": self.recoveries, "refused": self.refused,
                "adv_starts": getattr(per, "adv_starts", 0),
                "adv_failures": getattr(per, "adv_failures", 0),
                "ghosts": getattr(self.ble, "ghosts", 0)}

    async def run(self):
        app = self.app
        while not getattr(app, "powered_off", False):
            try:
                self.tick()
                if self.nowplaying is not None:
                    self.nowplaying.poll()
            except Exception as e:     # noqa: BLE001 - the link must keep running
                self.last_error = repr(e)
                self._log("tick: %r" % (e,))
            await asyncio.sleep(TICK_S)
        self.per.stop_advertising()

    # ---- UI ----------------------------------------------------------------------

    def _note(self, title, text):
        try:
            self.app.notify(title, text, timeout_ms=5000)
        except Exception:      # noqa: BLE001
            pass

    def phone_name(self):
        for p in self.store.phones:
            if p.get("name"):
                return p["name"]
        return "iPhone" if self.bonded() else ""

    def rows(self):
        st = self.state()
        text = {"off": "Off", "idle": "Not paired", "pairing": "Pairing",
                "waiting": "Not connected", "connecting": "Connecting",
                "connected": "Connected"}[st]
        out = [("Phone", text)]
        if self.bonded():
            out.append(("Paired", self.phone_name()))
        m = self.media.state
        if st == "connected":
            out.append(("Media", m.player or ("Playing" if m.playing else (m.status or "Ready"))))
        return out


def _up_ms(c):
    t = getattr(c, "up_ms", None)
    return compat.ticks_diff(compat.ticks_ms(), t) if t is not None else 0


def _up_s(c):
    return _up_ms(c) // 1000


def _random_passkey():
    try:
        import os
        b = os.urandom(4)
        n = b[0] | (b[1] << 8) | (b[2] << 16) | (b[3] << 24)
    except (ImportError, AttributeError, NotImplementedError):
        n = compat.ticks_ms() * 7919
    return n % 1000000


def setup(app, hal):
    """Bring the phone link up on hal.ble (see the module doc)."""
    ble = getattr(hal, "ble", None)
    if ble is None:
        return []
    log = getattr(hal, "log", None)
    clock = getattr(hal, "clock", None)
    # bond keys in internal flash, migrated once from the eMMC store
    old = ble.secrets
    store = BondStore(open_kv(hal, log))
    if not isinstance(old, BondStore):
        store.migrate_from(old)
        ble.secrets = store
    else:
        store = old
    ble.configure_security(bond=True, le_secure=True, mitm=True, io=C.IO_DISPLAY_ONLY)
    try:
        ble.radio.config(gap_name=NAME)
    except (OSError, ValueError, TypeError, AttributeError):
        pass
    per = P.get()
    if getattr(per, "log", None) is None:
        per.log = log
    try:
        per.start(ble)
    except OSError as e:
        if log is not None:
            log("phone: service registration failed: %r" % (e,))
    sig = per.signature()
    if store.gatt != sig:
        if store.gatt is not None:
            # the table changed since the phones bonded: tell each of them once
            for a in store.peer_addrs():
                if a not in store.sc_pending:
                    store.sc_pending.append(a)
        store.gatt = sig
        store.dirty = True
    ble.reserve = 1                   # the sensor manager leaves a link for the phone
    from c706.phone.ams import AmsMedia
    ticks = clock.ticks_ms if clock is not None else None
    media = AmsMedia(ticks=ticks, log=log)
    link = PhoneLink(app, ble, per, store, media, clock=clock, log=log)
    per.add_listener(link)
    ble.passkey_handler = link.passkey_action
    app.media = media
    app.phone = link
    try:
        from c706.ui.nowplaying import NowPlaying
        link.nowplaying = NowPlaying(app)
    except ImportError:
        pass
    if store.dirty:
        store.save()
    ble.start()
    return [link.run()]
