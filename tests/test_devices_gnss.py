# SPDX-License-Identifier: GPL-3.0-or-later
"""GNSS: NMEA parsing, baud probing, $PAIR commands, PAIR590 / EPO (port of
c606-oss tools/tests/test_gps_aid_protocol.c and test_epo.c)."""
import asyncio
import os
import struct
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from c706.compat import ManualClock  # noqa: E402
from c706.devices import gnss, gnss_aid, timeutil  # noqa: E402
from c706.hal.base import ByteStream, UtcClock  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402


def nmea(body):
    return gnss_aid.pair_frame(body)


def mk():
    c = ManualClock(ticks=0)
    tel = Telemetry(c)
    utc = UtcClock(c.ticks_ms)
    s = ByteStream()
    g = gnss.Gnss(s, tel, clock=c, utc=utc)
    return c, tel, utc, s, g


def test_classic_sentences_with_their_published_checksums():
    c, tel, utc, s, g = mk()
    g.feed(b"$GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47\r\n")
    g.feed(b"$GPRMC,123519,A,4807.038,N,01131.000,E,022.4,084.4,230394,003.1,W*6A\r\n")
    assert g.sentences == 2 and g.bad_checksum == 0
    assert tel.get("sats") == 8 and tel.get("hdop") == 0.9 and tel.get("gnss_alt") == 545.4
    assert abs(tel.get("lat") - 48.1173) < 1e-6 and abs(tel.get("lon") - 11.516666) < 1e-6
    assert g.lat_e7 == 481173000 and g.lon_e7 == 115166666
    assert abs(tel.get("gnss_speed") - 22.4 * 0.514444) < 1e-9
    assert tel.get("heading") == 84.4
    assert tel.get("fix") == 3
    assert tel.get("utc") is None          # 1994: not a usable date


def test_rmc_time_sets_utc_clock_and_southern_western_hemisphere():
    c, tel, utc, s, g = mk()
    g.feed(nmea("GNRMC,095853.50,A,3352.12345,S,15112.54321,W,0.00,,170926,,,A"))
    # whole seconds: the .50 is dropped, the epoch stays an int end to end
    # (decision 261230-114500-119, external review finding 21d)
    want = timeutil.unix_from_civil(2026, 9, 17, 9, 58, 53)
    assert tel.get("utc") == want and isinstance(tel.get("utc"), int)
    assert utc.utc() == want and isinstance(utc.utc(), int) and utc.source == "gnss"
    assert isinstance(g.utc_s, int)
    assert abs(g.lat - -(33 + 52.12345 / 60)) < 1e-7
    assert abs(g.lon - -(151 + 12.54321 / 60)) < 1e-7
    assert tel.get("heading") is None and tel.get("gnss_speed") == 0.0


def test_no_fix_rmc_keeps_position_out_and_reports_fix_0():
    c, tel, utc, s, g = mk()
    g.feed(nmea("GPRMC,000012.000,V,,,,,,,170926,,,N"))
    assert tel.get("fix") == 0 and tel.get("lat") is None
    assert utc.utc() is not None and utc.source == "gnss_nofix"


def test_talkers_gsa_gsv_sum():
    c, tel, utc, s, g = mk()
    g.feed(nmea("GNGSA,A,2,05,07,,,,,,,,,,,2.1,1.2,1.7,1"))
    g.feed(nmea("GPGSV,3,1,11,05,40,083,46,07,15,225,40,08,10,300,,09,67,276,44"))
    g.feed(nmea("GLGSV,2,1,06,65,20,100,30"))
    g.feed(nmea("GAGSV,1,1,03,11,20,100,30"))
    g.feed(nmea("GBGSV,1,1,04,11,20,100,30"))
    g.feed(nmea("GPGSV,3,2,11,10,40,083,46"))     # same talker again: replaces, not adds
    assert tel.get("sats_view") == 11 + 6 + 3 + 4
    g.feed(nmea("GNGGA,095853.50,5130.0000,N,00007.0000,W,1,09,1.20,35.6,M,47.0,M,,"))
    g.feed(nmea("GNRMC,095853.50,A,5130.0000,N,00007.0000,W,3.0,270.0,170926,,,A"))
    assert tel.get("fix") == 2 and g.pdop == 2.1 and g.vdop == 1.7
    c.advance(3500)                                # GSA too old: 3D from GGA quality + altitude
    g.feed(nmea("GNRMC,095857.00,A,5130.0000,N,00007.0000,W,3.0,270.0,170926,,,A"))
    assert tel.get("fix") == 3


def test_vtg_only_without_rmc():
    c, tel, utc, s, g = mk()
    g.feed(nmea("GNVTG,123.4,T,,M,10.0,N,18.0,K,A"))
    assert tel.get("gnss_speed") == 5.0 and tel.get("heading") == 123.4
    g.feed(nmea("GNRMC,095853.50,A,5130.0000,N,00007.0000,W,0.0,10.0,170926,,,A"))
    g.feed(nmea("GNVTG,200.0,T,,M,10.0,N,36.0,K,A"))
    assert tel.get("heading") == 10.0 and tel.get("gnss_speed") == 0.0


def test_bad_checksum_split_lines_garbage_and_overlong():
    c, tel, utc, s, g = mk()
    good = nmea("GNGGA,095853.50,5130.0000,N,00007.0000,W,1,09,1.20,35.6,M,47.0,M,,")
    bad = bytearray(good)
    bad[10] ^= 1
    g.feed(good)                                   # baud detected
    g.feed(bytes(bad))
    assert g.bad_checksum == 1 and g.sentences == 1
    g.feed(b"\x00\x13garbage$GN" + good[3:20])
    g.feed(good[20:])
    assert g.sentences == 2
    g.feed(b"$" + b"A" * 400 + b"\r\n" + good)
    assert g.sentences == 3
    g.feed(b"$GNGGA,1*\r\n$GNGGA*Z1\r\n$*")         # truncated checksums
    assert g.sentences == 3


def test_baud_probing_rotates_every_2s_until_nmea():
    c, tel, utc, s, g = mk()
    assert g.probe_step()
    assert s.bauds == [115200]
    c.advance(1999)
    assert not g.probe_step()
    c.advance(1)
    assert g.probe_step() and s.bauds == [115200, 921600]
    for _ in range(4):
        c.advance(2000)
        g.probe_step()
    assert s.bauds == [115200, 921600, 460800, 230400, 9600, 115200]
    c.advance(2000)
    g.probe_step()
    assert s.bauds[-1] == 921600
    g.feed(b"\xff\xfe\x00garbage at the wrong rate\r\n")
    assert g.baud is None
    g.feed(nmea("GNGGA,095853.50,5130.0000,N,00007.0000,W,0,00,99.9,,M,,M,,"))
    assert g.baud == 921600
    c.advance(5000)
    assert not g.probe_step() and s.bauds[-1] == 921600


def test_pair_command_waits_for_ack():
    c, tel, utc, s, g = mk()
    g.feed(nmea("GNGGA,,,,,,0,00,99.9,,M,,M,,"))     # baud known
    written = []

    def on_write(b):
        written.append(bytes(b))
        if b.startswith(b"$PAIR590"):
            s.feed(nmea("PAIR001,590,1"))           # still processing: keep waiting
            s.feed(nmea("PAIR001,590,0"))
        if b.startswith(b"$PAIR471"):
            n = len([w for w in written if w.startswith(b"$PAIR471")])
            s.feed(nmea("PAIR001,471,%d" % (0 if n < 3 else 2)))

    s.on_write = on_write
    rec = epo_records(410400)

    async def go():
        t = asyncio.create_task(g.reader())
        assert await g.assist_time(1549789258) is None      # before 2024: not a synced clock
        r1 = await g.assist_time(1767225600.7)
        r2 = await g.upload_epo(b"".join(rec))
        t.cancel()
        return r1, r2

    r1, r2 = asyncio.run(go())
    assert r1 == 0
    assert written[0] == nmea("PAIR590,2026,1,1,0,0,0")
    assert r2 == 2                                   # third record rejected: stop there
    assert len([w for w in written if w.startswith(b"$PAIR471")]) == 3


def test_command_refused_while_probing_and_timeout():
    c, tel, utc, s, g = mk()

    async def go():
        a = await g.command("PAIR491")
        g.feed(nmea("GNGGA,,,,,,0,00,99.9,,M,,M,,"))
        b = await g.command("PAIR491", timeout_ms=60)
        return a, b

    assert asyncio.run(go()) == (None, None)
    assert s.tx == b"$PAIR491*36\r\n"


# ---- PAIR590 (test_gps_aid_protocol.c) ----------------------------------------


def test_pair590_documented_frame_and_dates():
    assert gnss_aid.time_frame(1549789258) == b"$PAIR590,2019,2,10,9,0,58*0B\r\n"
    assert gnss_aid.time_frame(1709164800).startswith(b"$PAIR590,2024,2,29,0,0,0*")
    assert gnss_aid.time_frame(1709251200).startswith(b"$PAIR590,2024,3,1,0,0,0*")
    assert gnss_aid.time_frame(0) is None and gnss_aid.time_frame(None) is None


def test_civil_conversions():
    for t in (0, 951782400, 1709164800, 1789649885, 4102444800):
        y, mo, d, hh, mm, ss = timeutil.civil_from_unix(t)
        assert timeutil.unix_from_civil(y, mo, d, hh, mm, ss) == t
    assert timeutil.civil_from_unix(1709164800) == (2024, 2, 29, 0, 0, 0)


# ---- EPO (test_epo.c) ------------------------------------------------------------


def epo_records(hour_word):
    out = []
    for sv in range(1, 33):
        rec = bytearray(72)
        w = hour_word + (sv << 24)
        rec[0:4] = struct.pack("<I", w)
        rec[68:72] = struct.pack("<I", w)
        out.append(bytes(rec))
    return out


def make_archive(hour):
    size = 224 + 72 + 5 * 12 * gnss_aid.SET_SIZE
    b = bytearray(size)
    b[0] = 6
    b[216:220] = struct.pack("<I", 1)
    b[220:224] = struct.pack("<I", 0xAA555AA5)
    b[1:1 + 13] = b"EPO_BDS_3.DAT"
    b[29:33] = struct.pack("<I", 72)
    off = 296
    for f in range(1, 6):
        name = ("EPO_GPS_3_%d.DAT" % f).encode()
        b[1 + f * 32:1 + f * 32 + len(name)] = name
        b[29 + f * 32:33 + f * 32] = struct.pack("<I", 12 * gnss_aid.SET_SIZE)
        for s in range(12):
            for i, rec in enumerate(epo_records(hour + ((f - 1) * 12 + s) * 6)):
                p = off + s * gnss_aid.SET_SIZE + i * 72
                b[p:p + 72] = rec
        off += 12 * gnss_aid.SET_SIZE
    return b


def test_epo_select_and_frames():
    hour = 410400                       # 2026-10-31 00:00 UTC
    utc = 315964800 + hour * 3600 + 21 * 3600
    b = make_archive(hour)
    st, gps_set, expires = gnss_aid.select_gps(b, utc)
    assert st == 1 and expires == 315964800 + hour * 3600 + 24 * 3600
    assert gps_set[0] == ((hour + 18) & 255) and gps_set[3] == 1 and gps_set[31 * 72 + 3] == 32
    assert gnss_aid.select_gps(b, 1700000000)[0] == 0
    assert gnss_aid.select_gps(b, utc + 20 * 86400)[0] == 0
    assert gnss_aid.select_gps(b[:-1], utc)[0] == -1
    b[29] = 0xFF
    assert gnss_aid.select_gps(b, utc)[0] == -1
    b[29:33] = struct.pack("<I", 72)
    b[296 + 12] ^= 1
    assert gnss_aid.select_gps(b, utc)[0] == -1
    b[296 + 12] ^= 1
    last = 296 + 31 * 72
    b[last + 3] = 31
    b[last + 71] = 31                   # valid XOR but a duplicate SV
    assert gnss_aid.select_gps(b, utc)[0] == -1
    b[last + 3] = 32
    b[last + 71] = 32
    st, gps_set, _ = gnss_aid.select_gps(b, utc)
    assert st == 1
    fr = gnss_aid.record_frame(gps_set[15 * 72:16 * 72])
    assert fr.startswith(b"$PAIR471,0,10,") and fr.endswith(b"\r\n")   # PRN 16 in hex
    assert fr.count(b",") == 20
    bad = bytearray(gps_set[:72])
    bad[5] ^= 1
    assert gnss_aid.record_frame(bad) is None


def test_vendor_epo_sample_if_present():
    path = os.environ.get("C706_EPO_SAMPLE")
    if not path or not os.path.exists(path):
        return
    data = open(path, "rb").read()
    st, _, expires = gnss_aid.select_gps(data, 1793481172)
    assert st == 1 and expires == 1793491200
