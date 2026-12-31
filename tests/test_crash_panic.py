# SPDX-License-Identifier: GPL-3.0-or-later
"""Native crash records (decision 261228-213515-44): the c706sys panic record
(firmware/cmodules/c706sys/mod_c706sys.c, "panic capture") parsed and turned
into a `panic` record by crashlog.boot(), the coredump-partition fallback and
its import, internal-RAM watch. The record builder and the c706sys / partition
stand-ins at the top are shared with test_crash_boot.py."""

import os
import re
import struct
import sys
import types
import zlib

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if os.path.join(ROOT, "src") not in sys.path:
    sys.path.insert(0, os.path.join(ROOT, "src"))

FMT = "<IHHIIqIIIIBBBB8s96s16s16s32II"
MAGIC = 0x4E503743      # "C7PN"


def record(pc=0x4200ABCD, exccause=28, excvaddr=4, sp=0x3FCE1230, core=0, flags=0x04,
           count=1, uptime_us=123456789, task=b"mp_task", other=b"IDLE1", other_core=1,
           details=b"", bt=(0x4200ABCD, 0x4200B000, 0x42010010), elf=bytes(range(8)),
           version=1, size=312, crc=None):
    bts = list(bt) + [0] * (32 - len(bt))
    vals = [MAGIC, version, size, count, flags, uptime_us, pc, exccause, excvaddr, sp,
            core, len(bt), other_core, 0, elf, details, task, other] + bts + [0]
    raw = struct.pack(FMT, *vals)
    c = zlib.crc32(raw[:308]) if crc is None else crc
    return raw[:308] + struct.pack("<I", c)


def fake_c706sys(raw=None, elf="0001020304050607" + "ab" * 24, heap=(200000, 150000, 90000)):
    """A c706sys module whose crash_read() returns raw until crash_clear()."""
    m = types.ModuleType("c706sys")
    m.state = {"raw": raw, "clears": 0}

    def crash_read():
        return m.state["raw"]

    def crash_clear():
        m.state["clears"] += 1
        had = m.state["raw"] is not None
        m.state["raw"] = None
        return had

    m.crash_read = crash_read
    m.crash_clear = crash_clear
    m.app_elf_sha = lambda: elf
    m.heap_info = lambda: heap
    m.reset_reason = lambda: 4
    return m


class FakePartition:
    """esp32.Partition stand-in: 4 KB blocks, writeblocks(n, buf) erases first."""

    def __init__(self, blocks=16):
        self.mem = bytearray(b"\xff" * (blocks * 4096))
        self.blocks = blocks

    def ioctl(self, cmd, arg):
        if cmd == 4:
            return self.blocks
        if cmd == 5:
            return 4096
        return 0

    def readblocks(self, n, buf):
        buf[:] = self.mem[n * 4096:n * 4096 + len(buf)]

    def writeblocks(self, n, buf):
        self.mem[n * 4096:n * 4096 + len(buf)] = buf


# ---- tests ---------------------------------------------------------------------------

from c706 import compat  # noqa: E402
from c706.diag import crashlog as CL  # noqa: E402


def _clock(ms=0):
    return compat.ManualClock(1767225600, ms)


def test_record_layout_matches_the_c_struct():
    src = open(os.path.join(ROOT, "firmware", "cmodules", "c706sys", "mod_c706sys.c")).read()
    assert "(struct \"%s\")" % CL.PANIC_FMT in src
    assert struct.calcsize(CL.PANIC_FMT) == CL.PANIC_SIZE == 312
    assert "sizeof(c706_crash_t) == %d" % CL.PANIC_SIZE in src
    assert "offsetof(c706_crash_t, crc) == %d" % CL.PANIC_CRC_LEN in src
    assert "#define CRASH_VERSION %d" % CL.PANIC_VERSION in src
    for name, val in (("CF_PSEUDO", CL.CF_PSEUDO), ("CF_ABORT", CL.CF_ABORT),
                      ("CF_FULL", CL.CF_FULL), ("CF_BT_CORRUPT", CL.CF_BT_CORRUPT),
                      ("CF_BT_MORE", CL.CF_BT_MORE)):
        assert re.search(r"#define %s 0x%02x\b" % (name, val), src), name


def test_crc32_fallback_matches_zlib():
    data = bytes(range(256)) * 2
    assert CL.crc32(data) == zlib.crc32(data)


def test_parse_load_prohibited():
    p = CL.parse_panic(record())
    assert p["valid"] and p["reason"] == "LoadProhibited" and p["pc"] == "0x4200abcd"
    assert p["task"] == "mp_task" and p["other_task"] == "IDLE1"
    assert p["bt"] == ["0x4200abcd", "0x4200b000", "0x42010010"]
    assert p["elf"] == "0001020304050607" and p["up_ms"] == 123456 and p["full"]
    assert CL.panic_message(p, "panic") == \
        "LoadProhibited at 0x4200abcd in mp_task (reset: panic)"


def test_parse_abort_pseudo_and_stage_one_only():
    p = CL.parse_panic(record(flags=0x01 | 0x02 | 0x04, exccause=1,
                              details=b"***ERROR*** A stack overflow in task c706crash has been detected."))
    assert p["reason"] == "abort"
    assert CL.panic_message(p, "panic") == ("***ERROR*** A stack overflow in task c706crash has "
                                            "been detected. in mp_task (reset: panic)")
    p = CL.parse_panic(record(flags=0x01, exccause=5, uptime_us=0, other_core=0xFF, bt=()))
    assert p["reason"] == "Interrupt wdt timeout on CPU0" and not p["full"]
    assert p["elf"] is None and p["up_ms"] is None and p["other_task"] is None
    assert CL.panic_message(p, "int_watchdog").startswith("Interrupt wdt timeout on CPU0 at")
    p = CL.parse_panic(record(flags=0x06, exccause=0, count=3))
    assert CL.panic_message(p, "task_watchdog") == \
        "task watchdog at 0x4200abcd in mp_task (reset: task_watchdog), 3 panics"


def test_parse_rejects_foreign_and_damaged():
    assert CL.parse_panic(None) is None
    assert CL.parse_panic(b"\x00" * 312) is None
    assert CL.parse_panic(record()[:300]) is None
    assert CL.parse_panic(record(crc=1)) == {"valid": False, "why": "crc"}
    assert not CL.parse_panic(record(version=2))["valid"]


def test_boot_writes_one_panic_record_and_clears(tmp_path, monkeypatch):
    sysmod = fake_c706sys(record())
    monkeypatch.setitem(sys.modules, "c706sys", sysmod)
    clk = _clock()
    cl = CL.open_log(str(tmp_path), clk)
    cl.boot("power_on")
    cl.heartbeat({"mv": 3650})
    assert sysmod.state["clears"] == 1        # the first boot recorded it already
    sysmod.state["raw"] = record(bt=tuple(0x42000000 + 4 * i for i in range(32)), flags=0x14)
    cl = CL.open_log(str(tmp_path), clk)
    msg = cl.boot()                            # cause from c706sys.reset_reason() = panic
    assert msg == "LoadProhibited at 0x4200abcd in mp_task (reset: panic)"
    assert sysmod.state["raw"] is None and sysmod.state["clears"] == 2
    recs = [r for r in cl.records() if r["kind"] == "panic"]
    assert len(recs) == 2 and not [r for r in cl.records() if r["kind"] == "reset"]
    d = recs[-1]["data"]
    assert d["cause"] == "panic" and d["raw"] == 4 and d["crashed_boot"] == 1
    assert len(d["bt"]) == 32 and d["bt_more"] and d["last"]["mv"] == 3650
    assert d["elf_match"] is True and d["fw"]["elf"] == "0001020304050607"
    assert d["up_ms"] == 123456 and recs[-1]["boot"] == 2
    s = cl.summary()
    assert s["panics"] == 2 and s["last_panic"]["task"] == "mp_task"
    assert s["fw"]["elf"] == "0001020304050607"


def test_damaged_panic_record_is_noted_and_cleared(tmp_path, monkeypatch):
    sysmod = fake_c706sys(record(crc=7))
    monkeypatch.setitem(sys.modules, "c706sys", sysmod)
    cl = CL.open_log(str(tmp_path), _clock())
    assert cl.boot() == "panic record damaged (crc)"
    assert sysmod.state["clears"] == 1


def test_ram_store_keeps_the_panic_for_a_later_boot(monkeypatch):
    sysmod = fake_c706sys(record())
    monkeypatch.setitem(sys.modules, "c706sys", sysmod)
    monkeypatch.setattr(CL, "find_partition", lambda label=CL.PART_LABEL: None)
    cl = CL.open_log(None, _clock())
    assert cl.kind == "ram"
    cl.boot()
    assert sysmod.state["clears"] == 0 and sysmod.state["raw"] is not None


def test_give_up_note_goes_to_flash_and_is_imported_once(tmp_path, monkeypatch):
    part = FakePartition()
    monkeypatch.setattr(CL, "find_partition", lambda label=CL.PART_LABEL: part)
    sysmod = fake_c706sys(record(flags=0x06, details=b"assert failed: x.c:1 (y)"))
    monkeypatch.setitem(sys.modules, "c706sys", sysmod)
    CL.close()
    monkeypatch.setattr(compat, "isdir", lambda p: False)
    assert CL.note_fallback("app did not start 3 times; staying in the REPL")
    assert CL.get().kind == "flash" and sysmod.state["raw"] is None
    flash = CL.CrashLog(CL.PartStore(part)).records()
    assert [r["kind"] for r in flash] == ["panic", "note"]
    monkeypatch.undo()
    monkeypatch.setattr(CL, "find_partition", lambda label=CL.PART_LABEL: part)
    monkeypatch.setitem(sys.modules, "c706sys", fake_c706sys(None))
    clk = _clock()
    cl = CL.open_log(str(tmp_path), clk)
    cl.boot("software", 3)
    msgs = [r["msg"] for r in cl.records()]
    assert msgs[0] == "[flash] assert failed: x.c:1 (y) in mp_task"
    assert msgs[1] == "[flash] app did not start 3 times; staying in the REPL"
    assert msgs[2] == "reset: software"
    cl = CL.open_log(str(tmp_path), clk)
    cl.boot("software", 3)
    assert len([r for r in cl.records() if r["msg"].startswith("[flash]")]) == 2
    CL.close()


def test_note_fallback_never_raises(monkeypatch):
    CL.close()

    def boom(*a, **k):
        raise OSError("no flash")
    monkeypatch.setattr(CL, "open_log", boom)
    assert CL.note_fallback("x") is False


def test_internal_ram_low_is_recorded_once_and_heartbeat_has_it(tmp_path, monkeypatch):
    sysmod = fake_c706sys(None, heap=(9000, 7000, 4000))
    monkeypatch.setitem(sys.modules, "c706sys", sysmod)
    clk = _clock()
    cl = CL.open_log(str(tmp_path), clk)
    cl.check_memory()
    cl.check_memory()
    low = [r for r in cl.records() if r["kind"] == "low_memory"]
    assert len(low) == 1 and low[0]["data"] == {"ifree": 9000, "imin": 7000, "ilargest": 4000}
    cl.heartbeat()
    assert cl.state["last"]["ifree"] == 9000 and cl.state["last"]["imin"] == 7000
    sysmod.heap_info = lambda: (40000, 7000, 30000)
    cl.check_memory()
    sysmod.heap_info = lambda: (9000, 7000, 4000)
    clk.advance(CL.SAME_MS)
    cl.check_memory()
    assert len([r for r in cl.records() if r["kind"] == "low_memory"]) == 2


def test_firmware_id_off_the_device():
    fw = CL.firmware_id()
    from c706 import VERSION
    assert fw["app"] == VERSION and fw["elf"] is None


def test_selftest_step_reports_waiting_and_logged_panics(tmp_path, monkeypatch):
    import asyncio
    import c706.diag as D
    from c706.hal import base
    monkeypatch.setattr(CL, "find_partition", lambda label=CL.PART_LABEL: None)

    def step():
        rep = asyncio.run(D.selftest(base.NullHAL(root=str(tmp_path)), log=lambda m: None,
                                     interactive=False, steps=("crashlog",)))
        return rep["steps"][0]

    CL.close()
    monkeypatch.setitem(sys.modules, "c706sys", fake_c706sys(None))
    assert step()["status"] == "skip"
    monkeypatch.setitem(sys.modules, "c706sys", fake_c706sys(record()))
    s = step()
    assert s["status"] == "pass" and s["data"]["pending_panic"]["pc"] == "0x4200abcd"
    assert s["data"]["panic_capture"] is True
    CL.open_log(str(tmp_path)).boot()
    s = step()
    assert s["data"]["pending_panic"] is None and s["data"]["panics"] == 1
    assert s["data"]["last_panic"]["bt"] == ["0x4200abcd", "0x4200b000", "0x42010010"]
    CL.close()
