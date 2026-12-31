# SPDX-License-Identifier: GPL-3.0-or-later
"""Crash and fault ring log (c706.diag.crashlog)."""

import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from c706 import compat  # noqa: E402
from c706.diag import crashlog as CL  # noqa: E402


class FakePartition:
    """esp32.Partition stand-in: 4 KB blocks, writeblocks(n, buf) erases first."""

    def __init__(self, blocks=16):
        self.mem = bytearray(b"\xff" * (blocks * 4096))
        self.blocks = blocks
        self.erases = 0

    def ioctl(self, cmd, arg):
        if cmd == 4:
            return self.blocks
        if cmd == 5:
            return 4096
        return 0

    def readblocks(self, n, buf):
        buf[:] = self.mem[n * 4096:n * 4096 + len(buf)]

    def writeblocks(self, n, buf):
        assert len(buf) % 4096 == 0
        self.erases += len(buf) // 4096
        self.mem[n * 4096:n * 4096 + len(buf)] = buf


def _clock(ms=0):
    return compat.ManualClock(1767225600, ms)


def test_records_survive_reopen_and_wrap(tmp_path):
    clk = _clock()
    cl = CL.open_log(str(tmp_path), clk)
    assert cl.kind == "file"
    path = os.path.join(str(tmp_path), CL.FILE)
    assert os.path.getsize(path) == 2 * CL.STATE + CL.SLOTS * CL.SLOT
    for i in range(CL.SLOTS + 5):
        clk.advance(CL.SAME_MS + CL.REFILL_MS)
        assert cl.record("note", "n%d" % i)
    cl2 = CL.CrashLog(CL.FileStore(path), clk)
    recs = cl2.records()
    assert len(recs) == CL.SLOTS
    assert recs[0]["msg"] == "n5" and recs[-1]["msg"] == "n%d" % (CL.SLOTS + 4)
    assert cl2.seq == CL.SLOTS + 5
    assert recs[-1]["utc"] is not None and recs[-1]["kind"] == "note"


def test_torn_record_is_ignored(tmp_path):
    clk = _clock()
    cl = CL.open_log(str(tmp_path), clk)
    cl.record("note", "good")
    clk.advance(100000)
    cl.record("note", "torn")
    path = os.path.join(str(tmp_path), CL.FILE)
    with open(path, "r+b") as f:          # damage the second record's payload
        f.seek(2 * CL.STATE + CL.SLOT + 40)
        f.write(b"XXXX")
    recs = CL.CrashLog(CL.FileStore(path), clk).records()
    assert [r["msg"] for r in recs] == ["good"]


def test_rate_limit_and_suppressed_count(tmp_path):
    clk = _clock()
    cl = CL.open_log(str(tmp_path), clk)
    assert cl.record("exception", "same")
    assert not cl.record("exception", "same")          # same message within SAME_MS
    n = 1
    for i in range(20):
        if cl.record("exception", "e%d" % i):
            n += 1
    assert n == CL.BURST
    # suppressed counts since the last written record; the total since the start
    assert cl.suppressed == 20 - (CL.BURST - 1)
    clk.advance(CL.REFILL_MS)
    assert cl.record("task", "after refill")
    last = cl.records()[-1]
    assert last["sup"] == 20 - (CL.BURST - 1)
    assert cl.state["sup_total"] == 1 + 20 - (CL.BURST - 1)


def test_boot_causes_and_clean_shutdown(tmp_path):
    clk = _clock()
    cl = CL.open_log(str(tmp_path), clk)
    assert cl.boot("power_on") is None               # first boot, clean
    cl.heartbeat({"mv": 3712, "pct": 41})
    # reset without clean_shutdown: the next power-on is a power loss
    cl = CL.open_log(str(tmp_path), clk)
    msg = cl.boot("power_on")
    assert "without a clean shutdown" in msg
    rec = cl.records()[-1]
    assert rec["kind"] == "reset" and rec["data"]["last"]["mv"] == 3712
    cl.clean_shutdown()
    cl = CL.open_log(str(tmp_path), clk)
    assert cl.boot("power_on") is None
    assert cl.boot("task_watchdog", 6) == "reset: task_watchdog"
    assert cl.records()[-1]["data"]["raw"] == 6
    assert cl.state["boots"] == {"power_on": 3, "task_watchdog": 1}
    assert cl.state["boot"] == 4
    s = cl.summary()
    assert s["records"] == 2 and s["store"] == "file"


def test_exception_traceback_is_kept_and_trimmed(tmp_path):
    clk = _clock()
    cl = CL.open_log(str(tmp_path), clk)

    try:
        raise ValueError("boom")
    except ValueError as e:
        assert cl.record_exception(e, where="ui")
    rec = cl.records()[-1]
    assert rec["msg"].startswith("ui: ValueError") and "ValueError: boom" in rec["tb"]
    clk.advance(CL.SAME_MS)
    long_tb = "".join('  File "x.py", line %d, in f\n' % i for i in range(200)) + "OSError: 5\n"
    assert cl.record("exception", "long", tb=long_tb)
    rec = cl.records()[-1]
    assert rec["tb"].startswith("...") and rec["tb"].endswith("OSError: 5\n")
    assert len(rec["tb"]) < CL.SLOT


def test_flash_partition_store():
    part = FakePartition()
    clk = _clock()
    cl = CL.open_log(None, clk, part=part)
    assert cl.kind == "flash" and cl.store.slots == 14
    cl.boot("brownout", 9)
    for i in range(20):
        clk.advance(CL.SAME_MS + CL.REFILL_MS)
        cl.record("note", "n%d" % i)
    cl2 = CL.open_log(None, clk, part=part)
    recs = cl2.records()
    assert len(recs) == 14 and recs[-1]["msg"] == "n19"
    assert cl2.state["boots"] == {"brownout": 1}


def test_ram_store_without_storage():
    cl = CL.open_log(None, _clock(), flash=False)
    assert cl.kind == "ram"
    assert cl.record("note", "x")
    assert cl.records()[0]["msg"] == "x"


def test_task_deaths_via_guard_and_loop_handler(tmp_path):
    cl = CL.open_log(str(tmp_path), _clock())

    async def boom():
        raise RuntimeError("task broke")

    async def main():
        CL.install(asyncio.get_running_loop())
        try:
            await CL.guard(boom(), "ui")
        except RuntimeError:
            pass
        t = asyncio.get_running_loop().create_task(boom())
        await asyncio.sleep(0)
        await asyncio.sleep(0)
        del t
        import gc
        gc.collect()
        await asyncio.sleep(0)

    asyncio.run(main())
    msgs = [r["msg"] for r in cl.records()]
    assert msgs[0].startswith("task ui died: RuntimeError")
    assert any("boom" in m for m in msgs[1:])
    CL.close()


def test_low_memory_record_once(tmp_path, monkeypatch):
    cl = CL.open_log(str(tmp_path), _clock())
    free = [100000]
    monkeypatch.setattr(CL, "mem_free", lambda: free[0])
    assert cl.check_memory(50000) == 100000
    free[0] = 30000
    cl.check_memory(50000)
    cl.check_memory(50000)
    assert [r["kind"] for r in cl.records()] == ["low_memory"]
    free[0] = 200000
    cl.check_memory(50000)
    free[0] = 1000
    cl.check_memory(50000)
    assert len(cl.records()) == 2


def test_record_exception_without_an_open_log_never_raises():
    CL.close()
    assert CL.record("note", "nobody") is False
    assert CL.record_exception(ValueError("x")) in (True, False)
    CL.close()
