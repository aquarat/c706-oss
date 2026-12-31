# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/c706sync.py end to end: against the simulator's TCP link after a
normal app start (development key, a ride recorded by the app), against the
CPython TCP server with a dropped link and a corrupted transfer, and against
the MicroPython unix port's server (tools/c706sync_mpserve.py)."""

import asyncio
import binascii
import importlib
import importlib.util
import json
import os
import socket
import subprocess
import sys
import time
import types

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import c706sync  # noqa: E402
from c706.link import engine, tcp  # noqa: E402
from c706.link import frames as F  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "make_vectors", os.path.join(ROOT, "tests", "fixtures", "link", "make_vectors.py"))
V = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(V)

MP = os.environ.get("MICROPYTHON") or os.path.join(ROOT, "build", "mpunix", "micropython")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


async def in_thread(fn, limit_s=60.0):
    """Run a blocking fn in a thread while the (virtual-time) loop keeps going;
    re-raises its exception. Not asyncio.to_thread: the executor's shutdown
    timeout runs on virtual time."""
    import threading
    box = {}

    def target():
        try:
            box["r"] = fn()
        except BaseException as e:       # noqa: BLE001 - handed to the test
            box["e"] = e
    th = threading.Thread(target=target, daemon=True)
    th.start()
    t0 = time.monotonic()
    while th.is_alive():
        await asyncio.sleep(0.01)
        if time.monotonic() - t0 > limit_s:
            raise AssertionError("client thread still running after %d s" % limit_s)
    if "e" in box:
        raise box["e"]
    return box.get("r")


def _need_app():
    sys.path.insert(0, ROOT)
    import sim
    sim.setup_paths()
    try:
        importlib.import_module("c706.main")
        import gfx
        gfx.Surface(4, 4)
    except (ImportError, OSError) as e:
        pytest.skip("app or host gfx not available: %s" % e)


# ---- the simulator ---------------------------------------------------------------------


def test_sim_link_accepts_the_dev_key_and_serves_a_recorded_ride(tmp_path):
    """A normal app start (main.register_phone_services creates the engine for
    GATT first), then the sim's TCP link: the dev key works, the ride the app
    recorded is listed, pulled, verified and acknowledged."""
    _need_app()
    import sim
    sim.setup_paths()
    from sim import run as simrun
    from sim import synth
    from sim.testing import run_virtual
    from sim.world import Simulator
    out = tmp_path / "rides"
    port = free_port()
    res = {}

    async def body(clock):
        s = Simulator(synth.generate(minutes=5), clock, workdir=str(tmp_path / "wd"), app="main",
                      gnss_fix_delay_s=2.0)
        a = simrun.build_parser().parse_args(["--link-port", str(port)])
        link = await simrun.start_link(s, a, 0)
        s.start()
        await asyncio.sleep(12.0)
        app = s.hal.app
        assert app is not None and s.app_error is None
        assert getattr(app, "link_engine", None) is not None     # made by the GATT hook
        app.ride.start()
        await asyncio.sleep(40.0)
        app.ride.stop()
        await asyncio.sleep(2.0)
        assert app.recorder.last_path and os.path.exists(app.recorder.last_path)
        res["device_file"] = app.recorder.last_path

        def client():
            cli = c706sync.LinkClient("127.0.0.1", port)
            info = cli.connect()
            res["info"] = info
            res["rows"] = cli.rides(True)
            res["pulled"] = c706sync.pull_tcp(cli, str(out), log=lambda m: None)
            res["after"] = cli.rides(True)
            cli.close()
        await in_thread(client)
        link.close()
        await s.shutdown()
    run_virtual(body)
    assert res["info"]["board"] == "sim" and res["info"]["proto"] == 0
    rid = os.path.basename(res["device_file"])[:-4]
    assert [r["id"] for r in res["rows"]] == [rid]
    assert res["rows"][0]["dur"] and res["rows"][0]["dur"] >= 30
    assert res["pulled"] == [rid] and res["after"] == []
    with open(res["device_file"], "rb") as f:
        assert (out / (rid + ".fit")).read_bytes() == f.read()
    idx = json.load(open(os.path.join(os.path.dirname(res["device_file"]), "index.json")))
    assert idx["rides"][rid]["synced"] is True


def test_engine_for_enables_the_dev_key_on_an_existing_engine(tmp_path):
    from c706.link.device import engine_for
    from c706.link import auth
    app = types.SimpleNamespace(root=str(tmp_path), hal=types.SimpleNamespace(board="sim"),
                                ride=None)
    eng = engine_for(app)                       # as main.register_phone_services does
    assert eng.keys.lookup(auth.kid_of(auth.DEV_KEY)) is None
    assert engine_for(app, dev_key=True) is eng
    assert eng.keys.lookup(auth.kid_of(auth.DEV_KEY)) == auth.DEV_KEY
    engine_for(app)                             # dev_key=False does not switch it off
    assert eng.keys.dev_key


# ---- CPython TCP server -----------------------------------------------------------------


def _rides(root, n=2, seconds=300):
    d = os.path.join(str(root), "c706", "rides")
    os.makedirs(d, exist_ok=True)
    out = {}
    for i in range(n):
        rid = "20261228-1%d0000" % i
        out[rid] = V.make_fit(os.path.join(d, rid + ".fit"), V.UTC + i * 3600, seconds, 1000)
    return out


def _serve(root, fn, patch=None):
    """Run fn(port) in a thread while a TCP link server runs on root."""
    async def body():
        eng = engine.Engine(V.FixedDevice(str(root)), dev_key=True)
        if patch is not None:
            patch(eng)
        srv = await tcp.start(lambda: eng, "127.0.0.1", 0)
        port = srv.sockets[0].getsockname()[1]
        try:
            return await asyncio.to_thread(fn, port), eng
        finally:
            srv.close()
    return asyncio.run(body())


def test_pull_resumes_after_dropped_links(tmp_path, monkeypatch):
    files = _rides(tmp_path / "dev", 2, 600)
    out = tmp_path / "out"
    drops = {"n": 0}
    orig = tcp.TcpTransport.send

    async def send(self, chan, data):
        if chan == F.CH_BULK:
            self.records_bulk = getattr(self, "records_bulk", 0) + 1
            if self.records_bulk == 7 and drops["n"] < 3:
                drops["n"] += 1
                self.w.close()                  # the link drops mid-transfer
                raise OSError("dropped")
        return await orig(self, chan, data)
    monkeypatch.setattr(tcp.TcpTransport, "send", send)
    offsets = []
    real_fetch = c706sync.LinkClient.fetch

    def fetch(self, op, sink, offset=0, progress=None, **kw):
        offsets.append(offset)
        return real_fetch(self, op, sink, offset, progress, **kw)
    monkeypatch.setattr(c706sync.LinkClient, "fetch", fetch)

    def client(port):
        cli = c706sync.LinkClient("127.0.0.1", port, frame=182)
        cli.connect()
        return c706sync.pull_tcp(cli, str(out), log=lambda m: None)
    got, eng = _serve(tmp_path / "dev", client)
    assert sorted(got) == sorted(files) and drops["n"] == 3
    assert any(o > 0 for o in offsets)          # resumed, not restarted
    for rid, data in files.items():
        assert (out / (rid + ".fit")).read_bytes() == data
        assert not (out / (rid + ".fit.part")).exists()


def test_pull_refetches_after_a_crc_mismatch(tmp_path, monkeypatch):
    files = _rides(tmp_path / "dev", 1, 200)
    rid = list(files)[0]
    out = tmp_path / "out"
    hit = {"n": 0}
    orig = engine._FileSource.readinto

    def readinto(self, mv):
        n = orig(self, mv)
        if n > 100 and hit["n"] == 0:
            hit["n"] = 1
            mv[50] = mv[50] ^ 0xFF               # one flipped byte in the first transfer
        return n
    monkeypatch.setattr(engine._FileSource, "readinto", readinto)
    logs = []

    def client(port):
        cli = c706sync.LinkClient("127.0.0.1", port)
        cli.connect()
        return c706sync.pull_tcp(cli, str(out), log=logs.append)
    got, eng = _serve(tmp_path / "dev", client)
    assert got == [rid] and (out / (rid + ".fit")).read_bytes() == files[rid]
    assert any("CRC-32 mismatch" in m for m in logs)


def test_cli_list_pull_and_logs(tmp_path, capsys):
    files = _rides(tmp_path / "dev", 2, 30)
    out = tmp_path / "out"

    def client(port):
        hp = "127.0.0.1:%d" % port
        rc = [c706sync.main(["list", "--tcp", hp]),
              c706sync.main(["pull", "--tcp", hp, "--out", str(out)]),
              c706sync.main(["list", "--tcp", hp]),
              c706sync.main(["list", "--tcp", hp, "--all"]),
              c706sync.main(["logs", "--tcp", hp, "--out", str(tmp_path / "log.txt")])]
        return rc
    rc, eng = _serve(tmp_path / "dev", client)
    assert rc == [0, 0, 0, 0, 0]
    text = capsys.readouterr().out
    assert text.count("new") >= 2 and "no new rides" in text and text.count("synced") == 2
    assert sorted(os.listdir(out)) == sorted(r + ".fit" for r in files)
    assert (tmp_path / "log.txt").read_bytes() == V.FixedDevice(None).logs


def test_wrong_key_is_refused(tmp_path):
    _rides(tmp_path / "dev", 1, 5)
    kf = tmp_path / "key.hex"
    kf.write_text("11" * 32)

    def client(port):
        return c706sync.main(["list", "--tcp", "127.0.0.1:%d" % port, "--key-file", str(kf)])
    rc, eng = _serve(tmp_path / "dev", client)
    assert rc == 1


def test_bad_record_closes_the_connection(tmp_path):
    def client(port):
        s = socket.create_connection(("127.0.0.1", port), 5)
        s.sendall(bytes([9, 1, 0, 0]))           # unknown channel
        s.settimeout(5)
        return s.recv(10)
    data, eng = _serve(tmp_path, client)
    assert data == b"" and eng.sessions == []


# ---- the MicroPython unix port -------------------------------------------------------------


def test_pull_from_the_unix_port_server(tmp_path):
    if not (os.path.isfile(MP) and os.access(MP, os.X_OK)):
        pytest.skip("no MicroPython unix port at %s" % MP)
    files = _rides(tmp_path / "dev", 2, 300)
    port = free_port()
    p = subprocess.Popen([MP, "-X", "heapsize=8m", os.path.join(ROOT, "tools", "c706sync_mpserve.py"),
                          str(tmp_path / "dev"), str(port), "60"],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        line = p.stdout.readline()
        assert line.startswith("serving"), line
        cli = c706sync.LinkClient("127.0.0.1", port, frame=182)
        info = cli.connect()
        assert info["board"] == "unix"
        got = c706sync.pull_tcp(cli, str(tmp_path / "out"), log=lambda m: None)
        assert sorted(got) == sorted(files)
        for rid, data in files.items():
            assert (tmp_path / "out" / (rid + ".fit")).read_bytes() == data
            assert binascii.crc32(data) == c706sync._crc_file(str(tmp_path / "out" / (rid + ".fit")))
        assert cli.rides(True) == []
        cli.close()
    finally:
        p.kill()
        p.wait(5)
    idx = json.load(open(tmp_path / "dev" / "c706" / "rides" / "index.json"))
    assert all(idx["rides"][r]["synced"] for r in files)
