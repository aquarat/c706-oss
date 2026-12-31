# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/c706push.py against the MicroPython unix port's raw REPL on a pty:
binary and base64 modes, resume from a partial file, skip of a complete one,
restart over a foreign partial file, dry run. The C706 speaks the same raw
REPL on USB-Serial-JTAG (not tried here)."""

import os
import random
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import c706push  # noqa: E402

MP = os.environ.get("MICROPYTHON") or os.path.join(ROOT, "build", "mpunix", "micropython")


@pytest.fixture
def mp(monkeypatch):
    if not (os.path.isfile(MP) and os.access(MP, os.X_OK)):
        pytest.skip("no MicroPython unix port at %s" % MP)
    # the 3 s Ctrl-C burst is for the C706's boot window; the unix port needs none
    real = c706push.RawRepl.spam_interrupt
    monkeypatch.setattr(c706push.RawRepl, "spam_interrupt",
                        lambda self, seconds=3.0: real(self, 0.2))
    return MP


def payload(n, seed=1):
    r = random.Random(seed)
    b = bytearray(r.getrandbits(8) for _ in range(n))
    b[0:8] = b"\x03\x04\x01\x02\r\n\x00\x05"      # REPL control bytes must pass untouched
    return bytes(b)


def run(mp, tmp_path, pairs, *extra):
    args = ["--repl-cmd", "%s -X heapsize=8m" % mp, "--root", str(tmp_path / "sd"),
            "--no-reset", "--quiet"] + list(extra)
    return c706push.main(args + ["%s:%s" % p for p in pairs])


@pytest.mark.parametrize("mode", ["bin", "b64"])
def test_push_new_files(tmp_path, mp, mode, capsys):
    (tmp_path / "sd").mkdir()
    a = tmp_path / "a.bin"
    a.write_bytes(payload(70000))
    b = tmp_path / "b.bin"
    b.write_bytes(b"")
    dst = tmp_path / "sd" / "c706" / "maps" / "x.c7m"
    dst2 = tmp_path / "sd" / "c706" / "gnss" / "e.bin"
    assert run(mp, tmp_path, [(a, dst), (b, dst2)], "--mode", mode, "--chunk", "8192") == 0
    assert dst.read_bytes() == a.read_bytes()
    assert dst2.read_bytes() == b""
    assert not os.path.exists(str(dst) + ".part")
    out = capsys.readouterr().out
    assert "verified on the device" in out
    # second run: nothing to send
    assert run(mp, tmp_path, [(a, dst)], "--mode", mode) == 0
    assert "skip" in capsys.readouterr().out


def test_resume_and_restart(tmp_path, mp, capsys):
    sd = tmp_path / "sd"
    (sd / "m").mkdir(parents=True)
    data = payload(50000, 2)
    a = tmp_path / "a.bin"
    a.write_bytes(data)
    dst = sd / "m" / "p.c7m"
    part = sd / "m" / "p.c7m.part"
    part.write_bytes(data[:20000] + b"\xff" * 100)     # 2 good 8 KB chunks, then junk
    assert run(mp, tmp_path, [(a, dst)], "--chunk", "8192") == 0
    out = capsys.readouterr().out
    assert "resume from 16384" in out
    assert dst.read_bytes() == data
    part.write_bytes(b"\x00" * 30000)                  # a different file's partial
    dst.write_bytes(b"old")
    assert run(mp, tmp_path, [(a, dst)], "--chunk", "8192") == 0
    out = capsys.readouterr().out
    assert ": 50000 bytes, new" in out
    assert dst.read_bytes() == data and not part.exists()


class Cut(Exception):
    pass


def test_cut_mid_transfer_then_resume(tmp_path, mp, monkeypatch, capsys):
    (tmp_path / "sd").mkdir()
    data = payload(3 * 1024 * 1024 + 123, 3)
    a = tmp_path / "a.bin"
    a.write_bytes(data)
    dst = tmp_path / "sd" / "m" / "big.c7m"
    real = c706push.Pusher._progress

    def cut(self, done, size, start, t0):
        if done >= 2 * 1024 * 1024 + 16384:
            raise Cut()                                   # host process dies mid-file
        real(self, done, size, start, t0)
    monkeypatch.setattr(c706push.Pusher, "_progress", cut)
    with pytest.raises(Cut):
        run(mp, tmp_path, [(a, dst)])
    assert not dst.exists()
    monkeypatch.setattr(c706push.Pusher, "_progress", real)
    capsys.readouterr()
    assert run(mp, tmp_path, [(a, dst)]) == 0
    out = capsys.readouterr().out
    assert "resume from" in out
    off = int(out.split("resume from ")[1].split()[0])
    assert off >= 2 * 1024 * 1024
    assert dst.read_bytes() == data


def test_dry_run_writes_nothing(tmp_path, mp, capsys):
    (tmp_path / "sd").mkdir()
    a = tmp_path / "a.bin"
    a.write_bytes(payload(1000))
    dst = tmp_path / "sd" / "d" / "x"
    assert run(mp, tmp_path, [(a, dst)], "--dry-run") == 0
    assert "new" in capsys.readouterr().out
    assert not (tmp_path / "sd" / "d").exists()


def test_missing_root_fails(tmp_path, mp):
    a = tmp_path / "a.bin"
    a.write_bytes(b"x")
    with pytest.raises(c706push.PushError):
        run(mp, tmp_path, [(a, tmp_path / "sd" / "x")])
