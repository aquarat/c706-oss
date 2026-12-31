# SPDX-License-Identifier: GPL-3.0-or-later
"""The link protocol engine: control ops, bulk transfers, events.

docs/design/link-protocol.md is the contract; this module implements the
device side once for every transport.

    eng = Engine(device, dev_key=False)       one per device
    s = eng.session(transport)                one per connection
    await s.handle(chan, frame)               every frame received
    s.close()                                 when the connection ends
    eng.event({"evt": ...})                   to every authenticated session

`device` (c706.link.device.AppDevice on the firmware, fakes in tests):
    .board .fw .dev_id .root            text, text, text, storage root or None
    battery() free_kb() rec_state() utc()
    set_time(unix_s, tz_offset_s or None)
    log_bytes() -> bytes                 logs.get snapshot (JSON lines)
  optional (route ops; without them the engine converts uploads itself):
    route_busy() -> bool                 a route conversion runs or waits
    route_job() -> store.ImportJob/None  the latest conversion (route.job of a
                                         session that has committed no upload)
    route_import(path, name, job, fmt, sha256) -> job, or None (no storage):
                                         into the app's one import queue
    route_delete(id) -> bool
  optional (nav ops, 3.10; without them they answer "unknown op"):
    nav_goto(lat_e7, lon_e7, name, go) -> state text; LinkError("busy")
    nav_status() -> dict                 the nav.status result
    nav_cancel()
    nav_recent() -> [{"lat", "lon", "name", "t"}], newest first
  optional (profile.get, 3.11; without it the op answers "unknown op"):
    profile() -> dict                    units, clock, zone references and bounds
                                         (device.profile_info)

`transport`:
    .kind                "ble" or "tcp"
    .max_frame           frame size the transport allows now (BLE: MTU - 3, capped)
    .secure              BLE: link encrypted (TCP: False)
    .bonded              BLE: link bonded
    async send(chan, data) -> bool   False when the link is gone; must copy
                                     `data` (a memoryview into a reused buffer)
                                     if it keeps it past the await

Memory: a transfer streams from the file through one BLOCK-sized read buffer
and one frame-sized chunk buffer; nothing holds a whole ride. A route upload
(c706.link.upload) writes through one BLOCK-sized buffer.
"""

import asyncio

from c706 import compat
from c706.link import cbor
from c706.link import frames as F
from c706.link.auth import KeyStore, client_mac, device_mac, equal, random_bytes
from c706.link.store import BLOCK, LinkError, RideStore, crc32, valid_id
from c706.link import upload as U

PRE_AUTH = ("info", "auth.challenge", "auth.prove")
FEAT = ["rides", "logs", "mint", "routes", "events", "nav"]
NAV_NAME_MAX = 48             # characters of a destination's name (longer ones are cut)
NAV_NAME_BYTES = 80           # ... and bytes of UTF-8: the replies with a name fit MIN_FRAME
TIME_MIN_MS = 1577836800000
TIME_MAX_MS = 4102444800000


def _uint(req, key, maxv=0xFFFFFFFF):
    v = req.get(key)
    if v is None:
        return None
    if not isinstance(v, int) or isinstance(v, bool) or v < 0 or v > maxv:
        raise LinkError("bad request")
    return v


def _bytes(req, key, n, optional=False):
    v = req.get(key)
    if v is None and optional:
        return None
    if not isinstance(v, (bytes, bytearray)) or len(v) != n:
        raise LinkError("bad request")
    return bytes(v)


def _ride(req):
    rid = req.get("ride")
    if not valid_id(rid):
        raise LinkError("bad request")
    return rid


class _FileSource:
    def __init__(self, path, offset):
        self.f = open(path, "rb")
        if offset:
            self.f.seek(offset)

    def readinto(self, mv):
        return self.f.readinto(mv)

    def close(self):
        f = self.f
        self.f = None
        if f is not None:
            f.close()


class _BytesSource:
    def __init__(self, data, offset):
        self.data = data
        self.pos = offset

    def readinto(self, mv):
        n = min(len(mv), len(self.data) - self.pos)
        mv[:n] = self.data[self.pos:self.pos + n]
        self.pos += n
        return n

    def close(self):
        self.data = b""


class Transfer:
    def __init__(self, xfer, src, size, offset, win, rid=None):
        self.xfer = xfer
        self.src = src
        self.size = size
        self.offset = offset
        self.win = win
        self.rid = rid
        self.acked = None          # latest acked seq; None: window not honoured
        self.ev = asyncio.Event()
        self.task = None
        self.sent = 0              # chunks sent
        self.done = False
        self.credit_timeouts = 0


class Engine:
    def __init__(self, device, dev_key=False):
        self.device = device
        self.keys = KeyStore(device.root, dev_key)
        self.sessions = []
        self._store = None
        self.route_job = None       # conversion run by the engine (no route_import hook)
        self.stats = {"requests": 0, "errors": 0, "chunks": 0, "credit_timeouts": 0,
                      "chunks_in": 0}

    def store(self):
        if self._store is None:
            self._store = RideStore(self.device.root)     # LinkError("no storage") without root
        return self._store

    def session(self, transport):
        s = Session(self, transport)
        self.sessions.append(s)
        return s

    def _drop(self, s):
        if s in self.sessions:
            self.sessions.remove(s)

    def status(self):
        try:
            rides, unsynced = self.store().counts()
        except LinkError:
            rides = unsynced = 0
        return {"rec": self.device.rec_state(), "rides": rides, "unsynced": unsynced,
                "free_kb": self.device.free_kb(), "bat": self.device.battery()}

    def event(self, evt):
        """Send an event map to every authenticated session (fire and forget)."""
        data = cbor.encode(evt)
        for s in list(self.sessions):
            if s.authed():
                try:
                    asyncio.create_task(s.send(F.CH_STATUS, data))
                except RuntimeError:
                    pass
        listeners = getattr(self, "on_event", None)
        if listeners is not None:
            listeners(evt)

    async def abort_ride(self, rid, reason=b"deleted"):
        """End every session's transfer of ride `rid` with an ABORT chunk
        (another transport, e.g. the hotspot's web app, deletes the ride)."""
        for s in list(self.sessions):
            try:
                await s._abort_ride(rid, reason)
            except OSError:
                pass

    # ---- routes ---------------------------------------------------------------

    def current_job(self):
        f = getattr(self.device, "route_job", None)
        j = f() if f is not None else None
        return j if j is not None else self.route_job

    def route_busy(self):
        f = getattr(self.device, "route_busy", None)
        if f is not None and f():
            return True
        j = self.route_job
        return j is not None and j.state == "converting"

    def start_route_import(self, path, name, fmt, sha):
        from c706.route.store import ImportJob
        job = ImportJob(name, self._route_done)
        self.route_job = job
        f = getattr(self.device, "route_import", None)
        if f is None:
            asyncio.create_task(self._route_import(path, name, job, fmt, sha))
        elif f(path, name, job, fmt, sha) is None:
            # never a second conversion beside the app's queue
            job.fail("no storage")
        return job

    async def _route_import(self, path, name, job, fmt, sha):
        """Convert an upload here (no app: unix port, tools, tests), one step
        at a time, yielding between steps."""
        from c706.route import store as RS
        h = []
        try:
            for p in RS.import_file_steps(self.device.root, path, name, None, h,
                                          self.device.utc(), fmt, sha):
                job.progress = p
                await asyncio.sleep(0)
        except (ValueError, OSError, MemoryError) as e:
            job.fail(RS.error_text(e))
            return
        if h:
            job.finish(h[0])
        else:
            job.fail("not imported")

    def _route_done(self, job):
        if job.state == "done":
            nm = job.name
            try:
                from c706.route import store as RS
                e = RS.entry(RS.load_index(self.device.root), job.route)
                if e is not None:
                    nm = str(e.get("name") or nm)
            except (OSError, ValueError):
                pass
            self.event({"evt": "route_added", "route": job.route, "name": nm[:U.ROW_NAME]})
        else:
            self.event({"evt": "route_failed", "name": job.name[:U.JOB_TEXT],
                        "err": (job.err or "")[:U.JOB_TEXT * 2]})

    def ride_saved(self, path):
        """The recorder finished a ride at `path`."""
        name = path.rsplit("/", 1)[-1]
        if not name.endswith(".fit"):
            return
        rid = name[:-4]
        if self._store is not None:
            self._store.reload()
        gaps = False
        try:
            from c706 import compat
            from c706.link.store import fit_summary
            size = compat.file_size(path) or 0
            gaps = fit_summary(path, size)[3]
        except OSError:
            size = 0
        evt = {"evt": "ride_saved", "ride": rid, "size": size}
        if gaps:
            evt["gaps"] = True           # the file holds less than the ride recorded
        self.event(evt)


    def ride_changed(self, rid):
        """The type of finished ride `rid` was changed on the device
        (c706.record.retype): its file has the same id and size and other
        bytes. Clients are told; a transfer of the ride that is running
        ends (the bytes it sent are the old file's)."""
        st = self._store
        if st is not None:
            st.reload()
        evt = {"evt": "ride_changed", "ride": rid}
        try:
            st = self.store()
            size = st.check(rid)
            evt["size"] = size
            kind = st.entry(rid, size).get("type")
            if kind:
                evt["type"] = kind
        except Exception:       # noqa: BLE001 - LinkError, OSError: the event still says which ride
            pass
        self.event(evt)
        if self.sessions:
            try:
                asyncio.create_task(self.abort_ride(rid, b"changed"))
            except RuntimeError:
                pass


class Session:
    def __init__(self, engine, transport):
        self.engine = engine
        self.t = transport
        self._authed = False
        self._req_frame = None
        self._nonce = None
        self._xfer_id = 0
        self.xfer = None
        self.up = None             # upload.Upload in progress
        self.job = None            # store.ImportJob of this session's last route.commit
        self.closed = False
        self._after = None

    # ---- state ------------------------------------------------------------

    def authed(self):
        if self.t.kind == "ble":
            return bool(self.t.secure)
        return self._authed

    def frame(self):
        f = self.t.max_frame
        if self._req_frame is not None and self._req_frame < f:
            f = self._req_frame
        return f

    def win(self):
        return F.WIN_BLE if self.t.kind == "ble" else F.WIN_TCP

    def up_win(self):
        return F.WIN_UP_BLE if self.t.kind == "ble" else F.WIN_UP_TCP

    async def send(self, chan, data):
        if self.closed:
            return False
        try:
            return await self.t.send(chan, data)
        except OSError:
            return False

    def close(self):
        self.closed = True
        self._stop_xfer()
        self._stop_up()
        self.engine._drop(self)

    # ---- input ------------------------------------------------------------

    async def handle(self, chan, data):
        if chan == F.CH_BULK:
            await self._on_bulk(data)
            return
        if chan != F.CH_CTRL:
            return            # nothing is read from status
        rid = 0
        try:
            try:
                req = cbor.decode(data)
            except ValueError:
                raise LinkError("bad request")
            if not isinstance(req, dict):
                raise LinkError("bad request")
            rid = req.get("id")
            if rid is not None and (not isinstance(rid, int) or isinstance(rid, bool)
                                    or rid < 0 or rid > 0xFFFF):
                rid = 0
                raise LinkError("bad request")
            op = req.get("op")
            if not isinstance(op, str):
                raise LinkError("bad request")
            if op == "ack":
                self._on_ack(req)
                return
            self.engine.stats["requests"] += 1
            if self.t.kind == "ble" and self.t.max_frame < F.MIN_FRAME:
                raise LinkError("mtu")
            if op not in PRE_AUTH and not self.authed():
                raise LinkError("unauthorized")
            fn = OPS.get(op)
            if fn is None:
                raise LinkError("unknown op")
            res = await fn(self, req)
            if rid is not None:
                await self._reply(rid, res)
            after = getattr(self, "_after", None)
            if after is not None:
                self._after = None
                after()
        except LinkError as e:
            self._drop_after()
            if rid is not None:
                await self._error(rid, e.args[0] if e.args else "internal")
        except OSError:
            self._drop_after()
            if rid is not None:
                await self._error(rid, "io")
        except Exception as e:     # noqa: BLE001 - one bad request must not kill the link
            self._drop_after()
            _record(e)
            if rid is not None:
                await self._error(rid, "internal")

    def _drop_after(self):
        self.engine.stats["errors"] += 1
        if self._after is not None:
            self._after = None
            self._stop_xfer()          # a transfer was set up but never announced

    async def _reply(self, rid, res):
        d = {"id": rid, "ok": True}
        if res:
            for k in res:
                d[k] = res[k]
        data = cbor.encode(d)
        if len(data) > self.frame():
            if self._after is not None:
                self._after = None
                self._stop_xfer()
            await self._error(rid, "too big")
            return
        await self.send(F.CH_CTRL, data)

    async def _error(self, rid, err):
        await self.send(F.CH_CTRL, cbor.encode({"id": rid, "ok": False, "err": err}))

    # ---- transfers --------------------------------------------------------

    def _new_xfer_id(self):
        self._xfer_id = self._xfer_id % 255 + 1
        return self._xfer_id

    def _stop_up(self):
        up = self.up
        self.up = None
        if up is not None:
            try:
                up.close()
            except OSError:
                pass

    async def _on_bulk(self, data):
        """A client chunk of the session's upload (7.1)."""
        up = self.up
        if up is None or not self.authed():
            return
        try:
            seq, flags, x, payload = F.parse_chunk(data)
        except ValueError:
            return
        if x != up.xfer:
            return                  # stale
        self.engine.stats["chunks_in"] += 1
        try:
            r = up.take(seq, flags, payload)
        except OSError:
            r = up._stop("io")
        if r is None:
            return
        if r == "ack":
            await self.send(F.CH_CTRL, cbor.encode({"op": "ack", "xfer": x,
                                                    "seq": up.last_seq()}))
        else:
            await self.send(F.CH_BULK, F.chunk(up.seq, F.F_LAST | F.F_ABORT, x, r.encode()))

    def _on_ack(self, req):
        x = self.xfer
        if x is None or not self.authed():
            return
        xid = req.get("xfer")
        seq = req.get("seq")
        if xid != x.xfer or not isinstance(seq, int) or isinstance(seq, bool):
            return
        x.acked = seq & 0xFFFF
        x.ev.set()

    def _stop_xfer(self):
        x = self.xfer
        self.xfer = None
        if x is None:
            return None
        if x.task is not None and not x.done:
            x.task.cancel()
        try:
            x.src.close()
        except OSError:
            pass
        return x

    def _new_xfer(self, src, size, offset, rid=None):
        self._stop_xfer()
        self._stop_up()
        x = Transfer(self._new_xfer_id(), src, size, offset, self.win(), rid)
        self.xfer = x

        def start():
            if self.xfer is x and not self.closed:
                x.task = asyncio.create_task(self._run_xfer(x))
        self._after = start
        return {"xfer": x.xfer, "size": size, "crc32": None, "offset": offset, "win": x.win}

    async def _run_xfer(self, x):
        frame = self.frame()
        pmax = frame - F.CHUNK_HDR
        cbuf = bytearray(frame)
        cmv = memoryview(cbuf)
        blk = bytearray(BLOCK)
        bmv = memoryview(blk)
        bpos = 0
        blen = 0
        pos = x.offset
        seq = 0
        try:
            while True:
                if x.acked is not None and ((seq - x.acked) & 0xFFFF) > x.win:
                    x.ev.clear()
                    try:
                        await asyncio.wait_for(x.ev.wait(), F.CREDIT_WAIT_MS / 1000)
                    except asyncio.TimeoutError:
                        x.acked = None
                        x.credit_timeouts += 1
                        self.engine.stats["credit_timeouts"] += 1
                    continue
                n = x.size - pos
                if n > pmax:
                    n = pmax
                k = 0
                while k < n:
                    if bpos >= blen:
                        blen = x.src.readinto(bmv)
                        bpos = 0
                        if not blen:
                            raise OSError("short read")
                    m = n - k
                    if m > blen - bpos:
                        m = blen - bpos
                    cmv[F.CHUNK_HDR + k:F.CHUNK_HDR + k + m] = bmv[bpos:bpos + m]
                    k += m
                    bpos += m
                last = pos + n >= x.size
                F.chunk_into(cbuf, seq, F.F_LAST if last else 0, x.xfer)
                if not await self.send(F.CH_BULK, cmv[:F.CHUNK_HDR + n]):
                    break
                self.engine.stats["chunks"] += 1
                x.sent += 1
                pos += n
                seq = (seq + 1) & 0xFFFF
                if last:
                    break
                await asyncio.sleep(0)
        except OSError:
            await self.send(F.CH_BULK, F.chunk(seq, F.F_LAST | F.F_ABORT, x.xfer, b"io"))
        finally:
            x.done = True
            try:
                x.src.close()
            except OSError:
                pass
            if self.xfer is x:
                self.xfer = None

    async def _abort_ride(self, rid, reason):
        x = self.xfer
        if x is not None and x.rid == rid:
            seq = x.sent
            self._stop_xfer()
            await self.send(F.CH_BULK, F.chunk(seq, F.F_LAST | F.F_ABORT, x.xfer, reason))


# ---- ops --------------------------------------------------------------------


async def op_info(s, req):
    f = req.get("frame")
    if f is not None:
        if not isinstance(f, int) or isinstance(f, bool) or f < 0:
            raise LinkError("bad request")
        s._req_frame = f if f > F.MIN_FRAME else F.MIN_FRAME
    d = s.engine.device
    return {"proto": F.PROTO, "fw": d.fw, "board": d.board, "dev": d.dev_id,
            "bat": d.battery(), "free_kb": d.free_kb(), "frame": s.frame(),
            "rec": d.rec_state(), "auth": s.authed(), "time": d.utc(), "feat": FEAT}


async def op_status(s, req):
    return s.engine.status()


async def op_time_set(s, req):
    ms = _uint(req, "unix_ms", maxv=1 << 63)
    if ms is None or not (TIME_MIN_MS <= ms < TIME_MAX_MS):
        raise LinkError("bad request")
    tz = req.get("tz_offset_s")
    if tz is not None:
        if not isinstance(tz, int) or isinstance(tz, bool) or not (-50400 <= tz <= 50400):
            raise LinkError("bad request")
    s.engine.device.set_time(ms // 1000, tz)
    return None


async def op_ride_list(s, req):
    off = _uint(req, "offset")
    if off is None:
        off = 0
    uns = req.get("unsynced", False)
    if not isinstance(uns, bool):
        raise LinkError("bad request")
    rid = req.get("id", 0)
    frame = s.frame()

    def fits(rows):
        return len(cbor.encode({"id": rid, "ok": True, "rides": rows, "next": 0xFFFFFFFF})) <= frame
    rows, nxt = s.engine.store().rows(off, uns, fits)
    res = {"rides": rows}
    if nxt is not None:
        res["next"] = nxt
    return res


async def op_ride_get(s, req):
    rid = _ride(req)
    off = _uint(req, "offset")
    if off is None:
        off = 0
    st = s.engine.store()
    size = st.check(rid)
    if off > size:
        raise LinkError("bad offset")
    c = await st.crc(rid, size, asyncio.sleep)
    src = _FileSource(st.path(rid), off)
    res = s._new_xfer(src, size, off, rid)
    res["crc32"] = c
    return res


async def op_ride_ack(s, req):
    rid = _ride(req)
    c = _uint(req, "crc32")
    await s.engine.store().ack(rid, c)
    return None


async def op_ride_del(s, req):
    rid = _ride(req)
    c = _uint(req, "crc32")
    force = req.get("force", False)
    if not isinstance(force, bool):
        raise LinkError("bad request")
    st = s.engine.store()
    st.check(rid)
    if force or st.synced(rid):
        await s._abort_ride(rid, b"deleted")
    await st.delete(rid, c, force)
    return None


class _LogSource(_FileSource):
    """An event log file read for a transfer: the log does not rotate it meanwhile."""

    def __init__(self, path, offset, size, ev):
        _FileSource.__init__(self, path, offset)
        self.left = size - offset
        self.ev = ev
        if ev is not None:
            ev.hold()

    def readinto(self, mv):
        if self.left <= 0:
            return 0
        if len(mv) > self.left:
            mv = mv[:self.left]
        n = self.f.readinto(mv)
        self.left -= n or 0
        return n

    def close(self):
        _FileSource.close(self)
        ev = self.ev
        self.ev = None
        if ev is not None:
            ev.release()


async def _crc_n(path, size):
    """CRC-32 of the first `size` bytes of a file, yielding between blocks."""
    buf = bytearray(BLOCK)
    mv = memoryview(buf)
    c = 0
    left = size
    f = open(path, "rb")
    try:
        while left > 0:
            n = f.readinto(mv[:left] if left < BLOCK else buf)
            if not n:
                break
            c = crc32(mv[:n], c)
            left -= n
            await asyncio.sleep(0)
    finally:
        f.close()
    return c


async def op_logs_get(s, req):
    off = _uint(req, "offset")
    if off is None:
        off = 0
    name = req.get("name")
    if name is not None and name != "crash":
        return await _events_get(s, name, off)
    data = s.engine.device.log_bytes()
    if off > len(data):
        raise LinkError("bad offset")
    res = s._new_xfer(_BytesSource(data, off), len(data), off)
    res["crc32"] = crc32(data)
    return res


async def _events_get(s, name, off):
    """logs.get of the event log ("events") or the file before it ("events.1")."""
    if name not in ("events", "events.1"):
        raise LinkError("bad request")
    root = s.engine.device.root
    if root is None:
        raise LinkError("no storage")
    from c706.diag import evlog
    ev = evlog.get()
    if ev is not None and name == "events":
        ev.flush()
    p = evlog.path_of(root, name + ".log")
    size = compat.file_size(p)
    if size is None:
        raise LinkError("not found")
    if off > size:
        raise LinkError("bad offset")
    c = await _crc_n(p, size)
    res = s._new_xfer(_LogSource(p, off, size, ev), size, off)
    res["crc32"] = c
    return res


async def op_xfer_cancel(s, req):
    s._stop_xfer()
    s._stop_up()
    return None


# ---- routes (3.9) -----------------------------------------------------------------


def _root(s):
    r = s.engine.device.root
    if r is None:
        raise LinkError("no storage")
    return r


async def op_route_list(s, req):
    from c706.route import store as RS
    off = _uint(req, "offset")
    if off is None:
        off = 0
    idx = RS.load_index(_root(s))
    lst = idx["routes"]
    rid = req.get("id", 0)
    frame = s.frame()
    rows = []
    i = off
    while i < len(lst):
        rows.append(U.route_row(lst[i], idx.get("active")))
        if len(cbor.encode({"id": rid, "ok": True, "routes": rows, "next": 0xFFFFFFFF})) > frame \
                and len(rows) > 1:
            rows.pop()
            break
        i += 1
    res = {"routes": rows}
    if i < len(lst):
        res["next"] = i
    return res


async def op_route_put(s, req):
    from c706.route import store as RS
    root = _root(s)
    name = req.get("name")
    if not isinstance(name, str) or not 1 <= len(name) <= U.NAME_MAX:
        raise LinkError("bad request")
    size = _uint(req, "size")
    if size is None:
        raise LinkError("bad request")
    sha = U.hexdigest(_bytes(req, "sha256", 32))
    fmt = req.get("fmt")
    if fmt is None:
        fmt = RS.file_format(name)
    elif not isinstance(fmt, str):
        raise LinkError("bad request")
    if fmt not in RS.FORMATS:
        raise LinkError("bad format")
    if size < 1 or size > U.MAX_SIZE:
        raise LinkError("too large")
    s._stop_xfer()
    s._stop_up()
    have = RS.find_sha(RS.load_index(root), sha)
    if have is not None:
        return {"route": have}
    if s.engine.route_busy():
        raise LinkError("busy")
    free = s.engine.device.free_kb()
    if free is not None and free * 1024 < size - U.kept(root, sha, size) + U.SPARE:
        raise LinkError("no space")
    up = U.Upload(root, s._new_xfer_id(), name, size, sha, fmt, s.up_win())
    s.up = up
    return {"xfer": up.xfer, "offset": up.offset(), "win": up.win}


async def op_route_commit(s, req):
    up = s.up
    if up is None:
        raise LinkError("no upload")
    s.up = None
    try:
        path = await up.commit(asyncio.sleep)
    finally:
        up.close()
    if s.engine.route_busy():
        raise LinkError("busy")
    s.job = s.engine.start_route_import(path, up.name, up.fmt, up.sha)
    return None


async def op_route_job(s, req):
    # the session's own upload once it committed one (external review 261230
    # finding 31d, decision 261230-220300-176), else the latest conversion
    j = s.job if s.job is not None else s.engine.current_job()
    if j is None:
        return {"state": "idle"}
    d = {"state": j.state, "name": j.name[:U.JOB_TEXT]}
    if j.state == "converting":
        p = int(j.progress * 100)
        d["pct"] = 0 if p < 0 else 100 if p > 100 else p
    elif j.state == "done":
        d["route"] = j.route
    else:
        d["err"] = (j.err or "")[:U.JOB_TEXT * 2]
    return d


async def op_route_del(s, req):
    from c706.route import store as RS
    rid = req.get("route")
    if not U.valid_route_id(rid):
        raise LinkError("bad request")
    root = _root(s)
    f = getattr(s.engine.device, "route_delete", None)
    ok = f(rid) if f is not None else RS.delete(root, rid)
    if not ok:
        raise LinkError("not found")
    return None


# ---- navigation (3.10) --------------------------------------------------------------


def _nav(s, name):
    f = getattr(s.engine.device, name, None)
    if f is None:
        raise LinkError("unknown op")
    return f


def _coord(req, key, lim):
    v = req.get(key)
    if not isinstance(v, int) or isinstance(v, bool) or v < -lim or v > lim:
        raise LinkError("bad request")
    return v


async def op_nav_goto(s, req):
    f = _nav(s, "nav_goto")
    lat = _coord(req, "lat", 900000000)
    lon = _coord(req, "lon", 1800000000)
    name = req.get("name", "")
    go = req.get("go", False)
    if not isinstance(name, str) or not isinstance(go, bool):
        raise LinkError("bad request")
    return {"nav": f(lat, lon, compat.clip_text(name, NAV_NAME_MAX, NAV_NAME_BYTES), go)}


async def op_nav_status(s, req):
    return _nav(s, "nav_status")()


async def op_nav_cancel(s, req):
    _nav(s, "nav_cancel")()
    return None


async def op_nav_recent(s, req):
    f = _nav(s, "nav_recent")
    off = _uint(req, "offset")
    if off is None:
        off = 0
    lst = f()
    rid = req.get("id", 0)
    frame = s.frame()
    rows = []
    i = off
    while i < len(lst):
        e = lst[i]
        t = e.get("t")
        if isinstance(t, bool) or not isinstance(t, int) or t < 0:
            t = 0                      # never a reason for "internal" (finding nav-11)
        rows.append({"lat": e["lat"], "lon": e["lon"],
                     "name": compat.clip_text(str(e.get("name") or ""), NAV_NAME_MAX,
                                              NAV_NAME_BYTES), "t": t})
        if len(cbor.encode({"id": rid, "ok": True, "places": rows, "next": 0xFFFFFFFF})) > frame \
                and len(rows) > 1:
            rows.pop()
            break
        i += 1
    res = {"places": rows}
    if i < len(lst):
        res["next"] = i
    return res


# ---- rider profile (3.11) --------------------------------------------------------------


async def op_profile_get(s, req):
    return _nav(s, "profile")()       # (_nav: any optional device method, "unknown op" without)


async def op_auth_challenge(s, req):
    s._nonce = random_bytes(16)
    return {"nonce": s._nonce, "dev": s.engine.device.dev_id}


async def op_auth_prove(s, req):
    nonce = s._nonce
    s._nonce = None
    kid = _bytes(req, "kid", 8)
    cn = _bytes(req, "cnonce", 16)
    mac = _bytes(req, "mac", 32)
    if nonce is None:
        raise LinkError("no challenge")
    key = s.engine.keys.lookup(kid)
    if key is None:
        raise LinkError("unknown key")
    if not equal(client_mac(key, nonce, cn), mac):
        raise LinkError("bad mac")
    s._authed = True
    return {"mac": device_mac(key, nonce, cn)}


async def op_auth_mint(s, req):
    if s.t.kind != "ble" or not s.t.secure or not s.t.bonded:
        raise LinkError("not bonded")
    name = req.get("name", "")
    if not isinstance(name, str):
        raise LinkError("bad request")
    kid, key = s.engine.keys.mint(name[:32], s.engine.device.utc())
    return {"kid": kid, "key": key}


async def op_auth_revoke(s, req):
    kid = _bytes(req, "kid", 8, optional=True)
    n = s.engine.keys.revoke(kid)
    if kid is not None and n == 0:
        raise LinkError("not found")
    return {"n": n}


OPS = {
    "info": op_info,
    "status": op_status,
    "time.set": op_time_set,
    "ride.list": op_ride_list,
    "ride.get": op_ride_get,
    "ride.ack": op_ride_ack,
    "ride.del": op_ride_del,
    "logs.get": op_logs_get,
    "xfer.cancel": op_xfer_cancel,
    "route.list": op_route_list,
    "route.put": op_route_put,
    "route.commit": op_route_commit,
    "route.job": op_route_job,
    "route.del": op_route_del,
    "nav.goto": op_nav_goto,
    "nav.status": op_nav_status,
    "nav.cancel": op_nav_cancel,
    "nav.recent": op_nav_recent,
    "profile.get": op_profile_get,
    "auth.challenge": op_auth_challenge,
    "auth.prove": op_auth_prove,
    "auth.mint": op_auth_mint,
    "auth.revoke": op_auth_revoke,
}


def _record(e):
    try:
        from c706.diag import crashlog
        crashlog.record_exception(e, "exception", "link")
    except Exception:     # noqa: BLE001 - logging must never raise here
        pass
