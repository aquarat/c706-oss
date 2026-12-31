# SPDX-License-Identifier: GPL-3.0-or-later
"""c706.ble.peripheral and c706.ble.bonds over the emulated radio: the
contract other services code against (register / on_write / notify / mtu /
listeners), handle mapping, value buffers, advertising payloads, Service
Changed, the bond store in internal flash and the connection budget."""

import asyncio
import json
import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from sim import ble_emu, phone_emu  # noqa: E402
from sim.testing import run_virtual  # noqa: E402

from c706.ble import bonds, peripheral as P, uuids  # noqa: E402
from c706.ble.central import Central, IO_DISPLAY_ONLY  # noqa: E402

SVC = "0000c706-1111-2222-3333-444455556666"
CTRL = "0000c706-1111-2222-3333-444455550001"
DATA = "0000c706-1111-2222-3333-444455550002"


@pytest.fixture(autouse=True)
def fresh_peripheral():
    P.reset()
    yield
    P.reset()


def rig(services=True):
    radio = ble_emu.Radio([])
    ble = Central(radio, None)
    p = P.get()
    hs = None
    if services:
        hs = P.register(SVC, [(CTRL, P.FLAG_WRITE | P.FLAG_WRITE_ENCRYPTED, 64),
                              (DATA, P.FLAG_NOTIFY | P.FLAG_INDICATE | P.FLAG_READ)])
    phone = phone_emu.FakePhone()
    phone.radio = radio
    radio.add(phone)
    return radio, ble, p, hs, phone


class Ears:
    def __init__(self):
        self.ev = []

    def on_connect(self, h, enc, bonded):
        self.ev.append(("connect", h, enc, bonded))

    def on_encrypted(self, h, bonded):
        self.ev.append(("enc", h, bonded))

    def on_disconnect(self, h):
        self.ev.append(("disc", h))


def test_register_handles_follow_nimble_layout_and_map():
    radio, ble, p, hs, phone = rig()
    # GAP 1..5, GATT 6..13; service decl 14, CTRL decl 15 value 16, DATA decl 17 value 18 CCCD 19
    assert hs == (16, 18)
    # the same definition again (soft reboot) gives the same handles; another is refused later
    assert P.register(SVC, [(CTRL, P.FLAG_WRITE | P.FLAG_WRITE_ENCRYPTED, 64),
                            (DATA, P.FLAG_NOTIFY | P.FLAG_INDICATE | P.FLAG_READ)]) == hs
    with pytest.raises(ValueError):
        P.register(SVC, [(CTRL, P.FLAG_READ)])
    assert P.start(ble)
    assert P.started()
    with pytest.raises(RuntimeError):
        P.register("0000c706-1111-2222-3333-4444555500ff", [(CTRL, P.FLAG_READ)])
    assert p._map == {16: 16, 18: 18}
    assert p.sc_handle == ble_emu.SC_HANDLE == 8
    # writable characteristic: buffer set to max_len; others to the default 244
    assert radio.server_buf[16] == 64 and radio.server_buf[18] == P.DEFAULT_LEN
    # one gatts_register_services with both characteristics and their flags
    (svc_u, chars), = radio.services_registered
    assert uuids.canon(svc_u) == SVC and [c[1] for c in chars] == [0x1008, 0x0032]


def test_stack_handles_differing_from_the_layout_are_mapped():
    radio, ble, p, hs, phone = rig()
    real = radio.gatts_register_services

    def shifted(services):
        r = real(services)
        return tuple(tuple(h + 4 for h in s) for s in r)
    radio.gatts_register_services = shifted
    radio.server = {}
    P.start(ble)
    assert p._map == {16: 20, 18: 22}
    assert p.sc_handle == 12          # first value handle - 8
    radio.server[20] = b""
    radio.server[22] = b""
    radio.server_buf[20] = 64
    p.write(18, b"x")
    assert radio.server[22] == b"x"


def test_write_notify_mtu_listeners_over_the_radio():
    async def go(clock):
        radio, ble, p, hs, phone = rig()
        ctrl, data = hs
        got = []
        P.on_write(ctrl, lambda c, d: got.append((c, d)))
        ears = Ears()
        P.add_listener(ears)
        ble.configure_security(bond=True, le_secure=True, mitm=True, io=IO_DISPLAY_ONLY)
        P.start(ble)
        ble.start()
        P.get().advertise(20000, b"\x02\x01\x06", b"")
        link = phone.connect()
        assert link is not None and radio.advertising is None   # advertising stops on connect
        await asyncio.sleep(0.3)
        h = link.handle
        assert P.connections() == [h]
        assert ears.ev[0] == ("connect", h, False, False)
        assert P.mtu(h) == 185                     # the phone exchanged its MTU
        # encrypted characteristic: refused before encryption
        assert phone.write(ctrl, b"hello") == ble_emu.ATT_INSUFFICIENT_ENC
        link.encrypted = True
        # three writes back to back: all delivered, in order, longer than 20 bytes
        long = bytes(range(60))
        assert phone.write(ctrl, b"one") == 0
        assert phone.write(ctrl, b"two") == 0
        assert phone.write(ctrl, long) == 0
        await asyncio.sleep(0.05)
        assert got == [(h, b"one"), (h, b"two"), (h, long)]
        assert P.notify(h, data, b"abc")
        assert P.indicate(h, data, b"def")
        assert P.indications_pending(h) == 1
        await asyncio.sleep(0.1)
        assert P.indications_pending(h) == 0
        assert phone.rx == [(18, b"abc", "n"), (18, b"def", "i")]
        with pytest.raises(ValueError):
            P.notify(h, data, bytes(183))
        radio.congested = True
        assert not P.notify(h, data, b"x")         # ENOMEM: try later
        radio.congested = False
        P.write(data, b"value")
        assert P.read(data) == b"value"
        assert P.connection(h).role == "peripheral"
        phone.dropped = True
        await asyncio.sleep(2.5)
        assert ("disc", h) in ears.ev
        assert P.connections() == [] and not P.notify(h, data, b"x")
    run_virtual(go)


def test_writes_beyond_the_default_buffer_are_cut_without_set_buffer():
    radio = ble_emu.Radio([])
    (h,), = radio.gatts_register_services(((0x1234, ((0x2345, 0x0008),)),))
    link = ble_emu.Link(radio, 0, None)
    link.encrypted = True
    radio.peer_write(link, h, bytes(40))
    assert len(radio.server[h]) == 20              # MicroPython's default, rowing finding 6
    radio.gatts_set_buffer(h, 64)
    radio.peer_write(link, h, bytes(40))
    assert len(radio.server[h]) == 40


def test_service_changed_handle_and_indication():
    async def go(clock):
        radio, ble, p, hs, phone = rig()
        P.start(ble)
        ble.start()
        P.get().advertise(20000, b"\x02\x01\x06", b"")
        link = phone.connect()
        await asyncio.sleep(0.2)
        assert p.service_changed(link.handle)
        assert radio.server_tx[-1] == (link.handle, 8, b"\x01\x00\xff\xff", "i")
    run_virtual(go)


def test_no_services_registered():
    radio, ble, p, hs, phone = rig(services=False)
    assert P.start(ble)
    assert radio.services_registered is None       # nothing to register
    assert p.sc_handle == 8 and p.app_service() is None


def test_advertising_payloads_fit_and_carry_the_uuids():
    for faces in (P.adv_faces("C706", SVC, True), P.adv_faces("C706", SVC, False),
                  P.adv_faces("C706", None, True), P.adv_faces("C706", None, False)):
        for adv, rsp in faces:
            assert len(adv) <= 31 and len(rsp) <= 31
    from c706.ble import adv as advmod
    pairing = P.adv_faces("C706", SVC, True)
    a, r = pairing[0]
    fa = dict((t, v) for t, v in advmod.fields(a))
    fr = dict((t, v) for t, v in advmod.fields(r))
    assert fa[0x01] == b"\x06"
    assert fa[0x15] == uuids.to_le(P.ANCS_SERVICE)
    assert fa[0x19] == b"\x81\x04"                 # cycling computer
    assert fa[0x09] == b"C706"
    assert fr[0x15] == uuids.to_le(P.AMS_SERVICE)
    a2, r2 = pairing[1]
    assert dict(advmod.fields(a2))[0x07] == uuids.to_le(SVC)
    assert dict(advmod.fields(r2))[0x15] == uuids.to_le(P.AMS_SERVICE)
    (a3, r3), = P.adv_faces("C706", SVC, False)
    assert dict(advmod.fields(a3))[0x07] == uuids.to_le(SVC)
    # a long name is shortened, never overflowing
    adv, rsp = P.build_adv("Magene C706 bike computer", [(0x15, P.ANCS_SERVICE)])
    assert len(adv) <= 31 and dict(advmod.fields(adv)).get(0x08)


def test_signature_changes_with_the_table():
    P.register(SVC, [(CTRL, P.FLAG_WRITE)])
    s1 = P.get().signature()
    P.reset()
    P.register(SVC, [(CTRL, P.FLAG_WRITE | P.FLAG_NOTIFY)])
    assert P.get().signature() != s1
    P.reset()
    P.register(SVC, [(CTRL, P.FLAG_WRITE)])
    assert P.get().signature() == s1


def test_fake_peripheral_api():
    fp = P.install(P.FakePeripheral())
    ctrl, data = P.register(SVC, [(CTRL, P.FLAG_WRITE, 32), (DATA, P.FLAG_NOTIFY)])
    got = []
    P.on_write(ctrl, lambda c, d: got.append((c, d)))
    ears = Ears()
    P.add_listener(ears)
    fp.start()
    with pytest.raises(RuntimeError):
        P.register("0000c706-1111-2222-3333-4444555500ff", [(CTRL, P.FLAG_READ)])
    h = fp.connect(encrypted=False, bonded=True, mtu=23)
    fp.encrypt(h)
    fp.phone_write(h, ctrl, bytes(40))
    assert got == [(h, bytes(32))]
    assert P.mtu(h) == 23
    with pytest.raises(ValueError):
        P.notify(h, data, bytes(21))
    fp.set_mtu(h, 185)
    assert P.notify(h, data, b"x") and fp.sent == [(h, data, b"x", "n")]
    fp.congested = True
    assert not P.notify(h, data, b"y")
    fp.disconnect(h)
    assert ears.ev == [("connect", h, False, True), ("enc", h, True), ("disc", h)]
    assert not P.notify(h, data, b"z")


# ---- bonds ------------------------------------------------------------------


class FakeNvs:
    def __init__(self):
        self.blobs = {}
        self.commits = 0

    def get_blob(self, key, buf):
        if key not in self.blobs:
            raise OSError(-4354)          # ESP_ERR_NVS_NOT_FOUND
        b = self.blobs[key]
        if len(b) > len(buf):
            raise OSError(-4364)
        buf[:len(b)] = b
        return len(b)

    def set_blob(self, key, data):
        self.blobs[key] = bytes(data)

    def commit(self):
        self.commits += 1

    def erase_key(self, key):
        self.blobs.pop(key, None)


PHONE_KEY = b"\x00" + bytes((0x01, 0x00, 0x00, 0xff, 0x06, 0xc7))
SENSOR_KEY = b"\x01" + bytes((0x01, 0x00, 0xe0, 0xb1, 0x06, 0xc7))


def test_bond_store_in_nvs_round_trip():
    nvs = FakeNvs()
    kv = bonds.NvsKV(nvs=nvs)
    s = bonds.BondStore(kv)
    assert s.items == [] and s.phones == []
    s.set(2, PHONE_KEY, b"\x02" * 80)
    s.set(1, PHONE_KEY, b"\x01" * 80)
    s.add_phone("c7:06:ff:00:00:01", "Rider's iPhone")
    s.gatt = "abcd1234"
    assert s.save() and nvs.commits == 1
    s2 = bonds.BondStore(bonds.NvsKV(nvs=nvs))
    assert s2.get(2, 0, PHONE_KEY) == b"\x02" * 80
    assert s2.get(2, 0, None) == b"\x02" * 80      # enumeration by index (IRK restore)
    assert s2.phones == [{"addr": "c7:06:ff:00:00:01", "name": "Rider's iPhone"}]
    assert s2.has_peer(bytes((0xc7, 0x06, 0xff, 0x00, 0x00, 0x01)))
    assert s2.peer_addrs() == ["c7:06:ff:00:00:01"]
    assert s2.gatt == "abcd1234"
    assert len(nvs.blobs["bonds"]) < 1500


def test_bond_store_file_backend_is_atomic(tmp_path):
    path = os.path.join(str(tmp_path), "flash", "ble_bonds.json")
    s = bonds.BondStore(bonds.FileKV(path))
    s.set(2, PHONE_KEY, b"\x02" * 80)
    assert s.save()
    assert not [n for n in os.listdir(os.path.dirname(path)) if n != "ble_bonds.json"]
    doc = json.load(open(path))
    assert doc["secrets"][0][0] == 2
    # a damaged file loads as empty rather than failing the boot
    open(path, "w").write("{not json")
    assert bonds.BondStore(bonds.FileKV(path)).items == []


def test_open_kv_uses_flash_root_not_storage(tmp_path):
    class H:
        flash_root = os.path.join(str(tmp_path), "flash")
        storage_root = os.path.join(str(tmp_path), "sd")
    kv = bonds.open_kv(H())
    assert isinstance(kv, bonds.FileKV) and kv.path.startswith(H.flash_root)
    assert bonds.open_kv(object()) is None         # no internal flash known: RAM only


def test_forget_phones_keeps_sensor_keys_and_migration_blanks_old(tmp_path):
    from c706.ble.central import SecretStore
    old_path = os.path.join(str(tmp_path), "sd", "ble_secrets.json")
    os.makedirs(os.path.dirname(old_path))
    old = SecretStore(old_path)
    old.set(2, SENSOR_KEY, b"\x05" * 80)
    old.set(2, PHONE_KEY, b"\x02" * 80)
    old.save()
    s = bonds.BondStore(bonds.FileKV(os.path.join(str(tmp_path), "flash", "b.json")))
    assert s.migrate_from(SecretStore(old_path)) == 2
    assert SecretStore(old_path).items == []       # forgotten keys cannot come back from it
    assert s.migrate_from(SecretStore(old_path)) == 0
    s.add_phone("c7:06:ff:00:00:01")
    n = s.forget_phones(keep=["c7:06:b1:e0:00:01"])
    assert n == 1 and s.phones == []
    assert s.get(2, 0, SENSOR_KEY) is not None and s.get(2, 0, PHONE_KEY) is None


def test_phone_record_cap():
    s = bonds.BondStore(None)
    for i in range(bonds.MAX_PHONES + 1):
        a = "c7:06:ff:00:00:%02x" % i
        s.set(2, b"\x00" + bytes(reversed(bytes.fromhex(a.replace(":", "")))), b"\x02")
        s.add_phone(a)
    assert len(s.phones) == bonds.MAX_PHONES
    assert not s.has_peer(bytes.fromhex("c706ff000000"))     # the oldest phone's keys went too


# ---- connection budget ---------------------------------------------------------


def test_sensor_links_leave_one_for_the_phone():
    async def go(clock):
        radio = ble_emu.Radio([])
        ble = Central(radio, None, max_connections=3)
        ble.reserve = 1
        ble.start()
        assert ble.links_free() == 2
        from c706.ble.central import Connection
        ble.conns[0] = Connection(ble, 0, 0, b"\x01" * 6)
        ble.conns[1] = Connection(ble, 1, 0, b"\x02" * 6)
        assert ble.links_free() == 0
        with pytest.raises(OSError) as e:
            await ble.connect(0, b"\x03" * 6, timeout_ms=100)
        assert e.value.args[0] == 12               # ENOMEM: the third link is the phone's
        # once the phone is connected it no longer holds a reservation
        ble.conns[2] = Connection(ble, 2, 0, b"\x04" * 6, role="peripheral")
        assert ble._reserved() == 0
        assert ble.links_free() == 0               # 2 sensors + the phone
        del ble.conns[1]
        assert ble.links_free() == 1               # 1 sensor + the phone
        del ble.conns[2]                           # phone gone: its link is held again
        assert ble.links_free() == 1
    run_virtual(go)
