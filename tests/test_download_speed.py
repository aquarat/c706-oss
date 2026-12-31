# SPDX-License-Identifier: GPL-3.0-or-later
"""Download speed on a real network (docs/design/map-install.md, "Speed on a
real network"; decision 261230-204900-169):

- the client can time the wait for the socket and the socket's read apart;
- the download job writes the partial file in whole sectors on sector
  boundaries (also after a resume from the middle of a sector), keeps every
  byte across a dropout, a stop and a power-off, and records its flow: the
  5 s samples summed up in the event log, bounded, and the signal for the
  download screen.

The join of the strongest access point is tests/test_wifi_strongest_ap.py."""

import asyncio
import os

import pytest

import install_helpers as IH
from c706 import compat
from c706.maps import catalog, install
from c706.wifi import client
from netfault import FaultServer


def run(coro):
    return asyncio.run(coro)


# ---- the client's timing ---------------------------------------------------------------------


@pytest.fixture
def srv():
    s = FaultServer().start()
    yield s
    s.stop()


def test_client_times_the_reads_when_asked(srv):
    data = IH.blob(300000, 5)
    srv.files["/f.bin"] = data

    async def body(timed):
        resp = await client.get(srv.url("/f.bin"))
        tm = [0, 0, 0]
        if timed:
            resp.timing = tm
            assert resp.timing is tm
        else:
            assert resp.timing is None
        buf = bytearray(8192)
        mv = memoryview(buf)
        out = bytearray()
        while True:
            n = await resp.readinto(mv)
            if n == 0:
                break
            out.extend(mv[:n])
        resp.close()
        assert resp.timing is None                  # closed
        return bytes(out), tm
    out, tm = run(body(True))
    assert out == data
    # on CPython the wait and the read are one: all of it counts as waiting
    assert tm[0] > 0 and tm[1] == 0 and tm[2] == 0
    out, tm = run(body(False))
    assert out == data and tm == [0, 0, 0]


# ---- the flow record -------------------------------------------------------------------------


def test_flow_samples_and_summary_lines():
    fl = install.Flow(1000)
    fl.t_job = 1000
    now = 1000
    for i in range(12):
        for _ in range(100):
            fl.read(8192, 9000)
        fl.read(1369, 150000)
        fl.read(4229, 2000)
        fl.io[0] += 2500000
        fl.io[1] += 1200000
        fl.io[2] += 7
        fl.st[0] += 600000
        fl.st[1] += 90000
        fl.st[2] += 20000
        now += 5000
        assert fl.due(now)
        due = fl.sample(now, -52, 11, 26000 - i * 100)
        assert not fl.due(now)
        assert due == (i == 11)                     # a summary once a minute
    a, b = fl.summary(now)
    assert a == ("maps: flow 60.0 s: 9665 KB, 161 KB/s (per 5 s: " + " ".join(["161"] * 12)
                 + "), signal -52 dBm channel 11, RAM 24 KB")
    assert b == ("maps: flow reads 1224 (12 to 1500 bytes, 12 to 4500, 1200 larger), "
                 "84 incomplete, longest wait 150 ms; ms: wait 30000 socket 14400 write 7200 "
                 "hash 1080 sync 240 other 7080")
    assert len(a) <= 200 and len(b) <= 200          # the event log's line limit
    # a fresh period
    assert fl.reads == 0 and fl.io == [0, 0, 0] and fl.st == [0, 0, 0] and fl.rates == []


def test_flow_summary_every_minute_then_every_ten(monkeypatch):
    fl = install.Flow(0)
    now = 0
    summaries = []
    while now < 45 * 60 * 1000:
        now += 5000
        fl.read(8192, 1000)
        if fl.sample(now, -60, 1, None):
            summaries.append(now // 1000)
            assert fl.summary(now) is not None
    # a pair of lines a minute for the first ten minutes, then one per ten
    assert summaries == [60 * i for i in range(1, 11)] + [1200, 1800, 2400]
    # a long period lists the range, not every sample, and stays within a line
    fl = install.Flow(0)
    fl.t_job = -3600000 & compat.TICKS_MAX
    now = 0
    for _ in range(120):
        now += 5000
        fl.read(100000, 1000)
        fl.sample(now, -74, 6, 23000)
    a, _b = fl.summary(now, "attempt ended")
    assert "(per 5 s: 120 samples, 19 to 19)" in a and a.endswith("; attempt ended")
    assert len(a) <= 200


def test_flow_with_nothing_read_gives_no_lines():
    fl = install.Flow(0)
    assert fl.summary(0) is None and fl.summary(10) is None
    fl.read(700, 100)                               # a short attempt still gets its lines
    a, _b = fl.summary(10)
    assert a.startswith("maps: flow 0.0 s: 0 KB, ")
    # a transfer that ends right after a summary adds no empty pair
    fl.sample(4000, -50, 11, None)
    assert fl.summary(4010) is None and fl.samples == 0
    # a period in which nothing arrived is still recorded
    fl.sample(9010, -50, 11, None)
    a, _b = fl.summary(9010)
    assert a.startswith("maps: flow 5.0 s: 0 KB, 0 KB/s (per 5 s: 0)")


@pytest.fixture
def env(tmp_path, monkeypatch):
    IH.fast(monkeypatch)
    packs = IH.Packs()
    s = FaultServer().start()
    packs.publish(s)
    ins = IH.make_installer(tmp_path, s)
    logged = []
    monkeypatch.setattr(install, "_log", logged.append)
    yield ins, s, packs, logged
    s.stop()


def test_job_logs_its_flow_and_keeps_the_signal(env):
    ins, srv, packs, logged = env
    seen = []
    job = IH.run_job(ins, ["gb"], lambda j: seen.append((j.phase, j.signal)))
    assert job.state == "done"
    flow = [ln for ln in logged if ln.startswith("maps: flow ")]
    # two lines per file (a transfer's end closes its period)
    assert len(flow) == 6 and job.flow.lines == 6
    assert flow[0].startswith("maps: flow 0.") and " s: 195 KB, " in flow[0]
    assert "signal -50 dBm channel 6" in flow[0]
    assert flow[1].startswith("maps: flow reads ") and "ms: wait " in flow[1]
    # every byte of the batch is in the summaries
    kb = sum(int(ln.split(" s: ")[1].split(" KB")[0]) for ln in flow[0::2])
    assert 290 <= kb <= 293
    # the screen's detail line had the signal while bytes arrived
    assert ("downloading", (-50, 6)) in seen
    # no network name in the log
    assert not [ln for ln in logged if IH.WIFI in ln]


def test_flow_lines_are_bounded(env, monkeypatch):
    ins, srv, packs, logged = env
    monkeypatch.setattr(install, "FLOW_LINES", 4)
    job = IH.run_job(ins, ["gb"])
    assert job.state == "done"
    assert len([ln for ln in logged if ln.startswith("maps: flow ")]) == 4


def test_flow_is_sampled_while_nothing_arrives(env, monkeypatch):
    ins, srv, packs, logged = env
    monkeypatch.setattr(install, "FLOW_MS", 40)
    monkeypatch.setattr(install, "STALL_MS", 400)
    srv.faults.append({"path": "/gb-2027-01-01.c7m", "stall_after": 40000})
    job = IH.run_job(ins, ["gb"], lambda j: j.tick())       # the download screen's tick
    assert job.state == "done" and job.retries == 1
    first = [ln for ln in logged if ln.startswith("maps: flow ") and "per 0 s" in ln][0]
    rates = first[first.index("per 0 s: ") + 9:first.index(")")].split()
    assert "0" in rates and len(rates) >= 3        # samples of the stall are in the record


# ---- whole sectors on sector boundaries -------------------------------------------------------


class Spy:
    """Every write to a partial file: (offset, length)."""

    def __init__(self, monkeypatch):
        self.writes = {}
        spy = self
        real = catalog.RegionDownload.write

        def write(dl, chunk):
            spy.writes.setdefault(os.path.basename(dl.part), []).append((dl.got, len(chunk)))
            return real(dl, chunk)
        monkeypatch.setattr(catalog.RegionDownload, "write", write)

    def check(self, name, size, resumed_at=()):
        """All of the file, in order; each write starts on a sector boundary
        and is whole sectors, except the one that brings a resumed file to
        the boundary and the file's last."""
        ws = self.writes[name]
        pos = ws[0][0]
        for off, n in ws:
            assert off == pos or off in resumed_at, (off, pos)
            pos = off + n
            last = pos == size
            if off % install.SECTOR:
                assert off in resumed_at, "write at %d does not start on a sector" % off
                assert (off + n) % install.SECTOR == 0 or last
            elif not last and off + n not in resumed_at:
                assert n % install.SECTOR == 0, "%d bytes at %d" % (n, off)
        assert pos == size


def test_writes_are_whole_sectors_on_sector_boundaries(env, monkeypatch):
    ins, srv, packs, logged = env
    spy = Spy(monkeypatch)
    # a body that arrives in odd pieces (as the first reads of a TLS
    # connection do): 1369 and 4229 bytes, never a sector's multiple
    real = client.Response.readinto
    sizes = [1369, 4229, 1369, 777, 8192, 3, 4229]
    k = [0]

    async def readinto(self, mv):
        n = sizes[k[0] % len(sizes)]
        k[0] += 1
        return await real(self, mv[:n] if n < len(mv) else mv)
    monkeypatch.setattr(client.Response, "readinto", readinto)
    job = IH.run_job(ins, ["gb"])
    assert job.state == "done"
    assert IH.read(ins.root, "c706/maps/gb.c7m") == packs.data("gb", ".c7m")
    spy.check("gb.c7m.part", 200000)
    spy.check("gb.c7d.part", 40000)
    spy.check("gb.c7n.part", 60000)
    # full buffers: 24 writes of 8,192 bytes and the rest
    assert [n for _o, n in spy.writes["gb.c7m.part"]] == [8192] * 24 + [200000 - 24 * 8192]


def test_a_dropout_keeps_every_byte_and_the_resume_realigns(env, monkeypatch):
    ins, srv, packs, logged = env
    spy = Spy(monkeypatch)
    srv.faults += [{"path": "/gb-2027-01-01.c7m", "drop_after": 50001},
                   {"path": "/gb-2027-01-01.c7m", "drop_after": 30007}]
    job = IH.run_job(ins, ["gb"])
    assert job.state == "done" and job.retries == 2
    assert IH.read(ins.root, "c706/maps/gb.c7m") == packs.data("gb", ".c7m")
    rs = [r for p, r in srv.log if p == "/gb-2027-01-01.c7m"]
    # the bytes still in the buffer when the connection dropped are in the
    # file: the next request starts exactly where the last one ended
    assert rs == [None, "bytes=50001-", "bytes=80008-"]
    spy.check("gb.c7m.part", 200000, resumed_at=(50001, 80008))
    ws = spy.writes["gb.c7m.part"]
    # after a resume: one write to the sector boundary, the whole sectors of
    # that buffer, then whole buffers
    i = [o for o, _n in ws].index(50001)
    assert ws[i] == (50001, 175) and ws[i + 1] == (50176, 7680)
    assert ws[i + 2] == (57856, 8192)


def test_resume_shorter_than_a_sector(env, monkeypatch):
    ins, srv, packs, logged = env
    spy = Spy(monkeypatch)
    # the dropout leaves 10 bytes to go, less than what the sector lacks
    srv.faults.append({"path": "/gb-2027-01-01.c7d", "drop_after": 39990})
    job = IH.run_job(ins, ["gb"])
    assert job.state == "done"
    assert IH.read(ins.root, "c706/maps/gb.c7d") == packs.data("gb", ".c7d")
    assert spy.writes["gb.c7d.part"][-1] == (39990, 10)


def test_power_off_writes_what_the_buffer_holds(env, monkeypatch):
    ins, srv, packs, logged = env
    srv.faults.append({"path": "/gb-2027-01-01.c7m", "slow": 0.005})
    real = client.Response.readinto

    async def readinto(self, mv):               # small reads: the buffer is never full here
        return await real(self, mv[:700] if len(mv) > 700 else mv)
    monkeypatch.setattr(client.Response, "readinto", readinto)
    state = {}

    def during(job):
        if "off" not in state and job._fill > 0 and job.net_bytes > 3000:
            state["off"] = (job.net_bytes, job._fill)
            ins.power_off()                         # App.power_off(): outside the loop
            state["size"] = os.path.getsize(os.path.join(ins.root, "c706/maps/gb.c7m.part"))
    job = IH.run_job(ins, ["gb"], during)
    assert job.state == "stopped" and job.reason == "Switched off"
    got, fill = state["off"]
    assert fill > 0 and state["size"] == got        # every byte received is in the file
    assert IH.read(ins.root, "c706/maps/gb.c7m.part") == packs.data("gb", ".c7m")[:got]


def test_cancel_with_bytes_in_the_buffer_deletes_the_part(env, monkeypatch):
    ins, srv, packs, logged = env
    srv.faults.append({"path": "/gb-2027-01-01.c7m", "slow": 0.005})
    real = client.Response.readinto

    async def readinto(self, mv):
        return await real(self, mv[:700] if len(mv) > 700 else mv)
    monkeypatch.setattr(client.Response, "readinto", readinto)

    def during(job):
        if job._fill > 0 and job.net_bytes > 3000:
            job.cancel()
    job = IH.run_job(ins, ["gb"], during)
    assert job.state == "cancelled"
    assert IH.leftovers(ins.root) == []             # the owner's rule


def test_finish_later_with_bytes_in_the_buffer_keeps_them(env, monkeypatch):
    ins, srv, packs, logged = env
    srv.faults.append({"path": "/gb-2027-01-01.c7m", "slow": 0.005})
    real = client.Response.readinto

    async def readinto(self, mv):
        return await real(self, mv[:700] if len(mv) > 700 else mv)
    monkeypatch.setattr(client.Response, "readinto", readinto)
    state = {}

    def during(job):
        if "n" not in state and job._fill > 0 and job.net_bytes > 3000:
            state["n"] = job.net_bytes
            job.later()
    job = IH.run_job(ins, ["gb"], during)
    assert job.state == "stopped"
    size = os.path.getsize(os.path.join(ins.root, "c706/maps/gb.c7m.part"))
    assert size >= state["n"] and size == job.net_bytes
    monkeypatch.setattr(client.Response, "readinto", real)
    srv.faults.clear()
    again = IH.run_job(ins, ["gb"], opened=True)
    assert again.state == "done"
    assert IH.read(ins.root, "c706/maps/gb.c7m") == packs.data("gb", ".c7m")
    assert [r for p, r in srv.log if p == "/gb-2027-01-01.c7m"][-1] == "bytes=%d-" % size


def test_storage_full_inside_a_buffer_write_stops_the_batch(env, monkeypatch):
    ins, srv, packs, logged = env
    real = catalog.RegionDownload.write
    n = [0]

    def write(dl, chunk):
        n[0] += 1
        if n[0] == 3:
            dl._broken()
            raise OSError(28, "ENOSPC")
        return real(dl, chunk)
    monkeypatch.setattr(catalog.RegionDownload, "write", write)
    job = IH.run_job(ins, ["gb"])
    assert job.state == "stopped" and job.reason == "Storage full"
    assert job._fill == 0
    part = os.path.join(ins.root, "c706/maps/gb.c7m.part")
    assert os.path.getsize(part) == 2 * 8192        # what reached the file; resumed from there


# ---- under the MicroPython unix port ----------------------------------------------------------

MPY = os.environ.get("C706_MPUNIX", os.path.join(IH.ROOT, "build", "mpunix", "micropython"))

MPY_SCRIPT = r'''
import sys
sys.path.insert(0, sys.argv[1])
ROOTDIR = sys.argv[2]
URL = sys.argv[3]
CADER = sys.argv[4]
import asyncio
import json
import ssl
from c706 import compat
from c706.maps import catalog, install
from c706.wifi import client, station

station.POLL_MS = 5
install.BACKOFF_S = (0.02, 0.03)


class Net:
    """hal.net's station half: a name with two access points; the scan's
    strongest is the one sta_connect() names."""
    def __init__(self):
        self.sta_active = False
        self.sta_code = 0
        self.sta_pinned = False
        self.st = "off"
        self.pins = {}
        self.joins = []
    def sta_start(self):
        self.sta_active = True
        self.st = "idle"
    def sta_scan(self):
        self.pins = {"Home network": 11}
        return [("Home network", -51, "psk")]
    def sta_connect(self, ssid, password):
        self.sta_pinned = ssid in self.pins
        self.joins.append(self.sta_pinned)
        self.st = "connected"
    def sta_unpin(self, ssid):
        self.pins.pop(ssid, None)
    def sta_status(self):
        return self.st
    def sta_linked(self):
        return self.st == "connected"
    def sta_rssi(self):
        return -51 if self.st == "connected" else None
    def sta_channel(self):
        return 11 if self.st == "connected" else None
    def sta_ip(self):
        return "127.0.0.1"
    def sta_stop(self):
        self.sta_active = False
        self.st = "off"
    def set_clock(self, utc):
        pass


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


with open(CADER, "rb") as f:
    CA = f.read()
ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
ctx.verify_mode = ssl.CERT_REQUIRED
ctx.load_verify_locations(cadata=CA)

LOG = []
install._log = LOG.append
WRITES = []
real_write = catalog.RegionDownload.write


def write(dl, chunk):
    WRITES.append((dl.part[dl.part.rfind("/") + 1:], dl.got, len(chunk)))
    return real_write(dl, chunk)


catalog.RegionDownload.write = write


async def main():
    res = {}
    # the client alone: the wait for the socket and the socket's read apart
    base = URL[:URL.rfind("/")]
    resp = await client.get(base + "/gb-2027-01-01.c7n", None, tls=ctx)
    tm = [0, 0, 0]
    resp.timing = tm
    buf = bytearray(8192)
    mv = memoryview(buf)
    got = 0
    reads = 0
    while True:
        n = await resp.readinto(mv)
        if n == 0:
            break
        got += n
        reads += 1
    resp.close()
    res["client"] = [got, reads, tm[0] > 0, tm[1] > 0, tm[2]]
    # the same without timing: the stream's own readinto
    resp = await client.get(base + "/gb-2027-01-01.c7d", None, tls=ctx)
    got = 0
    while True:
        n = await resp.readinto(mv)
        if n == 0:
            break
        got += n
    resp.close()
    res["plain"] = [got, resp.timing]

    ins = install.Installer(App())
    ins.tls = ctx
    ins.station.saved.put("Home network", "correct horse")
    ok = await ins.open()
    res["open"] = [ok, ins.state, ins.app.hal.net.joins, ins.station.channel()]
    ins.toggle("gb")
    job = ins.start(ins.plan())
    n = 0
    sig = None
    while job.state == "running":
        await asyncio.sleep(0.005)
        if job.phase == "downloading" and job.signal:
            sig = job.signal
        n += 1
        if n > 6000:
            raise RuntimeError("job did not end: %s %s" % (job.phase, job.note))
    await asyncio.sleep(0.02)
    res["job"] = [job.state, job.retries, job.done_bytes(), list(sig) if sig else None]
    res["flow"] = [ln for ln in LOG if ln.startswith("maps: flow ")]
    res["writes"] = WRITES
    res["io"] = [job.flow.io, job.flow.st]
    ins.close()
    print("RESULT " + json.dumps(res))


asyncio.run(main())
'''


def test_timing_and_whole_sectors_under_micropython(tmp_path):
    """MicroPython's streams and mbedtls: the client takes the stream's read
    apart (the wait in the loop's I/O queue, then the socket's read), the
    job fills its buffer from TLS records and writes whole sectors."""
    import json
    import subprocess
    import test_wifi_client as T
    if not os.path.exists(MPY):
        pytest.skip("no MicroPython unix port (tools/mpunix.sh)")
    _ca, der, cert, key = T.make_tls(tmp_path)
    packs = IH.Packs()
    root = os.path.join(str(tmp_path), "sd")
    os.makedirs(root)
    script = os.path.join(str(tmp_path), "speed.py")
    with open(script, "w") as f:
        f.write(MPY_SCRIPT)
    with FaultServer(tls=(cert, key)) as srv:
        packs.publish(srv)
        srv.faults += [{"path": "/gb-2027-01-01.c7m", "drop_after": 50001}]
        r = subprocess.run([MPY, "-X", "heapsize=8m", script, os.path.join(IH.ROOT, "src"), root,
                            srv.url("/catalog.json"), der],
                           capture_output=True, text=True, timeout=120, cwd=IH.ROOT)
        log = list(srv.log)
    assert r.returncode == 0, r.stdout + r.stderr
    line = [ln for ln in r.stdout.splitlines() if ln.startswith("RESULT ")]
    assert line, r.stdout + r.stderr
    res = json.loads(line[0][7:])
    got, reads, waited, in_socket, _incomplete = res["client"]
    assert got == 60000 and reads >= 60000 // 8192
    assert waited and in_socket                     # both parts of a read were timed
    assert res["plain"] == [40000, None]
    # joined the access point the scan named, on its channel
    assert res["open"] == [True, "ready", [True], 11]
    state, retries, done, sig = res["job"]
    assert state == "done" and done == 300000 and sig == [-51, 11]
    assert IH.read(root, "c706/maps/gb.c7m") == packs.data("gb", ".c7m")
    assert IH.leftovers(root) == []
    flow = res["flow"]
    assert len(flow) == 2 * (3 + retries) and "signal -51 dBm channel 11" in flow[0]
    assert " socket " in flow[1]
    # whole sectors on sector boundaries, except the write that brings a
    # resumed file to the boundary and each file's last
    sizes = {"gb.c7m.part": 200000, "gb.c7d.part": 40000, "gb.c7n.part": 60000}
    resumed = [int(rng[6:-1]) for p, rng in log if p == "/gb-2027-01-01.c7m" and rng]
    assert retries == len(resumed) == 1 and resumed[0] == 50001
    seen = {}
    for name, off, n in res["writes"]:
        end = off + n
        assert off == seen.get(name, 0), (name, off)
        seen[name] = end
        if off % 512:
            assert off in resumed and (end % 512 == 0 or end == sizes[name])
        elif end != sizes[name] and end not in resumed:
            assert n % 512 == 0, (name, off, n)
    assert seen == sizes
