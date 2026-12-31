# SPDX-License-Identifier: GPL-3.0-or-later
"""c706.phone.ams: the parsers against byte layouts from Apple's AMS
specification, and AmsMedia over the emulated iPhone (sim/phone_emu.py) on
the real Central: registration, track and player updates, truncated values
read through Entity Attribute, supported commands and command writes."""

import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from sim import ble_emu, phone_emu  # noqa: E402
from sim.testing import run_virtual  # noqa: E402

from c706.ble.central import Central  # noqa: E402
from c706.phone import ams  # noqa: E402
from c706.phone.media import MediaState  # noqa: E402


# ---- parsers (byte layouts from the AMS specification) ---------------------------


def test_entity_update_notification_layout():
    # EntityIDTrack (2), TrackAttributeIDTitle (2), flags 0, "Holocene"
    assert ams.parse_entity_update(b"\x02\x02\x00Holocene") == (2, 2, 0, "Holocene")
    # truncated flag, UTF-8 value cut inside "í" (0xC3 0xAD): the partial byte is dropped
    r = ams.parse_entity_update(b"\x02\x02\x01Hopp\xc3")
    assert r == (2, 2, 1, "Hopp")
    assert ams.parse_entity_update(b"\x00\x01\x00") == (0, 1, 0, "")     # empty value
    assert ams.parse_entity_update(b"\x02\x02") is None
    assert ams.parse_entity_update(b"") is None


def test_utf8_trim():
    assert ams.utf8_trim(b"abc") == b"abc"
    assert ams.utf8_trim("é".encode()) == "é".encode()
    assert ams.utf8_trim(b"x\xe2\x82") == b"x"                 # 3-byte "€" cut after 2
    assert ams.utf8_trim("€".encode()) == "€".encode()
    assert ams.utf8_trim(b"x\xf0\x9f\x8e") == b"x"             # 4-byte emoji cut after 3
    assert ams.decode_text(b"o\xffk") == "o?k"                  # not UTF-8 at all


def test_playback_info_and_numbers():
    # PlayerAttributeIDPlaybackInfo: "PlaybackState,PlaybackRate,ElapsedTime"
    assert ams.parse_playback_info("1,1.0,12.345") == (1, 1.0, 12.345)
    assert ams.parse_playback_info("0,0.0,90.5") == (0, 0.0, 90.5)
    assert ams.parse_playback_info("3,2.0,1") == (3, 2.0, 1.0)
    assert ams.parse_playback_info("") == (None, None, None)    # no player
    assert ams.parse_playback_info("1,,") == (1, None, None)
    assert ams.parse_float("0.75") == 0.75
    assert ams.parse_float("") is None and ams.parse_float("x") is None


def test_command_and_registration_bytes():
    assert ams.entity_update_cmd(ams.ENT_TRACK, ams.TRACK_ATTRS) == b"\x02\x00\x01\x02\x03"
    assert ams.entity_update_cmd(ams.ENT_PLAYER, ams.PLAYER_ATTRS) == b"\x00\x00\x01\x02"
    assert ams.entity_attribute_cmd(ams.ENT_TRACK, ams.TRACK_TITLE) == b"\x02\x02"
    assert ams.remote_command(ams.CMD_NEXT) == b"\x03"
    assert ams.parse_remote_commands(b"\x00\x01\x02\x03\x04\x05\x06") == [0, 1, 2, 3, 4, 5, 6]
    assert ams.parse_remote_commands(b"\x02\x7f") == [2]          # unknown ids ignored
    assert ams.COMMAND_IDS == {"play_pause": 2, "next": 3, "prev": 4, "vol_up": 5, "vol_down": 6}


def test_apply_keeps_media_state_contract():
    ticks = [1000]
    m = ams.AmsMedia(ticks=lambda: ticks[0], spawn=lambda c: c.close())
    s = m.state
    assert isinstance(s, MediaState) and s.status == "No phone connected" and not s.connected
    v0 = s.version
    m.apply(ams.ENT_TRACK, ams.TRACK_TITLE, "Teardrop")
    m.apply(ams.ENT_TRACK, ams.TRACK_ARTIST, "Massive Attack")
    m.apply(ams.ENT_TRACK, ams.TRACK_ALBUM, "Mezzanine")
    m.apply(ams.ENT_TRACK, ams.TRACK_DURATION, "330.5")
    m.apply(ams.ENT_PLAYER, ams.PLAYER_PLAYBACK, "1,1.0,10.0")
    m.apply(ams.ENT_PLAYER, ams.PLAYER_VOLUME, "0.25")
    assert (s.title, s.artist, s.album, s.duration_s) == ("Teardrop", "Massive Attack", "Mezzanine", 330.5)
    assert s.playing and s.volume == 0.25 and s.track_seq == 2 and s.version > v0
    ticks[0] += 2500
    assert abs(m.position() - 12.5) < 1e-6                     # extrapolated while playing
    m.apply(ams.ENT_PLAYER, ams.PLAYER_PLAYBACK, "0,0.0,12.6")
    ticks[0] += 5000
    assert m.position() == 12.6 and not s.playing
    m.apply(ams.ENT_PLAYER, ams.PLAYER_VOLUME, "7")
    assert s.volume == 1.0
    m.apply(ams.ENT_TRACK, ams.TRACK_DURATION, "")
    assert s.duration_s is None
    seq = s.track_seq
    m.apply(ams.ENT_TRACK, ams.TRACK_TITLE, "Teardrop")          # same title: no new track
    assert s.track_seq == seq
    # not connected: commands are refused
    assert not m.command("next") and not m.available("next")


def test_command_choice_from_supported_list():
    m = ams.AmsMedia(spawn=lambda c: c.close())
    m.state.connected = True
    assert m.available("next")                                  # not told yet: try
    m._on_rc(bytes((0, 1, 4)))                                  # play, pause, previous only
    assert not m.available("next") and m.available("prev") and m.available("play_pause")
    assert m.command_id("play_pause") == ams.CMD_PLAY
    m.state.playing = True
    assert m.command_id("play_pause") == ams.CMD_PAUSE
    m._on_rc(b"")
    assert not m.available("play_pause")
    assert not m.available("bogus")


# ---- AmsMedia over the emulated iPhone ------------------------------------------------


def link_rig(mtu=185):
    radio = ble_emu.Radio([])
    ble = Central(radio, None)
    phone = phone_emu.FakePhone(mtu=mtu)
    phone.radio = radio
    radio.add(phone)
    ble.configure_security(bond=True, le_secure=True, mitm=False)
    ble.start()
    got = {}
    ble.on_incoming = lambda c: got.setdefault("conn", c)
    ble.advertise(20000, b"\x02\x01\x06", b"")
    return radio, ble, phone, got


def test_ams_over_the_emulated_phone():
    async def go(clock):
        radio, ble, phone, got = link_rig()
        phone.bond = None
        phone.connect()
        await asyncio.sleep(0.3)
        conn = got["conn"]
        m = ams.AmsMedia(ticks=clock.ticks_ms)
        # before encryption the phone refuses: status says so, not connected
        assert not await m.attach(conn)
        assert not m.state.connected and m.state.status == "Media service not available"
        assert await conn.pair()                                 # just works here (mitm off)
        assert await m.attach(conn)
        await asyncio.sleep(0.3)
        s = m.state
        assert s.connected and s.title == "Holocene" and s.artist == "Bon Iver"
        assert s.album == "Bon Iver, Bon Iver" and s.duration_s == 337.0
        assert s.playing and s.volume == 0.5 and s.player == "Music"
        assert s.commands == [0, 1, 2, 3, 4, 5, 6, 9, 10]
        assert phone.eu_track == (0, 1, 2, 3) and phone.eu_player == (0, 1, 2)
        # commands from the C706
        assert m.command("next")
        await asyncio.sleep(0.3)
        assert phone.commands == [ams.CMD_NEXT] and s.title.startswith("Hopp")
        assert s.title == "Hoppípolla" and s.artist == "Sigur Rós"
        assert m.command("play_pause")
        await asyncio.sleep(0.3)
        assert not phone.playing and not s.playing
        assert m.command("vol_up")
        await asyncio.sleep(0.3)
        assert abs(s.volume - 0.5625) < 0.01
        # changes made on the phone arrive as notifications
        phone.set_track(3)
        await asyncio.sleep(0.3)
        assert s.title == "Teardrop" and s.album == "Mezzanine"
        # the last track: the phone stops offering "next"
        phone.set_track(4)
        await asyncio.sleep(0.5)
        assert ams.CMD_NEXT not in s.commands and not m.available("next")
        assert not m.command("next")
        # its long title arrives truncated, then whole through Entity Attribute
        assert s.title == phone.playlist[4][0]
        # link lost
        phone.dropped = True
        await asyncio.sleep(2.5)
        assert not conn.connected
        m.detach()
        assert not s.connected and s.status == "No phone connected"
    run_virtual(go)


def test_truncated_title_read_back_at_small_mtu():
    async def go(clock):
        radio, ble, phone, got = link_rig(mtu=40)
        phone.connect()
        await asyncio.sleep(0.3)
        conn = got["conn"]
        assert conn.mtu == 40
        await conn.pair()
        phone.index = 4
        m = ams.AmsMedia(ticks=clock.ticks_ms)
        seen = []
        orig = m.apply

        def spy(e, a, v):
            if e == ams.ENT_TRACK and a == ams.TRACK_TITLE:
                seen.append(v)
            orig(e, a, v)
        m.apply = spy
        assert await m.attach(conn)
        await asyncio.sleep(0.5)
        full = phone.playlist[4][0]
        # the notification carries MTU - 6 = 34 bytes, flagged truncated; the read
        # returns up to MTU - 1 = 39 bytes (no long read in MicroPython 1.29)
        assert seen[0] == full[:34]
        assert seen[-1] == full.encode()[:39].decode()
        assert m.state.title == seen[-1]
    run_virtual(go)
