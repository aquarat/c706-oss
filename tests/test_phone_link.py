# SPDX-License-Identifier: GPL-3.0-or-later
"""The phone link end to end in the simulator (c706.main on the emulated
radio, sim/phone_emu.py as the iPhone): bonded reconnect at boot and after
a reboot, keys in internal flash, pairing with the passkey screen, a wrong
passkey, pairing refused outside the window, Forget phone, Service Changed
after a table change, advertising policy, AXS keys driving AMS, the track
popup, and coexistence with BLE sensor links."""

import asyncio
import json
import os

import pytest

import test_ui_helpers as H
from sim import phone_emu
from sim.testing import flat_tape, run_virtual
from sim.world import Simulator

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)


async def boot(clock, tmp_path, bonded=True, ble_sensors=(), track_s=None, secs=4.0):
    s = Simulator(flat_tape(900), clock, workdir=str(tmp_path), app="main", ble_sensors=ble_sensors)
    phone = phone_emu.attach(s, bonded=bonded, track_s=track_s)
    s.start()
    await asyncio.sleep(secs)
    assert s.app_error is None, s.app_error
    return s, phone, s.hal.app


def bond_file(tmp_path):
    return os.path.join(str(tmp_path), "flash", "ble_bonds.json")


def test_bonded_phone_reconnects_at_boot_and_after_reboot(tmp_path):
    async def go(clock):
        s, phone, app = await boot(clock, tmp_path)
        st = app.media.state
        assert st.connected and st.title == "Holocene" and st.artist == "Bon Iver"
        assert app.phone.state() == "connected"
        assert phone.restores == 1 and phone.pairings == 0
        assert app.media.state.player == "Music"
        # keys live in internal flash, not on the eMMC
        doc = json.load(open(bond_file(tmp_path)))
        assert doc["secrets"] and doc["gatt"]
        assert not os.path.exists(os.path.join(str(tmp_path), "sd", "c706", "config",
                                               "ble_secrets.json")) or \
            not json.load(open(os.path.join(str(tmp_path), "sd", "c706", "config",
                                            "ble_secrets.json")))["secrets"]
        # reboot: the phone link drops, the C706 advertises again, the phone comes back
        await s.restart_app("test reboot")
        await asyncio.sleep(4.0)
        app2 = s.hal.app
        assert app2 is not app and s.app_error is None
        assert app2.media.state.connected and app2.media.state.title == "Holocene"
        assert phone.restores == 2 and phone.pairings == 0
        await s.shutdown()
    run_virtual(go)


def test_pairing_with_passkey_screen(tmp_path):
    async def go(clock):
        from c706.phone import menu as PM
        s, phone, app = await boot(clock, tmp_path, bonded=False)
        radio = s.ble_radio
        assert app.phone.state() == "idle"
        assert radio.advertising is None               # nothing to reconnect to: silent
        PM.open_pairing(app)
        ps = app.popup
        await asyncio.sleep(0.3)
        assert radio.advertising is not None and radio.advertising[0] == 20000
        adv = radio.advertising[1]
        from c706.ble import uuids
        assert uuids.to_le("7905f431-b5ce-4e99-a40f-4b1e122d00d0") in adv    # ANCS solicited
        phone_emu.command(s, "pair")
        await asyncio.sleep(1.0)
        # the C706 shows the passkey it gave its stack; the phone asks the user for it
        assert app.phone.passkey is not None and app.phone.passkey == phone.shown_passkey
        assert app.popup is ps and ps._lines()[1] == app.phone.passkey
        await asyncio.sleep(4.0)
        assert phone.pairings == 1 and phone.bond is not None
        assert app.phone.pair_result == "ok" and not app.phone.pairing()
        assert app.media.state.connected and app.media.state.title == "Holocene"
        doc = json.load(open(bond_file(tmp_path)))
        assert len(doc["secrets"]) == 2 and doc["phones"][0]["name"] == "iPhone"
        assert ("Paired", "iPhone") in app.phone.rows()
        await asyncio.sleep(3.0)
        assert app.popup is None                        # result shown, then closed
        await s.shutdown()
    run_virtual(go)


def test_wrong_passkey_fails(tmp_path):
    async def go(clock):
        s, phone, app = await boot(clock, tmp_path, bonded=False)
        app.phone.pair_start()
        phone.typed = 123
        phone_emu.command(s, "pair")
        await asyncio.sleep(5.0)
        assert phone.failed_pairings >= 1 and phone.bond is None and phone.pairings == 0
        assert not app.media.state.connected
        assert not app.phone.bonded()
        await s.shutdown()
    run_virtual(go)


def test_pairing_refused_outside_the_window(tmp_path):
    async def go(clock):
        s, phone, app = await boot(clock, tmp_path)
        assert app.media.state.connected
        # the rider forgets the C706 on the phone only; the phone tries to pair again
        phone.forget()
        phone.want_pair = True
        await asyncio.sleep(5.0)
        assert app.phone.refused >= 1
        assert not app.media.state.connected
        assert phone.pairings == 0
        notes = [app.banner.title if app.banner else None] + [n[0] for n in app._notes]
        assert "Phone pairing refused" in notes
        await s.shutdown()
    run_virtual(go)


def test_forget_phone(tmp_path):
    async def go(clock):
        s, phone, app = await boot(clock, tmp_path)
        assert app.media.state.connected
        app.phone.forget()
        await asyncio.sleep(3.0)
        assert not app.media.state.connected and not app.phone.bonded()
        assert app.phone.state() == "idle"
        assert s.ble_radio.advertising is None and phone.link is None
        doc = json.load(open(bond_file(tmp_path)))
        assert doc["secrets"] == [] and doc["phones"] == []
        await s.shutdown()
    run_virtual(go)


def test_service_changed_sent_once_after_a_table_change(tmp_path):
    async def go(clock):
        s, phone, app = await boot(clock, tmp_path)
        assert not [t for t in s.ble_radio.server_tx if t[1] == 8]
        await s.shutdown()
        # a firmware with another table bonded this phone
        path = bond_file(tmp_path)
        doc = json.load(open(path))
        doc["gatt"] = "0badc0de"
        json.dump(doc, open(path, "w"))
        s, phone, app = await boot(clock, tmp_path)
        sc = [t for t in s.ble_radio.server_tx if t[1] == 8]
        assert sc and sc[0][2] == b"\x01\x00\xff\xff" and sc[0][3] == "i"
        assert app.phone.sc_sent == 1
        assert json.load(open(path))["sc_pending"] == []
        await s.restart_app("again")
        await asyncio.sleep(4.0)
        assert s.hal.app.phone.sc_sent == 0             # told once, not on every connect
        await s.shutdown()
    run_virtual(go)


def test_advertising_fast_then_slow_while_the_phone_is_away(tmp_path):
    async def go(clock):
        s, phone, app = await boot(clock, tmp_path)
        radio = s.ble_radio
        assert radio.advertising is None                # connected: not advertising
        phone.dropped = True
        await asyncio.sleep(3.0)
        assert not app.media.state.connected
        assert radio.advertising[0] == 20000
        assert app.phone.state() == "waiting"
        await asyncio.sleep(31.0)
        assert radio.advertising[0] == 417500
        phone.dropped = False
        await asyncio.sleep(3.0)
        assert app.media.state.connected
        await s.shutdown()
    run_virtual(go)


def test_axs_button_skips_track_and_popup_follows(tmp_path):
    async def go(clock):
        s, phone, app = await boot(clock, tmp_path)
        from c706 import controls as C
        app.controls.set_action("axs:f2", C.DOUBLE, "music_next")
        # what the AXS decoder reports for a double press of "ANT+ Function 2"
        app.controls.press("axs:f2", C.DOUBLE)
        await asyncio.sleep(0.8)
        assert phone.commands == [3] and phone.index == 1
        # key feedback first, then the new track's popup
        await asyncio.sleep(0.5)
        from c706.ui.nowplaying import TrackBanner
        b = app.banner
        assert isinstance(b, TrackBanner) and b.title == "Hoppípolla" and b.line1 == "Sigur Rós"
        await asyncio.sleep(4.0)
        assert app.banner is None
        # a track change on the phone itself
        phone.next()
        await asyncio.sleep(1.0)
        assert app.banner is not None and app.banner.title == "Midnight City"
        await s.shutdown()
    run_virtual(go)


def test_phone_and_ble_sensors_share_the_radio(tmp_path):
    async def go(clock):
        s, phone, app = await boot(clock, tmp_path, ble_sensors=("hr", "power", "csc"), secs=3.0)
        sm = app.sensors
        ble = s.hal.ble
        assert ble.reserve == 1
        assert app.media.state.connected
        # pair the emulated sensors through the manager's search
        sm.scan(True)
        await asyncio.sleep(4.0)
        for d in sm.found():
            sm.pair(d["id"])
        sm.scan(False)
        await asyncio.sleep(10.0)
        kinds = [x.kind for x in sm.ble_sensors if x.state == "connected"]
        assert sorted(kinds) == ["csc", "hr", "power"]
        roles = sorted(c.role for c in ble.connections())
        assert roles == ["central", "central", "central", "peripheral"]
        assert ble.links_free() == ble.max_connections - 4
        assert app.media.state.connected and app.tel.get("hr")
        await s.shutdown()
    run_virtual(go)
