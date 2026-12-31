# SPDX-License-Identifier: GPL-3.0-or-later
"""A small HTTP/1.1 file server with scripted faults, for the download tests
(tests/test_install_*.py, tests/test_wifi_client.py). Not a test module.

    srv = FaultServer({"/catalog.json": b"...", "/gb.c7m": data})
    srv.start()                       # 127.0.0.1, a free port; srv.url("/gb.c7m")
    srv.faults.append({"drop_after": 5000})       # the next request is cut after 5000 body bytes
    srv.faults.append({"path": "/gb.c7m", "status": 503})
    srv.restart()                     # listener closed and opened again on the same port
    srv.log                           # [(path, Range header or None)] of every request
    srv.stop()

One fault is used per request (the first whose "path" matches or that has
none), in order. Faults:

    {"drop_after": n}      headers for the whole body, n body bytes, then the connection closes
    {"stall_after": n}     n body bytes, then nothing (the connection stays open until stop())
    {"status": code}       answer with this status and a short body
    {"ignore_range": 1}    200 and the whole file whatever Range says
    {"wrong_range": 1}     206 that starts somewhere else
    {"corrupt": 1}         one byte of the body flipped
    {"redirect": "/x"}     302 to another path
    {"close": 1}           the connection closes before any answer
    {"hang": 1}            the request is read and never answered
    {"garbage": 1}         an answer that is not HTTP
    {"no_length": 1}       no Content-Length; the body ends with the connection
    {"chunked": 1}         chunked transfer encoding
    {"length": n}          200 claiming n bytes (a catalogue that is out of date)
    {"date": "..."}        this Date header
    {"slow": seconds}      a pause before each 4 KB piece
    {"headers": {...}}     extra response headers (with "status": a challenge page's)
    {"html": 1}            200 with an HTML page instead of the file

Like the real host: a query string is ignored (srv.queries has them), every
file answer carries a strong ETag ('"<hash>-2"'), and a Range request whose
If-Range is not that ETag gets 200 and the whole file. srv.requests holds
each request's headers. With tls=(certfile, keyfile) it serves HTTPS.
"""

import socket
import ssl
import threading
import time


class FaultServer:
    def __init__(self, files=None, tls=None, host="127.0.0.1"):
        self.files = dict(files or {})
        self.faults = []
        self.log = []
        self.host = host
        self.port = 0
        self.tls = tls
        self._sock = None
        self._thread = None
        self._stop = threading.Event()
        self._conns = []
        self._lock = threading.Lock()
        self.served = 0             # body bytes sent
        self.queries = []           # (path, query) of requests that had one
        self.accepted = 0           # connections accepted (also ones whose TLS handshake failed)
        self.requests = []          # (path, headers) of every request

    # ---- life cycle --------------------------------------------------------------

    def start(self):
        s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        s.bind((self.host, self.port))
        s.listen(16)
        s.settimeout(0.1)
        self.port = s.getsockname()[1]
        self._sock = s
        self._stop.clear()
        self._thread = threading.Thread(target=self._accept, daemon=True)
        self._thread.start()
        return self

    def stop(self):
        self._stop.set()
        if self._thread is not None:
            self._thread.join(2)
            self._thread = None
        if self._sock is not None:
            self._sock.close()
            self._sock = None
        with self._lock:
            conns = list(self._conns)
            self._conns = []
        for c in conns:
            try:
                c.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            c.close()

    def restart(self, down_s=0):
        self.stop()
        if down_s:
            time.sleep(down_s)
        self.start()

    def url(self, path="/"):
        return "%s://127.0.0.1:%d%s" % ("https" if self.tls else "http", self.port, path)

    def __enter__(self):
        return self.start()

    def __exit__(self, *a):
        self.stop()

    # ---- serving -----------------------------------------------------------------

    def _accept(self):
        ctx = None
        if self.tls:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.load_cert_chain(self.tls[0], self.tls[1])
        while not self._stop.is_set():
            try:
                c, _a = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            with self._lock:
                self._conns.append(c)
                self.accepted += 1
            threading.Thread(target=self._serve, args=(c, ctx), daemon=True).start()

    def _fault(self, path):
        with self._lock:
            for i in range(len(self.faults)):
                f = self.faults[i]
                if f.get("path") in (None, path):
                    return self.faults.pop(i)
        return {}

    def _serve(self, c, ctx):
        try:
            c.settimeout(10)
            if ctx is not None:
                c = ctx.wrap_socket(c, server_side=True)
            head = b""
            while b"\r\n\r\n" not in head:
                d = c.recv(4096)
                if not d:
                    return
                head += d
            lines = head.split(b"\r\n")
            path = lines[0].split()[1].decode()
            hdrs = {}
            for ln in lines[1:]:
                if b":" in ln:
                    k, v = ln.split(b":", 1)
                    hdrs[k.strip().lower().decode()] = v.strip().decode()
            rng = hdrs.get("range")
            if "?" in path:
                path, q = path.split("?", 1)
                with self._lock:
                    self.queries.append((path, q))
            with self._lock:
                self.log.append((path, rng))
                self.requests.append((path, hdrs))
            f = self._fault(path)
            self._answer(c, path, rng, f, hdrs)
        except (OSError, ssl.SSLError, IndexError, ValueError):
            pass
        finally:
            try:
                c.close()
            except OSError:
                pass

    def _send_head(self, c, status, hdrs, f):
        reason = {200: "OK", 206: "Partial Content", 302: "Found", 404: "Not Found",
                  416: "Range Not Satisfiable"}.get(status, "Status")
        out = ["HTTP/1.1 %d %s" % (status, reason),
               "Date: " + f.get("date", "Wed, 30 Dec 2026 12:00:00 GMT"),
               "Connection: close"]
        for k in hdrs:
            out.append("%s: %s" % (k, hdrs[k]))
        extra = f.get("headers") or {}
        for k in extra:
            out.append("%s: %s" % (k, extra[k]))
        c.sendall(("\r\n".join(out) + "\r\n\r\n").encode())

    def etag(self, path):
        import hashlib
        return '"%s-2"' % hashlib.md5(self.files[path]).hexdigest()

    def _answer(self, c, path, rng, f, req=None):
        req = req or {}
        if f.get("close"):
            return
        if f.get("hang"):
            self._stop.wait(60)
            return
        if f.get("garbage"):
            c.sendall(b"SSH-2.0-not-http\r\n\r\n")
            return
        if "redirect" in f:
            self._send_head(c, 302, {"Location": f["redirect"], "Content-Length": 0}, f)
            return
        if "status" in f:
            body = b"<html>fault</html>\n" * 50
            self._send_head(c, f["status"], {"Content-Length": len(body),
                                             "Content-Type": "text/html"}, f)
            c.sendall(body)
            return
        if f.get("html"):
            body = b"<html>Just a moment...</html>\n" * 40
            self._send_head(c, 200, {"Content-Length": len(body),
                                     "Content-Type": "text/html; charset=UTF-8"}, f)
            c.sendall(body)
            return
        data = self.files.get(path)
        if data is None:
            body = b"<html>not found</html>\n" * 1200        # 28 kB, as the real host's
            self._send_head(c, 404, {"Content-Length": len(body),
                                     "Content-Type": "text/html"}, f)
            c.sendall(body)
            return
        size = len(data)
        start = 0
        status = 200
        etag = self.etag(path)
        hdrs = {"Accept-Ranges": "bytes", "ETag": etag,
                "Content-Type": "application/octet-stream"}
        if rng and req.get("if-range") not in (None, etag):
            rng = None                      # another version: the whole file
        if rng and not f.get("ignore_range"):
            try:
                start = int(rng.split("=")[1].split("-")[0])
            except (IndexError, ValueError):
                start = 0
            if start >= size:
                self._send_head(c, 416, {"Content-Range": "bytes */%d" % size,
                                         "Content-Length": 0}, f)
                return
            status = 206
            shown = start + 7 if f.get("wrong_range") else start
            hdrs["Content-Range"] = "bytes %d-%d/%d" % (shown, size - 1, size)
        body = data[start:]
        if f.get("corrupt") and body:
            i = len(body) // 2
            body = body[:i] + bytes([body[i] ^ 0x5A]) + body[i + 1:]
        if f.get("chunked"):
            hdrs["Transfer-Encoding"] = "chunked"
        elif "length" in f:
            hdrs["Content-Length"] = f["length"]
        elif not f.get("no_length"):
            hdrs["Content-Length"] = len(body)
        self._send_head(c, status, hdrs, f)
        limit = len(body)
        if "drop_after" in f:
            limit = min(limit, f["drop_after"])
        if "stall_after" in f:
            limit = min(limit, f["stall_after"])
        sent = 0
        while sent < limit:
            n = min(4096, limit - sent)
            piece = body[sent:sent + n]
            if f.get("slow"):
                time.sleep(f["slow"])
            if f.get("chunked"):
                c.sendall(b"%x\r\n" % n + piece + b"\r\n")
            else:
                c.sendall(piece)
            sent += n
            with self._lock:
                self.served += n
        if f.get("chunked") and "drop_after" not in f and "stall_after" not in f:
            c.sendall(b"0\r\n\r\n")
        if "stall_after" in f:
            self._stop.wait(60)
