# SPDX-License-Identifier: GPL-3.0-or-later
"""Emulated iPhone for the phone link: connects to the C706 as a BLE
central, pairs (LE Secure Connections, passkey typed by an emulated user,
bonding) and serves Apple Media Service with a playlist, at the byte level
of Apple's AMS specification. It also acts as the companion app's GATT
client of our own services (write, receive notifications).

    phone = FakePhone(playlist=None, addr=...)
    phone_emu.attach(simulator, bonded=True)   add it to a sim.world.Simulator
    phone.connect()            connect now if the C706 advertises (else when it does)
    phone.auto_connect = True  reconnect whenever the C706 advertises (iOS does
                               this for bonded accessories)
    phone.typed = None | int   the passkey the emulated user types; None:
                               the one shown (phone.shown_passkey), which the
                               C706 handed to the stack with gap_passkey
    phone.next() / prev() / play_pause() / set_track(i)   what the rider does
                               on the phone (notifications follow)
    phone.write(handle, data)  app-side write to one of our characteristics
    phone.rx [(handle, bytes, kind)]  our notifications / indications

Pairing as NimBLE and iOS do it: the C706's security request (gap_pair) makes
the phone either restore encryption with its keys (the C706's stack asks for
its own copy through _IRQ_GET_SECRET; missing there: a new pairing, as
NimBLE's repeat-pairing path does) or start pairing: _IRQ_PASSKEY_ACTION
(display), gap_passkey with the six digits, the user types them, then
_IRQ_SET_SECRET (peer and our keys) and _IRQ_ENCRYPTION_UPDATE. A wrong
passkey fails the pairing (encryption update with encrypted 0).

The AMS characteristics need an encrypted link (ATT error 0x0F before).
Entity Update values are cut to MTU - 6 bytes with the Truncated flag, and
the whole value is readable through Entity Attribute (up to MTU - 1).
"""

import asyncio

from sim import ble_emu

AMS = "89d3502b-0f36-433a-8ef4-c502ad55f8dc"
RC = "9b3c81d8-57b1-4a8a-b8df-0e56f7ca51c2"
EU = "2f7cabce-808d-411f-9a0c-bb92ba96c102"
EA = "c6b2f38c-23ab-46d8-a6ab-a3a870bbd5d7"

PLAYLIST = (
    ("Holocene", "Bon Iver", "Bon Iver, Bon Iver", 337.0),
    ("Hoppípolla", "Sigur Rós", "Takk...", 268.0),
    ("Midnight City", "M83", "Hurry Up, We're Dreaming", 243.0),
    ("Teardrop", "Massive Attack", "Mezzanine", 330.0),
    ("Svefn-g-englar (a very long title that the notification cuts off)",
     "Sigur Rós", "Ágætis byrjun", 604.0),
)

PASSKEY_DISPLAY = 3
SEC_KEY_LEN = 80        # sizeof(struct ble_store_value_sec), close enough


class FakePhone(ble_emu.Peripheral):
    kind = "phone"
    advertises = False

    def __init__(self, playlist=PLAYLIST, addr="c7:06:ff:00:00:01", name="iPhone", mtu=185):
        self.rc = ble_emu.Char(RC, ble_emu.P_WRITE | ble_emu.P_NOTIFY, b"", self._rc_write)
        self.eu = ble_emu.Char(EU, ble_emu.P_WRITE | ble_emu.P_NOTIFY, b"", self._eu_write)
        self.ea = ble_emu.Char(EA, ble_emu.P_WRITE | ble_emu.P_READ, b"", self._ea_write)
        self.ea.on_read = self._ea_read
        for c in (self.rc, self.eu, self.ea):
            c.secure = True
        gap = ble_emu.Service(0x1800, [ble_emu.Char(0x2A00, ble_emu.P_READ, name.encode())])
        svcs = [gap, ble_emu.Service(AMS, [self.rc, self.eu, self.ea])]
        ble_emu.Peripheral.__init__(self, name, addr, svcs, addr_type=0, rssi=-50, mtu=mtu)
        self.playlist = list(playlist)
        self.index = 0
        self.playing = True
        self.elapsed = 0.0
        self.volume = 0.5
        self.rate = 1.0
        self.radio = None
        self.auto_connect = True
        self.want_pair = False       # connect while the C706 advertises for pairing
        self.bond = None            # our copy of the keys (the C706's address) or None
        self.typed = None
        self.shown_passkey = None
        self.pairings = 0
        self.failed_pairings = 0
        self.restores = 0
        self.eu_track = ()           # registered attribute ids
        self.eu_player = ()
        self.ea_sel = None
        self.rx = []
        self.commands = []           # RemoteCommandIDs received
        self.track_s = None          # auto-advance after this many seconds (demo); None: duration
        self._t_track = 0.0
        self.link_t = 0.0

    # ---- radio side -------------------------------------------------------

    @property
    def dropped(self):
        return self._dropped

    @dropped.setter
    def dropped(self, v):
        self._dropped = bool(v)
        if not v and getattr(self, "radio", None) is not None:
            self.radio._later(0.5, self._maybe_connect)

    def on_advertising(self, radio):
        """The C706 started (or changed) advertising: iOS reconnects a bonded
        accessory within a moment."""
        radio._later(0.3, self._maybe_connect)

    def _maybe_connect(self):
        r = self.radio
        if (self.auto_connect and self.link is None and not self._dropped and r is not None
                and r.advertising is not None and (self.bond is not None or self.want_pair)):
            self.connect()

    def connect(self):
        """Connect now if the C706 advertises connectably."""
        if self.radio is None or self.link is not None or self.dropped:
            return None
        return self.radio.accept(self)

    def connected(self, link):
        link.mtu = 23
        # iOS asks for its MTU at once
        self.radio._later(0.05, lambda: self._mtu(link))

    def _mtu(self, link):
        if link.alive:
            link.mtu_done = True
            link.mtu = min(self.radio.mtu, self.mtu)
            self.radio._emit(ble_emu._IRQ_MTU_EXCHANGED, (link.handle, link.mtu))

    def disconnected(self):
        self.eu_track = ()
        self.eu_player = ()

    def _key(self):
        """ble_addr_t of the phone as NimBLE keys its store: type, LSB first."""
        return bytes((self.addr_type,)) + bytes(self.addr[5 - i] for i in range(6))

    def security_request(self, link):
        if not link.alive or link.encrypted:
            return
        r = self.radio
        if self.bond is not None:
            have = r._emit(ble_emu._IRQ_GET_SECRET, (2, 0, self._key()))
            if have:
                self.restores += 1
                link.encrypted = True
                r._emit(ble_emu._IRQ_ENCRYPTION_UPDATE, (link.handle, 1, 1, 1, 16))
                return
        # no keys on one side: pair. DisplayOnly + MITM on the C706 -> passkey entry
        io = r.cfg.get("io", 3)
        if io == 3 or not r.cfg.get("mitm"):
            self._paired(link, auth=0)
            return
        self.shown_passkey = None
        r._emit(ble_emu._IRQ_PASSKEY_ACTION, (link.handle, PASSKEY_DISPLAY, 0))
        r._later(30.0, lambda: self._pair_timeout(link))

    def passkey_given(self, link, action, value):
        """The C706 handed the displayed passkey to its stack; the user types."""
        if not link.alive or link.encrypted:
            return
        self.shown_passkey = value
        typed = self.typed if self.typed is not None else value
        self.radio._later(2.0, lambda: self._typed(link, typed))

    def _typed(self, link, typed):
        if not link.alive or link.encrypted:
            return
        if typed == self.shown_passkey:
            self._paired(link, auth=1)
        else:
            self.failed_pairings += 1
            self.radio._emit(ble_emu._IRQ_ENCRYPTION_UPDATE, (link.handle, 0, 0, 0, 0))

    def _pair_timeout(self, link):
        if link.alive and not link.encrypted and self.shown_passkey is None:
            self.failed_pairings += 1
            self.radio._emit(ble_emu._IRQ_ENCRYPTION_UPDATE, (link.handle, 0, 0, 0, 0))

    def _paired(self, link, auth):
        r = self.radio
        self.pairings += 1
        bond = bool(r.cfg.get("bond"))
        link.encrypted = True
        if bond:
            k = self._key()
            r._emit(ble_emu._IRQ_SET_SECRET, (2, k, b"\x02" * SEC_KEY_LEN))
            r._emit(ble_emu._IRQ_SET_SECRET, (1, k, b"\x01" * SEC_KEY_LEN))
            self.bond = "c7:06:00:00:00:00"
        r._emit(ble_emu._IRQ_ENCRYPTION_UPDATE, (link.handle, 1, auth, 1 if bond else 0, 16))

    def forget(self):
        """The rider forgets the C706 in the iPhone's Bluetooth settings."""
        self.bond = None
        if self.link is not None:
            self.radio._drop(self.link.handle)

    # ---- app side (GATT client of our services) ---------------------------

    def write(self, handle, data):
        if self.link is None:
            return ble_emu.ATT_INVALID_HANDLE
        return self.radio.peer_write(self.link, handle, data)

    def on_server_value(self, link, vh, data, kind):
        self.rx.append((vh, data, kind))

    # ---- AMS ----------------------------------------------------------------

    def track(self):
        if not self.playlist:
            return ("", "", "", 0.0)
        return self.playlist[self.index % len(self.playlist)]

    def track_value(self, attr):
        t = self.track()
        if attr == 0:
            return t[1]
        if attr == 1:
            return t[2]
        if attr == 2:
            return t[0]
        if attr == 3:
            return "%.3f" % t[3] if t[3] else ""
        return ""

    def player_value(self, attr):
        if attr == 0:
            return "Music"
        if attr == 1:
            st = 1 if self.playing else 0
            return "%d,%.1f,%.3f" % (st, self.rate if self.playing else 0.0, self.elapsed)
        if attr == 2:
            return "%.2f" % self.volume
        return ""

    def supported(self):
        out = [0, 1, 2, 5, 6, 9, 10]
        if self.index + 1 < len(self.playlist):
            out.append(3)
        out.append(4)
        out.sort()
        return out

    def _notify_eu(self, ent, attr, text):
        link = self.link
        if link is None:
            return
        raw = text.encode()
        room = link.mtu - 3 - 3
        flags = 0
        if len(raw) > room:
            raw = raw[:room]
            flags = 1
        link.notify(self.eu, bytes((ent, attr, flags)) + raw)

    def _push(self, track=True, player=True):
        if track:
            for a in self.eu_track:
                self._notify_eu(2, a, self.track_value(a))
        if player:
            for a in self.eu_player:
                self._notify_eu(0, a, self.player_value(a))

    def _push_rc(self):
        if self.link is not None:
            self.link.notify(self.rc, bytes(self.supported()))

    def _eu_write(self, link, data):
        if len(data) < 2:
            return 0xA1                  # Invalid Command
        ent = data[0]
        attrs = tuple(data[1:])
        if ent == 2:
            self.eu_track = attrs
        elif ent == 0:
            self.eu_player = attrs
        elif ent != 1:
            return 0xA1
        self.radio._later(0.03, lambda: self._push(ent == 2, ent == 0))
        if ent == 2:
            self.radio._later(0.04, self._push_rc)
        return 0

    def _ea_write(self, link, data):
        if len(data) != 2:
            return 0xA1
        self.ea_sel = (data[0], data[1])
        return 0

    def _ea_read(self, link):
        if self.ea_sel is None:
            return b""
        ent, attr = self.ea_sel
        v = self.track_value(attr) if ent == 2 else self.player_value(attr)
        return v.encode()

    def _rc_write(self, link, data):
        if len(data) != 1:
            return 0xA1
        cmd = data[0]
        if cmd not in self.supported():
            return 0xA1
        self.commands.append(cmd)
        if cmd == 0:
            self.play_pause(True)
        elif cmd == 1:
            self.play_pause(False)
        elif cmd == 2:
            self.play_pause()
        elif cmd == 3:
            self.next()
        elif cmd == 4:
            self.prev()
        elif cmd == 5:
            self.set_volume(self.volume + 0.0625)
        elif cmd == 6:
            self.set_volume(self.volume - 0.0625)
        return 0

    # ---- what the rider does on the phone --------------------------------

    def set_track(self, i):
        self.index = max(0, min(len(self.playlist) - 1, i))
        self.elapsed = 0.0
        self._t_track = 0.0
        self._push(True, True)
        self._push_rc()

    def next(self):
        if self.index + 1 < len(self.playlist):
            self.set_track(self.index + 1)
        else:
            self.set_track(0)

    def prev(self):
        if self.elapsed > 3.0:
            self.elapsed = 0.0
            self._push(False, True)
        else:
            self.set_track(self.index - 1)

    def play_pause(self, on=None):
        self.playing = (not self.playing) if on is None else bool(on)
        self._push(False, True)

    def set_volume(self, v):
        self.volume = max(0.0, min(1.0, v))
        self._push(False, True)

    async def run(self, link):
        """Playback clock while connected (the phone keeps playing either way)."""
        while True:
            await asyncio.sleep(1.0)
            self.tick(1.0)

    def tick(self, dt):
        if not self.playing:
            return
        self.elapsed += dt
        self._t_track += dt
        dur = self.track()[3]
        limit = self.track_s if self.track_s is not None else dur
        if limit and self._t_track >= limit:
            self.next()


def attach(simulator, bonded=True, track_s=None, playlist=PLAYLIST):
    """Add a FakePhone to the simulator's BLE radio. bonded: the C706's
    internal-flash store and the phone start with a bond (as after pairing),
    so the phone connects as soon as the C706 advertises."""
    radio = simulator.hal.radio()
    for p in radio.peripherals:
        if p.kind == "phone":
            return p
    phone = FakePhone(playlist)
    phone.track_s = track_s
    phone.radio = radio
    phone.want_pair = False
    radio.add(phone)
    if bonded:
        seed_bond(simulator.hal.flash_root, phone)
    simulator.phone = phone
    return phone


def seed_bond(flash_root, phone):
    """Write the C706's side of a bond with `phone` into the simulated
    internal flash (c706.ble.bonds file format) and give the phone its side."""
    import json
    import os
    path = os.path.join(flash_root, "ble_bonds.json")
    doc = {"version": 1, "migrated": True, "gatt": None, "sc_pending": [], "phones": [],
           "secrets": []}
    if os.path.exists(path):
        try:
            with open(path) as f:
                doc = json.load(f)
        except ValueError:
            pass
    k = phone._key().hex()
    have = [s for s in doc.get("secrets", []) if s[1] == k]
    if not have:
        doc.setdefault("secrets", []).append([2, k, ("02" * SEC_KEY_LEN)])
        doc["secrets"].append([1, k, ("01" * SEC_KEY_LEN)])
    from c706.ble import adv as advmod
    a = advmod.addr_str(phone.addr)
    if not [p for p in doc.get("phones", []) if p.get("addr") == a]:
        doc.setdefault("phones", []).append({"addr": a, "name": phone.name})
    os.makedirs(flash_root, exist_ok=True)
    with open(path, "w") as f:
        json.dump(doc, f)
    phone.bond = "c7:06:00:00:00:00"


def command(simulator, cmd):
    """Browser / script control: next, prev, play, pause, toggle, away, back,
    pair (connect to pair while the C706's pairing window is open), forget."""
    phone = getattr(simulator, "phone", None)
    if phone is None:
        return False
    if cmd == "next":
        phone.next()
    elif cmd == "prev":
        phone.prev()
    elif cmd in ("play", "pause", "toggle"):
        phone.play_pause(None if cmd == "toggle" else cmd == "play")
    elif cmd == "away":
        phone.dropped = True
    elif cmd == "back":
        phone.dropped = False
    elif cmd == "pair":
        phone.want_pair = True
        phone.connect()
    elif cmd == "forget":
        phone.forget()
    else:
        return False
    simulator.log("sim: phone %s" % cmd)
    return True


def status(phone):
    t = phone.track()
    return {"connected": phone.link is not None, "encrypted": bool(phone.link and phone.link.encrypted),
            "bonded": phone.bond is not None, "title": t[0], "artist": t[1],
            "playing": phone.playing, "index": phone.index, "pairings": phone.pairings,
            "passkey": phone.shown_passkey}
