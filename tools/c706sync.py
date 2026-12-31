# SPDX-License-Identifier: GPL-3.0-or-later
"""c706sync: rides off the C706 (or the simulator) and up to Strava, from a desktop.

    c706sync.py list   [device] [--all]
    c706sync.py pull   [device] --out DIR [--all] [--no-ack]
    c706sync.py logs   [device] [--out FILE]                 (TCP only)
    c706sync.py route-push [device] FILE... [--name NAME] [--no-wait]   (TCP only)
    c706sync.py route-list [device]                          (TCP only)
    c706sync.py route-del  [device] ID                       (TCP only)
    c706sync.py strava auth   [--creds FILE]
    c706sync.py strava upload [--creds FILE] (--dir DIR | FILE...)

device, one of:
    --tcp HOST[:PORT]     the link protocol over TCP (docs/design/link-protocol.md);
                          default 127.0.0.1:7060, the simulator (tools/sim.sh)
    --serial PORT         the raw REPL on USB (/dev/ttyACM0): files read from
                          <root>/c706/rides like mpremote cp
    --repl-cmd "CMD"      the raw REPL of a program (the MicroPython unix port)

TCP keys: --key-file FILE (64 hex digits, or JSON {"key": hex}) or
C706_LINK_KEY_FILE; without one the public development key (simulator, unix
port). A C706 mints a key over its bonded BLE link (auth.mint).

`pull` fetches the rides not yet acknowledged (all with --all) into DIR as
<id>.fit, resuming a <id>.fit.part left by a dropped link, checks size and
CRC-32 against the device, renames, then acknowledges the ride (ride.ack
with the CRC) so it is not offered again. `route-push` uploads GPX / FIT / .c7r
files (route.put, resumed after a dropped link, route.commit) and waits for
the device to convert each (route.job). Strava credentials: --creds FILE or
C706_STRAVA_CREDS (tools/c706sync_strava.py); docs/design/sync.md.
"""

import argparse
import base64
import binascii
import hashlib
import json
import os
import shlex
import socket
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (os.path.join(ROOT, "src"), HERE):
    if p not in sys.path:
        sys.path.insert(0, p)

from c706.link import auth, cbor  # noqa: E402
from c706.link import frames as F  # noqa: E402

ENV_KEY = "C706_LINK_KEY_FILE"
MAX_RESUMES = 5


class SyncError(Exception):
    pass


class LinkFailure(SyncError):
    """The device answered ok: false; .err is the protocol's err text."""

    def __init__(self, op, err):
        SyncError.__init__(self, "%s: %s" % (op, err))
        self.err = err


class Interrupted(SyncError):
    """An upload stopped (device ABORT, no ack in time): route.put again."""


class Gap(SyncError):
    """A chunk went missing: resume from .good bytes."""

    def __init__(self, good):
        SyncError.__init__(self, "missing chunk after %d bytes" % good)
        self.good = good


# ---- TCP client ---------------------------------------------------------------------


def load_key(path=None):
    path = path or os.environ.get(ENV_KEY)
    if not path:
        return auth.DEV_KEY
    with open(os.path.expanduser(path)) as f:
        text = f.read().strip()
    if text.startswith("{"):
        text = json.loads(text)["key"]
    key = bytes.fromhex(text)
    if len(key) != 32:
        raise SyncError("%s: a key is 32 bytes (64 hex digits)" % path)
    return key


class LinkClient:
    def __init__(self, host="127.0.0.1", port=F.TCP_PORT, key=None, frame=None, timeout=10.0):
        self.host = host
        self.port = port
        self.key = key if key is not None else auth.DEV_KEY
        self.frame_req = frame
        self.timeout = timeout
        self.sock = None
        self.parser = None
        self.queue = []
        self.next_id = 1
        self.info = None
        self.events = []
        self.bytes_in = 0

    def connect(self):
        self.close()
        s = socket.create_connection((self.host, self.port), self.timeout)
        s.settimeout(self.timeout)
        s.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.sock = s
        self.parser = F.RecordParser(max_len=0xFFFF)
        self.queue = []
        args = {"frame": self.frame_req} if self.frame_req else {}
        self.info = self.request("info", **args)
        if self.info.get("proto") != F.PROTO:
            raise SyncError("device speaks protocol %r, this tool %d"
                            % (self.info.get("proto"), F.PROTO))
        if not self.info.get("auth"):
            self.authenticate()
        return self.info

    def close(self):
        if self.sock is not None:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None

    def authenticate(self):
        ch = self.request("auth.challenge")
        cn = os.urandom(16)
        mac = auth.client_mac(self.key, ch["nonce"], cn)
        r = self.request("auth.prove", kid=auth.kid_of(self.key), cnonce=cn, mac=mac)
        if not auth.equal(r["mac"], auth.device_mac(self.key, ch["nonce"], cn)):
            raise SyncError("the device's answer does not match the key")

    def _send(self, chan, data):
        self.sock.sendall(F.record(chan, data))

    def _recv(self, timeout=None):
        if timeout is not None:
            self.sock.settimeout(timeout)
        try:
            return self._recv1(timeout or self.timeout)
        finally:
            if timeout is not None:
                self.sock.settimeout(self.timeout)

    def _recv1(self, timeout):
        while not self.queue:
            try:
                d = self.sock.recv(65536)
            except socket.timeout:
                raise SyncError("no answer from the device in %.0f s" % timeout)
            if not d:
                raise ConnectionError("link closed by the device")
            self.bytes_in += len(d)
            self.queue.extend(self.parser.feed(d))
        return self.queue.pop(0)

    def send_raw(self, msg):
        self._send(F.CH_CTRL, cbor.encode(msg))

    def request(self, op, **args):
        rid = self.next_id
        self.next_id = (self.next_id + 1) & 0xFFFF
        msg = {"id": rid, "op": op}
        msg.update(args)
        self._send(F.CH_CTRL, cbor.encode(msg))
        while True:
            chan, frame = self._recv()
            if chan == F.CH_STATUS:
                self.events.append(cbor.decode(frame))
                continue
            if chan != F.CH_CTRL:
                continue              # a stale chunk of an earlier transfer
            r = cbor.decode(frame)
            if r.get("id") != rid:
                continue
            if not r.get("ok"):
                raise LinkFailure(op, r.get("err", "?"))
            return r

    def rides(self, unsynced=False):
        out = []
        off = 0
        while True:
            args = {"offset": off}
            if unsynced:
                args["unsynced"] = True
            r = self.request("ride.list", **args)
            out.extend(r["rides"])
            nxt = r.get("next")
            if nxt is None:
                return out
            if nxt <= off:
                raise SyncError("ride.list did not advance (%d after %d)" % (nxt, off))
            off = nxt

    def fetch(self, op, sink, offset=0, progress=None, **args):
        """Run a transfer (ride.get / logs.get) from `offset`; sink(bytes) gets
        the payloads in order. -> the response (size, crc32 ...). Raises Gap
        on a missing chunk, LinkFailure on ok: false, ConnectionError when
        the link drops."""
        r = self.request(op, offset=offset, **args)
        xfer = r["xfer"]
        win = max(2, int(r.get("win", 16)))
        every = max(1, win // 2)
        expect = 0
        got = offset
        n = 0
        while True:
            chan, frame = self._recv()
            if chan == F.CH_STATUS:
                self.events.append(cbor.decode(frame))
                continue
            if chan != F.CH_BULK:
                continue
            seq, flags, x, payload = F.parse_chunk(frame)
            if x != xfer:
                continue
            if flags & F.F_ABORT:
                raise SyncError("transfer stopped by the device: %s"
                                % bytes(payload).decode(errors="replace"))
            if seq != expect:
                try:
                    self.request("xfer.cancel")
                except SyncError:
                    pass
                raise Gap(got)
            if payload:
                sink(bytes(payload))
                got += len(payload)
            expect = (expect + 1) & 0xFFFF
            n += 1
            if progress is not None:
                progress(got, r["size"])
            if flags & F.F_LAST:
                if got != r["size"]:
                    raise SyncError("transfer ended at %d of %d bytes" % (got, r["size"]))
                return r
            if n % every == 0:
                self.send_raw({"op": "ack", "xfer": xfer, "seq": seq})


    # ---- route upload (link-protocol.md 3.9, 7.1) ----------------------------------

    def upload(self, r, data, progress=None, ack_wait=5.0):
        """Send data[offset:] for a route.put response `r`, within the credit
        window, until the device acknowledges the LAST chunk. Raises
        Interrupted on an ABORT chunk or when no ack comes in ack_wait s."""
        xfer, pos, win = r["xfer"], r["offset"], max(1, int(r["win"]))
        size = len(data)
        if pos >= size:
            return
        pmax = int(self.info["frame"]) - F.CHUNK_HDR
        n = 0               # chunks sent
        acked = -1          # last chunk acknowledged
        while True:
            while pos < size and n <= acked + win:
                part = data[pos:pos + pmax]
                last = pos + len(part) >= size
                self._send(F.CH_BULK, F.chunk(n & 0xFFFF, F.F_LAST if last else 0, xfer, part))
                pos += len(part)
                n += 1
            if acked == n - 1 and pos >= size:
                return
            try:
                chan, frame = self._recv(ack_wait)
            except SyncError:
                raise Interrupted("no acknowledgement from the device in %.0f s" % ack_wait)
            if chan == F.CH_STATUS:
                self.events.append(cbor.decode(frame))
            elif chan == F.CH_BULK:
                seq, flags, x, payload = F.parse_chunk(frame)
                if x == xfer and flags & F.F_ABORT:
                    raise Interrupted("upload stopped by the device: %s"
                                      % bytes(payload).decode(errors="replace"))
            elif chan == F.CH_CTRL:
                m = cbor.decode(frame)
                if m.get("op") == "ack" and m.get("xfer") == xfer and "id" not in m:
                    k = (n - 1) - (((n - 1) - m["seq"]) & 0xFFFF)
                    if k > acked:
                        acked = k
                    if progress is not None:
                        progress(min(size, r["offset"] + (acked + 1) * pmax), size)

    def routes(self):
        out = []
        off = 0
        while True:
            r = self.request("route.list", offset=off)
            out.extend(r["routes"])
            nxt = r.get("next")
            if nxt is None:
                return out
            if nxt <= off:
                raise SyncError("route.list did not advance (%d after %d)" % (nxt, off))
            off = nxt

    def wait_job(self, timeout=300.0, poll=0.5, sleep=time.sleep):
        """Poll route.job until the conversion ends. -> the final job map."""
        end = time.monotonic() + timeout
        while True:
            j = self.request("route.job")
            if j.get("state") != "converting":
                return j
            if time.monotonic() > end:
                raise SyncError("the device is still converting after %.0f s" % timeout)
            sleep(poll)


def push_route(cli, path, name=None, fmt=None, wait=True, log=print, retries=MAX_RESUMES,
               timeout=300.0):
    """Upload one route file and (with wait) wait for its conversion.
    -> the route id on the device (None without wait)."""
    with open(path, "rb") as f:
        data = f.read()
    name = name or os.path.basename(path)
    sha = hashlib.sha256(data).digest()
    args = {"name": name, "size": len(data), "sha256": sha}
    if fmt:
        args["fmt"] = fmt
    attempts = 0
    t0 = time.monotonic()
    while True:
        try:
            r = cli.request("route.put", **args)
            if "route" in r:
                log("%s: already on the device as %s" % (name, r["route"]))
                return r["route"]
            if r["offset"]:
                log("%s: resuming at %d of %d bytes" % (name, r["offset"], len(data)))
            cli.upload(r, data)
            cli.request("route.commit")
            break
        except LinkFailure as e:
            if e.err == "busy" and attempts < retries:
                attempts += 1
                log("%s: the device is converting another route, waiting" % name)
                cli.wait_job(timeout)
                continue
            if e.err in ("incomplete", "hash mismatch") and attempts < retries:
                attempts += 1
                continue
            raise
        except (Interrupted, ConnectionError, OSError) as e:
            attempts += 1
            if attempts > retries:
                raise SyncError("%s: %s" % (name, e))
            log("%s: %s; resuming" % (name, e))
            time.sleep(0.2)
            cli.connect()
    dt = time.monotonic() - t0
    log("%s: %d bytes sent in %.1f s" % (name, len(data), dt))
    if not wait:
        return None
    j = cli.wait_job(timeout)
    if j.get("state") == "done":
        log("%s: converted, route %s" % (name, j.get("route")))
        return j.get("route")
    raise SyncError("%s: the device did not convert it: %s" % (name, j.get("err", j)))


# ---- raw REPL (USB) -----------------------------------------------------------------


class PtyProcess:
    """A program's terminal as a byte transport (the MicroPython unix port's REPL)."""

    def __init__(self, cmd, env=None):
        import pty
        import subprocess
        m, s = pty.openpty()
        import tty
        tty.setraw(s)
        self.p = subprocess.Popen(cmd if isinstance(cmd, list) else shlex.split(cmd),
                                  stdin=s, stdout=s, stderr=s, close_fds=True, env=env)
        os.close(s)
        self.fd = m
        os.set_blocking(m, False)

    def read(self, n=4096, timeout=0.05):
        import select
        end = time.time() + timeout
        while True:
            r, _, _ = select.select([self.fd], [], [], max(0.0, end - time.time()))
            if r:
                try:
                    return os.read(self.fd, n)
                except (BlockingIOError, OSError):
                    return b""
            if time.time() >= end:
                return b""

    def write(self, b):
        view = memoryview(bytes(b))
        while view:
            try:
                k = os.write(self.fd, view)
            except BlockingIOError:
                time.sleep(0.002)
                continue
            view = view[k:]

    def close(self):
        try:
            self.p.kill()
            self.p.wait(5)
        except OSError:
            pass
        try:
            os.close(self.fd)
        except OSError:
            pass


LIST_CODE = """
import json, asyncio
from c706.link.store import RideStore
_s = RideStore(%r)
_r, _n = _s.rows(0, %r)
print(json.dumps(_r))
"""

GET_CODE = """
import binascii
_f = open(%r, 'rb')
_c = 0
_n = 0
while True:
    _b = _f.read(%d)
    if not _b:
        break
    _c = binascii.crc32(_b, _c)
    _n += len(_b)
    print(binascii.b2a_base64(_b).decode().strip())
_f.close()
print('END', _n, _c & 0xffffffff)
"""

ACK_CODE = """
import asyncio
from c706.link.store import RideStore
asyncio.run(RideStore(%r).ack(%r, %d))
print('ACK')
"""


class ReplDevice:
    """Rides over the raw REPL: lists and acknowledges through
    c706.link.store on the device (frozen there), reads files as base64."""

    def __init__(self, transport, root="/sd", reset=False, echo=None):
        from bringup_repl import RawRepl
        self.t = transport
        self.root = root
        self.reset = reset
        self.repl = RawRepl(transport, echo or (lambda *a: None))
        self.repl.enter()

    def rides(self, unsynced=False):
        return self.repl.eval_json(LIST_CODE % (self.root, bool(unsynced)), 60)

    def get(self, rid, chunk=768, progress=None):
        path = self.root.rstrip("/") + "/c706/rides/" + rid + ".fit"
        data = bytearray()
        end = [None]

        def line(ln):
            if ln.startswith("END "):
                f = ln.split()
                end[0] = (int(f[1]), int(f[2]))
            elif ln:
                data.extend(base64.b64decode(ln))
                if progress is not None:
                    progress(len(data), None)

        out, err = self.repl.exec_stream(GET_CODE % (path, chunk), line, idle_timeout=30)
        if err.strip():
            raise SyncError(err.strip().splitlines()[-1])
        if end[0] is None:
            raise SyncError("%s: transfer incomplete" % rid)
        size, crc = end[0]
        if size != len(data) or (binascii.crc32(bytes(data)) & 0xFFFFFFFF) != crc:
            raise SyncError("%s: size or CRC-32 mismatch after transfer" % rid)
        return bytes(data), crc

    def ack(self, rid, crc):
        out = self.repl.exec(ACK_CODE % (self.root, rid, crc), 30)
        if "ACK" not in out:
            raise SyncError("%s: acknowledge failed" % rid)

    def close(self):
        try:
            self.repl.exit()
            if self.reset:
                self.t.write(b"\x04")      # soft reset: the app starts again
        finally:
            self.t.close()


# ---- commands -------------------------------------------------------------------------


def _fmt_row(r):
    st = "-"
    if r.get("start"):
        st = time.strftime("%Y-%m-%d %H:%M", time.gmtime(r["start"])) + "Z"
    dur = "-" if r.get("dur") is None else "%d:%02d:%02d" % (
        r["dur"] // 3600, r["dur"] // 60 % 60, r["dur"] % 60)
    dist = "-" if r.get("dist") is None else "%.1f km" % (r["dist"] / 1000.0)
    return "%-19s %-17s %9s %9s %9d %s" % (r["id"], st, dur, dist, r["size"],
                                           "synced" if r.get("synced") else "new")


def _crc_file(path):
    c = 0
    with open(path, "rb") as f:
        while True:
            b = f.read(65536)
            if not b:
                return c & 0xFFFFFFFF
            c = binascii.crc32(b, c)


def pull_tcp(cli, out, unsynced=True, ack=True, log=print, retries=MAX_RESUMES):
    """Fetch rides into `out`; -> list of ride ids fetched (or already there)."""
    os.makedirs(out, exist_ok=True)
    done = []
    for row in cli.rides(unsynced):
        rid = row["id"]
        dst = os.path.join(out, rid + ".fit")
        part = dst + ".part"
        crc = None
        if os.path.exists(dst) and os.path.getsize(dst) == row["size"]:
            crc = _crc_file(dst)
        attempts = 0
        while crc is None:
            off = os.path.getsize(part) if os.path.exists(part) else 0
            if off > row["size"]:
                os.remove(part)
                off = 0
            try:
                with open(part, "ab") as f:
                    r = cli.fetch("ride.get", f.write, off, ride=rid)
            except Gap:
                attempts += 1
            except (ConnectionError, OSError, SyncError) as e:
                if isinstance(e, LinkFailure):
                    raise
                attempts += 1
                if attempts > retries:
                    raise SyncError("%s: %s" % (rid, e))
                log("%s: link lost at %d bytes, resuming" % (rid, os.path.getsize(part)))
                time.sleep(0.2)
                cli.connect()
                continue
            else:
                c = _crc_file(part)
                if os.path.getsize(part) == r["size"] and c == r["crc32"]:
                    os.replace(part, dst)
                    crc = c
                    break
                log("%s: CRC-32 mismatch, fetching again from the start" % rid)
                os.remove(part)
                attempts += 1
            if attempts > retries:
                raise SyncError("%s: gave up after %d attempts" % (rid, attempts))
        log("%s: %d bytes, CRC-32 %08x" % (rid, os.path.getsize(dst), crc))
        if ack:
            cli.request("ride.ack", ride=rid, crc32=crc)
        done.append(rid)
    return done


def pull_repl(dev, out, unsynced=True, ack=True, log=print):
    os.makedirs(out, exist_ok=True)
    done = []
    for row in dev.rides(unsynced):
        rid = row["id"]
        dst = os.path.join(out, rid + ".fit")
        if os.path.exists(dst) and os.path.getsize(dst) == row["size"]:
            crc = _crc_file(dst)
        else:
            data, crc = dev.get(rid)
            tmp = dst + ".part"
            with open(tmp, "wb") as f:
                f.write(data)
            os.replace(tmp, dst)
        log("%s: %d bytes, CRC-32 %08x" % (rid, os.path.getsize(dst), crc))
        if ack:
            dev.ack(rid, crc)
        done.append(rid)
    return done


def parse_hostport(s):
    if not s:
        return "127.0.0.1", F.TCP_PORT
    if ":" in s:
        h, p = s.rsplit(":", 1)
        return h or "127.0.0.1", int(p)
    return s, F.TCP_PORT


def open_device(a):
    if a.serial or a.repl_cmd:
        if a.serial:
            from bringup_repl import Serial
            t = Serial(a.serial)
        else:
            env = dict(os.environ)
            if a.repl_path:
                env["MICROPYPATH"] = a.repl_path + ":.frozen"     # keep the frozen asyncio
            t = PtyProcess(a.repl_cmd, env)
        return "repl", ReplDevice(t, a.root, reset=bool(a.serial) and not a.no_reset)
    host, port = parse_hostport(a.tcp)
    cli = LinkClient(host, port, load_key(a.key_file), a.frame)
    cli.connect()
    return "tcp", cli


def cmd_list(a):
    kind, dev = open_device(a)
    try:
        rows = dev.rides(not a.all)
    finally:
        dev.close()
    if not rows:
        print("no rides" if a.all else "no new rides")
    for r in rows:
        print(_fmt_row(r))
    return 0


def cmd_pull(a):
    kind, dev = open_device(a)
    try:
        if kind == "tcp":
            got = pull_tcp(dev, a.out, not a.all, not a.no_ack)
        else:
            got = pull_repl(dev, a.out, not a.all, not a.no_ack)
    finally:
        dev.close()
    print("%d ride(s) in %s" % (len(got), a.out))
    return 0


def cmd_logs(a):
    kind, dev = open_device(a)
    if kind != "tcp":
        dev.close()
        raise SyncError("logs: TCP only (over USB use tools/bringup.py)")
    buf = bytearray()
    try:
        r = dev.fetch("logs.get", buf.extend)
    finally:
        dev.close()
    if binascii.crc32(bytes(buf)) & 0xFFFFFFFF != r["crc32"]:
        raise SyncError("logs: CRC-32 mismatch")
    if a.out:
        with open(a.out, "wb") as f:
            f.write(buf)
    else:
        sys.stdout.write(buf.decode(errors="replace"))
    return 0


def _tcp_only(a, what):
    kind, dev = open_device(a)
    if kind != "tcp":
        dev.close()
        raise SyncError("%s: TCP only" % what)
    return dev


def _fmt_route(r):
    asc = "-" if r.get("asc") is None else "%d m" % r["asc"]
    return "%-34s %-32s %8.1f km %7s %2d climbs%s" % (
        r["id"], r["name"], r["dist"] / 1000.0, asc, r.get("climbs", 0),
        "  (loaded)" if r.get("active") else "")


def cmd_route_push(a):
    if a.name and len(a.files) > 1:
        raise SyncError("route-push: --name is for one file")
    dev = _tcp_only(a, "route-push")
    try:
        for p in a.files:
            push_route(dev, p, a.name, a.fmt, not a.no_wait)
    finally:
        dev.close()
    return 0


def cmd_route_list(a):
    dev = _tcp_only(a, "route-list")
    try:
        rows = dev.routes()
    finally:
        dev.close()
    if not rows:
        print("no routes")
    for r in rows:
        print(_fmt_route(r))
    return 0


def cmd_route_del(a):
    dev = _tcp_only(a, "route-del")
    try:
        dev.request("route.del", route=a.id)
    finally:
        dev.close()
    print("deleted", a.id)
    return 0


def cmd_strava(a):
    import c706sync_strava as S
    st = S.Strava(S.creds_path(a.creds), log=print)
    if a.action == "auth":
        print("Open this address, allow access, then paste the address you are sent to "
              "(or just its code):")
        print(st.authorize_url())
        code = input("code> ")
        st.exchange(code)
        return 0
    if a.dir:
        res = S.upload_folder(st, a.dir)
    else:
        if not a.files:
            raise SyncError("strava upload: give --dir DIR or FIT files")
        folder = os.path.dirname(os.path.abspath(a.files[0]))
        res = S.upload_folder(st, folder, [os.path.abspath(p) for p in a.files])
    bad = [r for r in res if r[1]["status"] == "error"]
    return 1 if bad else 0


def build_parser():
    ap = argparse.ArgumentParser(prog="c706sync", description="C706 rides to disk and Strava")
    sub = ap.add_subparsers(dest="cmd", required=True)

    def device_args(p):
        p.add_argument("--tcp", metavar="HOST[:PORT]", help="link over TCP (default 127.0.0.1:7060)")
        p.add_argument("--serial", metavar="PORT", help="raw REPL on a serial port")
        p.add_argument("--repl-cmd", metavar="CMD", help="raw REPL of a program (unix port)")
        p.add_argument("--repl-path", help="MICROPYPATH for --repl-cmd")
        p.add_argument("--root", default="/sd", help="device storage root for the REPL (/sd)")
        p.add_argument("--no-reset", action="store_true", help="serial: no soft reset at the end")
        p.add_argument("--key-file", help="TCP link key (default: %s or the development key)"
                       % ENV_KEY)
        p.add_argument("--frame", type=int, default=None, help="TCP: ask for this frame size")
        p.add_argument("--all", action="store_true", help="every ride, not only new ones")

    p = sub.add_parser("list", help="rides on the device")
    device_args(p)
    p = sub.add_parser("pull", help="fetch new rides and acknowledge them")
    device_args(p)
    p.add_argument("--out", required=True, help="folder for the FIT files")
    p.add_argument("--no-ack", action="store_true", help="do not mark rides as synced")
    p = sub.add_parser("logs", help="the device's crash log (TCP)")
    device_args(p)
    p.add_argument("--out", help="file to write (default: stdout)")
    p = sub.add_parser("route-push", help="upload GPX / FIT route files (TCP)")
    device_args(p)
    p.add_argument("files", nargs="+", help="GPX, FIT or .c7r files")
    p.add_argument("--name", help="file name to give the device (one file)")
    p.add_argument("--fmt", choices=("gpx", "fit", "c7r"), help="format (default: extension)")
    p.add_argument("--no-wait", action="store_true", help="do not wait for the conversion")
    p = sub.add_parser("route-list", help="routes on the device (TCP)")
    device_args(p)
    p = sub.add_parser("route-del", help="delete a route on the device (TCP)")
    device_args(p)
    p.add_argument("id", help="route id (route-list)")
    p = sub.add_parser("strava", help="Strava authorisation and uploads")
    p.add_argument("action", choices=("auth", "upload"))
    p.add_argument("--creds", help="credentials JSON (default: $C706_STRAVA_CREDS)")
    p.add_argument("--dir", help="upload: every .fit in this folder not uploaded yet")
    p.add_argument("files", nargs="*", help="upload: FIT files")
    return ap


def main(argv=None):
    a = build_parser().parse_args(argv)
    fn = {"list": cmd_list, "pull": cmd_pull, "logs": cmd_logs, "strava": cmd_strava,
          "route-push": cmd_route_push, "route-list": cmd_route_list,
          "route-del": cmd_route_del}[a.cmd]
    try:
        return fn(a)
    except (SyncError, OSError) as e:
        sys.stderr.write("c706sync: %s\n" % e)
        return 1
    except Exception as e:      # noqa: BLE001 - Strava errors etc. as one line
        if type(e).__name__ in ("StravaError", "RateLimited", "ReplError"):
            sys.stderr.write("c706sync: %s\n" % e)
            return 1
        raise


if __name__ == "__main__":
    sys.exit(main())
