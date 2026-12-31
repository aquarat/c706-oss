# SPDX-License-Identifier: GPL-3.0-or-later
"""tools/bringup.py crashlog on a ring holding a panic record: the readable
lines, the ELF found by its SHA-256 and the addr2line command
(decision 261228-213515-44)."""

import hashlib
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (os.path.join(ROOT, "src"), os.path.join(ROOT, "tools")):
    if p not in sys.path:
        sys.path.insert(0, p)

import bringup  # noqa: E402
from c706 import compat  # noqa: E402
from c706.diag import crashlog as CL  # noqa: E402

from test_crash_panic import fake_c706sys, record  # noqa: E402


def _ring_with_panic(tmp_path, monkeypatch, elf_bytes):
    sha = hashlib.sha256(elf_bytes).digest()
    monkeypatch.setitem(sys.modules, "c706sys", fake_c706sys(record(elf=sha[:8]),
                                                             elf=sha.hex()))
    monkeypatch.setattr(CL, "find_partition", lambda label=CL.PART_LABEL: None)
    cl = CL.open_log(str(tmp_path / "card"), compat.ManualClock(1767225600, 0))
    cl.heartbeat({"mv": 3600})
    cl.boot()
    CL.close()
    return str(tmp_path / "card" / CL.FILE)


def test_panic_record_is_printed_with_the_decode_command(tmp_path, monkeypatch):
    elf = tmp_path / "micropython.elf"
    elf.write_bytes(b"\x7fELF fake image")
    ring = _ring_with_panic(tmp_path, monkeypatch, elf.read_bytes())
    monkeypatch.setattr(bringup.shutil, "which", lambda name: None)
    out = []
    a = types.SimpleNamespace(file=ring, flash=False, elf=str(elf))
    assert bringup.cmd_crashlog(a, echo=out.append) == 0
    text = "\n".join(out)
    assert "panic: LoadProhibited at 0x4200abcd in mp_task (reset: panic)" in text
    assert "reason LoadProhibited (exccause 28), pc 0x4200abcd" in text
    assert "backtrace: 0x4200abcd 0x4200b000 0x42010010" in text
    assert ("decode: xtensa-esp32s3-elf-addr2line -pfiaC -e %s 0x4200abcd 0x4200b000 0x42010010"
            % elf) in text
    assert "WARNING" not in text and '"mv": 3600' in text


def test_a_different_elf_is_flagged(tmp_path, monkeypatch):
    ring = _ring_with_panic(tmp_path, monkeypatch, b"the image that crashed")
    other = tmp_path / "other.elf"
    other.write_bytes(b"a later build")
    monkeypatch.setattr(bringup.shutil, "which", lambda name: None)
    out = []
    a = types.SimpleNamespace(file=ring, flash=False, elf=str(other))
    bringup.cmd_crashlog(a, echo=out.append)
    assert any(ln.strip().startswith("WARNING: %s does not match" % other) for ln in out)
