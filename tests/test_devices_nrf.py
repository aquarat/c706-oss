# SPDX-License-Identifier: GPL-3.0-or-later
"""nRF link: CRC, framing, link phases, handshake, keys, RTC, sensors.

Wire formats from the companion specification (docs/research/
c706-companion-spec.md §§4-7, offline analysis of N74 1.142/1.156,
2026-12-28, unverified on this unit). The C606 captures from
c606-oss-HARDWARE.md stay as a separate fixture (C606_*).
"""
import asyncio
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from c706 import input as inp  # noqa: E402
from c706.compat import ManualClock  # noqa: E402
from c706.devices import nrf, timeutil  # noqa: E402
from c706.hal.base import ByteStream, UtcClock  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402


def h(s):
    return bytes.fromhex(s.replace(" ", ""))


def test_crc_check_value():
    assert nrf.crc16_xmodem(b"123456789") == 0x31C3
    assert nrf.crc16_xmodem(b"123456789xx", 9) == 0x31C3
    assert nrf.crc16_xmodem(b"") == 0


def test_build_frame_matches_vendor_precomputed_panel_reset():
    # c606-oss-HARDWARE.md, C706 display: the vendor image carries this frame
    want = h("A5 0C 6F F1 02 10 E2 02 09 00 00 02 00 00 7A 3C")
    assert nrf.build_frame(2, 0x10, h("E2 02 09 00 00 02 00 00")) == want


def test_build_frame_layout():
    f = nrf.build_frame(1, 0x00, b"")
    assert len(f) == 8 and f[1] == 4 and f[2] == 0x6F and f[3] == 0xF1
    try:
        nrf.build_frame(2, 0x10, bytes(0x81))
        assert False
    except ValueError:
        pass


# ---- C606 captures (c606-oss; payload only, CRCs were not recorded) ----------
C606_BATTERY = (4, 0x00, h("52 FF FF FF F7 10 64 FF"))
C606_STATUS_F0 = (4, 0x10, h("F0 02 00 00 00 00 00 00"))      # C606 zero padding
C606_ACK = (5, 0x10, h("E2 02 01 00 00 00 00 00"))            # no such ACK in N74
C606_REASON = (4, 0x10, h("E2 02 00 00 FF 04 00 FF"))
C606_VERSION = (4, 0x01, h("01 01 00 00 00 00 00 00 02 13"))   # N22 1.902
C606_RTC = (4, 0x00, h("53 FF 05 3A 0C 91 08 7E"))             # 2026-09-17 12:58:05 UTC
C606_KEY_CLICK = (4, 0x10, h("49 02 00 00 00 00 01 80"))
C606_KEY_LONG = (4, 0x10, h("49 00 00 00 00 00 04 80"))
C606_KEY_REL = (4, 0x10, h("49 00 00 00 00 00 05 80"))
C606_SENSOR_T = (4, 0x10, h("F1 03 AD 0B BC 2B 92 00"))       # 29.89 degC, 957.9 hPa

# ---- C706 stock format (spec §4) ------------------------------------------
REASON6 = (4, 0x10, h("E2 02 00 00 FF 06 00 FF"))
IDENT = (4, 0x01, nrf.IDENTITY_1156)
F0_1 = (4, 0x10, h("F0 02 01 FF FF FF FF FF"))
F0_0 = (4, 0x10, h("F0 02 00 FF FF FF FF FF"))
MODE_APP = (4, 0x01, h("24 01 FF FF 00 01 FF FF"))
MODE_LOADER = (4, 0x01, h("24 01 FF FF 00 00 FF FF"))
BATTERY = (4, 0x00, h("52 FF FF FF 3C 0F 32 FF"))
HR_DATA = (4, 0x78, h("00 01 02 03 04 05 06 07"))


def frame(t):
    return nrf.build_frame(t[0], t[1], t[2], dir_=0xF1)


def key(idx, evt, t=4):
    e = evt + 0x8000
    return nrf.build_frame(t, 0x10, bytes((0x49, idx & 0xFF, idx >> 8, 0xFF, 0xFF, 0xFF,
                                           e & 0xFF, (e >> 8) & 0xFF)))


def test_parser_c606_frames_with_garbage_and_split():
    frames = [C606_BATTERY, C606_STATUS_F0, C606_ACK, C606_REASON, C606_VERSION, C606_RTC,
              C606_KEY_CLICK, C606_SENSOR_T]
    stream = b"\x00\xff\xa5\x01" + b"".join(frame(t) + b"\x13\x37" for t in frames)
    p = nrf.FrameParser()
    out = []
    for i in range(0, len(stream), 5):
        out += p.feed(stream[i:i + 5])
    assert [(o[1], o[2], o[3]) for o in out] == frames
    assert all(o[0] == 0xF1 for o in out)


def test_parser_resyncs_after_bad_crc_and_bad_header():
    good = frame(C606_BATTERY)
    bad = bytearray(good)
    bad[-1] ^= 0xFF
    too_long = bytearray(good)
    too_long[1] = 0x85
    bad_type = bytearray(good)
    bad_type[4] = 6
    p = nrf.FrameParser()
    out = p.feed(bytes(bad) + bytes(too_long) + bytes(bad_type) + good)
    assert len(out) == 1 and out[0][3] == C606_BATTERY[2]
    assert p.bad_crc >= 1


def test_parser_never_stalls_on_noise():
    p = nrf.FrameParser(size=64)
    noise = bytes((i * 37 + 11) & 0xFF for i in range(2000)).replace(b"\xa5", b"\x00")
    assert p.feed(noise) == []
    assert p.feed(frame(C606_KEY_CLICK))[0][3] == C606_KEY_CLICK[2]


def mk_link(ticks=0):
    c = ManualClock(ticks=ticks)
    tel = Telemetry(c)
    utc = UtcClock(c.ticks_ms)
    s = ByteStream()
    link = nrf.NrfLink(s, tel, clock=c, utc=utc)
    return c, tel, utc, s, link


def test_link_decodes_c606_captures_but_not_the_c606_ack():
    c, tel, utc, s, link = mk_link()
    keys = []
    link.add_key_handler(lambda i, e: keys.append((i, e)))
    link.feed(frame(C606_ACK))
    # spec §9: "any sufficiently long E2 02 makes the link alive" was the old
    # assumption; N74 has no class-5 ACK, only the reason reply counts
    assert not link.alive and link.phase == "unknown" and link.rejects.get("ctrl") == 1
    for t in (C606_BATTERY, C606_REASON, C606_VERSION, C606_RTC, C606_KEY_CLICK, C606_KEY_LONG,
              C606_KEY_REL, C606_SENSOR_T, C606_STATUS_F0):
        link.feed(frame(t))
    assert link.battery_mv == 4343 and link.battery_pct == 100
    assert tel.get("battery") == 100 and tel.get("battery_mv") == 4343
    assert link.alive and link.reason == 4
    assert link.fw == (0, 2, 19) and link.identity["version"] == "1.902"
    assert link.rtc_utc == 1789649885            # 2026-09-17 12:58:05 UTC
    assert utc.utc() == 1789649885 and utc.source == "rtc"
    assert keys == [(2, 1), (0, 4), (0, 5)]
    assert abs(tel.get("temp") - 29.89) < 1e-6
    assert abs(tel.get("pressure") - 95794.52) < 0.01         # 0x00922BBC / 100
    alt = tel.get("baro_alt")
    assert abs(alt - 470.97) < 0.05                           # ISA, QNH 1013.25 hPa
    assert link.status_f0 == 0 and link.reserved_odd == 1     # zero padding noted
    assert link.unknown == 0


def test_phases_unknown_app_reason_guard_ready_across_wrap():
    c, tel, utc, s, link = mk_link(ticks=(1 << 30) - 3000)
    assert link.phase == "unknown" and not link.ready() and link.ant_wait_ms() is None
    assert link.send_ant(2, 0x01, bytes(8)) is False and s.tx == b""
    link.feed(frame(MODE_APP))
    assert link.phase == "app" and not link.alive
    link.feed(frame(REASON6))
    assert link.phase == "reason" and link.alive and link.reason == 6
    link.feed(frame(IDENT))
    assert link.phase == "reason"                 # F0 still outstanding
    link.feed(frame(F0_1))
    assert link.phase == "guard"
    c.advance(7999)
    assert link.send_ant(2, 0x01, bytes(8)) is False and s.tx == b""
    assert link.ant_wait_ms() == 1 and link.phase == "guard"
    c.advance(1)
    assert link.phase == "ready" and link.ready() and link.ant_ready()
    assert link.send_ant(2, 0x01, bytes(8)) is True
    assert nrf.FrameParser().feed(s.take()) == [(0xF1, 2, 0x01, bytes(8))]


def test_reason_without_mode_reply_and_settle_without_identity():
    c, tel, utc, s, link = mk_link()
    link.feed(frame(REASON6))
    assert link.alive and link.phase == "reason" and link.mode is None
    c.advance(nrf.EXCHANGE_SETTLE_MS)
    assert link.phase == "guard"                  # identity lost: the guard still runs
    c.advance(nrf.ANT_HOLDOFF_MS - nrf.EXCHANGE_SETTLE_MS)
    assert link.ready()


def test_identity_and_f0_in_either_order():
    for order in ((REASON6, IDENT, F0_1), (REASON6, F0_1, IDENT), (IDENT, F0_1, REASON6),
                  (F0_1, REASON6, IDENT)):
        c, tel, utc, s, link = mk_link()
        for t in order:
            link.feed(frame(t))
        assert link.alive and link.reason == 6
        assert link.identity["version"] == "1.156" and link.status_f0 == 1
        assert link.status_f0_ms == 0 and link.identity_ms == 0


def test_invalid_reason_replies_are_rejected():
    bad = [
        (4, 0x10, h("E2 02 00 00 FF 07 00 FF")),      # unknown reason value
        (4, 0x10, h("E2 02 00 00 FF 06 01 FF")),      # reason LE16 0x0106
        (4, 0x10, h("E2 02 00 00 00 06 00 00")),      # request padding, not a reply
        (5, 0x10, h("E2 02 00 00 FF 06 00 FF")),      # wrong type
        (4, 0x10, h("E2 02 00 00 FF 06 00")),         # short
        (4, 0x10, h("E2 02 00 01 FF 06 00 FF")),      # id high byte
    ]
    c, tel, utc, s, link = mk_link()
    for t in bad:
        link.feed(frame(t))
    assert not link.alive and link.reason is None and link.rejects["reason"] == len(bad)


def test_identity_layout_and_boot_flag():
    c, tel, utc, s, link = mk_link()
    link.feed(frame((4, 0x01, h("01 85 34 12 6B 00 07 02 38 0B"))))
    i = link.identity
    assert i["boot"] is True and i["address"] == 5 and i["node"] == 0x1234
    assert i["config"] == 7 and i["hw"] == 2 and i["fw_raw"] == (0x38, 0x0B)
    assert i["version"] == "1.156"
    link.feed(frame((4, 0x01, h("01 01 4A 00 6B 00 FF 00 38 0B 00 00"))))   # padded: invalid
    assert link.rejects["identity"] == 1


def test_loader_indication_suspends_application_traffic():
    c, tel, utc, s, link = mk_link()
    loader = []
    link.add_loader_handler(lambda: loader.append(1))
    link.feed(frame(REASON6))
    c.advance(9000)
    assert link.ready()
    link.feed(frame(MODE_LOADER))
    assert link.phase == "loader" and not link.alive and not link.ready()
    assert loader == [1] and link.loader_seen == 1 and "loader" in link.last_diag
    s.take()
    assert link.send_ant(2, 0x01, bytes(8)) is False
    assert link.power_on() is False and link.gps_power(1) is False
    assert link.set_rtc(1789649880) is False
    assert s.take() == b"" and link.tx_refused >= 2
    # the mode query still goes out (to see the application come back)
    assert link.send(nrf.TYPE_SET, nrf.CMD_ANT, nrf.QUERY_SLAVE_MODE) is True
    s.take()

    async def go():
        return await asyncio.wait_for(link.handshake(period_ms=20), 1)
    assert asyncio.run(go()) is False and s.take() == b""    # no handshake in the loader
    link.feed(frame(MODE_APP))
    assert link.phase == "app"
    link.feed(frame(REASON6))
    assert link.alive and link.phase == "reason"


def test_handshake_sends_query_then_power_on_until_reason():
    c, tel, utc, s, link = mk_link()
    sent = []

    def on_write(b):
        for f in nrf.FrameParser().feed(b):
            sent.append(f)
            if f[2] == 0x10 and f[3][:3] == h("E2 02 00") and len([x for x in sent if x[3][:3] == h("E2 02 00")]) == 2:
                s.feed(frame(C606_ACK))         # ignored
                s.feed(frame(REASON6))

    s.on_write = on_write

    async def go():
        t = asyncio.create_task(link.reader())
        await asyncio.wait_for(link.handshake(period_ms=60), 2)
        t.cancel()

    asyncio.run(go())
    assert link.alive and link.reason == 6
    assert sent[0][1:] == (2, 0x01, nrf.QUERY_SLAVE_MODE)
    po = [f for f in sent if f[3] == h("E2 02 00 00 00 01 00 00")]
    gps = [f for f in sent if f[3] == h("E2 02 07 00 00 01 00 00")]
    assert len(po) == 2 and len(gps) == 2      # GNSS wake with every power-on
    assert all(f[1] == 2 for f in po)


def test_handshake_retry_bound_and_backoff():
    c, tel, utc, s, link = mk_link()

    async def go():
        return await asyncio.wait_for(link.handshake(period_ms=1, max_tries=13), 5)
    assert asyncio.run(go()) is False
    po = [f for f in nrf.FrameParser().feed(s.take()) if f[3] == h("E2 02 00 00 00 01 00 00")]
    assert len(po) == 13 and link.handshake_tries == 13 and link.handshake_gave_up
    assert "no power-on reason" in link.last_diag
    # a reason that arrives later is still accepted
    link.feed(frame(REASON6))
    assert link.alive


def test_handshake_does_not_run_again_once_alive():
    c, tel, utc, s, link = mk_link()
    link.feed(frame(REASON6))

    async def go():
        return await link.handshake(period_ms=10)
    assert asyncio.run(go()) is True
    assert s.take() == b""                         # no mode query, no power-on


def test_handshake_skips_retries_while_ant_traffic_flows():
    c, tel, utc, s, link = mk_link()

    async def go():
        t = asyncio.create_task(link.handshake(period_ms=20, max_tries=6))
        for _ in range(40):
            link.feed(frame(HR_DATA))              # an active ANT session (ESP-only reset)
            await asyncio.sleep(0.005)
        return await asyncio.wait_for(t, 2)
    assert asyncio.run(go()) is False
    po = [f for f in nrf.FrameParser().feed(s.take()) if f[3] == h("E2 02 00 00 00 01 00 00")]
    assert len(po) == 1 and link.handshake_suppressed == 5


def test_late_sensor_and_ant_packets_do_not_start_a_handshake():
    c, tel, utc, s, link = mk_link()
    link.feed(frame(REASON6))
    c.advance(9000)
    s.take()
    link.feed(nrf.build_frame(4, 0x10, h("F1 03 CA 08 14 9C 9A 00")))
    link.feed(frame(HR_DATA))
    link.feed(frame(BATTERY))
    assert s.take() == b"" and link.ready()


def test_exchanges_restart_the_guard_and_peer_restart_invalidates():
    c, tel, utc, s, link = mk_link()
    restarts = []
    link.add_restart_handler(lambda solicited: restarts.append(solicited))
    link.feed(frame(REASON6))
    c.advance(9000)
    assert link.ready() and restarts == []
    # a solicited repeat (e.g. a diagnostic exchange) closes the radios too
    assert link.request_exchange() is True
    c.advance(100)
    link.feed(frame(REASON6))
    assert restarts == [True] and not link.ready() and link.peer_restarts == 0
    c.advance(9000)
    # pending work: a clock set and a held key
    assert link.set_rtc(1789649880)
    link.feed(key(2, 4))
    assert link.key_held[2] == 1 and link.rtc_set_state == "pending"
    # unsolicited reason: the nRF restarted
    c.advance(5000)
    link.feed(frame(REASON6))
    assert restarts == [True, False] and link.peer_restarts == 1
    assert link.phase == "reason" and not link.ready()
    assert link.rtc_set_state == "invalidated" and link.key_held[2] == 0
    assert "restart" in link.last_diag
    assert link.alive_ms == 0 and link.reason_ms == c.ticks_ms()


def test_exchange_refused_while_radios_are_busy():
    c, tel, utc, s, link = mk_link()
    link.feed(frame(REASON6))
    c.advance(9000)
    busy = [True]
    link.radio_busy = lambda: busy[0]
    s.take()
    assert link.request_exchange() is False and s.take() == b""
    assert link.request_exchange(force=True) is True and s.take() != b""
    busy[0] = False
    link.feed(frame(HR_DATA))
    assert link.request_exchange() is False      # data seen within RADIO_QUIET_MS
    c.advance(nrf.RADIO_QUIET_MS)
    assert link.request_exchange() is True


def test_silence_expires_freshness():
    c, tel, utc, s, link = mk_link()
    assert not link.fresh("battery") and not link.fresh("link")
    link.feed(frame(BATTERY))
    link.feed(frame(F0_0))
    assert link.fresh("battery") and link.fresh("f0") and link.fresh("link")
    assert link.battery_ms == 0 and link.status_f0_ms == 0
    c.advance(nrf.LINK_STALE_MS + 1)
    assert not link.fresh("link") and link.fresh("battery")
    c.advance(nrf.BATTERY_STALE_MS)
    assert not link.fresh("battery") and not link.fresh("f0")
    assert link.battery_mv == 3900 and link.status_f0 == 0     # values stay, age tells


def test_rtc_report_month_zero_based_and_validation():
    c, tel, utc, s, link = mk_link()
    link.feed(nrf.build_frame(4, 0, h("53 FF 00 00 00 01 00 64")))     # 2000-01-01: never set
    assert link.rtc_utc is None and utc.utc() is None and link.rejects["rtc_unset"] == 1
    # one second below the stock minimum 0x67EB7B2A: ignored; equal: accepted
    y, mo, d, hh, mm, ss = timeutil.civil_from_unix(nrf.RTC_MIN_UNIX - 1)
    link.feed(nrf.build_frame(4, 0, bytes((0x53, 0xFF, ss, mm, hh, d, mo - 1, y - 1900))))
    assert link.rtc_utc is None
    link.feed(nrf.build_frame(4, 0, bytes((0x53, 0xFF, ss + 1, mm, hh, d, mo - 1, y - 1900))))
    assert link.rtc_utc == nrf.RTC_MIN_UNIX
    link.feed(nrf.build_frame(4, 0, h("53 FF 00 00 00 1E 01 7E")))     # 30 February 2026
    link.feed(nrf.build_frame(4, 0, h("53 FF 00 00 00 01 0C 7E")))     # month0 12
    link.feed(nrf.build_frame(4, 0, h("53 00 00 00 00 01 00 7E")))     # reserved byte
    link.feed(nrf.build_frame(2, 0, h("53 FF 00 00 00 01 00 7E")))     # a set, not a report
    assert link.rejects["rtc"] == 4 and link.rtc_utc == nrf.RTC_MIN_UNIX
    # leap day 2028 (month0 1 = February)
    link.feed(nrf.build_frame(4, 0, h("53 FF 3B 3B 17 1D 01 80")))
    assert link.rtc_utc == timeutil.unix_from_civil(2028, 2, 29, 23, 59, 59)


def test_rtc_set_one_based_and_type05_confirmation():
    c, tel, utc, s, link = mk_link()
    t = timeutil.unix_from_civil(2026, 9, 17, 12, 58, 0)
    assert link.set_rtc(t) is False                       # no reason yet
    link.feed(frame(REASON6))
    s.take()
    assert link.set_rtc(nrf.RTC_MIN_UNIX - 1) is False and s.take() == b""
    assert link.set_rtc(t) is True
    f = nrf.FrameParser().feed(s.take())
    assert f == [(0xF1, 2, 0x00, h("53 FF 00 3A 0C 11 09 7E"))]   # month 9, one-based
    assert link.rtc_set_state == "pending"
    c.advance(1000)
    link.feed(nrf.build_frame(5, 0, h("53 FF 01 3A 0C 11 08 7E")))  # first tick: type 05
    assert link.rtc_set_state == "confirmed" and link.rtc_set_acked
    assert link.rtc_utc == t + 1
    # a set the nRF did not apply: the type 05 report shows another time
    link.set_rtc(t + 3600)
    link.feed(nrf.build_frame(5, 0, h("53 FF 02 3A 0C 11 08 7E")))
    assert link.rtc_set_state == "mismatch"
    # no type 05 (pending flag consumed while reports were suppressed), wrong time
    link.set_rtc(t + 7200)
    c.advance(nrf.RTC_SET_CONFIRM_MS + 1)
    link.feed(nrf.build_frame(4, 0, h("53 FF 05 3A 0C 11 08 7E")))
    assert link.rtc_set_state == "unconfirmed"


def test_keys_full_le16_and_event_codes():
    c, tel, utc, s, link = mk_link()
    got = []
    raw = []
    link.add_key_handler(lambda i, e: got.append((i, e)))
    link.add_key_handler(lambda i, e: raw.append((i, e)), raw=True)
    link.feed(key(4, 1))
    link.feed(key(3, 2))                       # double click
    link.feed(key(0x0100, 1))                  # key 256: low byte 0, rejected
    link.feed(nrf.build_frame(4, 0x10, h("49 01 00 FF FF FF 01 81")))   # event 0x101
    link.feed(nrf.build_frame(4, 0x10, h("49 01 00 FF FF FF 03 80")))   # event 3
    link.feed(key(1, 5))                       # release without a preceding 4
    assert raw == [(4, 1), (3, 2), (1, 5)]
    assert got == [(4, 1), (3, 1), (3, 1), (1, 5)]
    assert link.rejects["key"] == 3


def test_hold_handler_fires_once_per_hold():
    c, tel, utc, s, link = mk_link()
    holds = []
    link.add_hold_handler(lambda i: holds.append(i))
    for _ in range(4):
        link.feed(key(0, 4))                   # first hold then repeats
    link.feed(key(0, 5))
    link.feed(key(0, 4))
    link.feed(key(0, 5))
    assert holds == [0, 0] and link.key_held[0] == 0


def test_keys_model_turns_releases_into_events():
    ks = inp.Keys()
    c, tel, utc, s, link = mk_link()
    ev = []
    link.add_key_handler(lambda i, e: ev.append(ks.feed(i, e)))
    for e in (4, 4, 5, 1, 5, 2):
        link.feed(key(2, e))
    # the second 5 has no 4 before it (a press just under the hold time): a click
    assert ev == [(1, 2, inp.HOLD), (1, 2, inp.REPEAT), (1, 2, inp.HOLD_END), (1, 2, inp.CLICK),
                  (1, 2, inp.CLICK), (1, 2, inp.CLICK), (1, 2, inp.CLICK)]


def test_key_release_across_reader_task_restart():
    c, tel, utc, s, link = mk_link()
    ks = inp.Keys()
    ev = []
    link.add_key_handler(lambda i, e: ev.append(ks.feed(i, e)))
    rel = key(1, 5)

    async def go():
        t = asyncio.create_task(link.reader())
        s.feed(key(1, 4) + rel[:5])            # hold, then half of the release frame
        await asyncio.sleep(0.03)
        t.cancel()                             # the supervisor restarts the reader
        await asyncio.sleep(0.01)
        t = asyncio.create_task(link.reader())
        s.feed(rel[5:])
        await asyncio.sleep(0.03)
        t.cancel()
    asyncio.run(go())
    assert ev == [(1, 1, inp.HOLD), (1, 1, inp.HOLD_END)]
    assert link.key_held[1] == 0


def test_control_commands():
    c, tel, utc, s, link = mk_link()
    link.power_off()
    link.gps_power(2)
    link.panel_power(2)
    link.sensor_rate(True)
    link.sensor_rate(False)
    out = nrf.FrameParser().feed(s.take())
    assert [f[3] for f in out] == [h("E2 02 00 00 00 00 00 00"), h("E2 02 07 00 00 02 00 00"),
                                   h("E2 02 09 00 00 02 00 00"), h("E2 02 08 00 00 00 00 00"),
                                   h("E2 02 08 00 00 01 00 00")]
    assert all(f[1] == 2 and f[2] == 0x10 for f in out)
    assert link.power_off_sent == 1


def test_panel_reset_waits_150_ms():
    c, tel, utc, s, link = mk_link()

    async def go():
        t0 = time.monotonic()
        await link.reset_panel()
        return time.monotonic() - t0
    assert asyncio.run(go()) >= 0.149
    assert nrf.FrameParser().feed(s.take())[0][3] == h("E2 02 09 00 00 02 00 00")


def test_sensor_subtypes_and_lengths():
    c, tel, utc, s, link = mk_link()
    link.feed(nrf.build_frame(4, 0x10, h("F1 01 00 00 00 00 00 04")))   # z = 1024 counts
    assert link.accel_raw == [0, 0, 1024] and link.accel == [0.0, 0.0, 1.0]
    assert not link.accel_scale_verified and not link.sensor_verified
    link.feed(nrf.build_frame(4, 0x10, h("F1 01 00 00 00 00 00 40")))   # 16384: beyond 14 bits
    link.feed(nrf.build_frame(4, 0x10, h("F1 02 00 80 00 00 00 00")))   # gyro: no producer
    link.feed(nrf.build_frame(4, 0x10, h("F1 00 01 02 03 04 05 06")))   # C606 8-byte mag
    link.feed(nrf.build_frame(4, 0x10, h("F1 04 32 00 00 00 77 00")))   # C606 8-byte light
    link.feed(nrf.build_frame(4, 0x10, h("F1 0A F6 0C 00 00 00 00")))   # C606 8-byte NTC
    link.feed(nrf.build_frame(4, 0x10, h("F1 03 CA 08 14 9C 9A")))      # short baro
    link.feed(nrf.build_frame(4, 0x10, h("F1 07 00 00 00 00 00 00")))   # unknown subtype
    assert link.rejects == {"sensor_accel": 1, "sensor_gyro": 1, "sensor_len": 5}
    assert link.gyro == [] and link.mag_raw is None and link.light_raw is None
    assert link.ntc_c is None and link.accel_raw == [0, 0, 1024]
    link.feed(nrf.build_frame(4, 0x10, h("F1 00 FF FF 00 80 01 00 AB CD")))
    assert link.mag_raw == [0xFFFF, 0x8000, 1] and link.mag_otp == h("AB CD")
    link.feed(nrf.build_frame(4, 0x10, h("F1 04 10 27 00 00")))
    link.feed(nrf.build_frame(4, 0x10, h("F1 0A 38 FF")))               # -2.00 degC
    assert link.light_raw == 10000 and link.ntc_c == -2.0


def test_baro_feeds_telemetry_and_rejects_implausible_values():
    c, tel, utc, s, link = mk_link()
    link.feed(nrf.build_frame(4, 0x10, h("F1 03 CA 08 14 9C 9A 00")))   # 22.5 degC, 1013.25 hPa
    assert tel.get("pressure") == 101325.0 and tel.get("temp") == 22.5
    assert abs(tel.get("baro_alt")) < 0.01
    link.feed(nrf.build_frame(4, 0x10, h("F1 03 CA 08 00 00 00 00")))   # 0 Pa
    link.feed(nrf.build_frame(4, 0x10, h("F1 03 10 27 14 9C 9A 00")))   # 100 degC
    assert link.rejects["sensor_baro"] == 2
    assert link.pressure_pa == 101325.0 and tel.get("pressure") == 101325.0


def test_sensor_freshness_per_subtype():
    c, tel, utc, s, link = mk_link()
    link.feed(nrf.build_frame(4, 0x10, h("F1 03 CA 08 14 9C 9A 00")))
    c.advance(1500)
    link.feed(nrf.build_frame(4, 0x10, h("F1 01 00 00 00 00 00 04")))
    c.advance(600)
    assert not link.fresh(nrf.SENSOR_BARO) and link.fresh(nrf.SENSOR_ACCEL)
    assert not link.fresh(nrf.SENSOR_MAG) and not link.fresh(nrf.SENSOR_GYRO)
    # the thermistor report alone does not mean the sensor stream runs
    c2, tel2, utc2, s2, l2 = mk_link()
    l2.feed(nrf.build_frame(4, 0x10, h("F1 0A C4 09")))
    assert l2.ntc_c == 25.0 and l2.fresh(nrf.SENSOR_NTC) and not l2.sensor_stream


def test_frame_handler_gets_first_look():
    c, tel, utc, s, link = mk_link()
    seen = []
    link.add_frame_handler(lambda t, cmd, p: seen.append(cmd) or cmd == 0x78)
    link.feed(nrf.build_frame(4, 0x78, bytes(8)))
    link.feed(frame(C606_BATTERY))
    assert seen == [0x78, 0x00] and link.unknown == 0 and link.battery_pct == 100


def test_name_and_diagnostic_pages_are_not_logged():
    logs = []
    c = ManualClock()
    link = nrf.NrfLink(ByteStream(), None, clock=c, log=logs.append)
    link.feed(nrf.build_frame(4, 0x01, h("27 11 22 33 44 55 66 05 37 34 5F 31 32")))
    link.feed(nrf.build_frame(4, 0x01, h("25 13 10 00 00 00 00 00")))
    assert link.name_pages == 1 and link.diag_pages == 1 and link.unknown == 0
    assert not [m for m in logs if "11 22 33" in m]


def test_a_failing_frame_handler_does_not_stall_keys():
    # review 261228-reliability-review-2 R4: a handler that raises on every
    # ANT page must not stop key frames in the same chunk
    c, tel, utc, s, link = mk_link()
    keys = []
    link.add_key_handler(lambda i, e: keys.append((i, e)))

    def bad(type_, cmd, p):
        if cmd == 0x78:
            raise ValueError("decoder bug")
        return False
    link.add_frame_handler(bad)
    page = nrf.build_frame(4, 0x78, bytes(8))
    for _ in range(5):
        link.feed(page + key(2, 1) + page)
    assert keys == [(2, 1)] * 5
    assert link.handler_errors == 10


def test_rtc_is_set_from_gnss_when_they_differ():
    # review 261228-reliability-review-2 R1: the firmware never set the nRF clock
    c, tel, utc, s, link = mk_link()
    link.feed(nrf.reason_frame())
    assert link.alive
    s.take()
    rtc_t = 1789649885                                   # 2026-09-17 12:58:05 UTC
    utc.set_gnss(rtc_t + 3600)                           # GNSS says one hour later
    link.feed(frame(C606_RTC))
    sent = s.take()
    assert sent and sent[4] == nrf.TYPE_SET and sent[6] == 0x53 and link.rtc_set_state == "pending"
    c.advance(1000)
    utc.set_gnss(rtc_t + 3601)
    link.feed(frame(C606_RTC))                           # within 10 min: no second set
    assert s.take() == b""
    # agreeing clocks: nothing sent
    c2, tel2, utc2, s2, link2 = mk_link()
    link2.feed(nrf.reason_frame())
    s2.take()
    utc2.set_gnss(rtc_t)
    link2.feed(frame(C606_RTC))
    assert s2.take() == b""
