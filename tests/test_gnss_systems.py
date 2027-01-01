# SPDX-License-Identifier: GPL-3.0-or-later
"""Constellation switching and GST (decisions 261231-196 and -197):
$PAIR066 / $PAIR067 bodies and replies, Gnss.apply_systems against a scripted
receiver and against sim.gnss_emu, GST on request, the time of the current
fix, the settings and Menu > GNSS (resolve(), greyed switches), and the
simulator end to end."""

import asyncio
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (os.path.join(ROOT, "src"), os.path.join(ROOT, "tests"), ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

from c706 import config  # noqa: E402
from c706.compat import ManualClock  # noqa: E402
from c706.devices import gnss as G  # noqa: E402
from c706.devices import gnss_aid  # noqa: E402
from c706.hal.base import ByteStream  # noqa: E402

GPS = 1 << G.SYS_GPS
GLO = 1 << G.SYS_GLONASS
GAL = 1 << G.SYS_GALILEO
BDS = 1 << G.SYS_BEIDOU
QZS = 1 << G.SYS_QZSS
ALL = G.SEARCH_ALL


def nmea(body):
    return gnss_aid.pair_frame(body)


# ---- bodies and replies ------------------------------------------------------------

def test_search_body_and_names():
    assert G.search_body(ALL) == "PAIR066,1,1,1,1,1,0"
    assert G.search_body(GPS | GAL) == "PAIR066,1,0,1,0,0,0"
    assert G.search_body(BDS) == "PAIR066,1,0,0,1,0,0"          # GPS always added
    assert G.systems_text(GPS | GAL | QZS) == "GPS, Galileo, QZSS"
    assert G.systems_text(GPS | BDS, "+") == "GPS+BeiDou"
    assert G.systems_text(None) == ""
    # the sets seen on the C706 (2026-12-31)
    for m in (ALL, ALL & ~QZS, GPS | GAL | BDS, GPS | GAL, GPS | BDS | QZS, BDS):
        assert m in G.SEARCH_SETS
    for m in (GPS, GPS | QZS, GPS | GLO, GPS | GLO | GAL, GPS | GLO | BDS | QZS, GAL | BDS):
        assert m not in G.SEARCH_SETS


def test_pair067_reply_is_parsed():
    g = G.Gnss(None, None, clock=ManualClock(ticks=0))
    g.feed(nmea("PAIR001,067,0"))
    g.feed(nmea("PAIR067,1,0,1,1,0,0"))
    assert g.systems == GPS | GAL | BDS and g.systems_replies == 1
    g.feed(nmea("PAIR067,1,1,1,1,2,0"))             # QZSS: any non-zero value is on
    assert g.systems == ALL and g.systems_replies == 2
    g.feed(nmea("PAIR067,1,1,,1,1,0"))              # a field missing: ignored
    assert g.systems == ALL and g.systems_replies == 2
    g.feed(nmea("PAIR063,8,1"))                     # other replies leave it alone
    assert g.systems == ALL and g.last_pair == b"PAIR063,8,1"


# ---- a scripted receiver ---------------------------------------------------------------

class Receiver:
    """Answers $PAIR066 / $PAIR067 / $PAIR062 like the C706's receiver
    (accepted sets ack 1 then 0), or as scripted: refuse (result), silent."""

    def __init__(self, mask=ALL, refuse=None, silent=False, reply=True, sets=G.SEARCH_SETS,
                 lie=None):
        self.mask = mask
        self.refuse = refuse
        self.silent = silent
        self.reply = reply
        self.sets = sets
        self.lie = lie
        self.sent = []
        self.stream = ByteStream()
        self.stream.on_write = self.on_write

    def bodies(self, prefix=""):
        return [b for b in self.sent if b.startswith(prefix)]

    def on_write(self, b):
        body = bytes(b).decode().strip()[1:].split("*")[0]
        self.sent.append(body)
        if self.silent:
            return
        s = self.stream
        if body == "PAIR067":
            s.feed(nmea("PAIR001,067,0"))
            if self.reply:
                m = self.mask if self.lie is None else self.lie
                s.feed(nmea("PAIR067,%s,0" % ",".join(
                    "1" if m & (1 << k) else "0" for k in G.SEARCH_ORDER)))
        elif body.startswith("PAIR066,"):
            v = body.split(",")[1:]
            m = 0
            for k in range(5):
                if v[k] == "1":
                    m |= 1 << G.SEARCH_ORDER[k]
            if self.refuse is not None or m not in self.sets:
                s.feed(nmea("PAIR001,066,%d" % (self.refuse or 4)))
                return
            s.feed(nmea("PAIR001,066,1"))
            s.feed(nmea("PAIR001,066,0"))
            self.mask = m
        elif body.startswith("PAIR062,"):
            s.feed(nmea("PAIR001,062,%d" % (self.refuse or 0)))


def drive(g, coro_fn):
    async def main():
        t = asyncio.create_task(g.reader())
        try:
            return await coro_fn()
        finally:
            t.cancel()
    return asyncio.run(main())


def gnss_on(rx, **kw):
    g = G.Gnss(rx.stream, None, clock=ManualClock(ticks=0), **kw)
    g.feed(nmea("GNGGA,,,,,,0,00,99.9,,M,,M,,"))   # baud known
    g.sys_settle_ms = 0
    return g


def short_timeouts(g):
    orig = g.command

    async def short(body, ack=None, timeout_ms=None, frame=None):
        return await orig(body, ack, 60, frame)
    g.command = short


def test_same_set_is_only_read_back():
    rx = Receiver(ALL)
    g = gnss_on(rx)
    g.request_systems(ALL)
    assert g.systems_state == "pending"

    async def body():
        assert await g.apply_systems() == "ok"
        assert await g.apply_systems() is None           # nothing more to do
    drive(g, body)
    assert rx.sent == ["PAIR067"] and g.systems == ALL and g.systems_restarts == 0


def test_another_set_is_sent_then_read_back():
    rx = Receiver(ALL)
    g = gnss_on(rx)
    g.request_systems(GAL | BDS)                         # GPS is added

    async def body():
        return await g.apply_systems()
    assert drive(g, body) == "ok"
    assert rx.sent == ["PAIR067", "PAIR066,1,0,1,1,0,0", "PAIR067"]
    assert g.systems_want == GPS | GAL | BDS == g.systems == rx.mask
    assert g.systems_result == 0 and g.systems_restarts == 1
    assert g.ttff_s is None and g.acq_s() == 0          # the receiver restarted


def test_refused_set_is_not_sent_again():
    logs = []
    rx = Receiver(ALL)
    g = gnss_on(rx, log=logs.append)
    g.request_systems(GPS | GLO)

    async def body():
        for _ in range(4):
            await g.apply_systems()
    drive(g, body)
    assert rx.bodies("PAIR066") == ["PAIR066,1,1,0,0,0,0"]
    assert g.systems_state == "refused" and g.systems_result == 4
    assert g.systems == ALL and rx.mask == ALL           # the receiver kept its set
    assert any("systems GPS+GLONASS: result 4" in m for m in logs)
    g.request_systems(GPS | GLO)                         # the same wish: nothing new
    assert g.systems_state == "refused"
    g.request_systems(GPS | GAL)                         # a new one is tried

    async def body2():
        return await g.apply_systems()
    assert drive(g, body2) == "ok" and rx.mask == GPS | GAL


def test_silent_receiver_gives_no_answer():
    logs = []
    rx = Receiver(silent=True)
    g = gnss_on(rx, log=logs.append)
    short_timeouts(g)
    g.request_systems(GPS | GAL)

    async def body():
        for _ in range(G.SYS_TRIES + 3):
            await g.apply_systems()
    drive(g, body)
    assert g.systems_state == "no answer" and g.systems is None
    assert len(rx.bodies("PAIR066")) == G.SYS_TRIES
    assert any("systems: no answer" in m for m in logs)


def test_mismatch_and_unchecked():
    rx = Receiver(ALL, lie=ALL)                          # always reports all
    g = gnss_on(rx)
    g.request_systems(GPS | GAL)

    async def body():
        return await g.apply_systems()
    assert drive(g, body) == "mismatch"
    rx = Receiver(ALL, reply=False)                      # acks the query, no reply line
    g = gnss_on(rx)
    g.request_systems(GPS | GAL)
    assert drive(g, body) == "unchecked"
    assert rx.mask == GPS | GAL


def test_not_while_probing_or_parked_and_again_after_wake_and_reset():
    rx = Receiver(ALL)
    g = G.Gnss(rx.stream, None, clock=ManualClock(ticks=0))
    g.sys_settle_ms = 0
    g.request_systems(GPS | GAL)

    async def body():
        assert await g.apply_systems() is None           # baud unknown
        g.feed(nmea("GNGGA,,,,,,0,00,99.9,,M,,M,,"))
        g.park()
        assert await g.apply_systems() is None
        g.wake()                                         # one query: still set
        assert await g.apply_systems() == "ok"
        rx.mask = ALL                                    # the hard reset's defaults
        g.hard_reset()
        assert g.systems_state == "pending"
        assert await g.apply_systems() == "ok"
    drive(g, body)
    assert rx.bodies("PAIR066") == ["PAIR066,1,0,1,0,0,0"] * 2
    assert rx.mask == GPS | GAL


def test_no_request_no_commands():
    rx = Receiver(ALL)
    g = gnss_on(rx)

    async def body():
        assert await g.apply_systems() is None
        assert await g.apply_gst() is None               # gst_on is off by default
    drive(g, body)
    assert rx.sent == []


def test_gst_on_once_and_a_refusal_is_kept():
    rx = Receiver(ALL)
    g = gnss_on(rx)
    g.gst_on = True

    async def body():
        assert await g.apply_gst() == 0
        assert await g.apply_gst() is None
        g.hard_reset()                                   # back to the default: sent again
        assert await g.apply_gst() == 0
    drive(g, body)
    assert rx.bodies("PAIR062") == ["PAIR062,8,1"] * 2 and g.gst_rate == 1
    rx = Receiver(ALL, refuse=3)
    g = gnss_on(rx)
    g.gst_on = True

    async def body2():
        for _ in range(4):
            await g.apply_gst()
    drive(g, body2)
    assert rx.bodies("PAIR062") == ["PAIR062,8,1"] and g.gst_result == 3 and g.gst_rate is None


def test_run_reads_and_sets_after_the_baud_lock():
    rx = Receiver(ALL)
    g = G.Gnss(rx.stream, None, clock=ManualClock(ticks=0))
    g.sys_settle_ms = 0
    g.gsv_slow = 0
    g.gst_on = True
    g.request_systems(GPS | GAL | BDS | QZS)

    async def main():
        t = asyncio.create_task(g.run())
        await asyncio.sleep(0.05)
        assert rx.sent == []
        rx.stream.feed(nmea("GNGGA,,,,,,0,00,99.9,,M,,M,,"))
        for _ in range(200):
            await asyncio.sleep(0.02)
            if g.systems_state == "ok" and g.gst_rate == 1:
                break
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass
    asyncio.run(main())
    assert rx.sent == ["PAIR067", "PAIR066,1,0,1,1,1,0", "PAIR067", "PAIR062,8,1"]


# ---- fix time and GST fields ---------------------------------------------------------

def test_fix_age_and_gst_ellipse():
    import test_gnss_helpers as H
    r = H.Rig(fix_delay_s=10.0)
    r.step(5)
    held, s = r.dev.fix_age_s()
    assert not held and s is None
    r.step(20)
    held, s = r.dev.fix_age_s()
    assert held and 8 <= s <= 15
    assert r.dev.acc_method == "GST" and r.dev.gst_fresh()
    assert r.dev.gst_smaj >= r.dev.gst_smin > 0 and 0 <= r.dev.gst_orient < 180
    r.emu.loss = True
    r.step(3)
    held, s = r.dev.fix_age_s()
    assert not held and 1.5 <= s <= 3.5 and r.dev.fix_type == G.FIX_NONE
    r.emu.loss = False
    r.step(5)
    held, s = r.dev.fix_age_s()
    assert held and s < 5


# ---- the emulator ------------------------------------------------------------------------

def emu_rig():
    import test_gnss_helpers as H
    out = []

    class Wire:
        def put(self, data, baud):
            out.append(data.decode().strip())
    r = H.Rig(fix_delay_s=5.0)
    r.emu.wire = Wire()
    return r, out


def test_emulator_search_sets_and_queries():
    from sim import gnss_emu as E
    r, out = emu_rig()
    r.step(12)
    n0 = r.emu.last["sats_view"]
    talkers = {ln[1:3] for ln in r.lines if ln[3:6] == "GSV"}
    assert talkers >= {"GP", "GL", "GA", "GB"}

    def cmd(body):
        out.clear()
        r.emu.from_esp(nmea(body))
        return [ln.split("*")[0][1:] for ln in out]
    assert cmd("PAIR067") == ["PAIR001,067,0", "PAIR067,1,1,1,1,1,0"]
    assert cmd("PAIR066,1,1,0,0,0,0") == ["PAIR001,066,4"]          # not a set it takes
    assert cmd("PAIR066,1,0,1,0,0") == ["PAIR001,066,4"]            # five fields
    assert cmd("PAIR066,1,0,1,0,0,1") == ["PAIR001,066,4"]          # reserved not 0
    assert r.emu.search_mask() == (1, 1, 1, 1, 1)
    out066 = cmd("PAIR066,1,0,1,0,0,0")                              # restarts: version line
    assert out066[:2] == ["PAIR001,066,1", "PAIR001,066,0"]
    assert len(out066) == 3 and out066[2].startswith("PAIR021,")
    assert r.emu.search_mask() == (1, 0, 1, 0, 0)
    assert cmd("PAIR067") == ["PAIR001,067,0", "PAIR067,1,0,1,0,0,0"]
    assert cmd("PAIR063,8") == ["PAIR001,063,0", "PAIR063,8,1"]
    r.step(1)
    assert {ln[1:3] for ln in r.lines if ln[3:6] == "GSV"} == {"GP", "GA"}
    assert all(s["sys"] in ("GPS", "Galileo") for s in r.dev.sky.snapshot() if s["age"] == 0)
    assert r.emu.last["sats_view"] < n0
    r.emu.power(2)                                                    # nRF hard reset
    assert r.emu.search_mask() == E.SEARCH_DEFAULT
    assert r.emu.rates[E.NMEA_GST] == 1                               # gst=True default
    r2 = emu_rig()[0]
    assert r2.emu.search_sets == E.SEARCH_SETS


def test_emulator_and_driver_end_to_end():
    """Gnss.apply_systems over a wire to the emulator: the sky follows."""
    import test_gnss_helpers as H
    r = H.Rig(fix_delay_s=5.0)
    r.step(12)
    s = ByteStream()

    class Wire:
        def put(self, data, baud):
            s.feed(data)
    r.emu.wire = Wire()
    s.on_write = lambda b: r.emu.from_esp(bytes(b))
    g = r.dev
    g.uart = s
    g.sys_settle_ms = 0
    g.request_systems(GPS | BDS | QZS)

    async def body():
        return await g.apply_systems()
    assert drive(g, body) == "ok"
    assert r.emu.search_mask() == (1, 0, 0, 1, 1)
    r.step(3)
    assert {ln[1:3] for ln in r.lines if ln[3:6] == "GSV"} == {"GP", "GB", "GQ"}


# ---- settings and the menu ----------------------------------------------------------------

def test_settings_mask_and_persistence(tmp_path):
    s = config.Settings(str(tmp_path))
    assert config.gnss_mask(s.get) == GPS | GAL | BDS          # decision 261231-200
    s.set("gnss_glonass", True)
    s.set("gnss_qzss", True)
    assert config.gnss_mask(s.get) == ALL
    s.save()
    s2 = config.Settings.load(str(tmp_path))
    assert config.gnss_mask(s2.get) == ALL
    assert s2.delta() == {"gnss_glonass": True, "gnss_qzss": True, "gnss_chosen": True}
    assert not s2.migrated
    s3 = config.Settings(None, {"gnss_beidou": "no", "gnss_galileo": 0, "gnss_chosen": True})
    assert config.gnss_mask(s3.get) == GPS | GAL | BDS          # bad values dropped


def test_resolve_keeps_to_the_sets_it_takes():
    from c706.ui.gnss_menu import resolve, sets_text
    assert resolve(ALL, G.SYS_GLONASS, False) == GPS | GAL | BDS | QZS
    assert resolve(ALL, G.SYS_GALILEO, False) == GPS | BDS | QZS          # GLONASS goes too
    assert resolve(ALL, G.SYS_BEIDOU, False) == GPS | GAL | QZS
    assert resolve(ALL, G.SYS_QZSS, False) == GPS | GLO | GAL | BDS
    assert resolve(GPS | BDS, G.SYS_BEIDOU, False) is None                # GPS alone: no
    assert resolve(GPS | GAL, G.SYS_GLONASS, True) == GPS | GLO | GAL | BDS
    assert resolve(GPS | GAL, G.SYS_BEIDOU, True) == GPS | GAL | BDS
    assert resolve(GPS | GAL | QZS, G.SYS_GLONASS, True) == ALL
    assert resolve(GPS | GLO, G.SYS_QZSS, True) == ALL                  # from a refused set
    assert sets_text() == "all, Galileo+BeiDou, Galileo, BeiDou"


def _menu_app(tmp_path):
    import test_ui_helpers as U
    app = U.make_app(tmp_path)
    rx = Receiver(ALL)
    g = gnss_on(rx)
    app.gnss = g
    return app, g, rx


def test_menu_switches_settings_and_receiver_state(tmp_path):
    from c706.ui import gnss_menu, settings
    from c706.ui.menu import TOGGLE
    app, g, rx = _menu_app(tmp_path)
    main = settings.main_menu(app)
    main.build()
    item = [it for it in main.items if it.label == "GNSS"]
    assert len(item) == 1
    m = item[0].action(app)
    assert isinstance(m, gnss_menu.GnssMenu)
    m.build()
    labels = [it.label for it in m.items]
    # Satellites (the page's drawing, decision 270101-105700-202) above the switches
    assert labels[:6] == ["Satellites", "GPS", "GLONASS", "Galileo", "BeiDou", "QZSS"]
    assert m.items[0].sep
    assert m.items[1].value_text() == "Always on"
    assert all(it.enabled for it in m.items[2:6]) and all(it.kind == TOGGLE for it in m.items[2:6])
    assert labels[6] == "Receiver: Not sent yet"
    assert "Default" in labels and m.items[labels.index("Default")].sub() == "GPS, Galileo, BeiDou"
    assert config.gnss_mask(app.settings.get) == GPS | GAL | BDS      # the default
    # QZSS on, then GLONASS on and Galileo off: GLONASS goes with it
    m.items[5].put(True)
    m.items[2].put(True)
    assert config.gnss_mask(app.settings.get) == ALL
    m.items[3].put(False)
    assert config.gnss_mask(app.settings.get) == GPS | BDS | QZS
    assert g.systems_want == GPS | BDS | QZS and g.systems_state == "pending"
    reloaded = config.Settings.load(app.root)
    assert config.gnss_mask(reloaded.get) == GPS | BDS | QZS
    m.build()
    by = {it.label: it for it in m.items}
    assert not by["BeiDou"].enabled          # the last of Galileo and BeiDou
    assert by["Galileo"].enabled and by["GLONASS"].enabled
    assert by["Receiver: Setting"].sub() == "In use: not reported"

    async def body():
        return await g.apply_systems()
    assert drive(g, body) == "ok"
    assert m.signature() == ("ok", GPS | BDS | QZS, 0)
    m.build()
    rows = [it for it in m.items if it.label.startswith("Receiver")]
    assert rows[0].label == "Receiver: Set and read back"
    assert rows[0].sub() == "In use: GPS, BeiDou, QZSS"
    # GLONASS on again: Galileo comes back with it
    by = {it.label: it for it in m.items}
    by["GLONASS"].put(True)
    assert config.gnss_mask(app.settings.get) == ALL
    # a refused set (a hand-edited settings file) is shown as refused
    app.settings.set("gnss_galileo", False)
    app.settings.set("gnss_beidou", False)
    app.apply_gnss_systems()
    assert drive(g, body) == "refused"
    assert gnss_menu.state_text(g) == "Refused this set (result 4)"
    assert gnss_menu.state_text(None) == "No GNSS receiver"


def test_set_setting_applies_to_the_receiver(tmp_path):
    app, g, rx = _menu_app(tmp_path)
    app.set_setting("gnss_qzss", True)
    assert g.systems_want == GPS | GAL | BDS | QZS
    app.set_setting("gnss_power", "normal")          # not a constellation key
    assert g.systems_want == GPS | GAL | BDS | QZS
    app.gnss = None
    app.set_setting("gnss_qzss", False)              # no receiver: nothing breaks


def test_simulator_applies_the_settings(tmp_path):
    """The app in the simulator: GST asked for, the settings' set read back
    from the emulated receiver at boot, a menu change applied at once."""
    from sim.testing import flat_tape, run_virtual
    from sim.world import Simulator
    res = {}

    async def body(clock):
        s = Simulator(flat_tape(), clock, workdir=str(tmp_path), gnss_parked=False,
                      gnss_fix_delay_s=1.0)
        s.start()
        await asyncio.sleep(8.0)
        app = s.hal.app
        g = app.gnss
        res["boot"] = (g.systems_state, g.systems, g.gst_rate, g.gst_on, s.gnss.search_mask())
        app.set_setting("gnss_qzss", True)
        await asyncio.sleep(12.0)
        res["after"] = (g.systems_state, g.systems, s.gnss.search_mask())
        await s.shutdown()

    run_virtual(body)
    # the emulated receiver starts with every system; the default set is sent
    assert res["boot"] == ("ok", GPS | GAL | BDS, 1, True, (1, 0, 1, 1, 0))
    assert res["after"] == ("ok", GPS | GAL | BDS | QZS, (1, 0, 1, 1, 1))


@pytest.mark.parametrize("key", [k for k, _ in config.GNSS_SYS_KEYS])
def test_constellation_keys_are_settings(key):
    # decision 261231-200: GPS + Galileo + BeiDou by default
    assert config.SETTINGS_DEFAULTS[key] is (key in ("gnss_galileo", "gnss_beidou"))
    assert config.GNSS_OLD_DEFAULTS[key] is True
