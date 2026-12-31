# SPDX-License-Identifier: GPL-3.0-or-later
"""Sensor debug log (c706.diag.sensorlog) and its host tool (tools/sensorlog.py):
record format, the firmware path (nRF frames -> NrfLink -> AntManager ->
log), UART reader statistics, BLE notifications, buffering, piecewise
writes, rotation, power-cut recovery, the setting and menu, and the gap
analysis of a synthetic ride with a 3.75 s power dropout. Synthetic sensor
numbers only."""

import asyncio
import importlib.util
import os
import sys
import types

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)
sys.path.insert(0, os.path.join(ROOT, "src"))

from c706.compat import ManualClock  # noqa: E402
from c706.devices import ant, nrf  # noqa: E402
from c706.diag import sensorlog as SL  # noqa: E402
from c706.hal.base import ByteStream  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402

_spec = importlib.util.spec_from_file_location("sensorlog_tool", os.path.join(ROOT, "tools", "sensorlog.py"))
tool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(tool)

REASON = nrf.build_frame(4, 0x10, bytes.fromhex("E2 02 00 00 FF 04 00 FF".replace(" ", "")))
HR, PWR, RADAR = 120, 11, 40


def hr_page(n, bpm=140):
    bt = (1024 * n) & 0xFFFF
    return bytes((0x04, 0xFF, 0xFF, 0xFF, bt & 0xFF, bt >> 8, n & 0xFF, bpm))


def pwr_page(n, w=200):
    return bytes((0x10, n & 0xFF, 0xFF, 90, (n * w) & 0xFF, ((n * w) >> 8) & 0xFF, w & 0xFF, w >> 8))


class Rig:
    """nRF link + ANT manager (+ sensor manager) + sensor log, as main wires them."""

    def __init__(self, root, buf=SL.BUF, file_max=SL.FILE_MAX, start=True, manager=False):
        self.c = ManualClock(utc=1767020591, ticks=1000)
        self.tel = Telemetry(self.c)
        self.s = ByteStream()
        self.link = nrf.NrfLink(self.s, self.tel, clock=self.c)
        self.ant = ant.AntManager(self.link, self.tel, root=root, clock=self.c)
        sm = None
        if manager:
            from c706.sensors.manager import SensorManager
            sm = SensorManager(self.tel, root, self.c)
            sm.attach_ant(self.ant)
        self.app = types.SimpleNamespace(root=root, clock=self.c, devices=self.link, ant=self.ant,
                                         tel=self.tel, sensors=sm, hal=types.SimpleNamespace(ble=None))
        self.link.feed(REASON)
        self.c.advance(nrf.ANT_HOLDOFF_MS)
        self.sl = None
        if start:
            self.sl = SL.start(self.app, spawn=False)
            self.sl.cap = min(self.sl.cap, buf)
            self.sl.file_max = file_max

    def rx(self, payload, cmd=0x01):
        self.link.feed(nrf.build_frame(4, cmd, payload))

    def status(self, t, num, trans, st):
        self.rx(bytes((0x17, t, num & 0xFF, num >> 8, trans, st, 0xFF, 0xFF)))

    def page(self, t, payload):
        self.rx(payload, cmd=t)

    def drain(self):
        for _ in range(20):
            self.ant.pump()
            self.c.advance(ant.CLOSE_GAP_MS)
        self.s.take()


def teardown_function(_f):
    SL.active = None
    SL._task = None


def _decode_dir(root):
    return tool.decode_files([os.path.join(root, "c706", "logs")])


# ---- records ----------------------------------------------------------------------


def test_record_round_trip(tmp_path):
    root = str(tmp_path)
    c = ManualClock(utc=1767020591, ticks=5000)
    sl = SL.SensorLog(root, c)
    sl.text("start, firmware test")
    sl.page(PWR, pwr_page(1))
    c.advance(250)
    sl.status(bytes((0x17, PWR, 0x34, 0x12, 5, 4, 0xFF, 0xFF)))
    c.advance(1)
    sl.ant_event(SL.EV_LOST_STATUS, PWR, 3120)
    sl.ble(2, 0x2A, bytes(range(80)))                   # cut to BLE_MAX
    sl.gc(37)
    sl.health(list(range(SL.H_FIELDS)))
    c.advance(70000)                                    # dt beyond 16 bits: a SYNC first
    sl.page(HR, hr_page(3))
    assert sl.flush()
    with open(os.path.join(root, "c706", "logs", "sensors.slg"), "rb") as f:
        data = f.read()
    assert data.startswith(SL.HEADER) and data[8:12] == SL.SYNC_MAGIC
    assert int.from_bytes(data[20:24], "little") == len(data) - 8        # the chunk's length
    dec = tool.decode_bytes(data)
    kinds = [r.kind for r in dec.recs]
    assert kinds == [SL.K_TEXT, SL.K_PAGE, SL.K_STATUS, SL.K_ANT, SL.K_BLE, SL.K_GC, SL.K_HEALTH,
                     SL.K_PAGE]
    r = dec.recs
    assert r[0].v == ("start, firmware test",) and r[0].t == 5000 and int(r[0].utc) == 1767020591
    assert r[1].v == (PWR, pwr_page(1))
    assert r[2].t == 5250 and r[2].v == (PWR, 0x1234, 5, 4)
    assert r[3].v == (SL.EV_LOST_STATUS, PWR, 3120)
    assert r[4].v == (2, 0x2A, bytes(range(SL.BLE_MAX)))
    assert r[5].v == (37,) and r[6].v == tuple(range(SL.H_FIELDS))
    assert r[7].t == 5251 + 70000 and r[7].v == (HR, hr_page(3))
    assert "lost (status 4), last data 3120 ms" in tool.rec_text(r[3])


def test_full_buffer_drops_and_counts(tmp_path):
    c = ManualClock(ticks=0)
    sl = SL.SensorLog(str(tmp_path), c, buf_size=16 + 12 * 10)
    for i in range(15):
        sl.page(PWR, pwr_page(i))
    assert sl.pages == 10 and sl.dropped == 5 and sl.n == sl.cap
    sl.health([0] * SL.H_FIELDS)
    assert sl.dropped == 6


def test_power_cut_mid_chunk_costs_only_that_chunk(tmp_path):
    root = str(tmp_path)
    c = ManualClock(ticks=0)
    sl = SL.SensorLog(root, c)
    for i in range(8):
        sl.page(HR, hr_page(i))
        c.advance(250)
    sl.flush()
    # a chunk of pages 100..107 whose write was cut after 5 1/2 records
    other = SL.SensorLog(str(tmp_path / "other"), c)
    for i in range(100, 108):
        other.page(HR, hr_page(i))
        c.advance(250)
    other.flush()
    with open(str(tmp_path / "other" / "c706" / "logs" / "sensors.slg"), "rb") as f:
        chunk = f.read()[len(SL.HEADER):]
    path = os.path.join(root, "c706", "logs", "sensors.slg")
    with open(path, "ab") as f:
        f.write(chunk[:16 + 12 * 5 + 6])
    for i in range(8, 12):
        sl.page(HR, hr_page(i))
        c.advance(250)
    sl.flush()
    dec = _decode_dir(root)
    assert dec.resyncs == 1
    assert [r.v[1][6] for r in dec.recs] == list(range(8)) + list(range(100, 105)) + list(range(8, 12))


# ---- writing ----------------------------------------------------------------------------


def test_async_write_goes_in_pieces_and_flush_finishes_it(tmp_path):
    root = str(tmp_path)
    c = ManualClock(ticks=0)
    sl = SL.SensorLog(root, c)
    for i in range(1000):                               # 12 KB of pages
        sl.page(PWR, pwr_page(i))
    assert not sl.due()
    c.advance(SL.FLUSH_MS)
    assert sl.due()
    yields = []

    async def go():
        t = asyncio.ensure_future(sl.write_async())
        while not t.done():
            yields.append(sl._wpos)
            if len(yields) == 2:
                sl.page(HR, hr_page(1))                 # goes to the other buffer meanwhile
            await asyncio.sleep(0)
        return t.result()

    assert asyncio.run(go())
    assert sl.writes == 1 and sl.n > 0 and sl._wbuf is None
    end = 16 + 12 * 1000
    assert [y for y in yields if y] == [SL.PIECE, 2 * SL.PIECE, end]
    assert sl.bytes_written == end
    # a write cut short (cancelled task): flush() finishes it, then writes the rest
    for i in range(1000):
        sl.page(PWR, pwr_page(i))
    sl._swap()
    sl._piece()
    assert sl._wbuf is not None
    assert sl.flush()
    dec = _decode_dir(root)
    assert sum(1 for r in dec.recs if r.kind == SL.K_PAGE) == 2001 and dec.skipped == 0


def test_rotation_keeps_four_files(tmp_path):
    root = str(tmp_path)
    c = ManualClock(ticks=0)
    sl = SL.SensorLog(root, c, file_max=4096)
    n = 0
    for chunk in range(12):
        for i in range(200):                            # 2.4 KB per chunk
            sl.page(HR, hr_page(n))
            n += 1
            c.advance(250)
        sl.flush()
    d = os.path.join(root, "c706", "logs")
    names = sorted(os.listdir(d))
    assert names == ["sensors.1.slg", "sensors.2.slg", "sensors.3.slg", "sensors.slg"]
    # one 2.4 KB chunk per file (two do not fit 4 KB): 12 chunks, 11 rotations
    assert sl.rotations == 11 and all(os.path.getsize(os.path.join(d, x)) <= 4096 for x in names)
    assert SL.sizes(root) == [os.path.getsize(os.path.join(d, x)) for x in SL.NAMES]
    dec = _decode_dir(root)
    seq = [r.v[1][6] for r in dec.recs]
    assert len(seq) == 800 and seq == [(k & 0xFF) for k in range(n - 800, n)]   # oldest first
    # a held file (download) is not rotated
    sl.hold()
    for i in range(400):
        sl.page(HR, hr_page(i))
    sl.flush()
    assert sl.rotations == 11
    sl.release()


# ---- the firmware path -------------------------------------------------------------------


def test_pages_statuses_and_channel_events_from_the_link(tmp_path):
    root = str(tmp_path)
    r = Rig(root)
    r.page(PWR, pwr_page(0))                            # before any binding: an unpaired channel
    assert r.ant.pair(RADAR, 0x0101, 1)
    assert r.ant.pair(HR, 0x4E21, 1)                    # its open waits 50 ms behind the radar's
    r.page(HR, hr_page(0))                              # open not sent yet: discarded, still logged
    assert r.ant.counts["stale_pages"] == 1
    r.drain()
    r.status(HR, 0x4E21, 1, 3)
    r.page(HR, hr_page(1))
    r.sl.probe()
    r.sl.flush()
    recs = _decode_dir(root).recs
    texts = [tool.rec_text(x) for x in recs]
    assert texts[0].startswith("text start, firmware")
    pages = [x for x in recs if x.kind == SL.K_PAGE]
    assert [(x.v[0], x.v[1][0]) for x in pages] == [(PWR, 0x10), (HR, 0x04), (HR, 0x04)]
    assert tool.rec_text(pages[0]).startswith("page Power 10 00 ff")
    evs = [(x.v[0], x.v[1]) for x in recs if x.kind == SL.K_ANT]
    stale = SL.EV_COUNT + ant.COUNT_KEYS.index("stale_pages")
    assert (SL.EV_OPEN_Q, HR) in evs and (stale, HR) in evs and (SL.EV_OPEN_TX, HR) in evs
    assert (SL.EV_CONNECTED, HR) in evs
    assert evs.index((SL.EV_OPEN_TX, HR)) < evs.index((SL.EV_CONNECTED, HR))
    st = [x.v for x in recs if x.kind == SL.K_STATUS]
    assert st == [(HR, 0x4E21, 1, 3)]
    h = [x.v for x in recs if x.kind == SL.K_HEALTH][-1]
    assert h[SL.H_NAMES.index("frames")] >= 4 and h[SL.H_NAMES.index("bad_crc")] == 0
    # off: nothing is attached any more
    assert SL.stop(r.app) and r.ant.slog is None and not r.link.rx_stats
    n = r.sl.records
    r.page(HR, hr_page(2))
    assert r.sl.records == n


def test_reader_statistics_and_uart_errors(tmp_path):
    r = Rig(str(tmp_path))
    assert r.link.rx_stats
    good = nrf.build_frame(4, HR, hr_page(1))
    bad = bytearray(good)
    bad[-1] ^= 0xFF

    async def go():
        t = asyncio.ensure_future(r.link.reader())
        r.s.feed(good + bytes(bad) + good * 20)
        await asyncio.sleep(0.05)
        t.cancel()

    asyncio.run(go())
    assert r.link.rx_reads >= 2 and r.link.rx_max_read == 256
    assert r.link.rx_max_pending > 0
    r.sl.probe()
    recs = tool.decode_bytes(bytes(r.sl.mv[:r.sl.n])).recs
    vals = [x.v for x in recs if x.kind == SL.K_HEALTH][-1]
    assert vals[SL.H_NAMES.index("bad_crc")] >= 1
    assert vals[SL.H_NAMES.index("max_read")] == 256 and r.link.rx_max_read == 0


def test_ble_notifications_are_logged():
    import sim
    sim.setup_paths()
    from sim import ble_emu
    from sim.testing import run_virtual
    from c706.ble import uuids
    from c706.ble.central import Central

    async def go(clock):
        radio = ble_emu.Radio(ble_emu.default_peripherals(lambda: {"hr": 140}, ("hr",)))
        ble = Central(radio, None)
        sl = SL.SensorLog(None, clock)
        ble.slog = sl
        per = radio.peripherals[0]
        c = await ble.connect(per.addr_type, per.addr, timeout_ms=3000)
        g = await c.discover()
        ch = g.char(uuids.HEART_RATE, uuids.HR_MEASUREMENT)
        got = []
        await c.subscribe(ch, got.append)
        await asyncio.sleep(3.5)
        return sl, got, ch

    sl, got, ch = run_virtual(go)
    assert len(got) == 3 and sl.ble_rx == 3
    recs = tool.decode_bytes(bytes(sl.mv[:sl.n])).recs
    b = [x.v for x in recs if x.kind == SL.K_BLE]
    assert [x[2] for x in b] == got and all(x[1] == ch.value_handle for x in b)
    assert any(x.kind == SL.K_TEXT and x.v[0].startswith("ble subscribe") for x in recs)


def test_gc_note_and_module_api(tmp_path):
    r = Rig(str(tmp_path))
    SL.note_gc(41)
    assert SL.get() is r.sl and SL.start(r.app) is r.sl
    assert SL.close()
    recs = _decode_dir(str(tmp_path)).recs
    assert [x.v for x in recs if x.kind == SL.K_GC] == [(41,)]
    assert recs[-1].v == ("power off",)
    assert SL.start(types.SimpleNamespace(root=None)) is None or SL.active is r.sl


def test_telemetry_staleness_lines(tmp_path):
    r = Rig(str(tmp_path))
    r.tel.put("power", 200)
    r.sl.probe()
    r.c.advance(3500)
    r.sl.probe()
    r.tel.put("power", 210)
    r.sl.probe()
    recs = tool.decode_bytes(bytes(r.sl.mv[:r.sl.n])).recs
    lines = [x.v[0] for x in recs if x.kind == SL.K_TEXT and x.v[0].startswith("tel power")]
    assert lines[0].startswith("tel power fresh") and lines[1].startswith("tel power stale: value 3500 ms")
    assert lines[2].startswith("tel power fresh: value 0 ms")


def test_arbiter_gaps_and_refusals():
    from c706.sensors.arbiter import Arbiter
    c = ManualClock(ticks=0)
    tel = Telemetry(c)
    sl = SL.SensorLog(None, c)
    arb = Arbiter(tel, c.ticks_ms)
    arb.slog = sl
    assert arb.put("ant:11", "power", 200, 3)
    c.advance(1000)
    assert not arb.put("ble", "power", 190, 3)          # the owner's value is fresh: not logged
    c.advance(1500)
    assert not arb.put("ble", "power", 190, 3)          # 2.5 s old: logged
    c.advance(1000)
    assert arb.put("ant:11", "power", 210, 3)           # 3.5 s after the last accepted one
    assert arb.put("ant:11", "speed", 9.0, 1)           # not a watched channel
    recs = tool.decode_bytes(bytes(sl.mv[:sl.n])).recs
    assert [x.v for x in recs] == [(SL.EV_ARB_REJECT, 1, 2500), (SL.EV_TEL_GAP, 1, 3500)]
    res = tool.analyse(_wrap(recs), 2.5)
    assert res["tel_gaps"] == [{"i": 1, "t": 3500, "seg": 0, "chan": "power", "len_ms": 3500,
                                "pages": 0, "refused": 1}]


def _wrap(recs):
    d = tool.Decoded()
    d.recs = recs
    return d


# ---- the setting ---------------------------------------------------------------------------


def test_setting_switches_the_log(tmp_path):
    from c706 import config
    assert config.SETTINGS_DEFAULTS["sensor_log"] is False
    from c706.hal.base import NullHAL
    from c706.app import App
    app = App(NullHAL(root=str(tmp_path)))

    from c706.ui.sensors_menu import debug_log_item
    it = debug_log_item(app)
    assert it.label == "Sensor debug log" and it.get() is False

    async def go():
        it.put(True)                                   # Menu > Sensors > Sensor debug log
        assert SL.active is not None and SL._task is not None and it.get() is True
        assert app.settings.get("sensor_log") is True
        first = SL.active
        app.set_setting("sensor_log", False)
        assert SL.active is None
        app.set_setting("sensor_log", True)            # on again: the same buffers
        assert SL.active is not first and SL.active._bufs is first._bufs
        app.set_setting("sensor_log", False)

    asyncio.run(go())
    with open(os.path.join(str(tmp_path), "c706", "logs", "sensors.slg"), "rb") as f:
        recs = tool.decode_bytes(f.read()).recs
    assert recs[0].v[0].startswith("start") and recs[-1].v == ("stop",)


# ---- the analysis -------------------------------------------------------------------------


def test_tool_finds_and_explains_a_power_dropout(tmp_path, capsys):
    """A ride of 60 s: HR and radar pages at 4 Hz throughout, power pages at
    4 Hz except for 3.75 s from 20 s, with a status 4 for the power channel
    in the middle (the nRF dropped to search). The tool must find exactly that
    gap and say the UART and the other sensors kept going."""
    root = str(tmp_path)
    r = Rig(root, manager=True)
    assert r.app.sensors.arb.slog is r.sl
    r.ant.pair(HR, 0x1001, 1)
    r.ant.pair(PWR, 0x2002, 1)
    r.ant.pair(RADAR, 0x3003, 1)
    r.ant.start()
    r.drain()
    for t, n in ((HR, 0x1001), (PWR, 0x2002), (RADAR, 0x3003)):
        r.status(t, n, 1, 3)
    t0 = r.c.ticks_ms()
    last_tick = t0
    for k in range(240):
        now = r.c.ticks_ms() - t0
        r.page(HR, hr_page(k))
        r.page(RADAR, bytes((0x30, 0, 0, 0, 0, 0, 0, 0)))
        if not (20000 <= now < 23750):
            r.page(PWR, pwr_page(k))
        if now == 22000:
            r.status(PWR, 0x2002, 1, 4)
        if r.c.ticks_ms() - last_tick >= 1000:
            last_tick = r.c.ticks_ms()
            r.ant.tick()
            r.sl.probe()
        r.c.advance(250)
    r.sl.flush()
    dec = _decode_dir(root)
    res = tool.analyse(dec, 2.5)
    s = res["sensors"]
    assert abs(s[("ant", HR)]["rate_hz"] - 4.0) < 0.05 and s[("ant", HR)]["gaps"][1] == 0
    assert s[("ant", PWR)]["gaps"] == {1: 1, 2: 1, 3: 1}
    assert len(res["gaps"]) == 1
    g = res["gaps"][0]
    assert g["key"] == ("ant", PWR) and g["len_ms"] == 4000
    assert g["others"][("ant", HR)] == 15 and g["others"][("ant", RADAR)] == 15 and g["frames"] > 0
    assert g["verdict"].startswith("UART frames kept coming and other ANT+ sensors kept arriving")
    assert "nRF status 4 for this channel" in g["verdict"]
    assert any(x.kind == SL.K_STATUS and x.v == (PWR, 0x2002, 1, 4) for x in g["context"])
    # every HR and radar page sat on a power slot here (all fed in the same step)
    assert g["slots"] == {("ant", HR): 0, ("ant", RADAR): 0}
    # the arbiter saw power come back 4 s after the last value, and no pages in between
    assert [(x["chan"], x["len_ms"], x["pages"]) for x in res["tel_gaps"]] == [
        ("cadence", 4000, 0), ("power", 4000, 0)]
    assert res["page_ids"][PWR] == {0x10: [225, 4000]}
    tool.main([os.path.join(root, "c706", "logs")])
    out = capsys.readouterr().out
    assert "1 gaps longer than 2.5 s" in out and "Bicycle power" not in out or "Power (ANT+ 11)" in out
    assert "nRF status Power 8194-1: 4 (lost/closed)" in out
    assert "power 4.00 s: no pages of its sensor in between" in out
    tool.main(["--dump", "--from", "0", os.path.join(root, "c706", "logs")])
    assert "page Heart rate 04 ff ff ff" in capsys.readouterr().out


def test_tool_lists_coasts_and_the_cadence_byte_in_them(tmp_path, capsys):
    """Review finding 22d' (decision 261230-231400-186): `--coast` finds the
    runs of a power meter's 0x10 pages with the event count still, or power
    0, and says whether the cadence byte went to 0 after 3 s. Pedalling
    advances the event count every other page (one update per revolution)."""
    root = str(tmp_path)
    c = ManualClock(utc=1767020591, ticks=5000)
    sl = SL.SensorLog(root, c)
    evt = acc = 0

    def page(cad, w, new):
        nonlocal evt, acc
        if new:
            evt = (evt + 1) & 0xFF
            acc = (acc + w) & 0xFFFF
        sl.page(PWR, bytes((0x10, evt, 0xFF, cad, acc & 0xFF, acc >> 8, w & 0xFF, w >> 8)))
        c.advance(250)

    for k in range(40):
        page(90, 200, k % 2 == 0)              # 10 s pedalling
    for _ in range(40):
        page(90, 200, False)                   # coast 1: event still, the old byte
    for k in range(40):
        page(85, 210, k % 2 == 0)
    for _ in range(40):
        page(0, 0, True)                       # coast 2: events go on, power 0, byte 0
    for k in range(8):
        page(80, 200, k % 2 == 0)
    assert sl.flush()
    dec = _decode_dir(root)
    cs = tool.coasts(dec)
    assert [(x["page"], x["moved"]) for x in cs] == [(0x10, False), (0x10, True)]
    assert 9500 <= cs[0]["len_ms"] <= 10000 and set(cs[0]["late"]) == {90}
    assert set(cs[1]["late"]) == {0}
    assert "still 90 after 3 s" in tool.coast_text(cs[0])
    assert "the meter zeroes it itself" in tool.coast_text(cs[1])
    tool.main(["--coast", os.path.join(root, "c706", "logs")])
    out = capsys.readouterr().out
    assert out.startswith("2 coasts of 3 s or more") and "event count still" in out
