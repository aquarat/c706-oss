# SPDX-License-Identifier: GPL-3.0-or-later
"""The power-off sequence (battery review H3), the GNSS park and power-mode
commands (M3) and the frames used without the app (M5)."""

import asyncio
import os
import sys

_SRC = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src")
if _SRC not in sys.path:
    sys.path.insert(0, _SRC)

from c706 import power as PW  # noqa: E402
from c706.compat import ManualClock  # noqa: E402
from c706.devices import ant as antmod  # noqa: E402
from c706.devices import gnss as G  # noqa: E402
from c706.devices import gnss_aid, nrf  # noqa: E402
from c706.hal import base  # noqa: E402


class Rec:
    def __init__(self):
        self.ev = []
        self.slept = 0


class FakeGnss:
    def __init__(self, rec):
        self.rec = rec

    def park(self):
        self.rec.ev.append("gnss.park")


class FakeLink:
    def __init__(self, rec, ready=True):
        self.rec = rec
        self.ready = ready

    def send_ant(self, type_, cmd, payload):
        if not self.ready:
            return False
        self.rec.ev.append("ant.close %d" % payload[1])
        return True

    def power_off(self):
        self.rec.ev.append("nrf.off")


class S:
    def __init__(self, dev_type, state):
        self.dev_type = dev_type
        self.state = state


class FakeAnt:
    def __init__(self):
        self.sensors = [S(120, antmod.ST_CONNECTED), S(11, antmod.ST_SEARCHING),
                        S(121, antmod.ST_IDLE)]


class FakeDisplay:
    def __init__(self, rec):
        self.rec = rec

    def backlight(self, v):
        self.rec.ev.append("backlight %d" % v)

    def power(self, on):
        self.rec.ev.append("display %s" % on)


class FakeBle:
    def __init__(self, rec):
        self.rec = rec

    def active(self, on=None):
        self.rec.ev.append("ble %s" % on)


class FakeHal:
    board = "c706"

    def __init__(self, rec):
        self.rec = rec
        self.display = FakeDisplay(rec)
        self.ble = FakeBle(rec)

    def power_off_ready(self):
        self.rec.ev.append("storage")


class FakeApp:
    def __init__(self, rec, link_ready=True):
        self.hal = FakeHal(rec)
        self.gnss = FakeGnss(rec)
        self.ant = FakeAnt()
        self.devices = FakeLink(rec, link_ready)


def test_shutdown_order_and_bounded_waits():
    rec = Rec()
    app = FakeApp(rec)

    def sleep(ms):
        rec.slept += ms
        rec.ev.append("sleep %d" % ms)
    steps = PW.shutdown(app, sleep)
    assert steps == ["gnss", "ant:2", "display", "ble", "storage", "nrf"]
    order = [e for e in rec.ev if not e.startswith("sleep")]
    assert order == ["gnss.park", "ant.close 120", "ant.close 11", "backlight 0", "display False",
                     "ble False", "storage", "nrf.off", "nrf.off"]
    assert rec.ev[1] == "sleep %d" % PW.PARK_MS          # the park frame drains first
    assert rec.slept <= 1500                             # the whole sequence is bounded


def test_shutdown_without_waits_and_with_parts_missing():
    rec = Rec()
    app = FakeApp(rec, link_ready=False)                # ANT hold-off: nothing to close
    app.gnss = None
    steps = PW.shutdown(app, None)
    assert steps == ["ant:0", "display", "ble", "storage", "nrf"]
    assert rec.ev.count("nrf.off") == 1                  # no second frame without waits
    rec = Rec()
    app = FakeApp(rec)
    app.devices = None
    app.ant = None
    assert PW.shutdown(app) == ["gnss", "display", "ble", "storage"]


class ClosingAnt:
    """An ANT manager with close_all(): the shutdown must use it (deliberate closes that the
    manager does not reopen) and send no close frames of its own."""

    def __init__(self, rec, n=2):
        self.rec = rec
        self.n = n
        self.sensors = FakeAnt().sensors

    def close_all(self):
        self.rec.ev.append("ant.close_all")
        return self.n


def test_shutdown_uses_the_ant_managers_close_all():
    rec = Rec()
    app = FakeApp(rec)
    app.ant = ClosingAnt(rec)
    steps = PW.shutdown(app, lambda ms: rec.ev.append("sleep %d" % ms))
    assert steps == ["gnss", "ant:2", "display", "ble", "storage", "nrf"]
    assert "ant.close_all" in rec.ev and not [e for e in rec.ev if e.startswith("ant.close ")]
    i = rec.ev.index("ant.close_all")
    assert rec.ev[i + 1] == "sleep %d" % (2 * PW.ANT_GAP_MS)
    rec = Rec()
    app = FakeApp(rec)
    app.ant = ClosingAnt(rec, n=0)
    assert PW.shutdown(app)[1] == "ant:0"


def test_power_off_frame_is_the_vendor_command():
    f = nrf.POWER_OFF_FRAME
    assert f[:14] == bytes((0xA5, 0x0C, 0x6F, 0xF1, 0x02, 0x10, 0xE2, 0x02, 0, 0, 0, 0, 0, 0))
    assert nrf.crc16_xmodem(f, 14) == f[14] | (f[15] << 8)
    s = base.ByteStream()
    link = nrf.NrfLink(s)
    link.power_off()
    assert s.take() == f and link.power_off_sent == 1
    assert nrf.ctrl_frame(nrf.CTRL_GPS, 1) == nrf.build_frame(
        2, 0x10, bytes((0xE2, 2, 7, 0, 0, 1, 0, 0)))


def test_device_power_off_now_without_the_app():
    from c706.hal import device
    s = base.ByteStream()
    assert device.power_off_now(s) is True
    assert s.take() == nrf.POWER_OFF_FRAME
    g = base.ByteStream()
    device.park_gnss(g)                                  # no machine module: still writes
    assert g.take() == b"$PAIR650,0*%02X\r\n" % gnss_aid.nmea_checksum(b"PAIR650,0")


def test_gnss_park_frame():
    s = base.ByteStream()
    gn = G.Gnss(s)
    gn.park()
    assert gn.parked and s.take() == gnss_aid.pair_frame("PAIR650,0")
    assert gnss_aid.pair_frame("PAIR650,0") == b"$PAIR650,0*25\r\n"


def _ack(cmd, res=0):
    body = ("PAIR001,%03d,%d" % (cmd, res)).encode()
    return b"$" + body + b"*%02X\r\n" % gnss_aid.nmea_checksum(body)


def test_gnss_power_mode_commands():
    clk = ManualClock()
    s = base.ByteStream()
    gn = G.Gnss(s, clock=clk)
    gn.baud = 115200                                     # as after the baud probe

    async def go():
        gn.request_power_mode("save")
        t = asyncio.ensure_future(gn.apply_power_mode())
        await asyncio.sleep(0.05)
        assert s.take() == gnss_aid.pair_frame("PAIR732,1")
        gn.feed(_ack(732, 0))
        r = await t
        assert r == 0 and gn.power_mode == "save" and not gn._mode_pending
        gn.request_power_mode("normal")
        t = asyncio.ensure_future(gn.apply_power_mode())
        await asyncio.sleep(0.05)
        assert s.take() == gnss_aid.pair_frame("PAIR732,0")
        gn.feed(_ack(732, 3))                            # rejected (e.g. constellations)
        assert await t == 3
        assert gn.power_mode == "save" and gn.power_mode_result == 3 and not gn._mode_pending
        gn.request_power_mode("bogus")
        assert gn.power_mode_want == "normal"
    asyncio.run(go())


def test_gnss_run_applies_the_mode_after_the_baud_lock(monkeypatch):
    monkeypatch.setattr(G, "MODE_RETRY_S", 0.05)
    s = base.ByteStream()
    gn = G.Gnss(s, bauds=(115200,))
    gn.request_power_mode("save")

    async def go():
        t = asyncio.ensure_future(gn.run())
        await asyncio.sleep(0.05)
        assert b"PAIR732" not in s.tx                    # no sentence yet: baud unknown
        body = b"GNRMC,120000.00,V,,,,,,,010126,,,N,V"
        s.feed(b"$" + body + b"*%02X\r\n" % gnss_aid.nmea_checksum(body))
        for _ in range(100):
            await asyncio.sleep(0.02)
            if b"PAIR732,1" in s.tx:
                break
        assert gn.baud == 115200 and b"PAIR732,1" in s.tx
        s.feed(_ack(732, 0))
        for _ in range(50):
            await asyncio.sleep(0.02)
            if gn.power_mode == "save":
                break
        assert gn.power_mode == "save"
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass
    asyncio.run(go())


def test_gnss_mode_gives_up_after_tries(monkeypatch):
    monkeypatch.setattr(G, "ACK_TIMEOUT_MS", 40)
    s = base.ByteStream()
    gn = G.Gnss(s)
    gn.baud = 115200

    async def go():
        gn.request_power_mode("save")
        for _ in range(G.MODE_TRIES):
            assert await gn.command("PAIR732,1", timeout_ms=40) is None
            gn._mode_tries += 1
        assert gn._mode_tries >= G.MODE_TRIES and gn.power_mode is None
    asyncio.run(go())
