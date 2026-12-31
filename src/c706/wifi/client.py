# SPDX-License-Identifier: GPL-3.0-or-later
"""HTTP(S) client for downloads over a joined Wi-Fi network
(docs/design/map-install.md; decision 261230-132600-134).

asyncio streams, the same code on MicroPython 1.29 and CPython. One request
per connection ("Connection: close"), bodies read into the caller's buffer,
so memory stays bounded whatever the size of the file.

    resp = await get(url, {"Range": "bytes=1000-"})   # follows redirects
    resp.status, resp.headers (lower-case names), resp.length
    n = await resp.readinto(mv)       # 1..len(mv) bytes; 0 at the end of the body
    resp.close()

    status, headers, body = await get_bytes(url, limit=262144)    # the catalogue

    prog = Progress()
    res = await supervised(coro, prog, stall_ms, stop)   # the timeout on every read

    resp.timing = [0, 0, 0]           # optional: readinto() then adds, per call, the
                                      # microseconds waited for the socket to have
                                      # data, the microseconds inside the socket's
                                      # own read (TLS included), and the reads that
                                      # found a TLS record incomplete

None of the calls above times out by itself: a transfer runs under
supervised(), which cancels it when `prog.note()` was not called for
stall_ms (connecting, the TLS handshake, the response head and every body
read count as progress), or when stop() returns true. One timer per transfer
instead of asyncio.wait_for() around each read, which starts two tasks per
call on MicroPython. Only the name lookup (socket.getaddrinfo) blocks.

HTTPS checks the server's certificate chain and host name against Mozilla's
root store: on CPython the system's, on MicroPython the roots in
c706.wifi.certs. No authority is pinned. The device cannot hold the whole
store parsed (mbedtls copies every trusted certificate into internal RAM),
so the roots are tried in the small groups of certs.GROUPS: a handshake that
fails only because the chain ends at a root that is not in the group is
tried again with the next group, until one fits or every root was tried.
trust_group() is the group that fits (the installer keeps it, so the search
runs once). A certificate with the wrong name or outside its dates fails at
once.

Errors are HttpError(text, kind): kind "dns", "connect", "tls", "timeout",
"closed" (the connection ended inside the body), "proto" (not HTTP, head too
large, bad chunk), "redirect", "insecure" (secure_only and an address that
is not https://).
"""

import asyncio

from c706 import compat

HEAD_MAX = 8192             # status line plus headers
HEAD_LINES = 64
MAX_REDIRECTS = 4
STALL_MS = 20000
USER_AGENT = "c706"


class HttpError(Exception):
    def __init__(self, text, kind="proto"):
        super().__init__(text, kind)
        self.text = text
        self.kind = kind


class Stopped(Exception):
    """supervised(): stop() returned true."""


class Progress:
    """Shared by a transfer and its supervisor: when it last moved, bytes so far."""

    def __init__(self):
        self.t = compat.ticks_ms()
        self.n = 0

    def note(self, n=0):
        self.t = compat.ticks_ms()
        self.n += n


def split_url(url):
    """(scheme, host, port, path) of an http or https URL."""
    i = url.find("://")
    if i < 0:
        raise HttpError("bad URL", "proto")
    scheme = url[:i].lower()
    if scheme not in ("http", "https"):
        raise HttpError("unsupported URL scheme", "proto")
    rest = url[i + 3:]
    j = rest.find("/")
    k = rest.find("?")
    if j < 0 or (0 <= k < j):
        j = k if k >= 0 else len(rest)
        path = "/" + rest[j:]
    else:
        path = rest[j:]
    hostport = rest[:j]
    if "@" in hostport:
        raise HttpError("bad URL", "proto")
    port = 443 if scheme == "https" else 80
    if hostport.startswith("["):
        e = hostport.find("]")
        host = hostport[1:e]
        tail = hostport[e + 1:]
        if tail.startswith(":"):
            port = int(tail[1:])
    elif ":" in hostport:
        host, p = hostport.rsplit(":", 1)
        try:
            port = int(p)
        except ValueError:
            raise HttpError("bad URL", "proto")
    else:
        host = hostport
    if not host:
        raise HttpError("bad URL", "proto")
    h = path.find("#")
    if h >= 0:
        path = path[:h]
    return scheme, host, port, path


def join_url(base, loc):
    """A Location header against the URL that answered."""
    if "://" in loc:
        return loc
    scheme, host, port, path = split_url(base)
    default = 443 if scheme == "https" else 80
    origin = scheme + "://" + host + ("" if port == default else ":%d" % port)
    if loc.startswith("//"):
        return scheme + ":" + loc
    if loc.startswith("/"):
        return origin + loc
    q = path.find("?")
    if q >= 0:
        path = path[:q]
    return origin + path[:path.rfind("/") + 1] + loc


_TLS = None
_GROUP = 0              # index into certs.GROUPS of the roots in _TLS


def trust_group():
    """The group of roots in use (the one the last handshake checked against)."""
    return _GROUP


def set_trust_group(i):
    """Start with group i (kept from an earlier session)."""
    global _GROUP, _TLS
    try:
        from c706.wifi import certs
        n = len(certs.GROUPS)
    except ImportError:
        n = 1
    i = i if isinstance(i, int) and 0 <= i < n else 0
    if i != _GROUP:
        _GROUP = i
        _TLS = None


def tls_context():
    """The client TLS context: certificate chain and host name checked. On
    MicroPython it trusts the current group of certs.ROOTS."""
    global _TLS
    if _TLS is None:
        import ssl
        if compat.MICROPYTHON:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx.verify_mode = ssl.CERT_REQUIRED
            from c706.wifi import certs
            g = certs.GROUPS[_GROUP]
            for i in range(g[0], g[0] + g[1]):
                ctx.load_verify_locations(cadata=certs.ROOTS[i])
        else:
            ctx = ssl.create_default_context()
        _TLS = ctx
    return _TLS


def drop_tls():
    """Free the TLS context (the parsed root certificates)."""
    global _TLS
    _TLS = None
    _collect()


def _collect():
    import gc
    gc.collect()


def _unknown_root(text):
    """True when a handshake failed only because the chain's root is not
    among the trusted ones (mbedtls's verify text), so another group of
    roots may fit. A wrong name or a date problem is not that."""
    t = text.lower()
    if "not correctly signed by the trusted ca" not in t:
        return False
    return "validity" not in t and "expired" not in t and "does not match" not in t


def _close(w):
    """Close a stream writer (MicroPython's Stream.close() does nothing)."""
    if w is None:
        return
    s = getattr(w, "s", None)
    try:
        if s is not None:
            s.close()
        else:
            w.close()
    except (OSError, RuntimeError, AttributeError):
        pass


def _readable(s):
    # MicroPython's Stream.readinto() is these two steps: wait in the loop's
    # I/O queue until the socket is readable, then one socket read. Taken
    # apart here so that the wait and the read can be timed separately.
    yield _core._io_queue.queue_read(s)


_core = None
if compat.MICROPYTHON:
    try:
        from asyncio import core as _core
        _core._io_queue.queue_read      # noqa: B018 - the attribute must exist
    except (ImportError, AttributeError):
        _core = None


class _Conn:
    def __init__(self, r, w):
        self.r = r
        self.w = w
        self.pre = b""          # bytes read from the stream and not yet consumed
        self.po = 0
        self._into = hasattr(r, "readinto")
        self.timing = None      # [wait us, socket us, incomplete reads] when asked for

    async def _raw(self, mv):
        r = self.r
        tm = self.timing
        if tm is not None:
            return await self._raw_timed(mv, tm)
        if self._into:
            while True:
                n = await r.readinto(mv)
                if n is not None:       # None: a TLS record is not complete yet
                    return n
        data = await r.read(len(mv))
        n = len(data)
        mv[:n] = data
        return n

    async def _raw_timed(self, mv, tm):
        """_raw() with the time waited for the socket and the time inside its
        read added to tm. On CPython the two cannot be told apart: all of it
        counts as waiting."""
        r = self.r
        us = compat.ticks_us
        diff = compat.ticks_diff
        s = getattr(r, "s", None) if (_core is not None and self._into) else None
        while True:
            t0 = us()
            if s is not None:
                await _readable(s)
                t1 = us()
                n = s.readinto(mv)
                tm[0] += diff(t1, t0)
                tm[1] += diff(us(), t1)
            elif self._into:
                n = await r.readinto(mv)
                tm[0] += diff(us(), t0)
            else:
                data = await r.read(len(mv))
                n = len(data)
                mv[:n] = data
                tm[0] += diff(us(), t0)
            if n is not None:           # None: a TLS record is not complete yet
                return n
            tm[2] += 1

    async def recv_into(self, mv):
        """1..len(mv) bytes into mv; 0 when the peer closed."""
        have = len(self.pre) - self.po
        if have > 0:
            n = have if have < len(mv) else len(mv)
            mv[:n] = self.pre[self.po:self.po + n]
            self.po += n
            if self.po >= len(self.pre):
                self.pre = b""
                self.po = 0
            return n
        return await self._raw(mv)

    async def line(self, limit):
        """One line without its CRLF; HttpError when longer than limit or cut."""
        tmp = None
        while True:
            i = self.pre.find(b"\n", self.po)
            if i >= 0:
                ln = self.pre[self.po:i]
                self.po = i + 1
                if self.po >= len(self.pre):
                    self.pre = b""
                    self.po = 0
                if ln.endswith(b"\r"):
                    ln = ln[:-1]
                if len(ln) > limit:
                    raise HttpError("response head too large", "proto")
                return ln
            if len(self.pre) - self.po > limit:
                raise HttpError("response head too large", "proto")
            if tmp is None:
                tmp = bytearray(512)
            n = await self._raw(memoryview(tmp))
            if n == 0:
                raise HttpError("connection closed", "closed")
            self.pre = self.pre[self.po:] + bytes(tmp[:n])
            self.po = 0

    def close(self):
        _close(self.w)
        self.w = None
        self.r = None


class Response:
    def __init__(self, conn, status, headers, url):
        self._c = conn
        self.status = status
        self.headers = headers
        self.url = url
        self.got = 0
        self.length = None
        self._chunked = False
        self._left = 0          # bytes left in the current chunk
        self._first = True
        self._done = False
        te = headers.get("transfer-encoding", "").lower()
        if "chunked" in te:
            self._chunked = True
        else:
            cl = headers.get("content-length")
            if cl is not None:
                try:
                    self.length = int(cl)
                except ValueError:
                    raise HttpError("bad Content-Length", "proto")
                if self.length < 0:
                    raise HttpError("bad Content-Length", "proto")
        if status in (204, 304) or 100 <= status < 200:
            self.length = 0
            self._chunked = False

    async def readinto(self, mv):
        """Body bytes into mv: 1..len(mv), or 0 at the end. HttpError "closed"
        when the connection ends before the body does."""
        if self._done or len(mv) == 0:
            return 0
        c = self._c
        if self._chunked:
            if self._left == 0:
                if not self._first:
                    await c.line(8)                     # the CRLF after a chunk
                self._first = False
                ln = await c.line(256)
                semi = ln.find(b";")
                if semi >= 0:
                    ln = ln[:semi]
                try:
                    self._left = int(ln.strip(), 16)
                except ValueError:
                    raise HttpError("bad chunk size", "proto")
                if self._left == 0:
                    for _ in range(HEAD_LINES):         # trailers
                        if not await c.line(HEAD_MAX):
                            break
                    self._done = True
                    return 0
            want = self._left if self._left < len(mv) else len(mv)
            n = await c.recv_into(mv[:want])
            if n == 0:
                raise HttpError("connection closed in the body", "closed")
            self._left -= n
            self.got += n
            return n
        if self.length is not None:
            left = self.length - self.got
            if left <= 0:
                self._done = True
                return 0
            n = await c.recv_into(mv[:left] if left < len(mv) else mv)
            if n == 0:
                raise HttpError("connection closed in the body", "closed")
            self.got += n
            return n
        n = await c.recv_into(mv)       # no length: the body ends with the connection
        if n == 0:
            self._done = True
        self.got += n
        return n

    @property
    def timing(self):
        return self._c.timing if self._c is not None else None

    @timing.setter
    def timing(self, tm):
        if self._c is not None:
            self._c.timing = tm

    def close(self):
        if self._c is not None:
            self._c.close()
            self._c = None


def _oserror_text(e):
    a = e.args
    if len(a) > 1 and isinstance(a[1], str):
        t = a[1]
    elif a:
        t = str(a[0])
    else:
        t = type(e).__name__
    return " ".join(t.split())          # mbedtls's verify text has line breaks


async def request(url, headers=None, tls=None, prog=None):
    """One GET; returns the Response whatever its status. tls: an
    ssl.SSLContext for https; by default tls_context(), and on MicroPython
    the groups of the root store one after another until the server's chain
    checks out."""
    if tls is not None or not compat.MICROPYTHON or not url.lower().startswith("https://"):
        return await _request(url, headers, tls, prog)
    global _GROUP, _TLS
    from c706.wifi import certs
    n = len(certs.GROUPS)
    start = _GROUP
    for _ in range(n):
        try:
            return await _request(url, headers, None, prog)
        except HttpError as e:
            if e.kind != "tls" or not _unknown_root(e.text):
                raise
        # not one of these roots: the next group. The context goes now: its
        # copies of the roots are internal RAM, which the Python heap's own
        # collections do not watch
        _GROUP = (_GROUP + 1) % n
        _TLS = None
        _collect()
    _GROUP = start
    raise HttpError("the certificate is not from an authority in the root store", "tls")


async def _request(url, headers, tls, prog):
    scheme, host, port, path = split_url(url)
    ctx = None
    if scheme == "https":
        try:
            ctx = tls if tls is not None else tls_context()
        except (OSError, ValueError, ImportError) as e:
            raise HttpError("TLS not available: %s" % (e,), "tls")
    if prog is not None:
        prog.note()
    try:
        if ctx is not None:
            r, w = await asyncio.open_connection(host, port, ssl=ctx, server_hostname=host)
        else:
            r, w = await asyncio.open_connection(host, port)
    except HttpError:
        raise
    except (OSError, ValueError) as e:
        kind = "connect"
        name = type(e).__name__
        if name == "gaierror" or (e.args and e.args[0] in (-2, -3, -202, -11001)):
            kind = "dns"
        elif "SSL" in name or "Certificate" in name:
            kind = "tls"
        raise HttpError(_oserror_text(e), kind)
    conn = _Conn(r, w)
    try:
        default = 443 if scheme == "https" else 80
        req = ["GET ", path, " HTTP/1.1\r\nHost: ", host]
        if port != default:
            req.append(":%d" % port)
        req.append("\r\nUser-Agent: " + USER_AGENT + "\r\nAccept-Encoding: identity\r\n"
                   "Connection: close\r\n")
        if headers:
            for k in headers:
                req.append("%s: %s\r\n" % (k, headers[k]))
        req.append("\r\n")
        try:
            w.write("".join(req).encode())
            await w.drain()                 # the TLS handshake completes here
            if prog is not None:
                prog.note()
            ln = await conn.line(HEAD_MAX)
        except HttpError:
            raise
        except (OSError, ValueError, EOFError) as e:
            # MicroPython reports a failed certificate check as OSError or
            # ValueError from the first write or read
            raise HttpError(_oserror_text(e), "tls" if ctx is not None else "connect")
        parts = ln.split(None, 2)
        if len(parts) < 2 or not parts[0].startswith(b"HTTP/1."):
            raise HttpError("not an HTTP response", "proto")
        try:
            status = int(parts[1])
        except ValueError:
            raise HttpError("not an HTTP response", "proto")
        hdrs = {}
        total = len(ln)
        for _ in range(HEAD_LINES + 1):
            ln = await conn.line(HEAD_MAX)
            if not ln:
                break
            total += len(ln)
            if total > HEAD_MAX:
                raise HttpError("response head too large", "proto")
            i = ln.find(b":")
            if i > 0:
                try:
                    hdrs[ln[:i].decode().strip().lower()] = ln[i + 1:].decode().strip()
                except (UnicodeError, ValueError):
                    pass
        else:
            raise HttpError("response head too large", "proto")
        if prog is not None:
            prog.note()
        return Response(conn, status, hdrs, url)
    except BaseException:       # noqa: BLE001 - also a cancel: the socket must go
        conn.close()
        raise


async def get(url, headers=None, tls=None, prog=None, redirects=MAX_REDIRECTS,
              secure_only=False):
    """GET following redirects (301, 302, 303, 307, 308; the same request
    headers, so a Range survives). secure_only: HTTPS at every step: an
    address that is not https://, the first one or a redirect's, is refused
    before any request to it (HttpError kind "insecure")."""
    n = 0
    while True:
        if secure_only and url[:8].lower() != "https://":
            raise HttpError("redirect to an address that is not HTTPS" if n
                            else "the address is not HTTPS", "insecure")
        resp = await request(url, headers, tls, prog)
        if resp.status not in (301, 302, 303, 307, 308):
            return resp
        loc = resp.headers.get("location")
        resp.close()
        if not loc:
            raise HttpError("redirect without an address", "redirect")
        n += 1
        if n > redirects:
            raise HttpError("too many redirects", "redirect")
        url = join_url(url, loc)


async def get_bytes(url, limit=262144, tls=None, prog=None, secure_only=False, headers=None):
    """(status, headers, body) of a small document; HttpError "proto" when
    the body is longer than limit. The body of an answer that is not 200 is
    not read (b"")."""
    resp = await get(url, headers, tls, prog, secure_only=secure_only)
    try:
        if resp.status != 200:
            return resp.status, resp.headers, b""       # an error page is not read
        if resp.length is not None and resp.length > limit:
            raise HttpError("document too large", "proto")
        buf = bytearray(2048)
        mv = memoryview(buf)
        out = bytearray()
        while True:
            n = await resp.readinto(mv)
            if n == 0:
                break
            if len(out) + n > limit:
                raise HttpError("document too large", "proto")
            out.extend(mv[:n])
            if prog is not None:
                prog.note(n)
        return resp.status, resp.headers, bytes(out)
    finally:
        resp.close()


async def _capture(coro, box):
    # an exception must not end the task unretrieved (MicroPython would hand
    # it to the loop's exception handler before the supervisor looks)
    try:
        box.append((True, await coro))
    except Exception as e:      # noqa: BLE001
        box.append((False, e))


async def supervised(coro, prog, stall_ms=STALL_MS, stop=None, poll_ms=100):
    """Run coro as a task and return its result (or raise its exception).
    HttpError "timeout" when prog was not noted for stall_ms; Stopped when
    stop() returns true. Either way the task is cancelled first, so its
    `finally` blocks close the connection."""
    box = []
    prog.note()
    task = asyncio.create_task(_capture(coro, box))
    why = None
    try:
        while not box and not task.done():
            await asyncio.sleep(poll_ms / 1000)
            if box:
                break
            if stop is not None and stop():
                why = Stopped()
                break
            if compat.ticks_diff(compat.ticks_ms(), prog.t) >= stall_ms:
                why = HttpError("no data for %d s" % (stall_ms // 1000), "timeout")
                break
    finally:
        if not box:
            task.cancel()
            try:
                await task
            except BaseException:   # noqa: BLE001 - CancelledError from the cancelled task
                pass
    if why is not None:
        raise why
    if not box:
        raise HttpError("transfer ended", "closed")
    ok, val = box[0]
    if ok:
        return val
    raise val


_MONTHS = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")


def parse_http_date(s):
    """Seconds since 1970 of an HTTP Date header ("Wed, 30 Dec 2026 12:34:56
    GMT"), or None."""
    try:
        p = s.replace(",", " ").split()
        day = int(p[1])
        mon = _MONTHS.index(p[2][:3].lower()) + 1
        year = int(p[3])
        hh, mm, ss = [int(x) for x in p[4].split(":")]
    except (ValueError, IndexError, AttributeError):
        return None
    if year < 2000 or not 1 <= day <= 31:
        return None
    # days since 1970-01-01 (civil-from-days, Howard Hinnant)
    y = year - (1 if mon <= 2 else 0)
    era = y // 400
    yoe = y - era * 400
    doy = (153 * (mon + (-3 if mon > 2 else 9)) + 2) // 5 + day - 1
    doe = yoe * 365 + yoe // 4 - yoe // 100 + doy
    days = era * 146097 + doe - 719468
    return days * 86400 + hh * 3600 + mm * 60 + ss
