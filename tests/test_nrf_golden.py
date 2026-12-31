# SPDX-License-Identifier: GPL-3.0-or-later
"""Golden UART vectors of the companion specification (§9 "Golden UART
vectors", §1 "N74 1.156 differences"): framing, CRC, fragmentation, and what
NrfLink makes of each page.

These are synthetic offline fixtures from the analysis of N74 1.142/1.156
(2026-12-28), not captures from this unit.
"""
import os
import sys
from binascii import crc_hqx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from c706.compat import ManualClock  # noqa: E402
from c706.devices import nrf  # noqa: E402
from c706.hal.base import ByteStream, UtcClock  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402

SPEC = os.path.join(ROOT, "docs", "research", "c706-companion-spec.md")

GOLDEN = """
A5 0C 6F F1 02 01 24 01 FF FF 00 FF FF FF 41 2D
A5 0C 6F F1 04 01 24 01 FF FF 00 01 FF FF AD A6
A5 0C 6F F1 02 10 E2 02 00 00 00 01 00 00 C8 2D
A5 0C 6F F1 04 10 E2 02 00 00 FF 06 00 FF B4 8E
A5 0E 6F F1 04 01 01 01 4A 00 6B 00 FF 00 2A 0B 67 92
A5 0C 6F F1 04 10 F0 02 01 FF FF FF FF FF 95 5D
A5 0C 6F F1 04 10 49 04 00 FF FF FF 01 80 F2 E4
A5 0C 6F F1 04 10 49 00 00 FF FF FF 04 80 C1 DA
A5 0C 6F F1 04 10 49 00 00 FF FF FF 05 80 F0 E9
A5 0C 6F F1 04 00 52 FF FF FF 3C 0F 32 FF 8B 78
A5 0C 6F F1 02 00 53 FF 00 3A 0C 11 09 7E FA 24
A5 0C 6F F1 05 00 53 FF 01 3A 0C 11 08 7E 91 4E
A5 0E 6F F1 04 10 F1 00 01 02 03 04 05 06 12 34 83 5A
A5 0C 6F F1 04 10 F1 01 00 00 00 00 00 04 80 04
A5 0C 6F F1 04 10 F1 03 CA 08 14 9C 9A 00 D6 35
A5 0A 6F F1 04 10 F1 04 32 00 00 00 FC 8E
A5 08 6F F1 04 10 F1 0A C4 09 4F 92
A5 0C 6F F1 02 10 E1 02 00 0A 00 FF 00 00 40 5B
A5 0C 6F F1 04 10 F3 03 78 34 12 01 D8 01 27 2B
A5 0C 6F F1 02 01 17 78 34 12 01 00 19 00 92 76
A5 0C 6F F1 04 01 17 78 34 12 01 03 FF FF 99 F8
A5 0C 6F F1 04 78 00 01 02 03 04 05 06 07 52 01
A5 0C 6F F1 02 10 E2 02 09 00 00 02 00 00 7A 3C
A5 0C 6F F1 02 10 E2 02 07 00 00 01 00 00 89 E5
"""
# §1: for 1.156 this replaces vector 5 (identity)
IDENTITY_1156 = "A5 0E 6F F1 04 01 01 01 4A 00 6B 00 FF 00 38 0B 76 F7"

FRAMES = [bytes.fromhex(s) for s in GOLDEN.strip().splitlines()]
FRAMES_1156 = FRAMES[:4] + [bytes.fromhex(IDENTITY_1156)] + FRAMES[5:]


def test_vectors_match_the_specification():
    with open(SPEC) as f:
        lines = [s for s in f.read().splitlines() if s.startswith("A5 ")]
    assert [bytes.fromhex(s) for s in lines] == FRAMES
    assert len(FRAMES) == 24
    with open(SPEC) as f:
        assert IDENTITY_1156 in f.read()


def _check(frames):
    parser = nrf.FrameParser()
    for f in frames:
        assert f[1] + 4 == len(f)
        assert crc_hqx(f[:-2], 0) == int.from_bytes(f[-2:], "little")
        assert nrf.crc16_xmodem(f[:-2]) == int.from_bytes(f[-2:], "little")
        assert nrf.build_frame(f[4], f[5], f[6:-2], f[3]) == f
        got = [row for byte in f for row in parser.feed(bytes([byte]))]
        assert got == [(f[3], f[4], f[5], f[6:-2])]
        for split in range(len(f) + 1):
            sp = nrf.FrameParser()
            assert sp.feed(f[:split]) + sp.feed(f[split:]) == got
        assert not nrf.FrameParser().feed(f[:-1] + bytes([f[-1] ^ 1]))
    assert nrf.FrameParser().feed(b"".join(frames)) == [(f[3], f[4], f[5], f[6:-2]) for f in frames]


def test_spec_offline_check_all_24_and_1156():
    # the specification's ready-made check, for both vector sets
    _check(FRAMES)
    _check(FRAMES_1156)


def test_two_part_split_count():
    n = sum(len(f) + 1 for f in FRAMES)
    assert n == 406          # "406 two-part splits (including empty parts)"


def test_corrupt_crc_then_good_frame_resyncs():
    p = nrf.FrameParser()
    out = []
    for f in FRAMES:
        out += p.feed(f[:-2] + bytes([f[-2] ^ 0x55, f[-1]]))
        out += p.feed(f)
    assert out == [(f[3], f[4], f[5], f[6:-2]) for f in FRAMES]
    assert p.bad_crc == len(FRAMES)


def test_every_payload_bit_flip_is_rejected():
    for f in FRAMES:
        for i in range(1, len(f) - 2):
            bad = bytearray(f)
            bad[i] ^= 0x01
            assert nrf.FrameParser().feed(bytes(bad)) == [], (f.hex(), i)


def test_stream_with_noise_between_frames():
    noise = b"\x00\xa5\x0c\x6f\xff\xa5"
    stream = b"".join(noise + f for f in FRAMES_1156) + noise
    p = nrf.FrameParser()
    out = []
    for i in range(0, len(stream), 7):
        out += p.feed(stream[i:i + 7])
    assert out == [(f[3], f[4], f[5], f[6:-2]) for f in FRAMES_1156]


def test_partial_frame_expires_after_timeout():
    p = nrf.FrameParser()
    f = FRAMES[3]
    want = [(f[3], f[4], f[5], f[6:-2])]
    assert p.feed(f[:7], now_ms=0) == []
    # a truncated frame, then a whole one 300 ms later: the N74 assembly
    # timeout is 0x1000 ticks (250 ms); the stale head goes, the new frame stays
    assert p.feed(f, now_ms=300) == want
    assert p.expired == 1 and p.late == 0
    # within the timeout the halves join
    assert p.feed(f[:7], now_ms=400) == [] and len(p.feed(f[7:], now_ms=600)) == 1
    # noise after a stale head: dropped as well
    assert p.feed(f[:7], now_ms=1000) == []
    assert p.feed(b"\x00" * 40 + f, now_ms=1400) == want and p.expired == 2


def test_frame_split_around_a_reader_stall_is_kept():
    """The reader's clock is not the wire's: bytes wait in the UART ring while
    the event loop is busy. A frame whose second half is read 300 ms (or
    2 s) after its first half is still a good frame."""
    p = nrf.FrameParser()
    f = FRAMES[3]
    want = [(f[3], f[4], f[5], f[6:-2])]
    assert p.feed(f[:7], now_ms=0) == []
    assert p.feed(f[7:] + f, now_ms=300) == want * 2
    assert p.expired == 0 and p.late == 1 and p.dropped == 0
    # split inside the header: the head alone cannot be judged, it stays
    assert p.feed(f[:3], now_ms=1000) == []
    assert p.feed(f[3:], now_ms=3000) == want and p.late == 2
    # the rest arrives in two more reads, the first one still short
    assert p.feed(f[:5], now_ms=4000) == []
    assert p.feed(f[5:8], now_ms=4400) == [] and p.feed(f[8:], now_ms=4410) == want
    assert p.expired == 0


def test_app_and_trace_length_limits_are_separate():
    # a loader data packet: N = 0x89 (133-byte payload), beyond the application limit
    payload = bytes([0x26]) + bytes(132)
    f = bytearray(len(payload) + 8)
    f[0:6] = bytes((0xA5, len(payload) + 4, 0x6F, 0xF1, 2, 1))
    f[6:6 + len(payload)] = payload
    crc = nrf.crc16_xmodem(f, len(payload) + 6)
    f[-2] = crc & 0xFF
    f[-1] = crc >> 8
    assert nrf.FrameParser().feed(bytes(f)) == []
    assert len(nrf.FrameParser(max_n=nrf.TRACE_MAX_N).feed(bytes(f))) == 1


def mk_link():
    c = ManualClock(1767261600, 1000)
    tel = Telemetry(c)
    utc = UtcClock(c.ticks_ms)
    s = ByteStream()
    link = nrf.NrfLink(s, tel, clock=c, utc=utc)
    return c, tel, utc, s, link


def test_link_interprets_every_nrf_vector():
    c, tel, utc, s, link = mk_link()
    keys = []
    link.add_key_handler(lambda i, e: keys.append((i, e)))
    radio = []

    def ant(t, cmd, p):          # stands in for the ANT manager (scan, status, data)
        if (cmd == 0x10 and p[0] == 0xF3) or (cmd == 0x01 and p[0] == 0x17) or cmd == 0x78:
            radio.append((t, cmd, p))
            return True
        return False
    link.add_frame_handler(ant)
    for f in FRAMES_1156:
        if f[4] == 2:
            continue                         # ESP -> nRF requests
        link.feed(f)
    assert link.mode == 1
    assert link.reason == 6 and link.alive
    ident = link.identity
    assert ident["version"] == "1.156" and ident["version_k"] == 1156
    assert ident["node"] == 0x4A and ident["manufacturer"] == 0x6B
    assert ident["address"] == 1 and ident["boot"] is False
    assert ident["hw"] == 0 and ident["config"] == 0xFF and ident["fw_raw"] == (0x38, 0x0B)
    assert link.status_f0 == 1
    assert keys == [(4, 1), (0, 4), (0, 5)]
    assert link.battery_mv == 3900 and link.battery_pct == 50
    # vector 12: type 05 report after the set, month zero-based: 2026-09-17 12:58:01
    assert link.rtc_utc == timeutil_unix(2026, 9, 17, 12, 58, 1)
    assert link.mag_raw == [0x0201, 0x0403, 0x0605] and link.mag_otp == b"\x12\x34"
    assert link.accel_raw == [0, 0, 1024]
    assert link.temp_c == 22.5 and link.pressure_pa == 101325.0
    assert abs(tel.get("baro_alt")) < 0.01
    assert link.light_raw == 50
    assert link.ntc_c == 25.0
    assert link.gyro == [] and link.gyro_available is False
    assert link.unknown == 0 and link.rejects == {}
    assert [r[1] for r in radio] == [0x10, 0x01, 0x78]


def test_link_reads_1142_identity():
    c, tel, utc, s, link = mk_link()
    link.feed(FRAMES[4])
    assert link.identity["version"] == "1.142"
    assert link.fw == (0, 0x2A, 0x0B)


def test_esp_requests_built_by_the_link_match_vectors():
    c, tel, utc, s, link = mk_link()
    link.send(nrf.TYPE_SET, nrf.CMD_ANT, nrf.QUERY_SLAVE_MODE)
    link.power_on()
    link.feed(FRAMES[3])                     # reason: set_rtc needs the application
    link.set_rtc(timeutil_unix(2026, 9, 17, 12, 58, 0))
    link.panel_power(2)
    link.gps_power(1)
    tx = s.take()
    assert tx == FRAMES[0] + FRAMES[2] + FRAMES[10] + FRAMES[22] + FRAMES[23]


def timeutil_unix(*a):
    from c706.devices import timeutil
    return timeutil.unix_from_civil(*a)



def test_c_crc_path_matches_python(monkeypatch):
    # the device uses c7rt.crc16_xmodem (C); here a stand-in (binascii) takes
    # its place so the C branch of FrameParser._scan and crc16_xmodem runs
    import binascii
    from c706.devices import nrf as N
    monkeypatch.setattr(N, "_crc_c", lambda mv: binascii.crc_hqx(bytes(mv), 0))
    f = N.build_frame(4, 0x10, bytes.fromhex("E2020000FF0600FF"))
    monkeypatch.setattr(N, "_crc_c", None)
    assert N.build_frame(4, 0x10, bytes.fromhex("E2020000FF0600FF")) == f   # same bytes either way
    monkeypatch.setattr(N, "_crc_c", lambda mv: binascii.crc_hqx(bytes(mv), 0))
    p = N.FrameParser()
    got = p.feed(f + f[:-1] + bytes([f[-1] ^ 1]) + f)
    assert len(got) == 2 and p.bad_crc >= 1
    assert got[0] == (f[3], f[4], f[5], f[6:-2])
