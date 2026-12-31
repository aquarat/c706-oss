# SPDX-License-Identifier: GPL-3.0-or-later
"""AMS parsers and backend, the bond store, the peripheral registration and
advertising payloads, and a whole phone link over the emulated radio (AMS
attach, a command, a notification) under the MicroPython unix port; the same
script under CPython must agree. Skipped until tools/mpunix.sh has built
build/mpunix/micropython."""

import json
import os
import subprocess
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "src")
MPY = os.environ.get("C706_MPUNIX", os.path.join(ROOT, "build", "mpunix", "micropython"))

SCRIPT = r'''
import sys
sys.path.insert(0, sys.argv[1])
sys.path.insert(0, sys.argv[3] + "/sim")
ROOT = sys.argv[2]
import json
import asyncio
from c706.phone import ams
from c706.ble import bonds, peripheral as P
from c706.ble.central import Central
import ble_emu

res = {}
res["eu"] = list(ams.parse_entity_update(b"\x02\x02\x01Hopp\xc3\xad"))
res["eu_cut"] = list(ams.parse_entity_update(b"\x02\x02\x01Hopp\xc3"))
res["pb"] = list(ams.parse_playback_info("1,1.0,12.5"))
res["rc"] = ams.parse_remote_commands(b"\x00\x02\x03\x7f")
m = ams.AmsMedia(ticks=lambda: 5000, spawn=lambda c: None)
m.apply(2, 2, "Teardrop")
m.apply(2, 3, "330.5")
m.apply(0, 1, "1,1.0,10.0")
res["state"] = [m.state.title, m.state.duration_s, m.state.playing, m.position(), m.state.track_seq]

kv = bonds.FileKV(ROOT + "/flash/b.json")
s = bonds.BondStore(kv)
s.set(2, b"\x00\x01\x00\x00\xff\x06\xc7", b"\x02" * 8)
s.add_phone("c7:06:ff:00:00:01", "iPhone")
s.save()
s2 = bonds.BondStore(bonds.FileKV(ROOT + "/flash/b.json"))
res["bonds"] = [len(s2.items), s2.peer_addrs(), s2.has_peer(b"\xc7\x06\xff\x00\x00\x01"),
                s2.forget_phones(), s2.phones]

P.reset()
hs = P.register("0000c706-1111-2222-3333-444455556666",
                [("0000c706-1111-2222-3333-444455550001", P.FLAG_WRITE, 64),
                 ("0000c706-1111-2222-3333-444455550002", P.FLAG_NOTIFY)])
res["handles"] = list(hs)
res["sig"] = P.get().signature()
res["faces"] = [[len(a), len(r)] for a, r in P.adv_faces("C706", "0000c706-1111-2222-3333-444455556666", True)]


class Phone(ble_emu.Peripheral):
    kind = "phone"
    advertises = False

    def __init__(self):
        self.rc = ble_emu.Char(ams.REMOTE_COMMAND, ble_emu.P_WRITE | ble_emu.P_NOTIFY, b"", self.rcw)
        self.eu = ble_emu.Char(ams.ENTITY_UPDATE, ble_emu.P_WRITE | ble_emu.P_NOTIFY, b"", self.euw)
        self.ea = ble_emu.Char(ams.ENTITY_ATTRIBUTE, ble_emu.P_WRITE | ble_emu.P_READ, b"")
        ble_emu.Peripheral.__init__(self, "iPhone", "c7:06:ff:00:00:01",
                                    [ble_emu.Service(ams.AMS_SERVICE, [self.rc, self.eu, self.ea])],
                                    addr_type=0, mtu=185)
        self.cmds = []

    def rcw(self, link, data):
        self.cmds.append(data[0])
        link.radio._later(0.02, lambda: link.notify(self.eu, b"\x02\x02\x00Midnight City"))
        return 0

    def euw(self, link, data):
        if data[0] == 2:
            link.radio._later(0.02, lambda: link.notify(self.eu, b"\x02\x02\x00Holocene"))
            link.radio._later(0.03, lambda: link.notify(self.rc, b"\x00\x01\x02\x03\x04"))
        return 0


async def flow():
    radio = ble_emu.Radio([])
    ble = Central(radio, None)
    phone = Phone()
    radio.add(phone)
    ble.start()
    got = []
    ble.on_incoming = got.append
    ble.advertise(20000, b"\x02\x01\x06", b"")
    radio.accept(phone)
    await asyncio.sleep(0.2)
    media = ams.AmsMedia()
    ok = await media.attach(got[0])
    await asyncio.sleep(0.2)
    first = media.state.title
    media.command("next")
    await asyncio.sleep(0.3)
    return [ok, first, media.state.title, phone.cmds, media.state.commands]

res["flow"] = asyncio.run(flow())
print(json.dumps(res))
'''


def run(cmd, tmp, name):
    script = os.path.join(tmp, "s.py")
    with open(script, "w") as f:
        f.write(SCRIPT)
    root = os.path.join(tmp, name)
    os.makedirs(os.path.join(root, "flash"))
    out = subprocess.run(cmd + [script, SRC, root, ROOT], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr + out.stdout
    return json.loads(out.stdout.strip().splitlines()[-1])


def test_cpython_run(tmp_path):
    b = run([sys.executable], str(tmp_path), "cpy")
    assert b["eu"] == [2, 2, 1, "Hoppí"] and b["eu_cut"] == [2, 2, 1, "Hopp"]
    assert b["pb"] == [1, 1.0, 12.5] and b["rc"] == [0, 2, 3]
    assert b["state"] == ["Teardrop", 330.5, True, 10.0, 1]
    assert b["bonds"] == [1, ["c7:06:ff:00:00:01"], True, 1, []]
    assert b["handles"] == [16, 18]
    assert all(a <= 31 and r <= 31 for a, r in b["faces"])
    assert b["flow"] == [True, "Holocene", "Midnight City", [3], [0, 1, 2, 3, 4]]


@pytest.mark.skipif(not os.path.exists(MPY), reason="MicroPython unix port not built")
def test_phone_modules_agree_on_micropython_and_cpython(tmp_path):
    a = run([MPY], str(tmp_path), "mpy")
    b = run([sys.executable], str(tmp_path), "cpy")
    assert a == b
