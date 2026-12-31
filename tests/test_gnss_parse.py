# SPDX-License-Identifier: GPL-3.0-or-later
"""GNSS sky table: GSV groups (multi-message, multi-band, talkers, legacy PRN
ranges), malformed and partial sentences, ageing, GSA used flags, GST and
HDOP accuracy, fix types, TTFF, a full table and allocation."""

import test_gnss_helpers as H
from test_gnss_helpers import nmea

from c706.compat import ManualClock
from c706.devices import gnss as G
from c706.hal.base import ByteStream
from c706.telemetry.store import Telemetry


def mk():
    c = ManualClock(ticks=0)
    tel = Telemetry(c)
    g = G.Gnss(ByteStream(), tel, clock=c)
    return c, tel, g


def feed(g, *bodies):
    for b in bodies:
        g.feed(nmea(b))


def sat(g, sys, prn):
    i = g.sky.find(sys, prn)
    assert i >= 0, (sys, prn)
    return i


def epoch(g, c, t, *bodies):
    """One epoch: RMC + GGA at time t, then the bodies."""
    c.advance(1000)
    feed(g, "GNRMC,%s,A,5130.0000,N,00007.0000,W,3.0,270.0,170926,,,A" % t,
         "GNGGA,%s,5130.0000,N,00007.0000,W,1,09,1.20,35.6,M,47.0,M,," % t, *bodies)


GPS_L1 = ("GPGSV,3,1,10,01,40,083,46,02,15,225,40,03,10,300,,04,67,276,44,1",
          "GPGSV,3,2,10,05,40,083,30,06,15,225,22,07,10,300,18,08,67,276,44,1",
          "GPGSV,3,3,10,09,05,010,12,10,80,190,49,1")
GPS_L5 = ("GPGSV,1,1,03,01,40,083,43,04,67,276,41,10,80,190,47,8",)


def test_multi_message_group_and_l1_l5():
    c, tel, g = mk()
    feed(g, *GPS_L1)
    feed(g, *GPS_L5)
    sky = g.sky
    assert sky.n == 10 and sky.multiband
    i = sat(g, G.SYS_GPS, 1)
    assert (sky.el[i], sky.az[i], sky.snr[2 * i], sky.snr[2 * i + 1]) == (40, 83, 46, 43)
    i = sat(g, G.SYS_GPS, 3)
    assert sky.snr[2 * i] == 0 and sky.bands[i] == 1          # listed, not tracked
    assert sky.snr[2 * sat(g, G.SYS_GPS, 2) + 1] == 0          # no L5 on PRN 2
    assert tel.get("sats_view") == 10                          # L5 group not added on top
    assert sky.count_tracked() == 9
    snap = sky.snapshot()
    assert [d["prn"] for d in snap] == list(range(1, 11))
    assert snap[0] == {"sys": "GPS", "letter": "G", "prn": 1, "el": 40, "az": 83,
                       "snr": [46, 43], "used": False, "age": 0}


def test_talkers_signal_ids_and_prn_ranges():
    c, tel, g = mk()
    feed(g,
         "GLGSV,1,1,02,65,20,100,30,88,30,110,31,1",          # GLONASS 65-96 -> 1, 24
         "GLGSV,1,1,01,72,20,100,30,3",                       # G2: other band, not kept
         "GAGSV,1,1,02,11,20,100,33,305,25,30,34,7",          # E1, legacy 305 -> 5
         "GAGSV,1,1,01,11,20,100,36,1",                       # E5a
         "GBGSV,1,1,03,19,20,100,35,203,40,40,36,410,45,45,37,1",   # B1I, 203 -> 3, 410 -> 10
         "GBGSV,1,1,01,19,20,100,38,5",                       # B2a
         "GQGSV,1,1,02,01,30,120,40,194,20,130,41,1",         # QZSS 1, legacy 194 -> 2
         "GIGSV,1,1,01,03,60,140,39,1",                       # NavIC L5
         "GPGSV,1,1,02,46,30,200,38,131,25,150,37,1",         # SBAS 46 -> 133, 131
         "GNGSV,1,1,04,05,10,10,20,70,11,11,21,301,12,12,22,201,13,13,23")
    sky = g.sky
    assert sky.snr[2 * sat(g, G.SYS_GLONASS, 1)] == 30
    assert sky.snr[2 * sat(g, G.SYS_GLONASS, 24)] == 31
    i8 = sat(g, G.SYS_GLONASS, 8)
    assert sky.snr[2 * i8] == 0 and sky.snr[2 * i8 + 1] == 0 and sky.bands[i8] == 0
    i = sat(g, G.SYS_GALILEO, 11)
    assert sky.snr[2 * i] == 33 and sky.snr[2 * i + 1] == 36
    assert sky.snr[2 * sat(g, G.SYS_GALILEO, 5)] == 34
    i = sat(g, G.SYS_BEIDOU, 19)
    assert sky.snr[2 * i] == 35 and sky.snr[2 * i + 1] == 38
    sat(g, G.SYS_BEIDOU, 3)
    sat(g, G.SYS_BEIDOU, 10)
    sat(g, G.SYS_QZSS, 1)
    sat(g, G.SYS_QZSS, 2)
    i = sat(g, G.SYS_NAVIC, 3)
    assert sky.snr[2 * i + 1] == 39 and sky.snr[2 * i] == 0
    sat(g, G.SYS_SBAS, 133)
    sat(g, G.SYS_SBAS, 131)
    for s, p in ((G.SYS_GPS, 5), (G.SYS_GLONASS, 6), (G.SYS_GALILEO, 1), (G.SYS_BEIDOU, 1)):
        sat(g, s, p)                                          # GN talker: by PRN range
    assert sky.bad == 0
    assert G.norm_prn(G.SYS_GALILEO, 40) == -1 and G.norm_prn(G.SYS_QZSS, 11) == -1
    assert G.norm_prn(0, 500) == -1 and G.norm_prn(G.SYS_GPS, 0) == -1
    assert G.band_of(G.SYS_GPS, 8) == 1 and G.band_of(G.SYS_GPS, 5) == -1
    assert G.band_of(G.SYS_GALILEO, 7) == 0 and G.band_of(G.SYS_BEIDOU, 0xB) == -1


def test_malformed_and_partial_sentences():
    c, tel, g = mk()
    feed(g,
         "GPGSV,2,3,08,01,40,083,46",                         # message 3 of 2
         "GPGSV,0,0,08,01,40,083,46",                         # zero counts
         "GPGSV,x,1,08,01,40,083,46",                         # not a number
         "GPGSV,1,1,02,01,40,083,46,Q",                       # non-hex signal id
         "GPGSV,17,1,02,01,40,083,46,1",                      # more than 16 messages
         "GPGSV,1,1",                                         # header only
         )
    assert g.sky.n == 0
    # one message per group of a multi-message set, so no cycle starts between them
    feed(g,
         "GPGSV,5,1,15,02,95,083,46,03,40,400,30,04,40,100,120",  # bad el / az / C/N0
         "GPGSV,5,2,15,05,40,083,46,06,30",                   # truncated second group
         "GPGSV,5,3,15,07,40,083,46,,,,,,,,,,,,,1",           # empty padding groups
         "GPGSV,5,4,15,99,40,083,46",                         # PRN out of range for GP
         "GPGSV,5,5,15,08,-5,083,00")                         # negative el, C/N0 00
    sky = g.sky
    i = sat(g, G.SYS_GPS, 2)
    assert sky.el[i] == G.NO_EL and sky.snr[2 * i] == 46
    i = sat(g, G.SYS_GPS, 3)
    assert sky.az[i] == G.NO_AZ and sky.el[i] == 40
    assert sky.snr[2 * sat(g, G.SYS_GPS, 4)] == 0
    sat(g, G.SYS_GPS, 5)
    assert sky.find(G.SYS_GPS, 6) < 0
    sat(g, G.SYS_GPS, 7)
    i = sat(g, G.SYS_GPS, 8)
    assert sky.el[i] == G.NO_EL and sky.snr[2 * i] == 0
    assert sky.bad == 1 and sky.n == 6
    # broken framing: no checksum, bad checksum, split across feeds
    g.feed(b"$GPGSV,1,1,01,09,40,083,46,1\r\n")
    bad = bytearray(nmea("GPGSV,1,1,01,10,40,083,46,1"))
    bad[12] ^= 1
    g.feed(bytes(bad))
    good = nmea("GPGSV,1,1,01,11,40,083,46,1")
    g.feed(good[:9])
    g.feed(good[9:])
    assert sky.find(G.SYS_GPS, 9) < 0 and sky.find(G.SYS_GPS, 10) < 0
    sat(g, G.SYS_GPS, 11)
    # GSA / GST / GGA with junk do not raise
    feed(g, "GNGSA,A,3,xx,,,,,,,,,,,,,,,", "GNGST,1,2", "GNGGA,,,,,,,,,,,,,,", "GNGSA")


def test_ageing_per_cycle_and_per_band():
    c, tel, g = mk()
    epoch(g, c, "100000.00", *(GPS_L1 + GPS_L5))
    sky = g.sky
    assert sky.n == 10
    # next epoch: PRN 9 gone, PRN 4 lost L5
    l1 = ("GPGSV,3,1,09,01,40,083,46,02,15,225,40,03,10,300,,04,67,276,44,1",
          "GPGSV,3,2,09,05,40,083,30,06,15,225,22,07,10,300,18,08,67,276,44,1",
          "GPGSV,3,3,09,10,80,190,49,1")
    l5 = ("GPGSV,1,1,02,01,40,083,43,10,80,190,47,8",)
    epoch(g, c, "100001.00", *(l1 + l5))
    assert sky.n == 10                         # PRN 9 was listed last cycle: kept for now
    i4 = sat(g, G.SYS_GPS, 4)
    assert sky.snr[2 * i4 + 1] == 41
    epoch(g, c, "100002.00", *(l1 + l5))
    assert sky.find(G.SYS_GPS, 9) < 0 and sky.n == 9
    assert sky.snr[2 * i4 + 1] == 0 and sky.snr[2 * i4] == 44 and sky.bands[i4] == 1
    assert tel.get("sats_view") == 9
    # epochs without GSV (GSV at a lower rate) do not age the table
    for t in ("100003.00", "100004.00", "100005.00"):
        epoch(g, c, t)
    assert sky.n == 9
    v = sky.version
    epoch(g, c, "100006.00", "GPGSV,1,1,01,01,40,083,46,1")
    assert sky.version > v
    epoch(g, c, "100007.00", "GPGSV,1,1,01,01,40,083,46,1")
    epoch(g, c, "100008.00", "GPGSV,1,1,01,01,40,083,46,1")
    assert sky.n == 1


def test_gsv_only_stream_ages_on_repeated_group():
    c, tel, g = mk()
    feed(g, *GPS_L1)
    feed(g, "GPGSV,1,1,01,01,40,083,46,1")
    feed(g, "GPGSV,1,1,01,01,40,083,46,1")
    feed(g, "GPGSV,1,1,01,01,40,083,46,1")
    assert g.sky.n == 1 and g.sky.cycle >= 2


def test_duplicated_sentences_change_nothing():
    rig = H.Rig(fix_delay_s=0.0).step(3)
    n = rig.dev.sky.n
    used = rig.dev.sats_used()
    for _ in range(3):
        rig.k += 1
        rig.mono.t += 1.0
        rig.clock.advance(1000)
        for ln in rig.emu.epoch_sentences(H.T0 + rig.k, rig.player.sample()):
            rig.dev.feed(ln.encode())
            rig.dev.feed(ln.encode())           # every sentence twice (replay fault "nmeadup")
    assert abs(rig.dev.sky.n - n) <= 2 and abs(rig.dev.sats_used() - used) <= 2


def test_gsa_used_flags_systems_and_continuation():
    c, tel, g = mk()
    epoch(g, c, "100000.00", *GPS_L1)
    feed(g, "GAGSV,1,1,02,11,20,100,33,12,25,30,34,7")
    epoch(g, c, "100001.00",
          "GNGSA,A,3,01,02,04,05,06,07,08,10,,,,,1.6,0.9,1.3,1",
          "GNGSA,A,3,11,12,,,,,,,,,,,1.6,0.9,1.3,3", *GPS_L1)
    sky = g.sky
    assert sky.count_used() == 10 and g.sats_used() == 10
    assert sky.used[sat(g, G.SYS_GPS, 1)] and not sky.used[sat(g, G.SYS_GPS, 3)]
    assert g.pdop == 1.6 and g.vdop == 1.3 and g.gsa_hdop == 0.9 and tel.get("pdop") == 1.6
    # next epoch: GPS list shrinks, Galileo continues over two sentences
    epoch(g, c, "100002.00",
          "GNGSA,A,3,01,02,,,,,,,,,,,1.6,0.9,1.3,1",
          "GNGSA,A,3,11,,,,,,,,,,,,1.6,0.9,1.3,3",
          "GNGSA,A,3,12,,,,,,,,,,,,1.6,0.9,1.3,3")
    assert sky.count_used() == 4
    assert sky.used[sat(g, G.SYS_GALILEO, 11)] and sky.used[sat(g, G.SYS_GALILEO, 12)]
    # legacy GN GSA without a system id: systems from PRN ranges
    epoch(g, c, "100003.00", "GNGSA,A,3,01,70,,,,,,,,,,,2.0,1.0,1.7")
    assert sky.used[sat(g, G.SYS_GPS, 1)] and sky.used[sat(g, G.SYS_GLONASS, 6)]
    assert not sky.used[sat(g, G.SYS_GPS, 2)]
    # no fix: every flag cleared
    epoch(g, c, "100004.00", "GNGSA,A,1,,,,,,,,,,,,,,,,1")
    assert sky.count_used() == 0


def test_gst_accuracy_then_hdop_fallback_and_no_fix():
    c, tel, g = mk()
    epoch(g, c, "100000.00", "GNGST,100000.00,2.0,1.5,1.0,30.0,1.2,1.6,3.0")
    epoch(g, c, "100001.00", "GNGST,100001.00,2.0,1.5,1.0,30.0,1.2,1.6,3.0")
    assert g.acc_method == "GST" and abs(g.est_acc - 2.0) < 1e-6
    assert abs(tel.get("gnss_acc") - 2.0) < 1e-6 and g.gst_alt == 3.0
    for t in ("100002.00", "100003.00", "100004.00"):
        epoch(g, c, t)
    assert g.acc_method == "HDOP" and abs(g.est_acc - 1.2 * G.UERE_M) < 1e-6
    c.advance(1000)
    feed(g, "GNRMC,100005.00,V,,,,,,,170926,,,N", "GNGGA,100005.00,,,,,0,00,99.9,,M,,M,,")
    assert g.est_acc is None and g.fix_type == G.FIX_NONE and tel.get("gnss_acc") is None


def test_fix_types():
    c, tel, g = mk()
    want = {"0": G.FIX_NONE, "1": G.FIX_3D, "2": G.FIX_DGPS, "4": G.FIX_RTK,
            "5": G.FIX_RTK_FLOAT, "6": G.FIX_DR}
    for q, code in want.items():
        c.advance(1000)
        feed(g, "GNGGA,1000%02d.00,5130.0000,N,00007.0000,W,%s,09,1.20,35.6,M,47.0,M,,"
             % (c.ticks_ms() // 1000 % 60, q))
        assert g.fix_type == code, q
        assert tel.get("fix_type") == code
    c2, tel2, g2 = mk()
    feed(g2, "GNGSA,A,2,01,02,03,,,,,,,,,,3.0,2.0,2.2,1",
         "GNRMC,100000.00,A,5130.0000,N,00007.0000,W,3.0,270.0,170926,,,A")
    assert g2.fix_type == G.FIX_2D
    assert G.fix_label(G.FIX_DGPS) == "DGPS" and G.fix_label(None) == "No fix"


def test_ttff_from_first_sentence_and_restarts():
    c, tel, g = mk()
    powered = []
    g.power = powered.append
    c.advance(5000)
    feed(g, "GNGGA,100000.00,,,,,0,00,99.9,,M,,M,,")
    assert g.ttff_s is None and g.acq_s() == 0
    c.advance(31500)
    assert g.acq_s() == 31.5
    feed(g, "GNGGA,100031.50,5130.0000,N,00007.0000,W,1,09,1.20,35.6,M,47.0,M,,")
    assert g.ttff_s == 31.5 and tel.get("ttff") == 31.5
    c.advance(10000)
    feed(g, "GNGGA,100041.50,5130.0000,N,00007.0000,W,1,09,1.20,35.6,M,47.0,M,,")
    assert g.ttff_s == 31.5                        # first fix only
    g.hard_reset()
    assert powered == [2] and g.ttff_s is None and g.sky.n == 0
    c.advance(12000)
    feed(g, "GNGGA,100053.50,5130.0000,N,00007.0000,W,1,09,1.20,35.6,M,47.0,M,,")
    assert g.ttff_s == 12.0


def test_ttff_restart_command():
    import asyncio
    c, tel, g = mk()
    feed(g, "GNGGA,100000.00,5130.0000,N,00007.0000,W,1,09,1.20,35.6,M,47.0,M,,")
    assert g.ttff_s == 0.0

    async def go():
        return await g.command("PAIR006", timeout_ms=40)
    asyncio.run(go())
    assert g.ttff_s is None and g.uart.tx.startswith(b"$PAIR006*")


def test_full_table_overflows_without_failing():
    c, tel, g = mk()
    bodies = []
    for s, talker, base in ((1, "GP", 1), (3, "GA", 1), (4, "GB", 1)):
        for k in range(8):
            f = ",".join("%02d,30,100,35" % (base + 4 * k + j) for j in range(4))
            bodies.append("%sGSV,8,%d,32,%s,1" % (talker, k + 1, f))
    feed(g, *bodies)
    assert g.sky.n == G.MAX_SV and g.sky.overflow == 96 - G.MAX_SV


def test_no_allocation_churn_in_the_table():
    import tracemalloc
    rig = H.Rig(fix_delay_s=0.0)
    rig.step(5)
    sky = rig.dev.sky
    arrays = [id(a) for a in (sky.sys, sky.prn, sky.el, sky.az, sky.snr, sky.used, sky.seen)]
    tracemalloc.start()
    rig.step(2)
    a0 = tracemalloc.get_traced_memory()[0]
    lines = [ln.encode() for ln in rig.lines]
    for _ in range(30):
        rig.clock.advance(1000)
        for ln in lines:
            rig.dev.feed(ln)
    a1 = tracemalloc.get_traced_memory()[0]
    tracemalloc.stop()
    assert [id(a) for a in (sky.sys, sky.prn, sky.el, sky.az, sky.snr, sky.used, sky.seen)] == arrays
    # CPython keeps a few freed ints in its free lists (seen in the coordinate
    # code, not the table); the MicroPython heap is measured in test_gnss_mpy.py
    assert a1 - a0 < 8192, a1 - a0


def test_snapshot_api():
    rig = H.scenario("good")
    s = rig.dev.snapshot()
    for k in ("fix", "fix_label", "quality", "sats_used", "sats_view", "sats_tracked", "hdop",
              "pdop", "vdop", "acc_m", "acc_method", "gst", "ttff_s", "acq_s", "multiband",
              "cycle", "sats"):
        assert k in s
    assert s["fix_label"] == "3D" and s["multiband"] and s["acc_method"] == "GST"
    assert 20 <= s["sats_used"] <= s["sats_view"] <= 60
    assert all(set(d) == {"sys", "letter", "prn", "el", "az", "snr", "used", "age"} for d in s["sats"])
