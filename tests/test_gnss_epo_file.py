# SPDX-License-Identifier: GPL-3.0-or-later
"""Host EPO from <root>/c706/gnss/epo.bin (Gnss.assist_from_file): time
sources, PAIR590 only with trusted time, the 32 PAIR471 records, every way it
gives up, the run() hook, the stepwise selector, and the same scenario under
the MicroPython unix port."""

import asyncio
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "tests"))

from c706.compat import ManualClock  # noqa: E402
from c706.devices import gnss, gnss_aid  # noqa: E402
from c706.hal.base import ByteStream, UtcClock  # noqa: E402
from test_devices_gnss import make_archive  # noqa: E402

HOUR = 410400                                 # 2026-10-31 00:00 UTC, first set of the archive
T0 = gnss_aid.GPS_EPOCH + HOUR * 3600
UTC = T0 + 21 * 3600 + 600                    # inside the set starting at 18:00 (4th)
MP = os.environ.get("MICROPYTHON") or os.path.join(ROOT, "build", "mpunix", "micropython")


def nmea(body):
    return gnss_aid.pair_frame(body)


def rig(tmp_path, data=None, reject_at=None, logs=None):
    c = ManualClock(ticks=0)
    utc = UtcClock(c.ticks_ms)
    s = ByteStream()
    path = None
    if data is not None:
        path = str(tmp_path / "epo.bin")
        with open(path, "wb") as f:
            f.write(data)
    g = gnss.Gnss(s, None, clock=c, utc=utc, log=(logs.append if logs is not None else None),
                  epo_path=path)
    written = []

    def on_write(b):
        written.append(bytes(b))
        if b.startswith(b"$PAIR590"):
            s.feed(nmea("PAIR001,590,0"))
        if b.startswith(b"$PAIR471"):
            n = len([w for w in written if w.startswith(b"$PAIR471")])
            s.feed(nmea("PAIR001,471,%d" % (2 if n == reject_at else 0)))

    s.on_write = on_write
    g.feed(nmea("GNGGA,,,,,,0,00,99.9,,M,,M,,"))           # baud known
    return c, utc, s, g, written


def go(g, **kw):
    async def main():
        t = asyncio.create_task(g.reader())
        r = await g.assist_from_file(**kw)
        t.cancel()
        return r
    return asyncio.run(main())


def rmc_nofix(utc):
    import time
    tm = time.gmtime(utc)
    return nmea("GNRMC,%02d%02d%02d.000,V,,,,,,,%02d%02d%02d,,,N" % (
        tm.tm_hour, tm.tm_min, tm.tm_sec, tm.tm_mday, tm.tm_mon, tm.tm_year % 100))


def test_net_time_sends_pair590_then_32_records(tmp_path):
    logs = []
    c, utc, s, g, written = rig(tmp_path, bytes(make_archive(HOUR)), logs=logs)
    utc.set_net(UTC)
    assert go(g) == "sent"
    assert g.epo_state == "sent" and g.epo_sent == 32 and g.epo_time == "clock"
    assert g.epo_expires == T0 + 24 * 3600
    assert written[0].startswith(b"$PAIR590,2026,10,31,21,10,0*")
    recs = [w for w in written if w.startswith(b"$PAIR471")]
    assert len(recs) == 32 and recs[0].startswith(b"$PAIR471,0,1,")
    sel = gnss_aid.select_gps(make_archive(HOUR), UTC)[1]
    assert recs[5] == gnss_aid.record_frame(sel[5 * 72:6 * 72])
    assert any("EPO from file: sent (32/32" in m for m in logs)


def test_receiver_time_without_fix_sends_records_only(tmp_path):
    c, utc, s, g, written = rig(tmp_path, bytes(make_archive(HOUR)))
    utc.set_rtc(UTC + 4000)                   # an RTC an hour off is not used
    g.feed(rmc_nofix(UTC))
    assert go(g) == "sent"
    assert g.epo_time == "receiver" and g.epo_expires == T0 + 24 * 3600
    assert not any(w.startswith(b"$PAIR590") for w in written)
    assert len([w for w in written if w.startswith(b"$PAIR471")]) == 32


def test_rtc_only_after_the_receiver_had_its_chance(tmp_path, monkeypatch):
    monkeypatch.setattr(gnss, "EPO_RX_TIME_S", 1)
    c, utc, s, g, written = rig(tmp_path, bytes(make_archive(HOUR)))
    utc.set_rtc(UTC)
    assert go(g, wait_s=5) == "sent"
    assert g.epo_time == "rtc"
    assert not any(w.startswith(b"$PAIR590") for w in written)


def test_gives_up_cleanly(tmp_path):
    good = bytes(make_archive(HOUR))
    # no path / missing file
    c, utc, s, g, written = rig(tmp_path)
    assert go(g) == "no file"
    g.epo_path = str(tmp_path / "missing.bin")
    assert go(g) == "no file" and written == []
    # truncated, oversized
    c, utc, s, g, written = rig(tmp_path, good[:-1])
    utc.set_net(UTC)
    assert go(g) == "bad file" and written == []
    c, utc, s, g, written = rig(tmp_path, b"\x06" * (gnss.EPO_MAX + 1))
    utc.set_net(UTC)
    assert go(g) == "bad file"
    # stale archive
    c, utc, s, g, written = rig(tmp_path, good)
    utc.set_net(UTC + 30 * 86400)
    assert go(g) == "expired" and written == []
    # receiver already has a fix
    c, utc, s, g, written = rig(tmp_path, good)
    g.feed(nmea("GNRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,311026,003.1,W"))
    assert g.valid
    assert go(g) == "fix first" and written == []
    # no time at all within wait_s
    c, utc, s, g, written = rig(tmp_path, good)
    assert go(g, wait_s=1) == "no time" and written == []
    # rejection part way
    c, utc, s, g, written = rig(tmp_path, good, reject_at=7)
    utc.set_net(UTC)
    assert go(g) == "partial" and g.epo_sent == 6


def test_errors_never_escape(tmp_path):
    c, utc, s, g, written = rig(tmp_path, bytes(make_archive(HOUR)))
    utc.set_net(UTC)

    def boom(b):
        raise OSError(5)
    s.on_write = boom
    assert go(g) == "error"


def test_run_starts_it_after_the_baud_lock(tmp_path):
    c = ManualClock(ticks=0)
    utc = UtcClock(c.ticks_ms)
    utc.set_net(UTC)
    s = ByteStream()
    path = str(tmp_path / "epo.bin")
    with open(path, "wb") as f:
        f.write(make_archive(HOUR))
    g = gnss.Gnss(s, None, clock=c, utc=utc, epo_path=gnss_aid.epo_path(str(tmp_path)))
    assert g.epo_path == str(tmp_path) + "/c706/gnss/epo.bin"
    g.epo_path = path

    def on_write(b):
        if b.startswith(b"$PAIR"):
            s.feed(nmea("PAIR001,%s,0" % b[5:8].decode()))
    s.on_write = on_write

    async def main():
        t = asyncio.create_task(g.run())
        await asyncio.sleep(0.05)
        assert g.epo_state is None                 # still probing: nothing sent
        s.feed(nmea("GNGGA,,,,,,0,00,99.9,,M,,M,,"))
        for _ in range(200):
            await asyncio.sleep(0.02)
            if g.epo_state is not None:
                break
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass
    asyncio.run(main())
    assert g.epo_state == "sent" and g.epo_sent == 32
    assert gnss_aid.epo_path(None) is None and gnss_aid.epo_path("/sd/") == "/sd/c706/gnss/epo.bin"


def test_stepwise_selector_matches_and_yields_per_set():
    b = make_archive(HOUR)
    out = []
    steps = sum(1 for _ in gnss_aid.select_gps_steps(b, UTC, out))
    assert steps == 60 and out[0] == gnss_aid.select_gps(b, UTC)
    out = []
    assert sum(1 for _ in gnss_aid.select_gps_steps(b[:100], UTC, out)) == 0
    assert out == [(-1, None, 0)]


MPY_SCRIPT = r'''
import sys
sys.path.insert(0, sys.argv[1])
import asyncio, time
from c706.compat import ManualClock
from c706.devices import gnss, gnss_aid
from c706.hal.base import ByteStream, UtcClock
c = ManualClock(ticks=0)
utc = UtcClock(c.ticks_ms)
utc.set_net(int(sys.argv[3]))
s = ByteStream()
g = gnss.Gnss(s, None, clock=c, utc=utc, epo_path=sys.argv[2])
w = []
def on_write(b):
    w.append(bytes(b))
    if b.startswith(b"$PAIR"):
        s.feed(gnss_aid.pair_frame("PAIR001,%s,0" % b[5:8].decode()))
s.on_write = on_write
g.feed(gnss_aid.pair_frame("GNGGA,,,,,,0,00,99.9,,M,,M,,"))
async def main():
    t = asyncio.create_task(g.reader())
    r = await g.assist_from_file()
    t.cancel()
    return r
r = asyncio.run(main())
data = open(sys.argv[2], "rb").read()
t0 = time.ticks_ms() if hasattr(time, "ticks_ms") else int(time.time() * 1000)
st = gnss_aid.select_gps(data, int(sys.argv[3]))[0]
t1 = time.ticks_ms() if hasattr(time, "ticks_ms") else int(time.time() * 1000)
print("RESULT", r, g.epo_sent, g.epo_expires, len(w), w[0][:8].decode(), st)
print("SELECT_MS", t1 - t0)
'''


def test_same_under_micropython(tmp_path):
    if not (os.path.isfile(MP) and os.access(MP, os.X_OK)):
        pytest.skip("no MicroPython unix port at %s" % MP)
    path = tmp_path / "epo.bin"
    path.write_bytes(make_archive(HOUR))
    script = tmp_path / "s.py"
    script.write_text(MPY_SCRIPT)
    out = subprocess.run([MP, "-X", "heapsize=8m", str(script), os.path.join(ROOT, "src"),
                          str(path), str(UTC)], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr + out.stdout
    line = [ln for ln in out.stdout.splitlines() if ln.startswith("RESULT")][0]
    assert line.split()[1:] == ["sent", "32", str(T0 + 24 * 3600), "33", "$PAIR590", "1"]
