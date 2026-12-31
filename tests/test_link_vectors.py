# SPDX-License-Identifier: GPL-3.0-or-later
"""The published link protocol vectors (tests/fixtures/link/vectors.json) match
the firmware code, and are self-consistent the way a client reads them."""

import binascii
import importlib.util
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FIX = os.path.join(ROOT, "tests", "fixtures", "link")
sys.path.insert(0, os.path.join(ROOT, "src"))

from c706.link import auth, cbor  # noqa: E402
from c706.link import frames as F  # noqa: E402


def _gen():
    spec = importlib.util.spec_from_file_location("make_vectors", os.path.join(FIX, "make_vectors.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


@pytest.fixture(scope="module")
def vec():
    with open(os.path.join(FIX, "vectors.json")) as f:
        return json.load(f)


def test_vectors_file_matches_the_generator():
    m = _gen()
    with open(os.path.join(FIX, "vectors.json")) as f:
        assert f.read() == m.dumps(m.build()), \
            "run tests/fixtures/link/make_vectors.py and note the change in link-protocol.md"


def test_constants(vec):
    assert vec["proto"] == F.PROTO == 0
    assert vec["uuids"]["service"] == "c7060001-f053-481f-9931-6e4d3f33ea11"
    c = vec["constants"]
    assert (c["tcp_port"], c["chunk_header"], c["min_frame"]) == (7060, 4, 160)


def test_cbor(vec):
    m = _gen()
    for c in vec["cbor"]:
        v = m.from_json(c["value"])
        assert cbor.encode(v).hex() == c["hex"], c["name"]
        assert cbor.decode(bytes.fromhex(c["hex"])) == v, c["name"]
    for c in vec["cbor_invalid"]:
        with pytest.raises(ValueError):
            cbor.decode(bytes.fromhex(c["hex"]))


def test_crc32(vec):
    for c in vec["crc32"]:
        assert binascii.crc32(bytes.fromhex(c["hex"])) == c["crc32"]
    assert binascii.crc32(b"123456789") == 0xCBF43926


def test_hmac(vec):
    h = vec["hmac"]
    key = bytes.fromhex(h["dev_key"])
    assert auth.kid_of(key).hex() == h["dev_kid"] == "5d087a751df6f311"
    n, cn = bytes.fromhex(h["nonce"]), bytes.fromhex(h["cnonce"])
    assert auth.client_mac(key, n, cn).hex() == h["client_mac"]
    assert auth.device_mac(key, n, cn).hex() == h["device_mac"]
    import hashlib
    import hmac
    assert hmac.new(key, bytes.fromhex(h["label_client"]) + n + cn, hashlib.sha256).hexdigest() \
        == h["client_mac"]
    r = h["rfc4231_case2"]
    assert r["mac"] == "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"


def test_exchanges_are_consistent(vec):
    m = _gen()
    for sess in vec["sessions"]:
        xfer_bytes = {}
        for e in sess["exchanges"]:
            data = bytes.fromhex(e["hex"])
            assert bytes.fromhex(e["tcp"]) == F.record(e["chan"], data)
            if e["chan"] == F.CH_BULK:
                seq, flags, xfer, payload = F.parse_chunk(data)
                assert e["chunk"] == {"seq": seq, "flags": flags, "xfer": xfer,
                                      "payload": bytes(payload).hex()}
                if e["dir"] == "d2c":
                    xfer_bytes.setdefault(xfer, bytearray()).extend(payload)
            else:
                assert cbor.decode(data) == m.from_json(e["decoded"])
        # each ride transfer reassembles into the right part of the file
        files = dict((c.get("file"), bytes.fromhex(c["hex"])) for c in vec["crc32"] if c.get("file"))
        a = files.get("20261228-102000.fit")
        if sess["name"].startswith("tcp: dev key"):
            assert bytes(xfer_bytes[1]) == a
            assert bytes(xfer_bytes[2]) == a[400:]


def test_frames_fit_the_frame(vec):
    # the first TCP session asks for frame 160; the BLE sessions have MTU 185 and 23
    limits = {"tcp: dev key, rides, resume, errors, logs": 160, "ble: MTU 23": 20,
              "tcp: route upload with a lost chunk, resumed": 160}
    for sess in vec["sessions"]:
        lim = limits.get(sess["name"], sess.get("frame", 4096))
        for e in sess["exchanges"]:
            assert len(e["hex"]) // 2 <= lim, (sess["name"], e)


def test_route_uploads_reassemble(vec):
    """The client chunks of the route sessions carry the route files: whole
    over BLE; over TCP chunk 0, then (after the gap) the rest from byte 156."""
    files = dict((k, bytes.fromhex(v["hex"])) for k, v in vec["route_files"].items())
    for k, v in vec["route_files"].items():
        import hashlib
        assert hashlib.sha256(files[k]).hexdigest() == v["sha256"]
    ble, tcp = vec["sessions"][4], vec["sessions"][5]
    up = {}
    for e in ble["exchanges"]:
        if e["dir"] == "c2d" and "chunk" in e:
            up.setdefault(e["chunk"]["xfer"], bytearray()).extend(bytes.fromhex(e["chunk"]["payload"]))
    assert bytes(up[1]) == files["Hills Loop.gpx"] and bytes(up[2]) == b"<gpx></gpx>"
    acks = [e["decoded"]["seq"] for e in ble["exchanges"]
            if e["dir"] == "d2c" and e.get("decoded", {}).get("op") == "ack"
            and e["decoded"]["xfer"] == 1]
    assert acks == [15, 23]                 # every win/2 = 16 chunks, and the LAST one
    rest = bytearray()
    for e in tcp["exchanges"]:
        if e["dir"] == "c2d" and "chunk" in e and e["chunk"]["xfer"] == 2:
            rest.extend(bytes.fromhex(e["chunk"]["payload"]))
    assert bytes(rest) == files["Short.gpx"][156:]
    aborts = [e["chunk"] for e in tcp["exchanges"] if e["dir"] == "d2c" and "chunk" in e]
    assert aborts == [{"seq": 1, "flags": 3, "xfer": 1, "payload": b"gap".hex()}]


def test_changed_ride_session(vec):
    """Session 8 (decision 261230-182200-162, link-protocol.md 3.5 "Changed
    rides"): the first transfer is the road file, the one cut by the retype
    holds the old file's first chunks and ends with ABORT `changed` after the
    ride_changed event, the transfer after it is the gravel file; then
    profile.get (3.11). Session 9: profile.get on a device without it."""
    sess = vec["sessions"][7]
    assert sess["name"].startswith("ble: a changed ride")
    (name, f), = sess["files"].items()
    before = bytes.fromhex(f["before"]["hex"])
    after = bytes.fromhex(f["after"]["hex"])
    assert binascii.crc32(before) == f["before"]["crc32"] and binascii.crc32(after) == f["after"]["crc32"]
    assert len(before) == len(after) == f["before"]["size"] and before != after
    got = {}
    order = []
    for e in sess["exchanges"]:
        if e["dir"] == "d2c" and "chunk" in e:
            c = e["chunk"]
            got.setdefault(c["xfer"], bytearray()).extend(bytes.fromhex(c["payload"]))
            if c["flags"] & F.F_ABORT:
                order.append(("abort", c["xfer"], bytes.fromhex(c["payload"])))
        elif e["dir"] == "d2c" and e["chan"] == F.CH_STATUS:
            order.append(("evt", e["decoded"]))
    assert bytes(got[1]) == before and bytes(got[3]) == after
    cut = bytes(got[2])[:-len(b"changed")]
    assert before.startswith(cut) and len(cut) == 2 * (182 - F.CHUNK_HDR)
    assert order == [("evt", {"evt": "ride_changed", "ride": name[:-4], "size": len(after),
                              "type": "gravel"}),
                     ("abort", 2, b"changed")]
    rows = [e["decoded"]["rides"] for e in sess["exchanges"]
            if e["dir"] == "d2c" and isinstance(e.get("decoded", {}).get("rides"), list)]
    assert [r[0].get("changed") for r in rows if r] == [None, None, True, True, None]
    assert [r[0].get("type") for r in rows if r] == ["road", "road", "gravel", "gravel", "gravel"]
    prof = [e["decoded"] for e in sess["exchanges"]
            if e["dir"] == "d2c" and "units" in e.get("decoded", {})]
    assert len(prof) == 2 and "ftp" in prof[0] and "ftp" not in prof[1]
    assert "power_zones" not in prof[1] and prof[0]["hr_zones"] == prof[1]["hr_zones"]
    old = vec["sessions"][8]
    ans = [e["decoded"] for e in old["exchanges"] if e["dir"] == "d2c"]
    assert ans[0]["feat"] == vec["sessions"][7]["exchanges"][1]["decoded"]["feat"]
    assert ans[1] == {"id": 2, "ok": False, "err": "unknown op"}
