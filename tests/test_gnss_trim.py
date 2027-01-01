# SPDX-License-Identifier: GPL-3.0-or-later
"""NMEA output trim, the GSV rate with nothing on screen, the output check
(watchdog) and its rate limit, and the self-test rig's full output
(decisions 261231-155600-198 and -199). Against a scripted receiver, the
driver fed sentences by hand, and the emulator in the simulator."""

import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (os.path.join(ROOT, "src"), os.path.join(ROOT, "tests"), ROOT):
    if p not in sys.path:
        sys.path.insert(0, p)

from c706.compat import ManualClock  # noqa: E402
from c706.devices import gnss as G  # noqa: E402
from c706.devices import gnss_aid  # noqa: E402
from test_gnss_systems import ALL, BDS, GAL, GPS, Receiver, drive, gnss_on  # noqa: E402

TOD = [100000]


def nmea(body):
    return gnss_aid.pair_frame(body)


def epoch(g, fix=True, gsv=False, gst=False, extra=(), clock=None, talkers=("GP",)):
    """One navigation epoch as the receiver prints it (a new RMC time)."""
    if clock is not None:
        clock.advance(1000)
    TOD[0] += 1
    t = TOD[0]
    if fix:
        g.feed(nmea("GNRMC,%06d.000,A,5240.0500,N,00041.7960,W,0.1,0.0,311226,,,A,V" % t))
        g.feed(nmea("GNGGA,%06d.000,5240.0500,N,00041.7960,W,1,12,0.9,110.0,M,47.0,M,," % t))
    else:
        g.feed(nmea("GNRMC,%06d.000,V,,,,,,,311226,,,N,V" % t))
    for body in extra:
        g.feed(nmea(body))
    if gsv:
        for tk in talkers:
            g.feed(nmea("%sGSV,1,1,01,05,40,100,35,1" % tk))
    if gst:
        g.feed(nmea("GNGST,%06d.000,5.5,17.0,12.5,161.9,16.6,13.0,23.4" % t))


def watched(**kw):
    """A driver in the state the app reaches after its configuration was
    acknowledged: GLL, VTG, ZDA off, GSV at 0, GST on, GPS + Galileo + BeiDou."""
    clock = ManualClock(ticks=0)
    g = G.Gnss(None, None, clock=clock)
    logs = []
    g.log = logs.append
    g.feed(nmea("GNGGA,,,,,,0,00,99.9,,M,,M,,"))          # baud known
    g.trim = True
    g.gsv_idle = 0
    g.gst_on = True
    for t in G.TRIM_TYPES:
        g.trim_rates[t] = 0
    g.gsv_rate = kw.get("gsv_rate", 0)
    g.gst_rate = 1
    g.systems_want = GPS | GAL | BDS
    g.systems = GPS | GAL | BDS
    g.systems_state = "ok"
    g._gsv_ep = g._ep
    g._cmd_ms = 0
    clock.advance(G.GUARD_GRACE_MS + 1000)                 # past the grace
    return g, clock, logs


# ---- trim and rates against a scripted receiver ------------------------------------------

def test_trim_turns_gll_vtg_zda_off_once():
    rx = Receiver(ALL)
    g = gnss_on(rx)
    logs = []
    g.log = logs.append
    g.trim = True

    async def body():
        assert await g.apply_trim() == 0
        assert await g.apply_trim() is None                 # all acknowledged: nothing sent
    drive(g, body)
    assert rx.bodies("PAIR062") == ["PAIR062,1,0", "PAIR062,5,0", "PAIR062,6,0"]
    assert g.trimmed() and logs == ["gnss: GLL, VTG, ZDA off"]


def test_trim_off_by_default_and_a_refusal_is_kept():
    rx = Receiver(ALL, refuse=3)
    g = gnss_on(rx)

    async def body():
        assert await g.apply_trim() is None                 # trim is off by default
        g.trim = True
        assert await g.apply_trim() == 3
        assert await g.apply_trim() is None
    drive(g, body)
    assert rx.bodies("PAIR062") == ["PAIR062,1,0", "PAIR062,5,0", "PAIR062,6,0"]
    assert not g.trimmed()


def test_trim_gives_up_after_three_silent_tries():
    from test_gnss_systems import short_timeouts
    rx = Receiver(ALL, silent=True)
    g = gnss_on(rx)
    g.trim = True
    short_timeouts(g)

    async def body():
        for _ in range(5):
            await g.apply_trim()
    drive(g, body)
    assert len(rx.bodies("PAIR062,1,0")) == G.RATE_TRIES


def test_gsv_off_with_nothing_shown_every_fifth_for_the_count():
    from c706.telemetry.store import Telemetry
    rx = Receiver(ALL)
    clock = ManualClock(ticks=0)
    tel = Telemetry(clock)
    g = G.Gnss(rx.stream, tel, clock=clock)
    g.feed(nmea("GNGGA,,,,,,0,00,99.9,,M,,M,,"))
    g.feed(nmea("GPGSV,1,1,03,05,40,100,35,1"))
    assert g.sats_view == 3 and tel.get("sats_view") == 3
    assert g.gsv_rate_wanted() == G.GSV_SLOW                # gsv_idle None: as before
    g.gsv_idle = 0
    assert g.gsv_rate_wanted() == 0

    async def body():
        assert await g.apply_gsv_rate() == 0
        assert g.gsv_rate == 0
        # no count rather than an old one
        assert g.sats_view == 0 and tel.get("sats_view") is None
        g.want_view()                                       # the IN VIEW field is on screen
        assert g.gsv_rate_wanted() == G.GSV_SLOW
        assert await g.apply_gsv_rate() == 0
        g.want_sky()                                        # a sky view wins
        assert g.gsv_rate_wanted() == 1
        assert await g.apply_gsv_rate() == 0
        clock.advance(G.SKY_HOLD_MS)
        assert g.gsv_rate_wanted() == 0
    drive(g, body)
    assert rx.bodies("PAIR062") == ["PAIR062,3,0", "PAIR062,3,5", "PAIR062,3,1"]


def test_in_view_field_tells_the_driver():
    from c706.telemetry import sources
    from c706.telemetry.store import Telemetry
    clock = ManualClock(ticks=0)
    g = G.Gnss(None, None, clock=clock)
    g.gsv_slow = 5
    g.gsv_idle = 0
    old = sources.ON_READ.get("sats_view")
    sources.ON_READ["sats_view"] = g.want_view
    try:
        assert g.gsv_rate_wanted() == 0
        sources.SOURCES["sats_view"].read(Telemetry(clock), None)
        assert g.gsv_rate_wanted() == 5
        sources.SOURCES["sats"].read(Telemetry(clock), None)   # other fields: nothing
    finally:
        if old is None:
            del sources.ON_READ["sats_view"]
        else:
            sources.ON_READ["sats_view"] = old


def test_rig_asks_for_the_receivers_full_output():
    rx = Receiver(ALL)
    g = gnss_on(rx)
    g.gsv_slow = 1
    g.output_defaults = True

    async def body():
        assert await g.apply_defaults() == 0
        assert await g.apply_defaults() is None
        assert await g.apply_gsv_rate() is None             # GSV every fix is the default
    drive(g, body)
    assert rx.bodies("PAIR062") == ["PAIR062,-1,0"]
    assert g.gsv_rate == 1 and g.gst_rate == 0 and g.trim_rates == {1: 1, 5: 1, 6: 1}


def test_rig_sets_the_defaults_flag():
    import inspect
    from c706.diag import core
    src = inspect.getsource(core)
    assert "output_defaults = True" in src and "gsv_slow = 1" in src


# ---- the output check: evidence ------------------------------------------------------------

def test_a_trimmed_sentence_coming_back_is_corrected():
    g, clock, logs = watched()
    epoch(g, clock=clock)
    assert g._why == 0
    epoch(g, clock=clock, extra=("GNGLL,5240.0500,N,00041.7960,W,100001.000,A,A",
                                 "GNZDA,100001.000,31,12,2026,,"))
    assert g._why == G.WHY_TRIM
    assert g.guard_reasons() == "GLL, ZDA on"
    assert g.guard_step() is True
    assert g.corrections == 1 and g.trim_rates == {} and g.gsv_rate is None
    assert g.gst_rate is None and g.systems_state == "pending"
    assert logs[-1] == ("gnss: receiver output differs (GLL, ZDA on): configuration sent "
                        "again (1 in the last hour)")
    assert g.guard_step() is False                          # evidence used up


def test_vtg_still_parsed_and_watched():
    g, clock, logs = watched()
    g.feed(nmea("GNVTG,123.4,T,,M,10.0,N,18.0,K,A"))
    assert g._why == G.WHY_TRIM and g.course == 123.4


def test_nothing_is_held_against_the_receiver_in_the_grace():
    g, clock, logs = watched()
    g._cmd_ms = clock.ticks_ms()                              # a command just went out
    epoch(g, clock=clock, gsv=True, extra=("GNGLL,,,,,100001.000,V,N",))
    epoch(g, clock=clock, gsv=True)
    assert g._why == 0
    g.parked = True
    clock.advance(G.GUARD_GRACE_MS)
    epoch(g, clock=clock, gsv=True, extra=("GNGLL,,,,,100001.000,V,N",))
    assert g._why == 0                                       # parked: not watched
    g.guard = False
    g.parked = False
    epoch(g, clock=clock, gsv=True, extra=("GNGLL,,,,,100001.000,V,N",))
    assert g._why == 0                                       # switched off


def test_gsv_when_it_should_be_off_or_slow():
    g, clock, logs = watched(gsv_rate=0)
    epoch(g, clock=clock, gsv=True)
    assert g._why == 0                                       # one is not enough
    epoch(g, clock=clock, gsv=True)
    assert g._why == G.WHY_GSV_FAST
    # at every fifth fix: on time is fine, every fix is not
    g, clock, logs = watched(gsv_rate=5)
    for k in range(30):
        epoch(g, clock=clock, gsv=k % 5 == 0, gst=True)
    assert g._why == 0
    for _ in range(3):
        epoch(g, clock=clock, gsv=True, gst=True)
    assert g._why == G.WHY_GSV_FAST and g.guard_reasons() == "GSV too often"


def test_gsv_missing_or_too_rare():
    g, clock, logs = watched(gsv_rate=5)
    epoch(g, clock=clock, gsv=True, gst=True)
    for _ in range(G.GSV_MISS_TIMES * 5 + 2):
        epoch(g, clock=clock, gst=True)
    assert g._why == 0
    epoch(g, clock=clock, gst=True)
    assert g._why == G.WHY_GSV_SLOW
    # a sky view wants every fix; the receiver sends every fifth
    g, clock, logs = watched(gsv_rate=1)
    for k in range(12):
        epoch(g, clock=clock, gsv=k % 5 == 0, gst=True)
    assert g._why == G.WHY_GSV_SLOW


def test_gst_missing_only_counts_with_a_fix():
    g, clock, logs = watched()
    for _ in range(20):
        epoch(g, clock=clock, fix=False)
    assert g._why == 0                                       # no fix: GST may not come
    for _ in range(10):
        epoch(g, clock=clock, gst=True)
    assert g._why == 0
    for _ in range(G.GST_MISS_EPOCHS + 1):
        epoch(g, clock=clock)
    assert g._why == G.WHY_GST


def test_a_constellation_that_is_off():
    g, clock, logs = watched(gsv_rate=1)
    epoch(g, clock=clock, gsv=True, gst=True, talkers=("GP", "GA", "GB"))
    assert g._why == 0
    epoch(g, clock=clock, gsv=True, gst=True, talkers=("GP", "GL"))
    assert g._why == G.WHY_SYS
    # in GSA too (GSV off): a GLONASS satellite used in the fix
    g, clock, logs = watched()
    epoch(g, clock=clock, extra=("GNGSA,A,3,05,12,,,,,,,,,,,1.5,0.9,1.2,1",))
    assert g._why == 0
    epoch(g, clock=clock, extra=("GNGSA,A,3,70,71,,,,,,,,,,,1.5,0.9,1.2,2",))
    assert g._why == G.WHY_SYS
    # not checked before the set was read back
    g, clock, logs = watched(gsv_rate=1)
    g.systems_state = "pending"
    epoch(g, clock=clock, gsv=True, talkers=("GL",))
    epoch(g, clock=clock, gsv=True, talkers=("GL",))
    assert g._why == 0


def test_restart_banner_but_not_our_own():
    g, clock, logs = watched()
    g._own_restart_ms = clock.ticks_ms()
    g.feed(nmea("PAIR021,AG3335M_V3.1.3.AG3335_20241105,S,N,x,1,1,0,,,x,1,x,1,,"))
    assert g._why == 0                                       # after our $PAIR066
    clock.advance(G.OWN_RESTART_MS)
    g.feed(nmea("PAIR021,AG3335M_V3.1.3.AG3335_20241105,S,N,x,1,1,0,,,x,1,x,1,,"))
    assert g._why == G.WHY_RESTART
    assert g.guard_reasons() == "restart banner"
    # before the first command (the receiver waking at boot): not evidence
    g2, clock2, _ = watched()
    g2._cmd_ms = None
    g2.feed(nmea("PAIR021,AG3335M_V3.1.3.AG3335_20241105,S,N,x,1,1,0,,,x,1,x,1,,"))
    assert g2._why == 0


# ---- the output check: rate limit -------------------------------------------------------------

def test_corrections_back_off_and_stop_at_the_cap():
    g, clock, logs = watched()
    gll = "GNGLL,,,,,100001.000,V,N"
    times = []
    t_first = None
    for _ in range(G.GUARD_WINDOW_MS // 1000 + 600):        # a receiver that ignores us
        clock.advance(1000)
        if g._cmd_ms is not None and not g._quiet(clock.ticks_ms()):
            for t in G.TRIM_TYPES:                          # it acked the trim again
                g.trim_rates[t] = 0
        g.feed(nmea(gll))
        if g.guard_step():
            times.append(clock.ticks_ms())
            if t_first is None:
                t_first = times[0]
    # within the first hour: GUARD_CAP corrections with growing waits between them
    first_hour = [t for t in times if t - t_first < G.GUARD_WINDOW_MS]
    assert len(first_hour) == G.GUARD_CAP
    gaps = [b - a for a, b in zip(first_hour, first_hour[1:])]
    assert gaps == sorted(gaps)
    for n, gap in enumerate(gaps, start=1):
        assert G.GUARD_GAP_MS[n] <= gap <= G.GUARD_GAP_MS[n] + G.GUARD_GRACE_MS + 2000
    # one log line per correction, one when the cap was reached
    fixed = [ln for ln in logs if "configuration sent again" in ln]
    capped = [ln for ln in logs if "corrections in the last hour" in ln]
    assert len(fixed) == len(times) and len(capped) >= 1
    assert "6 corrections in the last hour" in capped[0]
    assert g.guard_capped > 0
    # an hour after the first one it may correct again
    assert len(times) > G.GUARD_CAP
    assert times[G.GUARD_CAP] - t_first >= G.GUARD_WINDOW_MS


def test_evidence_waits_for_the_gap_and_is_not_lost():
    g, clock, logs = watched()
    g.feed(nmea("GNGLL,,,,,100001.000,V,N"))
    assert g.guard_step()
    for t in G.TRIM_TYPES:
        g.trim_rates[t] = 0
    clock.advance(G.GUARD_GRACE_MS + 100)
    g.feed(nmea("GNGLL,,,,,100001.000,V,N"))
    assert not g.guard_step()                               # 10 s not over yet
    assert g._why == G.WHY_TRIM
    clock.advance(G.GUARD_GAP_MS[1])
    assert g.guard_step() and g.corrections == 2


# ---- the app in the simulator ------------------------------------------------------------------

def _sentences(lines):
    out = set()
    for ln in lines:
        if ln.startswith("$") and len(ln) > 6:
            out.add(ln[3:6])
    return out


def test_simulator_trim_restart_and_correction(tmp_path):
    """The app in the simulator: GLL, VTG, ZDA and GSV gone from the
    emulated receiver's output; a receiver restart to its defaults is put
    right within seconds, with one log line; a constellation change (our own
    restart) is not counted as a correction."""
    from sim.testing import flat_tape, run_virtual
    from sim.world import Simulator
    from sim import gnss_emu as E
    res = {}

    async def body(clock):
        s = Simulator(flat_tape(), clock, workdir=str(tmp_path), gnss_parked=False,
                      gnss_fix_delay_s=1.0)
        s.start()
        await asyncio.sleep(10.0)
        app = s.hal.app
        g = app.gnss
        emu = s.gnss
        lines = []
        orig = emu._send

        def send(text):
            lines.append(text)
            orig(text)
        emu._send = send
        await asyncio.sleep(3.0)
        res["boot"] = (dict(emu.rates), g.trimmed(), g.gsv_rate, g.gst_rate,
                       g.systems_state, _sentences(lines), g.corrections)
        emu.reboot()                                        # back to its defaults
        await asyncio.sleep(12.0)
        lines.clear()
        await asyncio.sleep(3.0)
        res["after"] = (dict(emu.rates), emu.search_mask(), g.corrections,
                        _sentences(lines), [ln for ln in s.logs if "configuration sent" in ln])
        app.set_setting("gnss_qzss", True)                  # our own restart
        await asyncio.sleep(15.0)
        res["own"] = (g.corrections, emu.search_mask(), g.systems_state)
        await s.shutdown()

    run_virtual(body)
    rates, trimmed, gsv, gst, state, seen, n = res["boot"]
    assert trimmed and gsv == 0 and gst == 1 and state == "ok" and n == 0
    assert rates[E.NMEA_GLL] == rates[E.NMEA_VTG] == rates[E.NMEA_ZDA] == rates[E.NMEA_GSV] == 0
    assert not seen & {"GLL", "VTG", "ZDA", "GSV"}
    assert {"RMC", "GGA", "GSA", "GST", "RLM"} <= seen
    rates, mask, n, seen, lines = res["after"]
    assert rates[E.NMEA_GLL] == rates[E.NMEA_VTG] == rates[E.NMEA_ZDA] == rates[E.NMEA_GSV] == 0
    assert rates[E.NMEA_GST] == 1
    assert mask == (1, 0, 1, 1, 0)                          # the default set again
    assert n == 1 and len(lines) == 1 and "restart banner" in lines[0]
    assert not seen & {"GLL", "VTG", "ZDA", "GSV"}
    assert res["own"] == (1, (1, 0, 1, 1, 1), "ok")


def test_emulator_rate_commands():
    import test_gnss_helpers as H
    from sim import gnss_emu as E
    out = []

    class Wire:
        def put(self, data, baud):
            out.append(data.decode().strip())
    r = H.Rig(fix_delay_s=2.0)
    r.emu.wire = Wire()

    def cmd(body):
        out.clear()
        r.emu.from_esp(nmea(body))
        return [ln.split("*")[0][1:] for ln in out]
    r.step(5)
    assert {"GLL", "VTG", "ZDA", "RLM"} <= _sentences(r.lines)
    for t in (1, 5, 6, 3):
        assert cmd("PAIR062,%d,0" % t) == ["PAIR001,062,0"]
    assert cmd("PAIR062,11,0") == ["PAIR001,062,4"]
    assert cmd("PAIR062,1,21") == ["PAIR001,062,4"]
    assert cmd("PAIR063,11") == ["PAIR001,063,4"]
    r.step(6)
    assert not _sentences(r.lines) & {"GLL", "VTG", "ZDA", "GSV"}
    assert "RLM" in _sentences(r.lines)                     # cannot be turned off
    q = cmd("PAIR063,-1")
    assert q[0] == "PAIR001,063,0" and len(q) == 1 + E.NMEA_TYPES
    assert "PAIR063,1,0" in q and "PAIR063,7,0" in q
    assert cmd("PAIR062,-1,0") == ["PAIR001,062,0"]
    assert r.emu.rates[E.NMEA_GLL] == 1 and r.emu.rates[E.NMEA_GSV] == 1
    assert r.emu.rates[E.NMEA_GST] == 0                     # the receiver's default
    cmd("PAIR062,1,0")
    out.clear()
    r.emu.reboot()
    assert out and out[0].startswith("$PAIR021,") and r.emu.rates[E.NMEA_GLL] == 1
    r.emu.ignore_rates = True
    assert cmd("PAIR062,1,0") == ["PAIR001,062,0"] and r.emu.rates[E.NMEA_GLL] == 1
