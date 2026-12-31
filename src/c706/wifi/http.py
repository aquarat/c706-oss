# SPDX-License-Identifier: GPL-3.0-or-later
"""A small HTTP/1.1 server on asyncio streams (MicroPython and CPython), for
the hotspot's web app (docs/design/wifi-admin.md).

    srv = Server(handler, max_conn=6)
    await srv.start(host, port)          srv.port is the bound port
    srv.close()

`await handler(req, resp)` answers one request. `req`: method, path, query
(dict of decoded values), headers (lower-case names), length (the body's
Content-Length), remaining, peer, and `await req.read(n)` for the body in
pieces (never more than what is left). `resp`: `await resp.send(status,
body, ctype, headers)`, `await resp.json(obj, status)`, `await resp.file(
path, ctype, name)` (streams a file in BLOCK pieces), `await resp.start(
status, length, ctype, headers)` + `await resp.write(data)` for anything else.

Keep-alive is the default (Safari reuses connections): a connection serves
requests until the client closes it, asks for `Connection: close`, stays
idle for IDLE_S, or a request fails. A body the handler left unread is
drained when small (under DRAIN_MAX) and otherwise closes the connection.
Request lines and headers are capped (HEAD_MAX bytes, HEADERS_MAX lines);
over max_conn connections a new one gets 503 and is closed.
"""

import asyncio

from c706 import compat

IDLE_S = 15
HEAD_TIMEOUT_S = 10
BODY_TIMEOUT_S = 30
WRITE_TIMEOUT_S = 30
HEAD_MAX = 8192
HEADERS_MAX = 40
DRAIN_MAX = 65536
BLOCK = 4096

REASONS = {200: "OK", 201: "Created", 204: "No Content", 400: "Bad Request",
           403: "Forbidden", 404: "Not Found", 405: "Method Not Allowed",
           409: "Conflict", 411: "Length Required", 413: "Payload Too Large",
           415: "Unsupported Media Type", 431: "Request Header Fields Too Large",
           500: "Internal Server Error", 503: "Service Unavailable",
           507: "Insufficient Storage"}


class HttpError(Exception):
    """args: (status, message)."""


def unquote(s, plus=False):
    """Percent-decoding (and '+' as space in a query) to a str; invalid UTF-8
    raises HttpError(400)."""
    if plus:
        s = s.replace("+", " ")
    if "%" not in s:
        return s
    out = bytearray()
    b = s.encode()
    i = 0
    n = len(b)
    while i < n:
        c = b[i]
        if c == 37 and i + 2 < n:
            try:
                out.append(int(bytes(b[i + 1:i + 3]).decode(), 16))
                i += 3
                continue
            except ValueError:
                pass
        out.append(c)
        i += 1
    try:
        return bytes(out).decode()
    except UnicodeError:
        raise HttpError(400, "bad encoding")


def parse_query(q):
    out = {}
    if not q:
        return out
    for part in q.split("&"):
        if not part:
            continue
        i = part.find("=")
        if i < 0:
            out[unquote(part, True)] = ""
        else:
            out[unquote(part[:i], True)] = unquote(part[i + 1:], True)
    return out


def parse_head(lines):
    """[request line, header lines...] (str, no CRLF) -> (method, target,
    version, headers). Raises HttpError(400) on a malformed head."""
    if not lines:
        raise HttpError(400, "empty request")
    f = lines[0].split(" ")
    if len(f) != 3 or not f[2].startswith("HTTP/1."):
        raise HttpError(400, "bad request line")
    method, target, version = f
    if not target.startswith("/"):
        # absolute form (a proxy request): keep only the path
        k = target.find("://")
        if k < 0:
            raise HttpError(400, "bad target")
        k = target.find("/", k + 3)
        target = target[k:] if k >= 0 else "/"
    headers = {}
    for ln in lines[1:]:
        k = ln.find(":")
        if k <= 0:
            raise HttpError(400, "bad header")
        headers[ln[:k].strip().lower()] = ln[k + 1:].strip()
    return method, target, version, headers


class Request:
    def __init__(self, reader, method, target, version, headers, peer=None):
        self.reader = reader
        self.method = method
        self.version = version
        self.headers = headers
        self.peer = peer
        q = target.find("?")
        self.path = unquote(target[:q] if q >= 0 else target)
        self.query = parse_query(target[q + 1:] if q >= 0 else "")
        te = headers.get("transfer-encoding")
        if te is not None and te.lower() != "identity":
            raise HttpError(411, "chunked bodies are not accepted")
        cl = headers.get("content-length")
        if cl is None:
            self.length = 0
        else:
            try:
                self.length = int(cl)
            except ValueError:
                raise HttpError(400, "bad length")
            if self.length < 0:
                raise HttpError(400, "bad length")
        self.remaining = self.length
        self._continue = (headers.get("expect", "").lower() == "100-continue")
        self.writer = None

    def keep_alive(self):
        c = self.headers.get("connection", "").lower()
        if self.version == "HTTP/1.0":
            return c == "keep-alive"
        return c != "close"

    async def read(self, n=BLOCK):
        """Up to n bytes of the body (b"" once it is all read)."""
        if self.remaining <= 0:
            return b""
        if self._continue and self.writer is not None:
            self._continue = False
            self.writer.write(b"HTTP/1.1 100 Continue\r\n\r\n")
            await self.writer.drain()
        if n > self.remaining:
            n = self.remaining
        b = await asyncio.wait_for(self.reader.read(n), BODY_TIMEOUT_S)
        if not b:
            raise OSError("body cut short")
        self.remaining -= len(b)
        return b


class Response:
    def __init__(self, writer, keep):
        self.w = writer
        self.keep = keep
        self.started = False
        self.status = None
        self.bytes = 0

    def _head(self, status, length, ctype, headers):
        h = ["HTTP/1.1 %d %s" % (status, REASONS.get(status, "Status"))]
        if ctype:
            h.append("Content-Type: " + ctype)
        if status != 204:
            h.append("Content-Length: %d" % length)
        h.append("Cache-Control: no-store")
        h.append("Connection: " + ("keep-alive" if self.keep else "close"))
        if headers:
            for k in headers:
                h.append("%s: %s" % (k, headers[k]))
        return ("\r\n".join(h) + "\r\n\r\n").encode()

    async def _drain(self):
        await asyncio.wait_for(self.w.drain(), WRITE_TIMEOUT_S)

    async def start(self, status, length, ctype=None, headers=None):
        if self.started:
            raise OSError("response already started")
        self.started = True
        self.status = status
        self.w.write(self._head(status, length, ctype, headers))

    async def write(self, data):
        self.w.write(data)
        self.bytes += len(data)
        await self._drain()

    async def send(self, status, body=b"", ctype="text/plain; charset=utf-8", headers=None):
        if isinstance(body, str):
            body = body.encode()
        await self.start(status, len(body), ctype, headers)
        if body:
            self.w.write(body)
            self.bytes += len(body)
        await self._drain()

    async def json(self, obj, status=200):
        import json
        await self.send(status, json.dumps(obj), "application/json")

    async def error(self, status, msg):
        await self.json({"error": msg}, status)

    async def file(self, path, ctype="application/octet-stream", name=None, size=None,
                   on_progress=None):
        """Stream a file (BLOCK at a time, the buffer reused)."""
        if size is None:
            size = compat.file_size(path)
        if size is None:
            raise HttpError(404, "not found")
        hdr = None
        if name is not None:
            hdr = {"Content-Disposition": 'attachment; filename="%s"' % name}
        f = open(path, "rb")
        try:
            await self.start(200, size, ctype, hdr)
            buf = bytearray(BLOCK)
            mv = memoryview(buf)
            left = size
            while left > 0:
                n = f.readinto(buf)
                if not n:
                    break
                if n > left:
                    n = left
                await self.write(mv[:n])
                left -= n
                if on_progress is not None:
                    on_progress(size - left, size)
            if left:
                self.keep = False       # the file shrank: the length is wrong now
        finally:
            f.close()


class Server:
    def __init__(self, handler, max_conn=6, idle_s=IDLE_S, log=None):
        self.handler = handler
        self.max_conn = max_conn
        self.idle_s = idle_s
        self.log = log
        self.srv = None
        self.port = None
        self.conns = []           # writers of open connections
        self.requests = 0
        self.errors = 0
        self.refused = 0

    async def start(self, host, port):
        self.srv = await asyncio.start_server(self._conn, host, port, backlog=4)
        self.port = port
        socks = getattr(self.srv, "sockets", None)      # CPython (port 0 in the simulator)
        if socks:
            try:
                self.port = socks[0].getsockname()[1]
            except (OSError, IndexError, AttributeError):
                pass
        return self

    def close(self):
        if self.srv is not None:
            self.srv.close()
            self.srv = None
        for w in list(self.conns):
            try:
                w.close()
            except OSError:
                pass
        self.conns = []

    async def _conn(self, reader, writer):
        if len(self.conns) >= self.max_conn:
            self.refused += 1
            try:
                # read the head first: closing with unread data makes the
                # client's stack reset the connection and drop the 503
                await self._read_head(reader, 2)
            except (OSError, asyncio.TimeoutError, HttpError, ValueError):
                pass
            try:
                r = Response(writer, False)
                await r.send(503, "Busy", headers={"Retry-After": "1"})
            except (OSError, asyncio.TimeoutError):
                pass
            await _close(writer)
            return
        self.conns.append(writer)
        try:
            peer = writer.get_extra_info("peername")
        except (AttributeError, TypeError):
            peer = None
        try:
            first = True
            while True:
                if not await self._one(reader, writer, peer, HEAD_TIMEOUT_S if first
                                       else self.idle_s):
                    break
                first = False
        except (OSError, asyncio.TimeoutError, ValueError, EOFError):
            pass
        finally:
            if writer in self.conns:
                self.conns.remove(writer)
            await _close(writer)

    async def _read_head(self, reader, timeout):
        lines = []
        total = 0
        while True:
            ln = await asyncio.wait_for(reader.readline(), timeout)
            if not ln:
                if lines:
                    raise HttpError(400, "head cut short")
                return None
            total += len(ln)
            if total > HEAD_MAX or len(lines) > HEADERS_MAX:
                raise HttpError(431, "head too large")
            ln = ln.rstrip(b"\r\n")
            if not ln:
                if not lines:
                    continue          # tolerate a stray CRLF between requests
                return lines
            try:
                lines.append(ln.decode())
            except UnicodeError:
                raise HttpError(400, "bad head")
            timeout = HEAD_TIMEOUT_S

    async def _one(self, reader, writer, peer, timeout):
        """Serve one request; False to close the connection."""
        resp = Response(writer, False)
        try:
            lines = await self._read_head(reader, timeout)
            if lines is None:
                return False
            m, t, v, h = parse_head(lines)
            req = Request(reader, m, t, v, h, peer)
            req.writer = writer
        except HttpError as e:
            self.errors += 1
            await resp.error(e.args[0], e.args[1])
            return False
        self.requests += 1
        resp.keep = req.keep_alive()
        try:
            await self.handler(req, resp)
        except HttpError as e:
            if resp.started:
                return False
            resp.keep = resp.keep and req.remaining <= DRAIN_MAX
            await resp.error(e.args[0], e.args[1])
        except (OSError, asyncio.TimeoutError):
            raise
        except Exception as e:      # noqa: BLE001 - one bad request must not end the server
            self.errors += 1
            if self.log is not None:
                self.log("http: %s %s: %r" % (req.method, req.path, e))
            if resp.started:
                return False
            resp.keep = False
            await resp.error(500, "internal error")
            return False
        if not resp.started:
            await resp.send(204, b"", None)
        if req.remaining:
            if req.remaining > DRAIN_MAX:
                return False
            while req.remaining:
                await req.read(BLOCK)
        return resp.keep


async def _close(writer):
    try:
        writer.close()
        await writer.wait_closed()
    except (OSError, AttributeError, asyncio.TimeoutError):
        pass
