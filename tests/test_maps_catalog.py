# SPDX-License-Identifier: GPL-3.0-or-later
"""Map catalogue parsing, region choice, and the resumable download state
machine against a fake HTTP server (range requests, restarts, bad data)."""

import hashlib
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools", "mappack"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import mkcatalog  # noqa: E402
from c706.maps import catalog as cat  # noqa: E402

DATA = os.path.join(ROOT, "tests", "data", "maps")
BLOB = bytes((i * 7 + (i >> 8)) & 0xFF for i in range(50000))
SHA = hashlib.sha256(BLOB).hexdigest()


def _entry(rid="gb-test", blob=BLOB, version="2026-12-27", url="gb-test.c7m",
           bounds=(-1.0, 52.0, 0.0, 53.0)):
    return {"id": rid, "name": rid.upper(), "version": version, "format": 1,
            "bounds": list(bounds), "size": len(blob),
            "sha256": hashlib.sha256(blob).hexdigest(), "url": url}


def _catalog(entries, base="https://maps.example.org/c706/v1/catalog.json"):
    return cat.parse(json.dumps(mkcatalog.make(entries)), base)


def test_parse_and_urls():
    c = _catalog([_entry(), _entry("nl", url="https://other.example/nl.c7m",
                                   bounds=(3.3, 50.7, 7.2, 53.6)),
                  _entry("x", url="/abs/x.c7m")])
    assert [r.id for r in c.regions] == ["gb-test", "nl", "x"]
    assert c.get("gb-test").url == "https://maps.example.org/c706/v1/gb-test.c7m"
    assert c.get("nl").url == "https://other.example/nl.c7m"
    assert c.get("x").url == "https://maps.example.org/abs/x.c7m"
    assert c.attribution.endswith("OpenStreetMap contributors")


def test_parse_rejects_and_skips():
    with pytest.raises(cat.CatalogError):
        cat.parse("not json")
    with pytest.raises(cat.CatalogError):
        cat.parse(json.dumps({"catalog": 2, "regions": []}))
    bad = _entry()
    bad["sha256"] = "abc"
    with pytest.raises(cat.CatalogError):
        _catalog([bad])
    evil = _entry("../evil")
    with pytest.raises(cat.CatalogError):
        _catalog([evil])
    future = _entry("future")
    future["format"] = 2
    assert [r.id for r in _catalog([_entry(), future]).regions] == ["gb-test"]


def test_choose():
    c = _catalog([_entry("gb", bounds=(-8.7, 49.8, 1.8, 60.9)),
                  _entry("gb-rutland", bounds=(-0.82, 52.52, -0.43, 52.76)),
                  _entry("nl", bounds=(3.3, 50.7, 7.2, 53.6))])
    assert [r.id for r in cat.choose(c, lat=52.67, lon=-0.72)] == ["gb-rutland", "gb"]
    assert [r.id for r in cat.choose(c, lat=52.37, lon=4.9)] == ["nl"]
    assert [r.id for r in cat.choose(c, bounds=(1.0, 51.0, 4.0, 52.0))] == ["nl", "gb"]
    assert cat.choose(c, lat=0.0, lon=0.0) == []


def test_test_pack_entry_matches_file():
    e = json.load(open(os.path.join(DATA, "oakham.json")))
    r = cat.Region(e)
    path = os.path.join(DATA, "oakham.c7m")
    assert cat.verify_file(path, r.sha256, r.size)
    assert not cat.verify_file(path, "0" * 64, r.size)


class FakeServer:
    """Serves BLOB; can stop after n bytes, ignore Range, or corrupt a byte."""

    def __init__(self, blob=BLOB):
        self.blob = blob
        self.cut = None
        self.ignore_range = False
        self.corrupt_at = None
        self.requests = []

    def get(self, headers):
        self.requests.append(dict(headers))
        start = 0
        rng = headers.get("Range")
        if rng and not self.ignore_range:
            start = int(rng.split("=")[1].rstrip("-"))
            status = 206
            hdr = {"Content-Range": "bytes %d-%d/%d" % (start, len(self.blob) - 1, len(self.blob))}
        else:
            status = 200
            hdr = {"Content-Length": str(len(self.blob))}
        body = bytearray(self.blob[start:])
        if self.corrupt_at is not None and self.corrupt_at >= start:
            body[self.corrupt_at - start] ^= 0xFF
        if self.cut is not None:
            body = body[:self.cut]
        return status, hdr, bytes(body)


def _attempt(dl, srv, chunk=4096):
    status, hdr, body = srv.get(dl.request_headers())
    dl.begin(status, hdr)
    try:
        for i in range(0, len(body), chunk):
            dl.write(body[i:i + chunk])
    finally:
        pass
    if dl.offset() < dl.region.size:
        dl.abort()
        return None
    return dl.finish()


def test_download_in_one_go(tmp_path):
    r = cat.Region(_entry())
    d = str(tmp_path / "maps")
    dl = cat.RegionDownload(r, d)
    assert dl.request_headers() == {}
    assert dl.space_ok()
    path = _attempt(dl, FakeServer())
    assert path == os.path.join(d, "gb-test.c7m")
    assert open(path, "rb").read() == BLOB
    assert sorted(os.listdir(d)) == ["gb-test.c7m"]


def test_download_resumes_with_range(tmp_path):
    r = cat.Region(_entry())
    d = str(tmp_path)
    srv = FakeServer()
    srv.cut = 12345
    assert _attempt(cat.RegionDownload(r, d), srv) is None
    # a new session (e.g. after a reboot) picks up the partial file
    dl = cat.RegionDownload(r, d)
    assert dl.offset() == 12345
    assert dl.request_headers() == {"Range": "bytes=12345-"}
    srv.cut = None
    path = _attempt(dl, srv)
    assert open(path, "rb").read() == BLOB
    assert srv.requests[-1] == {"Range": "bytes=12345-"}


def test_download_restarts_when_server_ignores_range(tmp_path):
    r = cat.Region(_entry())
    srv = FakeServer()
    srv.cut = 1000
    _attempt(cat.RegionDownload(r, str(tmp_path)), srv)
    srv.cut = None
    srv.ignore_range = True
    path = _attempt(cat.RegionDownload(r, str(tmp_path)), srv)
    assert open(path, "rb").read() == BLOB


def test_checksum_mismatch_discards(tmp_path):
    r = cat.Region(_entry())
    srv = FakeServer()
    srv.corrupt_at = 777
    dl = cat.RegionDownload(r, str(tmp_path))
    with pytest.raises(cat.DownloadError):
        _attempt(dl, srv)
    assert not os.path.exists(os.path.join(str(tmp_path), "gb-test.c7m"))
    assert not os.path.exists(os.path.join(str(tmp_path), "gb-test.c7m.part"))
    srv.corrupt_at = None
    assert _attempt(cat.RegionDownload(r, str(tmp_path)), srv)


def test_wrong_resume_offset_and_overlong_body(tmp_path):
    r = cat.Region(_entry())
    srv = FakeServer()
    srv.cut = 100
    _attempt(cat.RegionDownload(r, str(tmp_path)), srv)
    dl = cat.RegionDownload(r, str(tmp_path))
    with pytest.raises(cat.DownloadError):
        dl.begin(206, {"Content-Range": "bytes 0-49999/50000"})
    dl = cat.RegionDownload(r, str(tmp_path))
    dl.begin(200, {})
    with pytest.raises(cat.DownloadError):
        dl.write(BLOB + b"x")
    with pytest.raises(cat.DownloadError):
        cat.RegionDownload(r, str(tmp_path)).begin(500, {})


def test_new_catalogue_version_discards_old_partial(tmp_path):
    r1 = cat.Region(_entry())
    srv = FakeServer()
    srv.cut = 2000
    _attempt(cat.RegionDownload(r1, str(tmp_path)), srv)
    blob2 = BLOB[::-1]
    r2 = cat.Region(_entry(blob=blob2, version="2027-01-27"))
    dl = cat.RegionDownload(r2, str(tmp_path))
    assert dl.offset() == 0
    path = _attempt(dl, FakeServer(blob2))
    assert open(path, "rb").read() == blob2


def test_swap_replaces_installed_and_calls_hook(tmp_path):
    d = str(tmp_path)
    open(os.path.join(d, "gb-test.c7m"), "wb").write(b"old")
    r = cat.Region(_entry())
    dl = cat.RegionDownload(r, d)
    status, hdr, body = FakeServer().get(dl.request_headers())
    dl.begin(status, hdr)
    dl.write(body)
    seen = []
    dl.finish(before_swap=lambda rid, path: seen.append((rid, path)))
    assert seen == [("gb-test", os.path.join(d, "gb-test.c7m"))]
    assert open(os.path.join(d, "gb-test.c7m"), "rb").read() == BLOB


def test_recover_after_power_loss(tmp_path):
    d = str(tmp_path)
    r = cat.Region(_entry())
    dl = cat.RegionDownload(r, d)
    status, hdr, body = FakeServer().get({})
    dl.begin(status, hdr)
    dl.write(body)
    # simulate: verified and state saved, then power lost before the rename
    dl.f.close()
    dl.f = None
    dl._save_state(True)
    assert cat.recover(d) == ["gb-test"]
    assert open(os.path.join(d, "gb-test.c7m"), "rb").read() == BLOB
    assert cat.recover(d) == []


def test_installed_and_updates(tmp_path):
    import shutil
    d = str(tmp_path)
    shutil.copy(os.path.join(DATA, "oakham.c7m"), os.path.join(d, "test-oakham.c7m"))
    have = cat.installed(d)
    assert have["test-oakham"][1] == "2026-12-27"
    e = json.load(open(os.path.join(DATA, "oakham.json")))
    c = _catalog([e])
    assert cat.updates(c, have) == []
    e2 = dict(e)
    e2["version"] = "2027-01-27"
    assert [r.id for r in cat.updates(_catalog([e2]), have)] == ["test-oakham"]
