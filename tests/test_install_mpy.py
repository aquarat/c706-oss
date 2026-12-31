# SPDX-License-Identifier: GPL-3.0-or-later
"""The map installer end to end under the MicroPython unix port: the real
c706.maps.install, c706.wifi.station and c706.wifi.client (MicroPython's
asyncio streams and its mbedtls) against a local HTTPS server with faults.
Joined through a stand-in hal.net, the catalogue fetched with the server's
certificate checked against a CA given as DER (as the device's roots are),
an entry of three files installed across dropouts, "Later" and a resume by
new objects (the partial file hashed again in steps), and a cancel that
leaves no partial file. Skipped until tools/mpunix.sh has built
build/mpunix/micropython."""

import json
import os
import subprocess

import pytest

import install_helpers as IH
import test_wifi_client as T
from netfault import FaultServer

ROOT = IH.ROOT
SRC = os.path.join(ROOT, "src")
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))

SCRIPT = r'''
import sys
sys.path.insert(0, sys.argv[1])
ROOTDIR = sys.argv[2]
URL = sys.argv[3]
CADER = sys.argv[4]
import asyncio
import json
from c706 import compat
from c706.maps import install
from c706.wifi import station

station.POLL_MS = 5
install.BACKOFF_S = (0.02, 0.03)


class Net:
    """hal.net's station half: one network, joined after two polls."""
    def __init__(self):
        self.sta_active = False
        self.sta_code = 0
        self.st = "off"
        self.polls = 0
        self.clock = None
    def sta_start(self):
        self.sta_active = True
        self.st = "idle"
    def sta_scan(self):
        return [("Home network", -51, "psk")]
    def sta_connect(self, ssid, password):
        self.st = "joining" if password == "correct horse" else "wrong_password"
        self.polls = 0
    def sta_status(self):
        if self.st == "joining":
            self.polls += 1
            if self.polls >= 2:
                self.st = "connected"
            else:
                return "connecting"
        return self.st
    def sta_linked(self):
        return self.st == "connected"
    def sta_rssi(self):
        return -51 if self.st == "connected" else None
    def sta_ip(self):
        return "127.0.0.1"
    def sta_stop(self):
        self.sta_active = False
        self.st = "off"
    def set_clock(self, utc):
        self.clock = utc


class Hal:
    board = "test"
    def __init__(self):
        self.net = Net()
        self.storage_root = ROOTDIR
        self.flash_root = ROOTDIR + "-flash"
        self.clock = compat.ManualClock(1798632000, 1000)


class Ride:
    state = "stopped"


class Tel:
    def get(self, k):
        return None


class Settings:
    def get(self, k):
        return URL


class App:
    def __init__(self):
        self.hal = Hal()
        self.root = ROOTDIR
        self.clock = self.hal.clock
        self.ride = Ride()
        self.tel = Tel()
        self.settings = Settings()
        self.power = None
        self.nav = None
        self.hotspot = None
        self.pages = []
        self.map_view = None
        self.map_packs = None


from c706.wifi import certs, client

# the root store as the device walks it: two real roots, each a group of its
# own, and after them (from step two on) the test CA the server's chain ends at
REAL = (certs.ROOTS[0], certs.ROOTS[2])
with open(CADER, "rb") as f:
    TEST_CA = f.read()
certs.ROOTS = REAL
certs.GROUPS = ((0, 1), (1, 1))


def make():
    return install.Installer(App())


async def run(ins, ids, during=None):
    for i in ids:
        if i not in ins.selected:
            ins.toggle(i)
    job = ins.start(ins.plan())
    n = 0
    while job.state == "running":
        await asyncio.sleep(0.005)
        if during is not None:
            during(job)
        n += 1
        if n > 6000:
            raise RuntimeError("job did not end: %s %s" % (job.phase, job.note))
    await asyncio.sleep(0.02)
    return job


async def main():
    res = {}
    ins = make()
    # no root of the store signed the server's chain: every group is tried, then refused
    ins.station.saved.put("Home network", "correct horse")
    ok = await ins.open()
    res["unknown_root"] = [ok, ins.state, ins.error, client.trust_group()]
    ins.close()

    # the store holds the server's root, in its third group: found by walking
    certs.ROOTS = REAL + (TEST_CA,)
    certs.GROUPS = ((0, 1), (1, 1), (2, 1))
    ins = make()
    ins.station.saved.put("Home network", "wrong")
    ok = await ins.open()
    res["wrong_password"] = [ok, ins.state, ins.error]
    ok = await ins.join("Home network", "correct horse")
    res["open"] = [ok, ins.state, [e.id for e in ins.entries], ins.app.hal.net.clock]
    res["group"] = [client.trust_group(), ins.station.saved.root]

    job = await run(ins, ["gb"])
    res["gb"] = [job.state, job.retries, job.done_bytes(), ins.entry("gb").state]

    def later(job):
        if job.done_bytes() > 30000:
            job.later()
    job = await run(ins, ["fr"], later)
    res["later"] = [job.state, job.reason, ins.queued(), ins.entry("fr").have]
    ins.close()

    client.set_trust_group(0)           # a restart: nothing in memory
    ins = make()                        # new objects: the part is hashed again
    ok = await ins.open()               # the saved network joins by itself now
    res["group_kept"] = [client.trust_group(), ins.station.saved.root]
    n = ins.select_queued()
    job = await run(ins, [])
    res["resume"] = [ok, n, job.state, job.rehashed, ins.entry("fr").state]

    def cancel(job):
        if job.done_bytes() > 20000:
            job.cancel()
    job = await run(ins, ["za"], cancel)
    res["cancel"] = [job.state, ins.entry("za").state, ins.station.state]
    ins.close()
    res["closed"] = [ins.state, ins.station.state, ins.app.hal.net.sta_active]
    print("RESULT " + json.dumps(res))


asyncio.run(main())
'''


def test_installer_under_micropython(tmp_path):
    if not os.path.exists(MPY):
        pytest.skip("no MicroPython unix port (tools/mpunix.sh)")
    _ca, der, cert, key = T.make_tls(tmp_path)
    packs = IH.Packs()
    root = os.path.join(str(tmp_path), "sd")
    os.makedirs(root)
    script = os.path.join(str(tmp_path), "flow.py")
    with open(script, "w") as f:
        f.write(SCRIPT)
    with FaultServer(tls=(cert, key)) as srv:
        packs.publish(srv)
        srv.faults += [{"path": "/gb-2027-01-01.c7m", "drop_after": 60000},
                       {"path": "/gb-2027-01-01.c7m", "drop_after": 20000},
                       {"path": "/gb-2027-01-01.c7n", "status": 503},
                       {"path": "/fr-2027-01-01.c7m", "slow": 0.01},
                       {"path": "/za-2027-01-01.c7m", "slow": 0.02}]
        r = subprocess.run([MPY, "-X", "heapsize=8m", script, SRC, root,
                            srv.url("/catalog.json"), der],
                           capture_output=True, text=True, timeout=120, cwd=ROOT)
        log = list(srv.log)
        accepted = srv.accepted
    assert r.returncode == 0, r.stdout + r.stderr
    line = [ln for ln in r.stdout.splitlines() if ln.startswith("RESULT ")]
    assert line, r.stdout + r.stderr
    res = json.loads(line[0][7:])
    assert res["unknown_root"] == [False, "error",
                                   "The map server's certificate was not accepted", 0]
    assert res["wrong_password"] == [False, "need_wifi", "Wrong password"]
    assert res["open"] == [True, "ready", ["gb", "fr", "za"], 1798632000]
    # the third group of roots fitted; kept with the saved networks, so the
    # next session starts there and every later connection is one handshake
    assert res["group"] == [2, 2] and res["group_kept"] == [2, 2]
    handshakes_failed = accepted - len(log)
    assert handshakes_failed == 2 + 2, (accepted, len(log))
    assert res["gb"] == ["done", 3, 300000, "installed"]
    assert res["later"][0:3] == ["stopped", "Stopped", ["fr"]] and res["later"][3] > 30000
    assert res["resume"] == [True, 1, "done", res["later"][3], "installed"]
    assert res["cancel"] == ["cancelled", "none", "connected"]
    assert res["closed"] == ["idle", "off", False]
    # the files are the server's, byte for byte
    for rel, (rid, ext) in (("c706/maps/gb.c7m", ("gb", ".c7m")),
                            ("c706/maps/gb.c7d", ("gb", ".c7d")),
                            ("c706/maps/gb.c7n", ("gb", ".c7n")),
                            ("c706/maps/fr.c7m", ("fr", ".c7m")),
                            ("c706/maps/fr.c7d", ("fr", ".c7d"))):
        assert IH.read(root, rel) == packs.data(rid, ext), rel
    assert IH.leftovers(root) == []
    assert "c706/maps/za.c7m" not in IH.tree(root)
    # resumes asked for the rest only
    gb = [rng for p, rng in log if p == "/gb-2027-01-01.c7m"]
    assert gb[0] is None and gb[1] == "bytes=60000-" and gb[2] == "bytes=80000-"
    fr = [rng for p, rng in log if p == "/fr-2027-01-01.c7m"]
    assert len(fr) == 2 and fr[1] == "bytes=%d-" % res["later"][3]
    # the saved networks are not on the data volume
    assert not [k for k in IH.tree(root) if "wifi" in k]
    saved = json.load(open(root + "-flash/wifi_networks.json"))
    assert saved["nets"][0]["ssid"] == "Home network" and saved["root"] == 2


SCREENS = r'''
import sys
sys.path.insert(0, sys.argv[1])
ROOTDIR = sys.argv[2]
import json
import gfx
from c706 import compat
from c706 import input as I
from c706.app import App
from c706.maps import catalog, install
from c706.ui import keyboard as K
from c706.ui import map_install as M


class Disp:
    def __init__(self):
        self.surface = gfx.Surface(320, 480)
    def flush(self, x, y, w, h):
        pass
    def backlight(self, level):
        pass


class Net:
    sta_active = True
    def sta_start(self):
        pass
    def sta_status(self):
        return "connected"
    def sta_rssi(self):
        return -62
    def sta_stop(self):
        self.sta_active = False


class Hal:
    board = "test"
    def __init__(self):
        self.display = Disp()
        self.touch = None
        self.clock = compat.ManualClock(1767261600, 1000)
        self.storage_root = ROOTDIR
        self.nrf_uart = None
        self.gnss_uart = None
        self.net = Net()
    def power_off_ready(self):
        pass


MBY = 1048576
CAT = {"catalog": 1, "groups": ["United Kingdom and Ireland", "Europe"], "regions": [
    {"id": "gb", "name": "United Kingdom", "group": "United Kingdom and Ireland",
     "version": "2027-01-01", "format": 1, "bounds": [0, 0, 1, 1], "size": 641 * MBY,
     "sha256": "a" * 64, "url": "gb.c7m",
     "files": [{"kind": "routing", "dir": "c706/maps", "name": "gb.c7n", "size": 96 * MBY,
                "sha256": "c" * 64, "url": "gb.c7n"}]},
    {"id": "fr", "name": "France", "group": "Europe", "version": "2027-01-01", "format": 1,
     "bounds": [0, 0, 1, 1], "size": 1480 * MBY, "sha256": "d" * 64, "url": "fr.c7m"},
    {"id": "nl", "name": "Netherlands", "group": "Europe", "version": "2027-01-01", "format": 1,
     "bounds": [0, 0, 1, 1], "size": 212 * MBY, "sha256": "e" * 64, "url": "nl.c7m"}]}

res = {}


def digest(app):
    import hashlib
    h = hashlib.sha256()
    h.update(app.hal.display.surface.buffer())
    return "".join("%02x" % b for b in h.digest())


def settle(app, n=3):
    for _ in range(n):
        app.clock.advance(250)
        app.frame()


def key(app, k):
    app.handle((I.EV_KEY, k, I.CLICK))


app = App(Hal())
install.storage = lambda root: (7280 * MBY, 6555 * MBY)

# the keyboard: taps, pages, the hardware keys
got = []
kb = K.TextEntry(app, "Password", lambda a, t: got.append(t), masked=True, min_len=8,
                 max_len=63, hint="8 to 63 characters")
app.push(kb)


def tap(kind, ch=None):
    for k in kb.keys:
        if k.kind == kind and (ch is None or k.ch == ch):
            app.handle((I.EV_TAP, k.x + k.w // 2, k.y + k.h // 2))
            return
    raise ValueError(ch)


for ch in "ride":
    tap(K.K_CHAR, ch)
tap(K.K_SHIFT)
tap(K.K_CHAR, "C")
tap(K.K_CHAR, "7")
tap(K.K_PAGE)
tap(K.K_CHAR, "#")
app.clock.advance(K.REVEAL_MS + 10)
settle(app)
res["kb_sym"] = digest(app)
tap(K.K_PAGE)
tap(K.K_SHOW)
key(app, I.KEY_D)
key(app, I.KEY_D)
key(app, I.KEY_C)
settle(app)
res["kb_keys"] = digest(app)
res["typed"] = kb.text
tap(K.K_DONE)
res["done"] = got

# the installer's screens over a parsed catalogue
ins = install.installer(app)
ins.station.state = "connected"
ins.station.ssid = "Home network"
c = catalog.parse(json.dumps(CAT), "https://maps.example/catalog.json")
ins.catalog = c
ins.entries = install.entries(c)
ins.refresh()
ins.state = "ready"
m = M.CatalogMenu(app)
m.started = True
app.push(m)
settle(app)
key(app, I.KEY_C)
key(app, I.KEY_D)
key(app, I.KEY_D)
key(app, I.KEY_C)
settle(app)
res["list"] = digest(app)
res["selected"] = ins.selected
res["button"] = m._button()
key(app, I.KEY_D)
key(app, I.KEY_C)
settle(app)
res["confirm"] = digest(app)
res["plan"] = [app.top().plan.download, app.top().plan.free_after, app.top().refusal]
app.pop()
job = install.Job(ins, ins.plan())
job.tick = lambda now=None: None
job.items[0].state = "active"
job.items[0].done = 310 * MBY
job.current = job.items[0]
job.phase = "downloading"
job.speed = 540 * 1024
scr = M.DownloadScreen(app, ins, job)
app.push(scr)
settle(app)
res["download"] = digest(app)
key(app, I.KEY_A)
settle(app)
res["stop"] = digest(app)
key(app, I.KEY_A)
job.state = "stopped"
job.reason = "No connection: The map server could not be reached"
settle(app)
res["stopped"] = digest(app)
res["human"] = [install.human(n) for n in (152188, 17091788, 672674792, 7633633280)]
res["eta"] = [job.eta_s(), install.duration(1234)]
print("RESULT " + json.dumps(res))
'''


def _run_screens(exe, script, out):
    import sys
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(ROOT, "sim", "hostmods")
    args = [exe, "-X", "heapsize=8m", script, SRC, out] if exe == MPY else [exe, script, SRC, out]
    r = subprocess.run(args, capture_output=True, text=True, timeout=180, env=env, cwd=ROOT)
    assert r.returncode == 0, r.stdout + r.stderr
    for line in r.stdout.splitlines():
        if line.startswith("RESULT "):
            return json.loads(line[7:])
    raise AssertionError("no result: " + r.stdout + r.stderr)


def test_screens_under_micropython_match_cpython(tmp_path):
    """The keyboard and the installer's screens drawn by the real App under
    MicroPython (built-in gfx, 32-bit floats): the same pixels as on CPython."""
    import sys
    import test_ui_helpers as H
    if not os.path.exists(MPY):
        pytest.skip("no MicroPython unix port (tools/mpunix.sh)")
    if not H.HAVE_GFX:
        pytest.skip("host gfx library not built")
    r = subprocess.run([MPY, "-c", "import gfx"], capture_output=True, text=True, timeout=30)
    if r.returncode != 0:
        pytest.skip("build/mpunix/micropython was built without the gfx module")
    script = os.path.join(str(tmp_path), "screens.py")
    with open(script, "w") as f:
        f.write(SCREENS)
    os.makedirs(os.path.join(str(tmp_path), "mp"))
    os.makedirs(os.path.join(str(tmp_path), "cp"))
    mp = _run_screens(MPY, script, os.path.join(str(tmp_path), "mp"))
    cp = _run_screens(sys.executable, script, os.path.join(str(tmp_path), "cp"))
    assert mp["typed"] == "rideC7#2" and mp["done"] == ["rideC7#2"]
    assert mp["selected"] == ["gb", "nl"]
    assert mp["button"] == ["Download 2 packs \u00b7 949 MB", True]
    assert mp["plan"] == [949 * 1048576, (6555 - 949) * 1048576, None]
    assert mp["human"] == ["149 KB", "16.3 MB", "642 MB", "7.1 GB"]
    assert mp["eta"][1] == "21 min"
    for k in ("kb_sym", "kb_keys", "list", "confirm", "download", "stop", "stopped"):
        assert mp[k] == cp[k], k
    assert mp == cp
