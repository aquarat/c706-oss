# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate tests/fixtures/link/vectors.json from the firmware's link code.

    .venv/bin/python tests/fixtures/link/make_vectors.py           write the file
    .venv/bin/python tests/fixtures/link/make_vectors.py --check   exit 1 if it differs

The vectors are what the iOS app's Swift implementation is tested against
(docs/design/link-protocol.md). They are produced by running the real engine
on a fixed device (FixedDevice) with fixed nonces, so a change in the
firmware that changes bytes on the wire shows up as a diff here. Keep them
stable; note any change in the protocol document's change log.

Also the shared helpers of tests/test_link_*.py: MemTransport, FixedDevice,
make_fit(), run().
"""

import asyncio
import binascii
import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from c706.link import auth, cbor, engine  # noqa: E402
from c706.link import frames as F  # noqa: E402
from c706.link.store import LinkError  # noqa: E402

OUT = os.path.join(HERE, "vectors.json")
UTC = 1798453200            # 2026-12-28 10:20:00 UTC
NONCE = bytes(range(16))
CNONCE = bytes(range(16, 32))


# ---- helpers shared with the tests -------------------------------------------------


class MemTransport:
    """Records every frame the engine sends: .out = [(chan, bytes)]."""

    def __init__(self, kind="tcp", max_frame=F.TCP_MAX_FRAME, secure=False, bonded=False):
        self.kind = kind
        self.max_frame = max_frame
        self.secure = secure
        self.bonded = bonded
        self.out = []
        self.alive = True
        self.on_send = None

    async def send(self, chan, data):
        if not self.alive:
            return False
        self.out.append((chan, bytes(data)))
        if self.on_send is not None:
            r = self.on_send(chan, bytes(data))
            if r is not None and hasattr(r, "__await__"):
                await r
        return self.alive

    def take(self):
        o = self.out
        self.out = []
        return o


class FixedDevice:
    def __init__(self, root, board="sim"):
        self.root = root
        self.board = board
        self.fw = "0.1.0"
        self.dev_id = "sim"
        self.bat = 87
        self.free = 1048576
        self.rec = "stopped"
        self.time = UTC
        self.time_set = None
        self.logs = (b'{"store": "file", "boot": 3, "records": 1}\n'
                     b'{"seq": 7, "kind": "note", "msg": "test"}\n')

    def battery(self):
        return self.bat

    def free_kb(self):
        return self.free

    def rec_state(self):
        return self.rec

    def utc(self):
        return self.time

    def set_time(self, unix_s, tz):
        self.time_set = (unix_s, tz)

    def log_bytes(self):
        return self.logs


class NavDevice(FixedDevice):
    """A device with the navigation ops (3.10), scripted: the states a C706
    goes through for a destination, without a routing pack. `fix` False: no
    position yet; `find` says how the search ends ("preview", or an err
    text); found(), go(), arrive() are what the device and its rider do."""

    def __init__(self, root):
        FixedDevice.__init__(self, root)
        self.engine = None
        self.fix = True
        self.find = "preview"
        self.busy = False
        self.state = "idle"
        self.name = ""
        self.pct = 0
        self.dist = 7812
        self.left = 0
        self.err = None
        self.places = [
            {"lat": 515362000, "lon": -392000, "name": "Victoria Park, Hackney",
             "t": UTC - 86400},
            {"lat": 514828000, "lon": -96000, "name": "Cutty Sark, Greenwich",
             "t": UTC - 3 * 86400},
        ]

    def nav_goto(self, lat, lon, name, go):
        if self.busy:
            raise LinkError("busy")
        self.name = name or "Map point"
        self.err = None
        self.pct = 0
        self.state = "searching" if self.fix else "waiting"
        self.go_now = go
        self.dest = (lat, lon)
        return self.state

    def nav_status(self):
        d = {"nav": self.state}
        if self.state != "idle" and self.name:
            d["name"] = self.name
        if self.state == "searching":
            self.pct = min(100, self.pct + 40)
            d["pct"] = self.pct
        elif self.state == "preview":
            d["dist"] = self.dist
        elif self.state in ("following", "crow"):
            d["left"] = self.left
        elif self.state == "failed":
            d["err"] = self.err
        return d

    def nav_cancel(self):
        if self.state != "idle":
            self.state = "idle"
            self.engine.event({"evt": "nav", "state": "idle"})

    def nav_recent(self):
        return self.places

    def _event(self):
        st = self.nav_status()
        d = {"evt": "nav", "state": st["nav"]}
        for k in ("name", "dist", "err"):
            if k in st:
                d[k] = st[k]
        self.engine.event(d)

    def found(self):
        """The search ends."""
        if self.find == "preview":
            self.state = "following" if self.go_now else "preview"
            self.left = self.dist
        else:
            self.state = "failed"
            self.err = self.find
        self._event()

    def go(self):
        """The rider presses Go on the preview."""
        self.state = "following"
        self.left = self.dist
        self.places.insert(0, {"lat": self.dest[0], "lon": self.dest[1], "name": self.name,
                               "t": UTC})
        self._event()

    def arrive(self):
        self.state = "idle"
        self.engine.event({"evt": "nav_arrived", "name": self.name})
        self.engine.event({"evt": "nav", "state": "idle"})


class ProfileDevice(FixedDevice):
    """A device with the profile.get op (3.11) whose ride can be retyped
    while a transfer of it runs: `transport` is the session's (scenario sets
    it), retype_at(rid, key, n) changes the ride's type on the device right
    after the n-th bulk chunk the transport sends (c706.record.retype, then
    Engine.ride_changed, as Menu > Rides does)."""

    def __init__(self, root, profile=None):
        FixedDevice.__init__(self, root)
        from c706.telemetry.profile import Profile
        self.engine = None
        self.transport = None
        self.p = profile if profile is not None else Profile()

    def profile(self):
        from c706.link.device import profile_info
        return profile_info(self.p)

    def retype_at(self, rid, key, n):
        t = self.transport
        seen = [0]

        def on_send(chan, data):
            if chan != F.CH_BULK:
                return
            seen[0] += 1
            if seen[0] == n:
                t.on_send = None
                from c706.record import retype
                if not retype.Job(self.root, rid, key, None, self.engine.store()).run():
                    raise RuntimeError("retype failed")
                self.engine.ride_changed(rid)
        t.on_send = on_send


def make_fit(path, start=UTC, seconds=20, dist_m=150, rtype=None):
    """A small FIT activity of ours: header messages, `seconds` records, a
    session (start, elapsed, distance) and the activity message. rtype: a
    ride type key (c706.telemetry.ridetype) for the sport message and the
    session; None writes cycling / generic, as files were before ride types."""
    from c706.record import fit, recorder as R
    w = fit.Writer(path)
    if rtype is None:
        R.write_header_messages(w, start, None)
    else:
        R.write_header_messages(w, start, None, 0, rtype)
    for i in range(seconds):
        vals = [None] * len(R.RECORD.fields)
        vals[R.RECORD.index(253)] = fit.ts(start + i)
        vals[R.RECORD.index(5)] = (dist_m * 100 * i) // max(1, seconds - 1)
        vals[R.RECORD.index(3)] = 120 + i % 7
        w.write(R.L_RECORD, R.RECORD, vals)
    s = [None] * len(R.SESSION.fields)
    s[R.SESSION.index(253)] = fit.ts(start + seconds)
    s[R.SESSION.index(2)] = fit.ts(start)
    s[R.SESSION.index(7)] = seconds * 1000
    s[R.SESSION.index(8)] = seconds * 1000
    s[R.SESSION.index(9)] = dist_m * 100
    if rtype is not None:
        from c706.telemetry import ridetype
        s[R.SESSION.index(5)], s[R.SESSION.index(6)] = ridetype.fit(rtype)
    w.write(R.L_SESSION, R.SESSION, s)
    w.write(R.L_ACTIVITY, R.ACTIVITY, (fit.ts(start + seconds), seconds * 1000, 1, 0, 26, 1,
                                        fit.ts(start + seconds)))
    w.close()
    with open(path, "rb") as f:
        return f.read()


def run(coro):
    return asyncio.run(coro)


async def drain(sess):
    """Wait until the session's transfer (if any) has finished."""
    for _ in range(100000):
        x = sess.xfer
        if x is None or x.done:
            return
        await asyncio.sleep(0)


# ---- JSON form of CBOR values ----------------------------------------------------------


def to_json(v):
    if isinstance(v, (bytes, bytearray)):
        return {"$bytes": bytes(v).hex()}
    if isinstance(v, list):
        return [to_json(x) for x in v]
    if isinstance(v, dict):
        return dict((k, to_json(x)) for k, x in v.items())
    return v


def from_json(v):
    if isinstance(v, dict):
        if list(v.keys()) == ["$bytes"]:
            return bytes.fromhex(v["$bytes"])
        return dict((k, from_json(x)) for k, x in v.items())
    if isinstance(v, list):
        return [from_json(x) for x in v]
    return v


# ---- vectors -------------------------------------------------------------------------


CBOR_VALUES = [
    ("uint 0", 0), ("uint 23", 23), ("uint 24", 24), ("uint 255", 255), ("uint 256", 256),
    ("uint 65535", 65535), ("uint 65536", 65536), ("uint 2^32-1", 0xFFFFFFFF),
    ("uint 2^32", 0x100000000), ("unix_ms", 1798453200123), ("int -1", -1), ("int -24", -24),
    ("int -25", -25), ("int -50400", -50400), ("text empty", ""), ("text ascii", "ride.list"),
    ("text utf-8", "Côte d'Azur"), ("bytes empty", b""), ("bytes", bytes(range(8))),
    ("array empty", []), ("array", [1, "a", None]), ("map empty", {}),
    ("false", False), ("true", True), ("null", None),
    ("request", {"id": 7, "op": "ride.get", "ride": "20261228-102000", "offset": 1024}),
]

CBOR_INVALID = [
    ("tag", "c11a5e1f4d40"),
    ("indefinite array", "9f01ff"),
    ("non-text map key", "a10102"),
    ("duplicate key", "a2616101616102"),
    ("trailing bytes", "0000"),
    ("truncated", "1901"),
    ("undefined", "f7"),
    ("too deep", "81" * 9 + "00"),
]


def frame_vec(chan, data, direction, note=None):
    d = {"dir": direction, "chan": chan, "hex": data.hex(), "tcp": F.record(chan, data).hex()}
    if chan == F.CH_BULK:
        seq, flags, xfer, payload = F.parse_chunk(data)
        d["chunk"] = {"seq": seq, "flags": flags, "xfer": xfer, "payload": bytes(payload).hex()}
    else:
        d["decoded"] = to_json(cbor.decode(data))
    if note:
        d["note"] = note
    return d


async def wait_job(eng):
    """Let the engine's route conversion run to its end."""
    for _ in range(100000):
        j = eng.route_job
        if j is None or j.state != "converting":
            return
        await asyncio.sleep(0)


async def scenario(root, steps, kind="tcp", max_frame=F.TCP_MAX_FRAME, secure=False,
                   bonded=False, dev_key=True, device=None):
    """Run requests through one session: [(request, note)] -> exchange list.
    A request is a dict (ctrl), a callable(exchanges) giving one, bytes (a
    client bulk chunk) or "wait" (no frame: the route conversion runs)."""
    dev = device or FixedDevice(root)
    eng = engine.Engine(dev, dev_key=dev_key)
    if hasattr(dev, "engine"):
        dev.engine = eng
    t = MemTransport(kind, max_frame, secure, bonded)
    if hasattr(dev, "transport"):
        dev.transport = t
    s = eng.session(t)
    ex = []
    for req, note in steps:
        if isinstance(req, tuple) and req[0] == "dev":
            # something happens on the device: only its events are frames
            req[1](dev)
            for _ in range(10):
                await asyncio.sleep(0)
            for chan, out in t.take():
                ex.append(frame_vec(chan, out, "d2c", note))
            continue
        if req == "wait":
            await wait_job(eng)
            for _ in range(10):
                await asyncio.sleep(0)            # the event the conversion sent
            for chan, out in t.take():
                ex.append(frame_vec(chan, out, "d2c", note))
            continue
        if callable(req):
            req = req(ex)
        if isinstance(req, (bytes, bytearray)):
            ex.append(frame_vec(F.CH_BULK, bytes(req), "c2d", note))
            await s.handle(F.CH_BULK, bytes(req))
        else:
            data = cbor.encode(req)
            ex.append(frame_vec(F.CH_CTRL, data, "c2d", note))
            await s.handle(F.CH_CTRL, data)
            if hasattr(dev, "engine"):
                for _ in range(5):
                    await asyncio.sleep(0)        # an event the op itself caused
        await drain(s)
        for chan, out in t.take():
            ex.append(frame_vec(chan, out, "d2c"))
    return ex, dev, eng, s


def route_gpx(n=40, name="Hills Loop"):
    """A small GPX track of n points (generated, 10 m apart going north-east,
    climbing 0.5 m per point)."""
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<gpx version="1.1" creator="c706 vectors"><trk><name>%s</name><trkseg>' % name]
    for i in range(n):
        la = 526675000 + i * 640
        lo = -6966000 + i * 1040
        out.append('<trkpt lat="%d.%07d" lon="-%d.%07d"><ele>%.1f</ele></trkpt>'
                   % (la // 10000000, la % 10000000, (-lo) // 10000000, (-lo) % 10000000,
                      100 + i * 0.5))
    out.append("</trkseg></trk></gpx>")
    return ("\n".join(out) + "\n").encode()


def upload_chunks(data, frame, xfer, offset=0):
    """The client's bulk chunks for data[offset:] at this frame size."""
    pmax = frame - F.CHUNK_HDR
    out = []
    pos = offset
    seq = 0
    while pos < len(data):
        part = data[pos:pos + pmax]
        last = pos + len(part) >= len(data)
        out.append(F.chunk(seq, F.F_LAST if last else 0, xfer, part))
        pos += len(part)
        seq += 1
    return out


def _fixed_nonce(n):
    return NONCE if n == 16 else bytes(range(32, 32 + n))


def build():
    saved = (engine.random_bytes, auth.random_bytes)
    engine.random_bytes = _fixed_nonce
    auth.random_bytes = _fixed_nonce
    try:
        with tempfile.TemporaryDirectory(prefix="c706vec-") as tmp:
            return _build(tmp)
    finally:
        engine.random_bytes, auth.random_bytes = saved


def _build(tmp):
    key = auth.DEV_KEY
    kid = auth.kid_of(key)
    rides = os.path.join(tmp, "c706", "rides")
    os.makedirs(rides)
    fit_a = make_fit(os.path.join(rides, "20261228-102000.fit"), UTC, 20, 150)
    fit_b = make_fit(os.path.join(rides, "20261228-140000.fit"), UTC + 13200, 5, 40)
    with open(os.path.join(rides, "20261228-160000.fit.part"), "wb") as f:
        f.write(b"\x0e")
    crc_a = binascii.crc32(fit_a)
    mac_c = auth.client_mac(key, NONCE, CNONCE)
    mac_d = auth.device_mac(key, NONCE, CNONCE)
    prove = {"id": 3, "op": "auth.prove", "kid": kid, "cnonce": CNONCE, "mac": mac_c}

    tcp_steps = [
        ({"id": 1, "op": "info", "frame": 160}, "frame 160: BLE-sized chunks over TCP"),
        ({"id": 2, "op": "ride.list"}, "before authentication"),
        ({"id": 2, "op": "auth.challenge"}, "nonce fixed to 000102..0f for the vector"),
        (prove, "cnonce 101112..1f, mac = HMAC(dev key, label|nonce|cnonce)"),
        ({"id": 4, "op": "time.set", "unix_ms": UTC * 1000 + 500, "tz_offset_s": 3600,
          "tz": "Europe/Paris"}, None),
        ({"id": 5, "op": "status"}, None),
        ({"id": 6, "op": "ride.list"}, "paged: a 160-byte frame holds two rows"),
        ({"id": 7, "op": "ride.list", "offset": 1}, None),
        ({"id": 8, "op": "ride.list", "unsynced": True}, None),
        ({"id": 9, "op": "ride.get", "ride": "20261228-102000"}, "whole file"),
        ({"op": "ack", "xfer": 1, "seq": 3}, "ack: no id, no answer"),
        ({"id": 10, "op": "ride.get", "ride": "20261228-102000", "offset": 400},
         "resume at byte 400; crc32 still covers the whole file"),
        ({"id": 11, "op": "ride.get", "ride": "20261228-160000"}, "the open (live) ride"),
        ({"id": 12, "op": "ride.get", "ride": "20261228-102000", "offset": 100000}, None),
        ({"id": 13, "op": "ride.ack", "ride": "20261228-102000", "crc32": crc_a ^ 1},
         "wrong crc32"),
        ({"id": 14, "op": "ride.del", "ride": "20261228-102000"}, "not acknowledged yet"),
        ({"id": 15, "op": "ride.ack", "ride": "20261228-102000", "crc32": crc_a}, None),
        ({"id": 16, "op": "ride.list", "unsynced": True}, None),
        ({"id": 17, "op": "ride.get", "ride": "20261228-999999"}, "no such ride"),
        ({"id": 18, "op": "ride.get", "ride": "../x"}, "malformed id"),
        ({"id": 19, "op": "logs.get"}, None),
        ({"id": 20, "op": "xfer.cancel"}, None),
        ({"id": 21, "op": "auth.mint"}, "never over TCP"),
        ({"id": 22, "op": "fw.begin"}, None),
        ({"id": 23, "op": "ride.del", "ride": "20261228-102000"}, None),
        ({"id": 24, "op": "ride.list"}, None),
    ]
    ex_tcp, dev, eng, s = run(scenario(tmp, tcp_steps, max_frame=F.TCP_MAX_FRAME))

    ble_steps = [
        ({"id": 1, "op": "info"}, "BLE, MTU 185: frame 182; encrypted link = authenticated"),
        ({"id": 2, "op": "auth.mint", "name": "iPhone"},
         "bonded link; key is random on a device (fixed here)"),
        ({"id": 3, "op": "auth.revoke"}, None),
    ]
    ex_ble = run(scenario(tmp, ble_steps, "ble", 182, True, True, dev_key=False))[0]
    ex_mtu = run(scenario(tmp, [({"id": 1, "op": "info"}, "ATT MTU 23")], "ble", 20, True,
                          True, dev_key=False))[0]
    bad = run(scenario(tmp, [({"id": 1, "op": "auth.prove", "kid": kid, "cnonce": CNONCE,
                               "mac": mac_c}, "no challenge first")]))[0]

    # routes over BLE (frame 182, upload window 32: a device ack every 16 chunks)
    import hashlib
    gpx = route_gpx(60)
    sha = hashlib.sha256(gpx).digest()
    chunks = upload_chunks(gpx, 182, 1)
    tiny = b"<gpx></gpx>"
    route_steps = [
        ({"id": 1, "op": "info"}, "encrypted BLE link, frame 182"),
        ({"id": 2, "op": "route.list"}, "no routes yet"),
        ({"id": 3, "op": "route.put", "name": "Hills Loop.gpx", "size": len(gpx),
          "sha256": sha}, "fmt from the extension; win 32"),
    ]
    for i in range(len(chunks)):
        route_steps.append((chunks[i], "client chunk %d of %d" % (i, len(chunks))
                            if i in (0, len(chunks) - 1) else None))
    route_steps += [
        ({"id": 4, "op": "route.commit"}, "after the device ack of the LAST chunk"),
        ({"id": 5, "op": "route.job"}, "the conversion has not run yet"),
        ("wait", "the conversion ran: route_added event"),
        ({"id": 6, "op": "route.job"}, "converted"),
        ({"id": 7, "op": "route.list"}, None),
        ({"id": 8, "op": "route.put", "name": "Copy.gpx", "size": len(gpx), "sha256": sha},
         "the same bytes again: already there"),
        ({"id": 9, "op": "route.put", "name": "tiny.gpx", "size": len(tiny),
          "sha256": bytes(32)}, "a wrong sha256"),
        (F.chunk(0, F.F_LAST, 2, tiny), None),
        ({"id": 10, "op": "route.commit"}, "the bytes do not match: deleted"),
        ({"id": 11, "op": "route.put", "name": "notes.txt", "size": 10, "sha256": sha}, None),
        ({"id": 12, "op": "route.put", "name": "big.fit", "size": 16777217, "sha256": sha},
         None),
        ({"id": 13, "op": "route.commit"}, "no route.put in this session"),
        ({"id": 14, "op": "route.del", "route": "hills-loop"}, None),
        ({"id": 15, "op": "route.del", "route": "hills-loop"}, None),
        ({"id": 16, "op": "route.del", "route": "../x"}, "malformed id"),
        ({"id": 17, "op": "route.list"}, None),
    ]
    rtmp = os.path.join(tmp, "routes-ble")
    os.makedirs(rtmp)
    ex_routes = run(scenario(rtmp, route_steps, "ble", 182, True, True, dev_key=False))[0]

    # a gap and a resume over TCP (frame 160): chunk 1 lost, the device stops the
    # upload, keeps chunk 0's bytes, and the next route.put resumes after them
    gpx2 = route_gpx(12, "Short")
    sha2 = hashlib.sha256(gpx2).digest()
    c2 = upload_chunks(gpx2, 160, 1)
    rest = upload_chunks(gpx2, 160, 2, 156)
    resume_steps = [
        ({"id": 1, "op": "info", "frame": 160}, None),
        ({"id": 2, "op": "route.put", "name": "Short.gpx", "size": len(gpx2),
          "sha256": sha2}, "before authentication"),
        ({"id": 3, "op": "auth.challenge"}, None),
        ({"id": 4, "op": "auth.prove", "kid": kid, "cnonce": CNONCE, "mac": mac_c}, None),
        ({"id": 5, "op": "route.put", "name": "Short.gpx", "size": len(gpx2),
          "sha256": sha2}, "win 64 on TCP"),
        (c2[0], None),
        (c2[2], "chunk 1 missing: the device sends ABORT gap"),
        (c2[3], "ignored after the abort"),
        ({"id": 6, "op": "route.commit"}, "not all bytes"),
        ({"id": 7, "op": "route.put", "name": "Short.gpx", "size": len(gpx2),
          "sha256": sha2}, "resume: offset 156 (chunk 0 kept)"),
    ] + [(c, None) for c in rest] + [
        ({"id": 8, "op": "route.commit"}, None),
        ("wait", None),
        ({"id": 9, "op": "route.job"}, None),
    ]
    rtmp2 = os.path.join(tmp, "routes-tcp")
    os.makedirs(rtmp2)
    ex_resume = run(scenario(rtmp2, resume_steps, "tcp", F.TCP_MAX_FRAME))[0]

    # a destination from the phone (3.10); the places are public landmarks
    def setattr_(name, value):
        return ("dev", lambda d: setattr(d, name, value))

    long_name = "Tottenham Hale station, Ferry Lane, Tottenham Hale, London N17 9LR"
    nav_steps = [
        ({"id": 1, "op": "info", "frame": 182}, "feat has nav"),
        ({"id": 2, "op": "nav.status"}, None),
        ({"id": 3, "op": "nav.goto", "lat": 515883000, "lon": -600000,
          "name": "Tottenham Hale station"}, "the device starts searching"),
        ({"id": 4, "op": "nav.status"}, None),
        (("dev", lambda d: d.found()), "the route is found: the preview is on the C706"),
        ({"id": 5, "op": "nav.status"}, None),
        (("dev", lambda d: d.go()), "the rider presses Go"),
        ({"id": 6, "op": "nav.status"}, None),
        ({"id": 7, "op": "nav.recent"}, "newest first"),
        (("dev", lambda d: d.arrive()), "at the destination"),
        ({"id": 8, "op": "nav.goto", "lat": 515362000, "lon": -392000,
          "name": "Victoria Park, Hackney", "go": True}, "send and go"),
        (("dev", lambda d: d.found()), "found: followed at once (the ride is stopped)"),
        ({"id": 9, "op": "nav.cancel"}, "ends the guidance"),
        ({"id": 10, "op": "nav.cancel"}, "nothing to cancel: still ok"),
        (setattr_("find", "too long"), None),
        ({"id": 11, "op": "nav.goto", "lat": 515748000, "lon": 1832000,
          "name": "Romford station"}, None),
        (("dev", lambda d: d.found()), "the search hit the memory cap"),
        ({"id": 12, "op": "nav.status"}, None),
        ({"id": 13, "op": "nav.cancel"}, None),
        (setattr_("fix", False), None),
        ({"id": 14, "op": "nav.goto", "lat": 515883000, "lon": -600000}, "no name, no fix yet"),
        ({"id": 15, "op": "nav.status"}, None),
        ({"id": 16, "op": "nav.cancel"}, None),
        (setattr_("fix", True), None),
        ({"id": 17, "op": "nav.goto", "lat": 515883000, "lon": -600000, "name": long_name},
         "a name of 66 characters is cut to 48"),
        ({"id": 18, "op": "nav.status"}, None),
        ({"id": 19, "op": "nav.cancel"}, None),
        ({"id": 20, "op": "nav.goto", "lat": 915883000, "lon": -600000, "name": "x"},
         "latitude beyond 90 degrees"),
        ({"id": 21, "op": "nav.goto", "lat": 515883000}, "no longitude"),
        ({"id": 22, "op": "nav.goto", "lat": "51.5883", "lon": "-0.06"}, "degrees as text"),
        ({"id": 23, "op": "nav.goto", "lat": 515883000, "lon": -600000, "go": 1},
         "go must be a bool"),
        (setattr_("busy", True), None),
        ({"id": 24, "op": "nav.goto", "lat": 515883000, "lon": -600000, "name": "x"},
         "a route import is converting"),
        ({"id": 25, "op": "nav.recent", "offset": 1}, None),
    ]
    ntmp = os.path.join(tmp, "nav-ble")
    os.makedirs(ntmp)
    ex_nav = run(scenario(ntmp, nav_steps, "ble", 182, True, True, dev_key=False,
                          device=NavDevice(ntmp)))[0]

    # a ride changed on the device after the phone had it (3.5, "Changed rides"),
    # and the rider profile (3.11)
    ctmp = os.path.join(tmp, "changed-ble")
    crides = os.path.join(ctmp, "c706", "rides")
    os.makedirs(crides)
    crid = "20261229-090000"
    cpath = os.path.join(crides, crid + ".fit")
    fit_c = make_fit(cpath, UTC + 81600, 30, 220, "road")
    crc_c = binascii.crc32(fit_c)
    from c706.record import retype
    from c706.telemetry.profile import Profile
    cdev = ProfileDevice(ctmp, Profile({"units": "imperial", "clock": "12h",
                                        "hr_zone_mode": "lthr", "lthr": 168, "ftp": 245,
                                        "hr_zones": [0.68, 0.85, 0.90, 0.95, 1.00]}))
    after = {}

    def keep_new(d):
        with open(cpath, "rb") as f:
            after["fit"] = f.read()

    def no_ftp(d):
        d.p.set("ftp", 0)

    changed_steps = [
        ({"id": 1, "op": "info"}, "encrypted BLE link, frame 182"),
        ({"id": 2, "op": "ride.list"}, "a road ride: type in the row"),
        ({"id": 3, "op": "ride.get", "ride": crid}, None),
        ({"id": 4, "op": "ride.ack", "ride": crid, "crc32": crc_c}, "the phone has the ride"),
        ({"id": 5, "op": "ride.list"}, "synced"),
        (("dev", lambda d: d.retype_at(crid, "gravel", 2)),
         "the rider will change the ride's type on the device after the second chunk"),
        ({"id": 6, "op": "ride.get", "ride": crid},
         "fetched again; changed to Gravel during the transfer: ride_changed, ABORT changed"),
        (("dev", keep_new), None),
        ({"id": 7, "op": "ride.list"}, "type gravel, still synced, changed: true"),
        ({"id": 8, "op": "ride.list", "unsynced": True}, "not listed as unsynced"),
        ({"id": 9, "op": "status"}, "nor counted"),
        ({"id": 10, "op": "ride.ack", "ride": crid, "crc32": crc_c}, "the old file's CRC-32"),
        ({"id": 11, "op": "ride.ack", "ride": crid}, "without crc32: changed stays"),
        ({"id": 12, "op": "ride.list"}, None),
        ({"id": 13, "op": "ride.get", "ride": crid}, "from offset 0: the new file"),
        (lambda ex: {"id": 14, "op": "ride.ack", "ride": crid,
                     "crc32": binascii.crc32(after["fit"])}, "the new file's CRC-32"),
        ({"id": 15, "op": "ride.list"}, "changed is gone"),
        ({"id": 16, "op": "profile.get"}, "imperial, 12 h, HR zones of LTHR"),
        (("dev", no_ftp), "the rider sets FTP to 0 (not set)"),
        ({"id": 17, "op": "profile.get"}, "no ftp, no power_zones"),
    ]
    ex_changed = run(scenario(ctmp, changed_steps, "ble", 182, True, True, dev_key=False,
                              device=cdev))[0]
    fit_c2 = after["fit"]
    if retype.file_key(cpath) != "gravel" or len(fit_c2) != len(fit_c):
        raise RuntimeError("the changed ride is not the vector's")

    otmp = os.path.join(tmp, "old-ble")
    os.makedirs(otmp)
    ex_old = run(scenario(otmp, [
        ({"id": 1, "op": "info"}, "feat is the same with and without profile.get"),
        ({"id": 2, "op": "profile.get"}, "a device without the op"),
    ], "ble", 182, True, True, dev_key=False))[0]

    return {
        "about": "Link protocol v0 test vectors; docs/design/link-protocol.md. Generated by "
                 "tests/fixtures/link/make_vectors.py; hex is lowercase; CBOR byte strings "
                 "appear in decoded forms as {\"$bytes\": hex}. Map key order carries no "
                 "meaning: compare decoded values for frames that hold maps; the cbor list's "
                 "map hex is for an encoder that keeps the keys in the order shown.",
        "proto": F.PROTO,
        "uuids": {"service": F.SERVICE_UUID, "ctrl": F.CTRL_UUID, "bulk": F.BULK_UUID,
                  "status": F.STATUS_UUID},
        "constants": {"tcp_port": F.TCP_PORT, "chan_ctrl": F.CH_CTRL, "chan_bulk": F.CH_BULK,
                      "chan_status": F.CH_STATUS, "chunk_header": F.CHUNK_HDR,
                      "flag_last": F.F_LAST, "flag_abort": F.F_ABORT,
                      "min_frame": F.MIN_FRAME, "ble_max_frame": F.BLE_MAX_FRAME,
                      "tcp_max_frame": F.TCP_MAX_FRAME, "win_ble": F.WIN_BLE,
                      "win_tcp": F.WIN_TCP, "credit_wait_ms": F.CREDIT_WAIT_MS,
                      "win_up_ble": F.WIN_UP_BLE, "win_up_tcp": F.WIN_UP_TCP},
        "crc32": [{"hex": b"".hex(), "crc32": 0},
                  {"hex": b"123456789".hex(), "ascii": "123456789",
                   "crc32": binascii.crc32(b"123456789")},
                  {"hex": bytes(range(256)).hex(), "crc32": binascii.crc32(bytes(range(256)))},
                  {"file": "20261228-102000.fit", "hex": fit_a.hex(), "crc32": crc_a},
                  {"file": "20261228-140000.fit", "hex": fit_b.hex(),
                   "crc32": binascii.crc32(fit_b)}],
        "cbor": [{"name": n, "value": to_json(v), "hex": cbor.encode(v).hex()}
                 for n, v in CBOR_VALUES],
        "cbor_invalid": [{"name": n, "hex": h} for n, h in CBOR_INVALID],
        "hmac": {"dev_key": key.hex(), "dev_kid": kid.hex(),
                 "label_client": auth.LABEL_CLIENT.hex(), "label_device": auth.LABEL_DEVICE.hex(),
                 "nonce": NONCE.hex(), "cnonce": CNONCE.hex(),
                 "client_mac": mac_c.hex(), "device_mac": mac_d.hex(),
                 "rfc4231_case2": {"key": b"Jefe".hex(),
                                   "data": b"what do ya want for nothing?".hex(),
                                   "mac": auth.hmac_sha256(
                                       b"Jefe", b"what do ya want for nothing?").hex()}},
        "route_files": {"Hills Loop.gpx": {"hex": gpx.hex(), "sha256": sha.hex()},
                        "Short.gpx": {"hex": gpx2.hex(), "sha256": sha2.hex()}},
        "files": {"20261228-102000.fit": {"size": len(fit_a), "crc32": crc_a},
                  "20261228-140000.fit": {"size": len(fit_b), "crc32": binascii.crc32(fit_b)},
                  "20261228-160000.fit.part": {"note": "open file: the live ride"}},
        "sessions": [
            {"name": "tcp: dev key, rides, resume, errors, logs", "transport": "tcp",
             "dev_key": True, "exchanges": ex_tcp},
            {"name": "ble: encrypted and bonded, mint and revoke", "transport": "ble",
             "frame": 182, "exchanges": ex_ble},
            {"name": "ble: MTU 23", "transport": "ble", "frame": 20, "exchanges": ex_mtu},
            {"name": "tcp: prove without challenge", "transport": "tcp", "exchanges": bad},
            {"name": "ble: route upload, commit, job, list, errors, delete", "transport": "ble",
             "frame": 182, "exchanges": ex_routes},
            {"name": "tcp: route upload with a lost chunk, resumed", "transport": "tcp",
             "dev_key": True, "exchanges": ex_resume},
            {"name": "ble: a destination: goto, status, recent, cancel, errors",
             "transport": "ble", "frame": 182, "exchanges": ex_nav},
            {"name": "ble: a changed ride: retyped during a transfer, fetched again; profile.get",
             "transport": "ble", "frame": 182,
             "files": {crid + ".fit": {"before": {"hex": fit_c.hex(), "size": len(fit_c),
                                                  "crc32": crc_c, "type": "road"},
                                       "after": {"hex": fit_c2.hex(), "size": len(fit_c2),
                                                 "crc32": binascii.crc32(fit_c2),
                                                 "type": "gravel"}}},
             "exchanges": ex_changed},
            {"name": "ble: profile.get on a device without it", "transport": "ble",
             "frame": 182, "exchanges": ex_old},
        ],
    }


def dumps(doc):
    return json.dumps(doc, indent=1, sort_keys=False) + "\n"


def main(argv):
    text = dumps(build())
    if "--check" in argv:
        with open(OUT) as f:
            old = f.read()
        if old != text:
            sys.stderr.write("vectors.json differs from the generator's output\n")
            return 1
        return 0
    with open(OUT, "w") as f:
        f.write(text)
    print("wrote", OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
