# SPDX-License-Identifier: GPL-3.0-or-later
"""What station mode, TLS and a download cost on the C706, without joining
any network (docs/design/map-install.md "Transport"; decision
261230-132600-134).

    python tools/net_bench.py --prefix > /tmp/prefix.py        # on the host
    python tools/repl_run.py /dev/cu.usbmodem1101 tools/net_bench.py \\
        --idle 120 --prefix "$(cat /tmp/prefix.py)"

On the device, from a clean REPL (no app), one "R {json}" line per step:

- internal RAM and PSRAM (c7rt.heap(): free and largest block of each)
  before the Wi-Fi driver starts, with the station interface on, and after a
  scan (how many networks, never their names);
- eMMC write speed from an internal DMA-capable buffer and from a GC-heap
  buffer, and SHA-256 speed;
- the firmware's download client (c706.wifi.client) fetching MB megabytes
  from a server on the device's own loopback interface into a file, hashed
  as the installer does: plain HTTP, then HTTPS with the certificate checked.
  RAM before, the lowest during, and the speed. The server runs on the same
  CPU and encrypts on it too, so the HTTPS speed is a floor and the RAM
  figure covers a client and a server session together;
- RAM taken by a client TLS context holding one group of the firmware's
  root store (the client holds one group at a time).

The host mode (--prefix) makes a throw-away CA and server certificate with
the openssl command and prints them as the prefix (with the host's time,
which the device's system clock is set to: mbedtls checks certificate dates
against it and nothing sets it in a clean REPL); no key is kept.
Without the prefix the HTTPS steps are skipped. The bench file
c706/maps/_bench.tmp is removed at the end.
"""

import sys

if sys.implementation.name != "micropython":
    # ---- host: make the prefix ---------------------------------------------------------
    import os
    import subprocess
    import tempfile

    def _prefix():
        d = tempfile.mkdtemp()

        def ossl(*args):
            subprocess.run(("openssl",) + args, cwd=d, check=True, capture_output=True)
        ossl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
             "-nodes", "-keyout", "ca.key", "-out", "ca.pem", "-subj", "/CN=C706 bench CA",
             "-days", "2", "-addext", "basicConstraints=critical,CA:TRUE")
        ossl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
             "-keyout", "srv.key", "-out", "srv.csr", "-subj", "/CN=localhost")
        with open(os.path.join(d, "ext.cnf"), "w") as f:
            f.write("subjectAltName=DNS:localhost,IP:127.0.0.1\nbasicConstraints=CA:FALSE\n")
        ossl("x509", "-req", "-in", "srv.csr", "-CA", "ca.pem", "-CAkey", "ca.key",
             "-CAcreateserial", "-out", "srv.pem", "-days", "2", "-extfile", "ext.cnf")
        ossl("x509", "-in", "ca.pem", "-outform", "DER", "-out", "ca.der")
        ossl("x509", "-in", "srv.pem", "-outform", "DER", "-out", "srv.der")
        ossl("pkey", "-in", "srv.key", "-outform", "DER", "-out", "srv.key.der")

        def rd(n):
            with open(os.path.join(d, n), "rb") as f:
                return f.read()
        import time
        out = "TLS = (%r, %r, %r)\nNOW = %d" % (rd("ca.der"), rd("srv.der"), rd("srv.key.der"),
                                                int(time.time()) + 60)
        for n in os.listdir(d):
            os.remove(os.path.join(d, n))
        os.rmdir(d)
        return out

    if "--prefix" in sys.argv:
        print(_prefix())
    else:
        print(__doc__)
    sys.exit(0)

# ---- device ----------------------------------------------------------------------------

import asyncio  # noqa: E402
import gc  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import time  # noqa: E402

try:
    TLS  # noqa: F821 - (ca der, server cert der, server key der) from the prefix
except NameError:
    TLS = None
try:
    NOW  # noqa: F821 - the host's time: certificate dates are checked against the system clock
except NameError:
    NOW = None
try:
    MB  # noqa: F821
except NameError:
    MB = 6
try:
    CLIENT_SRC  # noqa: F821 - c706/wifi/client.py's text, for an image without it
except NameError:
    CLIENT_SRC = None

try:
    PATH  # noqa: F821 - the bench file (a path on the host, for a run under the unix port)
except NameError:
    PATH = "/sd/c706/maps/_bench.tmp"

PORT = 8706


def R(name, **kw):
    kw["step"] = name
    print("R " + json.dumps(kw))


def heap():
    try:
        import c7rt
        h = c7rt.heap()
        return list(h) if h is not None else None
    except ImportError:
        return None


def load_client():
    if CLIENT_SRC is None:
        from c706.wifi import client
        return client
    g = {"__name__": "client"}
    exec(CLIENT_SRC, g)

    class M:
        def __getattr__(self, k):
            return g[k]
    return M()


def dma_buffer(n):
    try:
        import c7rt
        return c7rt.Buffer(n, 1)
    except (ImportError, AttributeError):
        return bytearray(n)


def write_speed(buf, total):
    mv = memoryview(buf)
    n = len(mv)
    f = open(PATH, "wb")
    t0 = time.ticks_ms()
    done = 0
    while done < total:
        f.write(mv)
        done += n
    f.close()
    return done * 1000 // max(1, time.ticks_diff(time.ticks_ms(), t0))


def sha_speed(buf, total):
    mv = memoryview(buf)
    h = hashlib.sha256()
    t0 = time.ticks_ms()
    done = 0
    while done < total:
        h.update(mv)
        done += len(mv)
    h.digest()
    return done * 1000 // max(1, time.ticks_diff(time.ticks_ms(), t0))


async def serve(reader, writer, total, piece):
    try:
        while True:
            ln = await reader.readline()
            if not ln or ln == b"\r\n":
                break
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n" % total)
        await writer.drain()
        left = total
        n = len(piece)
        while left > 0:
            writer.write(piece if left >= n else piece[:left])
            await writer.drain()
            left -= n
    except OSError as e:
        print("server:", e)
    writer.close()
    await writer.wait_closed()


async def transfer(client, name, url, tls_ctx, total, buf):
    low = [heap()]

    def note():
        h = heap()
        if h is not None and low[0] is not None:
            for i in range(4):
                if h[i] < low[0][i]:
                    low[0][i] = h[i]
    prog = client.Progress()
    before = heap()
    hs = hashlib.sha256()
    mv = memoryview(buf)
    f = open(PATH, "wb")
    t0 = time.ticks_ms()

    async def body():
        resp = await client.get(url, None, tls=tls_ctx, prog=prog)
        t_head = time.ticks_diff(time.ticks_ms(), t0)
        got = 0
        k = 0
        try:
            while True:
                n = await resp.readinto(mv)
                if n == 0:
                    break
                f.write(mv[:n])
                hs.update(mv[:n])
                got += n
                prog.note(n)
                k += 1
                if k & 31 == 0:
                    note()
        finally:
            resp.close()
        return got, t_head
    try:
        got, t_head = await client.supervised(body(), prog, 20000)
    finally:
        f.close()
    ms = time.ticks_diff(time.ticks_ms(), t0)
    note()
    R(name, bytes=got, ms=ms, connect_ms=t_head,
      kb_s=got * 1000 // max(1, ms - t_head) // 1024, heap_before=before, heap_low=low[0],
      heap_after=heap())
    await asyncio.sleep(0.3)
    gc.collect()


async def main():
    try:
        from c706.hal.device import mount_storage
        mount_storage()
    except Exception as e:      # noqa: BLE001
        print("mount", e)
    try:
        st = os.statvfs(PATH[:PATH.rfind("/")])
        R("storage", total_mb=st[2] * (st[1] or st[0]) >> 20, free_mb=st[4] * (st[1] or st[0]) >> 20)
    except OSError as e:
        R("storage", error=repr(e))
    gc.collect()
    h0 = heap()
    R("boot", heap=h0, gc_free=gc.mem_free())

    import network
    sta = network.WLAN(network.STA_IF)
    R("wlan_object", heap=heap())
    t0 = time.ticks_ms()
    sta.active(True)
    while not sta.active():
        time.sleep_ms(20)
    R("station_on", ms=time.ticks_diff(time.ticks_ms(), t0), heap=heap())
    t0 = time.ticks_ms()
    try:
        found = sta.scan()
        rssi = sorted([r[3] for r in found], reverse=True)
        R("scan", ms=time.ticks_diff(time.ticks_ms(), t0), networks=len(found),
          strongest_dbm=rssi[0] if rssi else None, weakest_dbm=rssi[-1] if rssi else None,
          auth_modes=sorted(set(r[4] for r in found)), heap=heap())
        found = None
    except OSError as e:
        R("scan", error=repr(e))
    gc.collect()
    R("station_idle", heap=heap())

    # ---- eMMC and SHA-256 ----
    total = 4 << 20
    dma = dma_buffer(8192)
    R("buffers", heap=heap())
    R("write_dma_8k", kb_s=write_speed(dma, total) // 1024)
    ga = bytearray(8192)
    R("write_gc_8k", kb_s=write_speed(ga, total) // 1024)
    dma16 = dma_buffer(16384)
    R("write_dma_16k", kb_s=write_speed(dma16, total) // 1024)
    dma16 = None
    R("sha256_dma_8k", kb_s=sha_speed(dma, total) // 1024)
    R("sha256_gc_8k", kb_s=sha_speed(ga, total) // 1024)
    ga = None
    gc.collect()

    # ---- the download client over loopback ----
    client = load_client()
    total = MB << 20
    piece = bytes(range(256)) * 16          # 4 KB of the server's body
    srv = await asyncio.start_server(lambda r, w: serve(r, w, total, piece), "127.0.0.1", PORT)
    R("plain_server", heap=heap())
    await transfer(client, "http", "http://127.0.0.1:%d/x" % PORT, None, total, dma)
    srv.close()
    await srv.wait_closed()
    gc.collect()

    if TLS is not None:
        import ssl
        if NOW is not None:
            try:
                import machine
                t = time.gmtime(NOW - (946684800 if time.gmtime(0)[0] == 2000 else 0))
                machine.RTC().datetime((t[0], t[1], t[2], t[6], t[3], t[4], t[5], 0))
            except ImportError:
                pass
        before = heap()
        sctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        sctx.load_cert_chain(TLS[1], TLS[2])
        R("tls_server_context", heap_before=before, heap=heap())
        before = heap()
        cctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        cctx.verify_mode = ssl.CERT_REQUIRED
        cctx.load_verify_locations(cadata=TLS[0])
        R("tls_client_context", heap_before=before, heap=heap())
        srv = await asyncio.start_server(lambda r, w: serve(r, w, total, piece), "127.0.0.1",
                                         PORT + 1, ssl=sctx)
        await transfer(client, "https", "https://127.0.0.1:%d/x" % (PORT + 1), cctx, total, dma)
        # a second run: the contexts and the driver's buffers are warm
        await transfer(client, "https_again", "https://127.0.0.1:%d/x" % (PORT + 1), cctx,
                       total, dma)
        srv.close()
        await srv.wait_closed()
        sctx = None
        cctx = None
        gc.collect()
        R("tls_closed", heap=heap())
        try:
            from c706.wifi import certs
            for g in (0, 1):
                before = heap()
                rctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
                rctx.verify_mode = ssl.CERT_REQUIRED
                first, count = certs.GROUPS[g]
                for i in range(first, first + count):
                    rctx.load_verify_locations(cadata=certs.ROOTS[i])
                R("root_group", group=g, roots=count, heap_before=before, heap=heap())
                rctx = None
                gc.collect()
        except ImportError:
            R("root_group", error="no c706.wifi.certs in this image")
    try:
        os.remove(PATH)
    except OSError:
        pass
    gc.collect()
    sta.active(False)
    time.sleep_ms(300)
    R("station_off", heap=heap())


asyncio.run(main())
print("DONE")
