# SPDX-License-Identifier: GPL-3.0-or-later
"""Shared by the map installer tests (not a test module): a stand-in app,
a catalogue with multi-file entries on a FaultServer, and loops that run
the installer's job."""

import asyncio
import hashlib
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
for p in (os.path.join(ROOT, "src"), os.path.join(ROOT, "sim", "hostmods"), ROOT, HERE,
          os.path.join(ROOT, "tools", "mappack")):
    if p not in sys.path:
        sys.path.insert(0, p)

from c706 import compat  # noqa: E402
from c706.maps import install  # noqa: E402
from c706.wifi import station as station_mod  # noqa: E402
from sim.hal_sim import SimNet  # noqa: E402

WIFI = "Home network"
WIFI_PW = "correct horse"


def blob(n, seed=1):
    return bytes(((i * 7 + (i >> 8)) * seed + seed) & 0xFF for i in range(n))


def sha(b):
    return hashlib.sha256(b).hexdigest()


class _Ride:
    state = "stopped"


class _Tel:
    def __init__(self):
        self.v = {}

    def get(self, k):
        return self.v.get(k)


class _Settings:
    def __init__(self):
        self.v = {"map_catalog_url": ""}

    def get(self, k):
        return self.v[k]


class _Hal:
    board = "test"

    def __init__(self, root, net):
        self.storage_root = root
        self.flash_root = os.path.join(os.path.dirname(root), "flash")
        self.net = net
        self.clock = compat.ManualClock(1798632000, 1000)


class StubApp:
    """What c706.maps.install and c706.wifi.station use of the App."""

    def __init__(self, tmp_path, net=None):
        root = os.path.join(str(tmp_path), "sd")
        os.makedirs(root, exist_ok=True)
        if net is None:
            net = SimNet()
            net.networks = {WIFI: (-50, "psk", WIFI_PW), "Other": (-70, "open", "")}
            net.join_polls = 1
        self.hal = _Hal(root, net)
        self.root = root
        self.clock = self.hal.clock
        self.ride = _Ride()
        self.tel = _Tel()
        self.settings = _Settings()
        self.power = None
        self.nav = None
        self.hotspot = None
        self.pages = []
        self.map_view = None
        self.map_packs = None


def fast(monkeypatch):
    """Short waits, so faults and retries take milliseconds."""
    monkeypatch.setattr(station_mod, "POLL_MS", 5)
    monkeypatch.setattr(station_mod, "FAIL_GRACE_MS", 30)
    monkeypatch.setattr(install, "BACKOFF_S", (0.02, 0.03))


class Packs:
    """Files and a catalogue for a FaultServer: entries "gb" (map, DEM and a
    routing file), "fr" (map and DEM) and "za" (map only)."""

    def __init__(self, version="2027-01-01", sizes=(200000, 40000, 60000), seed=1):
        self.version = version
        self.files = {}
        self.entries = []
        self.add("gb", "United Kingdom", "United Kingdom and Ireland", sizes, seed,
                 routing=True)
        self.add("fr", "France", "Europe", (sizes[0] // 2, sizes[1] // 2, 0), seed + 1)
        self.add("za", "South Africa", "Africa", (sizes[0] // 4, 0, 0), seed + 2)

    def add(self, rid, name, group, sizes, seed, routing=False, version=None):
        v = version or self.version
        m = blob(sizes[0], seed)
        e = {"id": rid, "name": name, "group": group, "version": v, "format": 1,
             "bounds": [-8.7, 49.8, 1.8, 60.9], "size": len(m), "sha256": sha(m),
             "url": "%s-%s.c7m" % (rid, v)}
        self.files["/" + e["url"]] = m
        if sizes[1]:
            d = blob(sizes[1], seed + 10)
            e["dem"] = {"format": 1, "version": v, "res_arcsec": 3, "size": len(d),
                        "sha256": sha(d), "url": "%s-%s.c7d" % (rid, v)}
            self.files["/" + e["dem"]["url"]] = d
        if routing and sizes[2]:
            r = blob(sizes[2], seed + 20)
            e["files"] = [{"kind": "routing", "dir": "c706/maps", "name": rid + ".c7n",
                           "version": v, "size": len(r), "sha256": sha(r),
                           "url": "%s-%s.c7n" % (rid, v)}]
            self.files["/" + e["files"][0]["url"]] = r
        self.entries = [x for x in self.entries if x["id"] != rid] + [e]
        return e

    def catalog(self):
        import mkcatalog
        return mkcatalog.make(self.entries, "2027-01-01T03:00:00Z",
                              ["United Kingdom and Ireland", "Europe", "Africa"])

    def publish(self, srv):
        srv.files.update(self.files)
        srv.files["/catalog.json"] = json.dumps(self.catalog()).encode()

    def data(self, rid, ext):
        for k in self.files:
            if k.startswith("/" + rid + "-") and k.endswith(ext):
                return self.files[k]
        return None


def make_installer(tmp_path, srv, saved=True, app=None):
    """srv: a FaultServer, or the catalogue's URL."""
    app = app or StubApp(tmp_path)
    url = srv if isinstance(srv, str) else srv.url("/catalog.json")
    app.settings.v["map_catalog_url"] = url
    ins = install.Installer(app)
    # the device fetches over HTTPS only; most tests here use a plain local
    # server, which only this switch allows (hal.net.plain_http in the simulator)
    ins.plain_http = url.startswith("http://")
    if saved:
        ins.station.saved.put(WIFI, WIFI_PW)
    return ins


async def wait_job(job, during=None, timeout=30):
    t0 = time.time()
    while job.state == "running":
        await asyncio.sleep(0.005)
        if during is not None:
            during(job)
        assert time.time() - t0 < timeout, "job did not end: %s %s" % (job.phase, job.note)
    await asyncio.sleep(0.02)
    return job


def run_job(ins, ids, during=None, timeout=30, opened=False):
    """Open the installer (Wi-Fi, catalogue), select ids and run the job to
    its end. Returns the Job."""
    async def body():
        if not opened:
            assert await ins.open(), (ins.state, ins.error)
        for i in ids:
            if i not in ins.selected:
                assert ins.toggle(i), i
        job = ins.start(ins.plan())
        return await wait_job(job, during, timeout)
    return asyncio.run(body())


def tree(root):
    """{relative path: size} of every file under root's c706 folder."""
    out = {}
    base = os.path.join(root, "c706")
    for d, _dirs, files in os.walk(base):
        for f in files:
            p = os.path.join(d, f)
            out[os.path.relpath(p, root).replace(os.sep, "/")] = os.path.getsize(p)
    return out


def leftovers(root):
    """Partial, state and temporary files under root."""
    return sorted(k for k in tree(root) if k.endswith((".part", ".state", ".tmp")))


def read(root, rel):
    with open(os.path.join(root, rel), "rb") as f:
        return f.read()
