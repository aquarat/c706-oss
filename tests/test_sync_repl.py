# SPDX-License-Identifier: GPL-3.0-or-later
"""c706sync over the raw REPL: list, pull (base64 + CRC-32) and acknowledge
against the real MicroPython unix port's REPL on a pty, with src/ on
MICROPYPATH standing in for the frozen package. The C706 itself speaks the
same raw REPL on USB-Serial-JTAG (not tried here)."""

import importlib.util
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "tools"))
sys.path.insert(0, os.path.join(ROOT, "src"))

import c706sync  # noqa: E402

_spec = importlib.util.spec_from_file_location(
    "make_vectors", os.path.join(ROOT, "tests", "fixtures", "link", "make_vectors.py"))
V = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(V)

MP = os.environ.get("MICROPYTHON") or os.path.join(ROOT, "build", "mpunix", "micropython")


@pytest.fixture
def mp():
    if not (os.path.isfile(MP) and os.access(MP, os.X_OK)):
        pytest.skip("no MicroPython unix port at %s" % MP)
    return MP


def test_pull_over_the_unix_port_raw_repl(tmp_path, mp, capsys):
    d = tmp_path / "sd" / "c706" / "rides"
    d.mkdir(parents=True)
    files = {}
    for i, secs in enumerate((400, 30)):
        rid = "20261228-0%d0000" % (8 + i)
        files[rid] = V.make_fit(str(d / (rid + ".fit")), V.UTC + i * 7200, secs, 2000)
    (d / "20261228-120000.fit.part").write_bytes(b"\x0e" * 10)       # the live ride
    out = tmp_path / "out"
    cmd = "%s -X heapsize=8m" % mp
    args = ["--repl-cmd", cmd, "--repl-path", os.path.join(ROOT, "src"),
            "--root", str(tmp_path / "sd")]
    assert c706sync.main(["list"] + args) == 0
    text = capsys.readouterr().out
    assert all(r in text for r in files) and "20261228-120000" not in text
    assert c706sync.main(["pull", "--out", str(out)] + args) == 0
    for rid, data in files.items():
        assert (out / (rid + ".fit")).read_bytes() == data
    idx = json.load(open(d / "index.json"))
    assert all(idx["rides"][r]["synced"] for r in files)
    capsys.readouterr()
    assert c706sync.main(["list"] + args) == 0
    assert "no new rides" in capsys.readouterr().out
