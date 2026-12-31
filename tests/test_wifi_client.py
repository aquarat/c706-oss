# SPDX-License-Identifier: GPL-3.0-or-later
"""The download client (c706.wifi.client) against a local server with
scripted faults: bodies by length, chunked and until close, Range, redirects,
dropped and stalled connections (the one supervised timeout), heads that are
too large or not HTTP, HTTPS with the certificate and the name checked, and
the helpers (URL split and join, the HTTP date)."""

import asyncio
import os
import shutil
import ssl
import subprocess
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (os.path.join(ROOT, "src"), HERE, os.path.join(ROOT, "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

from c706.wifi import client  # noqa: E402
from netfault import FaultServer  # noqa: E402

DATA = bytes((i * 7 + (i >> 8)) & 0xFF for i in range(100000))


def run(coro):
    return asyncio.run(coro)


async def fetch(url, headers=None, tls=None, stall_ms=3000, **kw):
    prog = client.Progress()

    async def body():
        resp = await client.get(url, headers, tls=tls, prog=prog, **kw)
        try:
            buf = bytearray(4096)
            mv = memoryview(buf)
            out = bytearray()
            while True:
                n = await resp.readinto(mv)
                if n == 0:
                    break
                out.extend(mv[:n])
                prog.note(n)
            return resp.status, resp.headers, bytes(out)
        finally:
            resp.close()
    return await client.supervised(body(), prog, stall_ms)


@pytest.fixture
def srv():
    s = FaultServer({"/f.bin": DATA, "/small.json": b'{"a": 1}'}).start()
    yield s
    s.stop()


def make_tls(tmp_path, names="DNS:localhost,IP:127.0.0.1"):
    """A throw-away CA and a server certificate for 127.0.0.1, made with the
    openssl command (no key material in the repository). Returns (ca pem,
    ca der, server cert, server key) paths."""
    if shutil.which("openssl") is None:
        pytest.skip("no openssl command")
    d = str(tmp_path)

    def ossl(*args):
        subprocess.run(("openssl",) + args, cwd=d, check=True, capture_output=True)
    ossl("req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
         "-keyout", "ca.key", "-out", "ca.pem", "-subj", "/CN=C706 test CA", "-days", "2",
         "-addext", "basicConstraints=critical,CA:TRUE", "-addext", "keyUsage=critical,keyCertSign")
    ossl("req", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1", "-nodes",
         "-keyout", "srv.key", "-out", "srv.csr", "-subj", "/CN=localhost")
    with open(os.path.join(d, "ext.cnf"), "w") as f:
        f.write("subjectAltName=%s\nbasicConstraints=CA:FALSE\n" % names)
    ossl("x509", "-req", "-in", "srv.csr", "-CA", "ca.pem", "-CAkey", "ca.key", "-CAcreateserial",
         "-out", "srv.pem", "-days", "2", "-extfile", "ext.cnf")
    ossl("x509", "-in", "ca.pem", "-outform", "DER", "-out", "ca.der")
    return (os.path.join(d, "ca.pem"), os.path.join(d, "ca.der"),
            os.path.join(d, "srv.pem"), os.path.join(d, "srv.key"))


# ---- helpers ------------------------------------------------------------------------------


def test_split_and_join_url():
    assert client.split_url("https://maps.example/a/b.json") == ("https", "maps.example", 443, "/a/b.json")
    assert client.split_url("http://h:8080") == ("http", "h", 8080, "/")
    assert client.split_url("http://h?x=1") == ("http", "h", 80, "/?x=1")
    assert client.split_url("HTTP://H/p#frag")[3] == "/p"
    for bad in ("ftp://h/x", "h/x", "http://user@h/x", "http:///x", "http://h:port/x"):
        with pytest.raises(client.HttpError):
            client.split_url(bad)
    base = "https://h:8443/a/b/c.json?x=1"
    assert client.join_url(base, "http://other/z") == "http://other/z"
    assert client.join_url(base, "/z") == "https://h:8443/z"
    assert client.join_url(base, "d.bin") == "https://h:8443/a/b/d.bin"
    assert client.join_url(base, "//cdn.example/q") == "https://cdn.example/q"
    assert client.join_url("http://h/x", "y") == "http://h/y"


def test_http_date():
    assert client.parse_http_date("Thu, 01 Jan 1970 00:00:00 GMT") is None       # before 2000
    assert client.parse_http_date("Sat, 01 Jan 2000 00:00:00 GMT") == 946684800
    assert client.parse_http_date("Wed, 30 Dec 2026 12:34:56 GMT") == 1798634096
    assert client.parse_http_date("Thu, 29 Feb 2024 23:59:59 GMT") == 1709251199
    for bad in ("", "yesterday", "Wed, 30 Foo 2026 12:34:56 GMT", None):
        assert client.parse_http_date(bad) is None


# ---- bodies ---------------------------------------------------------------------------------


def test_get_whole_and_range(srv):
    st, h, body = run(fetch(srv.url("/f.bin")))
    assert st == 200 and body == DATA and h["content-length"] == str(len(DATA))
    st, h, body = run(fetch(srv.url("/f.bin"), {"Range": "bytes=90000-"}))
    assert st == 206 and body == DATA[90000:]
    assert h["content-range"] == "bytes 90000-99999/100000"
    st, h, body = run(fetch(srv.url("/f.bin"), {"Range": "bytes=100000-"}))
    assert st == 416 and body == b""
    st, h, body = run(fetch(srv.url("/none")))
    assert st == 404
    assert srv.log[0] == ("/f.bin", None) and srv.log[1] == ("/f.bin", "bytes=90000-")


def test_chunked_and_no_length_bodies(srv):
    srv.faults.append({"chunked": 1})
    st, h, body = run(fetch(srv.url("/f.bin")))
    assert st == 200 and body == DATA and "content-length" not in h
    srv.faults.append({"no_length": 1})
    st, h, body = run(fetch(srv.url("/f.bin")))
    assert st == 200 and body == DATA


def test_redirects(srv):
    srv.faults.append({"redirect": "/f.bin"})
    st, _h, body = run(fetch(srv.url("/old.bin"), {"Range": "bytes=99990-"}))
    assert st == 206 and body == DATA[99990:]
    assert srv.log[-1] == ("/f.bin", "bytes=99990-")        # the Range survives
    srv.faults.append({"redirect": srv.url("/small.json")})  # an absolute address
    st, _h, body = run(fetch(srv.url("/x")))
    assert body == b'{"a": 1}'
    for _ in range(6):
        srv.faults.append({"redirect": "/loop"})
    with pytest.raises(client.HttpError) as e:
        run(fetch(srv.url("/loop")))
    assert e.value.kind == "redirect"
    srv.faults.clear()
    srv.faults.append({"status": 302})                      # no Location
    with pytest.raises(client.HttpError):
        run(fetch(srv.url("/x")))


def test_get_bytes_limit(srv):
    st, _h, body = run(client.get_bytes(srv.url("/small.json")))
    assert st == 200 and body == b'{"a": 1}'
    with pytest.raises(client.HttpError) as e:
        run(client.get_bytes(srv.url("/f.bin"), limit=5000))
    assert "too large" in e.value.text
    srv.faults.append({"chunked": 1})                       # no length up front
    with pytest.raises(client.HttpError):
        run(client.get_bytes(srv.url("/f.bin"), limit=5000))


# ---- faults ---------------------------------------------------------------------------------


def test_dropped_connection_is_reported(srv):
    srv.faults.append({"drop_after": 30000})
    with pytest.raises(client.HttpError) as e:
        run(fetch(srv.url("/f.bin")))
    assert e.value.kind == "closed"
    srv.faults.append({"close": 1})
    with pytest.raises(client.HttpError) as e:
        run(fetch(srv.url("/f.bin")))
    assert e.value.kind in ("closed", "connect")
    srv.faults.append({"chunked": 1, "drop_after": 8192})
    with pytest.raises(client.HttpError) as e:
        run(fetch(srv.url("/f.bin")))
    assert e.value.kind == "closed"


def test_stall_times_out_and_closes(srv):
    srv.faults.append({"stall_after": 20000})
    t0 = asyncio.new_event_loop().time()
    with pytest.raises(client.HttpError) as e:
        run(fetch(srv.url("/f.bin"), stall_ms=400))
    assert e.value.kind == "timeout"
    assert asyncio.new_event_loop().time() - t0 < 5
    # nothing is left running: the next request works
    st, _h, body = run(fetch(srv.url("/f.bin")))
    assert st == 200 and body == DATA


def test_stop_cancels_a_transfer(srv):
    srv.faults.append({"stall_after": 4096})
    flag = []

    async def body():
        prog = client.Progress()

        async def slow():
            resp = await client.get(srv.url("/f.bin"), prog=prog)
            try:
                buf = bytearray(1024)
                while await resp.readinto(memoryview(buf)):
                    prog.note()
                    flag.append(1)
            finally:
                resp.close()
                flag.append("closed")
        with pytest.raises(client.Stopped):
            await client.supervised(slow(), prog, 10000, lambda: len(flag) >= 4)
    run(body())
    assert flag[-1] == "closed"


def test_not_http_and_oversized_head(srv):
    srv.faults.append({"garbage": 1})
    with pytest.raises(client.HttpError) as e:
        run(fetch(srv.url("/f.bin")))
    assert e.value.kind == "proto"
    srv.faults.append({"date": "x" * 9000})
    with pytest.raises(client.HttpError) as e:
        run(fetch(srv.url("/f.bin")))
    assert e.value.kind == "proto" and "too large" in e.value.text


def test_refused_and_unknown_host():
    with pytest.raises(client.HttpError) as e:
        run(fetch("http://127.0.0.1:9/x"))
    assert e.value.kind == "connect"
    with pytest.raises(client.HttpError) as e:
        run(fetch("http://no-such-host.invalid/x"))
    assert e.value.kind in ("dns", "connect")


def test_supervised_returns_results_and_errors():
    async def ok():
        await asyncio.sleep(0.01)
        return 7

    async def bad():
        raise ValueError("x")

    async def body():
        assert await client.supervised(ok(), client.Progress(), 1000) == 7
        with pytest.raises(ValueError):
            await client.supervised(bad(), client.Progress(), 1000)
    run(body())


# ---- HTTPS ----------------------------------------------------------------------------------


def test_https_checks_the_chain_and_the_name(tmp_path):
    ca, _der, cert, key = make_tls(tmp_path)
    with FaultServer({"/f.bin": DATA}, tls=(cert, key)) as s:
        good = ssl.create_default_context(cafile=ca)
        # 127.0.0.1 is in the certificate
        st, _h, body = run(fetch(s.url("/f.bin"), tls=good))
        assert st == 200 and body == DATA
        st, _h, body = run(fetch(s.url("/f.bin"), {"Range": "bytes=50000-"}, tls=good))
        assert st == 206 and body == DATA[50000:]
        # a client that does not know the CA refuses
        with pytest.raises(client.HttpError) as e:
            run(fetch(s.url("/f.bin"), tls=ssl.create_default_context()))
        assert e.value.kind == "tls"
        # the system's default context is what tls=None uses
        client.drop_tls()
        with pytest.raises(client.HttpError) as e:
            run(fetch(s.url("/f.bin")))
        assert e.value.kind == "tls"
        client.drop_tls()


def test_https_wrong_name_is_refused(tmp_path):
    ca, _der, cert, key = make_tls(tmp_path, names="DNS:maps.example")
    with FaultServer({"/f.bin": DATA}, tls=(cert, key)) as s:
        with pytest.raises(client.HttpError) as e:
            run(fetch(s.url("/f.bin"), tls=ssl.create_default_context(cafile=ca)))
        assert e.value.kind == "tls"


def test_secure_only_refuses_a_plain_redirect(tmp_path):
    ca, _der, cert, key = make_tls(tmp_path)
    with FaultServer({"/f.bin": DATA}) as plain, FaultServer({}, tls=(cert, key)) as s:
        ctx = ssl.create_default_context(cafile=ca)
        s.faults.append({"redirect": plain.url("/f.bin")})
        with pytest.raises(client.HttpError) as e:
            run(fetch(s.url("/cat"), tls=ctx, secure_only=True))
        assert e.value.kind == "insecure" and "redirect" in e.value.text
        # a first address that is not https is refused the same way
        with pytest.raises(client.HttpError) as e:
            run(fetch(plain.url("/f.bin"), secure_only=True))
        assert e.value.kind == "insecure" and "redirect" not in e.value.text
        assert plain.log == []                  # nothing was asked of the plain server
        # without secure_only the client follows (the installer always sets it:
        # decision 261230-164500-153)
        s.faults.append({"redirect": plain.url("/f.bin")})
        st, _h, body = run(fetch(s.url("/cat"), tls=ctx))
        assert st == 200 and body == DATA


def test_root_store_module():
    """Mozilla's whole store, in small groups for the device, current with
    the tool that writes it."""
    import hashlib
    import mkcerts
    from c706.wifi import certs
    assert len(certs.ROOTS) == len(certs.NAMES) > 100
    assert len(set(certs.ROOTS)) == len(certs.ROOTS)
    # every root is in exactly one group, in order, and a group stays small
    seen = []
    for first, count in certs.GROUPS:
        assert count >= 1
        seen.extend(range(first, first + count))
        size = sum(len(certs.ROOTS[i]) for i in range(first, first + count))
        assert size <= mkcerts.GROUP_BYTES, (first, size)
    assert seen == list(range(len(certs.ROOTS)))
    # the first groups are the authorities the map server's host uses
    assert [certs.NAMES[i] for i in range(4)] == ["GTS Root R4", "ISRG Root X2", "GTS Root R1",
                                                  "ISRG Root X1"]
    assert certs.GROUPS[:3] == ((0, 2), (2, 1), (3, 1))
    for name, fp in mkcerts.FINGERPRINTS.items():
        assert hashlib.sha256(certs.ROOTS[certs.NAMES.index(name)]).hexdigest() == fp
    for der in certs.ROOTS:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        ctx.load_verify_locations(cadata=der)       # parses as a certificate
    # no authority is singled out: well-known others are in the store too
    for other in ("DigiCert Global Root G2", "USERTrust RSA Certification Authority",
                  "Amazon Root CA 1", "GlobalSign Root CA - R3"):
        assert other in certs.NAMES


def test_unknown_root_is_told_from_other_certificate_faults():
    f = client._unknown_root
    assert f("The certificate is not correctly signed by the trusted CA")
    assert f(" The certificate is not correctly signed by the trusted CA ")
    assert not f("The certificate Common Name (CN) does not match with the expected CN")
    assert not f("The certificate validity starts in the future "
                 "The certificate is not correctly signed by the trusted CA")
    assert not f("The certificate validity has expired")
    assert not f("connection reset")


def test_get_bytes_does_not_read_an_error_page(srv):
    st, h, body = run(client.get_bytes(srv.url("/missing.json"), headers={"Cache-Control": "no-cache"}))
    assert st == 404 and body == b"" and int(h["content-length"]) > 20000
    assert srv.requests[-1][1]["cache-control"] == "no-cache"
    assert srv.served == 0
