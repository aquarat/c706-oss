# SPDX-License-Identifier: GPL-3.0-or-later
"""Phone link recovery (docs/design/ble.md "Phone link recovery", decision
261229-150311-63) on the emulated radio with sim/phone_emu.py as the iPhone,
in virtual time, without the UI: a lost link and advertising coming back,
stack faults that NimBLE does not report (a link deleted without a
disconnect, a reused handle, advertising stopped silently, a connection gone
before the pump saw it, a misreported connect), a reconnect after 30 minutes
out of range, advertising failures, advertising while sensors scan, and
flapping links that must not wedge the state."""

import asyncio
import random

import sim

sim.setup_paths()

from c706 import compat  # noqa: E402
from c706.ble import peripheral as P  # noqa: E402
from c706.ble.central import Central  # noqa: E402
from c706.phone import link as L  # noqa: E402
from sim import ble_emu, phone_emu  # noqa: E402
from sim import clock as clockmod  # noqa: E402
from sim.testing import run_virtual as _run_virtual  # noqa: E402


def run_virtual(go):
    """sim.testing.run_virtual with c706.compat's clock on virtual time."""
    async def wrap(clock):
        undo = []
        clockmod.patch_compat(clock, undo)
        try:
            return await go(clock)
        finally:
            clockmod.unpatch(undo)
    return _run_virtual(wrap)


class App:
    def __init__(self):
        self.notes = []
        self.powered_off = False
        self.sensors = None
        self.clock = compat

    def notify(self, title, text, timeout_ms=0):
        self.notes.append((title, text))


class Hal:
    def __init__(self, radio, flash, logs):
        self.log = logs.append
        self.ble = Central(radio, None, log=self.log)
        self.clock = None
        self.flash_root = flash


class Rig:
    async def up(self, tmp_path, handles="next", secs=3.0):
        self.radio = ble_emu.Radio([])
        self.radio.handles = handles
        self.phone = phone_emu.FakePhone()
        self.phone.radio = self.radio
        self.radio.add(self.phone)
        flash = str(tmp_path / "flash")
        phone_emu.seed_bond(flash, self.phone)
        self.logs = []
        self.hal = Hal(self.radio, flash, self.logs)
        self.ble = self.hal.ble
        self.app = App()
        P.reset()
        P.bind(self.ble)
        tasks = L.setup(self.app, self.hal)
        self.link = self.app.phone
        self.link.nowplaying = None
        self.task = asyncio.create_task(tasks[0])
        await asyncio.sleep(secs)
        return self

    def connected(self):
        """Connected with AMS up, on the link the phone really has."""
        c = self.link.conn
        pl = self.phone.link
        return (self.link.state() == "connected" and self.app.media.state.connected
                and c is not None and pl is not None and c.handle == pl.handle)

    def logged(self, text):
        return [m for m in self.logs if text in m]

    async def wait(self, cond, secs):
        t = 0.0
        while t < secs:
            if cond():
                return True
            await asyncio.sleep(0.1)
            t += 0.1
        return cond()

    async def down(self):
        self.app.powered_off = True
        await asyncio.sleep(0.3)
        self.task.cancel()
        self.ble.stop()


def phone_handle(r):
    return r.phone.link.handle if r.phone.link is not None else None


def test_lost_link_advertising_resumes_and_the_reason_is_logged(tmp_path):
    async def go(clock):
        r = await Rig().up(tmp_path)
        assert r.connected() and r.radio.advertising is None
        assert r.logged("phone: connected h0 c7:06:ff:00:00:01 (bonded True")
        r.phone.dropped = True                  # out of range: supervision timeout
        await asyncio.sleep(3.0)
        assert r.link.state() == "waiting" and r.radio.advertising[0] == L.ADV_FAST_US
        assert r.logged("ble: h0 c7:06:ff:00:00:01 phone down after")
        assert r.logged("by the peer or link loss")
        assert r.logged("phone: disconnected h0 after")
        assert r.logged("phone: advertising fast")
        r.phone.dropped = False
        assert await r.wait(r.connected, 5.0)
        assert r.link.stats()["disconnects"] == 1
        await r.down()
    run_virtual(go)


def test_our_own_disconnects_say_why(tmp_path):
    async def go(clock):
        r = await Rig().up(tmp_path)
        r.link.forget()
        await asyncio.sleep(1.0)
        assert r.logged("by us: phones forgotten")
        assert r.radio.advertising is None
        await r.down()
    run_virtual(go)


def test_link_deleted_by_the_stack_is_replaced_when_the_phone_comes_back(tmp_path):
    """ESP-IDF's connection re-attempt path: the link goes without a
    disconnect event, NimBLE advertises again by itself (empty data) and the
    phone reconnects on a new handle. The ghost is probed and dropped."""
    async def go(clock):
        r = await Rig().up(tmp_path)
        h0 = phone_handle(r)
        r.radio.lose(h0, readvertise=True)
        assert await r.wait(lambda: r.connected() and phone_handle(r) not in (None, h0), 5.0)
        assert r.link.recoveries == 1 and r.ble.ghosts == 1
        assert r.logged("was gone from the stack; taking h1")
        assert not r.logged("second central")
        assert list(r.ble.conns) == [phone_handle(r)]
        await r.down()
    run_virtual(go)


def test_link_deleted_on_a_reused_handle(tmp_path):
    async def go(clock):
        r = await Rig().up(tmp_path, handles="lowest")
        r.radio.lose(0, readvertise=True)
        assert await r.wait(lambda: r.connected() and r.ble.ghosts == 1, 5.0)
        assert phone_handle(r) == 0
        assert r.logged("stale: handle reused by a new connection")
        assert r.link.conn is r.ble.conns[0] and r.link.conn.connected
        await r.down()
    run_virtual(go)


def test_missed_disconnect_without_readvertising_is_found_by_the_audit(tmp_path):
    """The stack lost the link and nothing advertises: before the fix the
    link stayed "connected" forever and the phone could never come back."""
    async def go(clock):
        r = await Rig().up(tmp_path)
        r.radio.lose(phone_handle(r))
        await asyncio.sleep(2.0)
        assert r.link.state() == "connected" and not r.connected()   # nothing told us yet
        assert await r.wait(r.connected, 45.0)         # audit (30 s) -> advertising -> phone
        assert r.ble.ghosts == 1 and r.logged("gone from the stack (probe)")
        await r.down()
    run_virtual(go)


def test_connection_gone_before_setup_does_not_stop_advertising(tmp_path):
    async def go(clock):
        r = await Rig().up(tmp_path)
        r.phone.auto_connect = False
        r.phone.dropped = True
        await asyncio.sleep(3.0)
        assert r.radio.advertising is not None
        r.phone.dropped = False
        link = r.radio.accept(r.phone)       # connects ...
        r.radio._drop(link.handle)           # ... and is gone before the pump runs
        assert r.radio.advertising is None   # NimBLE stopped advertising on the connect
        await asyncio.sleep(1.0)
        assert r.logged("ended before it was set up")
        assert r.radio.advertising is not None          # we advertise again at once
        r.phone.auto_connect = True
        r.radio.gap_advertise(*r.radio.advertising)     # the phone notices it
        assert await r.wait(r.connected, 5.0)
        await r.down()
    run_virtual(go)


def test_misreported_connect_is_dropped_and_the_phone_reconnects(tmp_path):
    async def go(clock):
        r = await Rig().up(tmp_path)
        r.phone.auto_connect = False
        r.phone.dropped = True
        await asyncio.sleep(3.0)
        r.phone.dropped = False
        r.radio.accept(r.phone, misreport=True)   # up in the stack, "failed" to the host
        await asyncio.sleep(1.0)
        assert r.ble.conn_failed == 1 and r.ble.orphans == 1
        assert r.logged("events for a link never reported as connected")
        assert r.phone.link is None                      # we dropped it
        r.phone.auto_connect = True
        assert await r.wait(r.connected, 15.0)           # advertising refresh brings it back
        await r.down()
    run_virtual(go)


def test_reconnect_after_30_minutes_out_of_range(tmp_path):
    async def go(clock):
        r = await Rig().up(tmp_path)
        r.phone.dropped = True
        await asyncio.sleep(600.0)
        assert r.radio.advertising[0] == L.ADV_SLOW_US
        n = r.radio.adverts_started
        # a host reset or an unseen connect ends advertising with no event
        r.radio.stop_advertising_silently()
        await asyncio.sleep(L.ADV_REFRESH_MS / 1000 + 1)
        assert r.radio.advertising is not None and r.radio.adverts_started > n
        await asyncio.sleep(1200.0)
        assert r.link.state() == "waiting" and r.radio.advertising[0] == L.ADV_SLOW_US
        r.phone.dropped = False
        assert await r.wait(r.connected, 5.0)
        await r.down()
    run_virtual(go)


def test_advertising_failures_are_counted_logged_and_retried(tmp_path):
    async def go(clock):
        r = await Rig().up(tmp_path)
        r.radio.adv_errors = 5
        r.phone.dropped = True
        await asyncio.sleep(10.0)
        per = r.link.per
        assert per.adv_failures == 5 and r.radio.advertising is not None
        assert len(r.logged("peripheral: advertising failed: OSError(16")) == 1   # rate-limited
        assert r.logged("advertising started after 5 failures")
        assert r.link.stats()["adv_failures"] == 5
        await r.down()
    run_virtual(go)


def test_advertising_resumes_while_sensors_scan(tmp_path):
    async def go(clock):
        r = await Rig().up(tmp_path)
        r.ble.scan_start("sensors", lambda a: None, fast=True)
        r.phone.dropped = True
        await asyncio.sleep(3.0)
        assert r.ble.scanning and r.radio.advertising is not None
        r.phone.dropped = False
        assert await r.wait(r.connected, 5.0)
        r.ble.scan_stop("sensors")
        await r.down()
    run_virtual(go)


def test_flapping_links_do_not_wedge_the_state(tmp_path):
    async def go(clock):
        rnd = random.Random(7)
        r = await Rig().up(tmp_path)
        for i in range(25):
            await r.wait(lambda: r.phone.link is not None, 5.0)
            await asyncio.sleep(rnd.choice((0.0, 0.02, 0.2, 0.5, 1.5, 3.0)))
            h = phone_handle(r)
            if h is None:
                continue
            k = i % 4
            if k == 0:
                r.radio._drop(h)                          # the phone or link loss
            elif k == 1:
                r.radio.lose(h, readvertise=True)         # the stack deletes it silently
            elif k == 2:
                r.radio.lose(h)                           # ... and does not advertise
            else:
                r.radio._drop(h)
                r.radio.stop_advertising_silently()
        assert await r.wait(r.connected, 60.0)
        await asyncio.sleep(3.0)
        assert r.connected()
        ph = [c for c in r.ble.conns.values() if c.role == "peripheral"]
        assert len(ph) == 1 and ph[0] is r.link.conn and ph[0].handle == phone_handle(r)
        assert list(r.link.per.conns) == [phone_handle(r)]
        assert r.radio.advertising is None
        assert len([t for t in r.link._tasks if not t.done()]) <= 2
        assert not r.logged("second central")
        await r.down()
    run_virtual(go)
