# SPDX-License-Identifier: GPL-3.0-or-later
"""hal.ble against stack faults (decision 261229-150311-62): the IRQ handler
never raises (MicroPython would disable it for good), the event queue never
drops link events, a handle reused while we still hold it ends the stale
link first, unanswered bond key requests are logged, the liveness probe,
pairing that does not repeat its security request after the peer encrypted,
and the disconnect log line."""

import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from sim import ble_emu  # noqa: E402
from sim import clock as clockmod  # noqa: E402
from sim.testing import run_virtual as _run_virtual  # noqa: E402

from c706.ble import central as C  # noqa: E402
from c706.ble.central import Central  # noqa: E402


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


class Adv:
    def __init__(self):
        self._queued = True


def make():
    logs = []
    radio = ble_emu.Radio([])
    ble = Central(radio, None, log=logs.append)
    return radio, ble, logs


def test_irq_handler_never_raises_and_the_pump_logs_it():
    async def go(clock):
        radio, ble, logs = make()
        ble.start()
        # a tuple the handler does not expect (a binding with another layout)
        assert ble._irq(C._IRQ_CONNECTION_UPDATE, (1, 2)) is None
        assert ble._irq(C._IRQ_GATTC_NOTIFY, None) is None
        assert ble.irq_errors == 2
        ble._queue(("rescan",))
        await asyncio.sleep(0.1)
        assert [m for m in logs if "IRQ handler error" in m and "2 so far" in m]
        # events after the error still arrive
        got = []
        ble.on_incoming = got.append
        ble._irq(C._IRQ_CENTRAL_CONNECT, (3, 0, b"\xc7\x06\xff\x00\x00\x01"))
        await asyncio.sleep(0.1)
        assert got and got[0].handle == 3
        ble.stop()
    run_virtual(go)


def test_queue_keeps_link_events_and_requeues_dropped_adverts():
    radio, ble, logs = make()
    advs = [Adv() for _ in range(C.QUEUE_MAX)]
    for a in advs:
        ble._queue(("adv", a))
    ble._queue(("disc", object()))                 # replaces the oldest advert
    assert len(ble._q) == C.QUEUE_MAX and ble._q[-1][0] == "disc"
    assert advs[0]._queued is False and ble.dropped == 1
    ble._q = [("call", None, ()) for _ in range(C.QUEUE_MAX)]
    ble._queue(("in", object()))
    ble._queue(("advring",))
    assert len(ble._q) == C.QUEUE_MAX + 2          # link events pass the bound
    late = Adv()
    ble._queue(("adv", late))                      # a full queue of link events: the advert goes
    assert late._queued is False and len(ble._q) == C.QUEUE_MAX + 2
    ble._queue(("n", None, 1, b"", False))
    assert ble.dropped == 3


def test_reused_handle_ends_the_stale_link_first():
    async def go(clock):
        radio, ble, logs = make()
        ble.start()
        seen = []
        ble.on_incoming = lambda c: seen.append(("in", c))
        ble._irq(C._IRQ_CENTRAL_CONNECT, (0, 0, b"\xc7\x06\xff\x00\x00\x01"))
        await asyncio.sleep(0.05)
        old = seen[0][1]
        old.on_disconnect.append(lambda c: seen.append(("disc", c)))
        # no disconnect for handle 0 ever came; a new connection gets handle 0
        ble._irq(C._IRQ_CENTRAL_CONNECT, (0, 0, b"\xc7\x06\xff\x00\x00\x01"))
        await asyncio.sleep(0.05)
        assert [k for k, c in seen] == ["in", "disc", "in"]
        assert not old.connected and seen[2][1].connected and ble.conns[0] is seen[2][1]
        assert ble.ghosts == 1
        assert [m for m in logs if "stale: handle reused by a new connection" in m]
        ble.stop()
    run_virtual(go)


def test_unanswered_bond_key_request_is_logged():
    async def go(clock):
        radio, ble, logs = make()
        ble.start()
        key = b"\x00\x01\x00\x00\xff\x06\xc7" + b"\x00" * 5
        assert ble._irq(C._IRQ_GET_SECRET, (2, 0, key)) is None
        assert ble.secret_misses == 1
        assert ble._irq(C._IRQ_GET_SECRET, (2, 0, None)) is None     # enumeration: not a miss
        assert ble.secret_misses == 1
        await asyncio.sleep(0.05)
        assert [m for m in logs if "no bond keys for c7:06:ff:00:00:01" in m]
        ble.stop()
    run_virtual(go)


def test_probe_and_audit():
    async def go(clock):
        radio = ble_emu.Radio(ble_emu.default_peripherals(lambda: {"hr": 140}, ("hr",)))
        logs = []
        ble = Central(radio, None, log=logs.append)
        per = radio.peripherals[0]
        c = await ble.connect(per.addr_type, per.addr, timeout_ms=3000)
        assert ble.probe(c) is True             # starts the exchange (none yet)
        await asyncio.sleep(0.1)
        assert ble.probe(c) is True             # EALREADY: alive, nothing sent
        assert await c.exchange_mtu() == c.mtu  # EALREADY is not an error
        assert ble.audit() == 0                 # too young / probed just now
        radio.lose(c.handle)                    # the stack deletes it silently
        assert ble.probe(c) is False
        await asyncio.sleep(31.0)
        assert ble.audit() == 1 and not c.connected and ble.conns == {}
        await asyncio.sleep(0.05)
        assert [m for m in logs if "sensor down after" in m and "gone from the stack (probe)" in m]
        ble.stop()
    run_virtual(go)


class PairRadio:
    """gap_pair answers EALREADY while the peer is encrypting by itself."""

    def __init__(self, conn_box):
        self.calls = 0
        self.box = conn_box

    def gap_pair(self, h):
        self.calls += 1
        self.box[0].encrypted = True
        raise OSError(C.EALREADY)


def test_pair_does_not_repeat_the_security_request_once_encrypted():
    async def go(clock):
        box = [None]
        r = PairRadio(box)
        ble = Central(r, None)
        c = C.Connection(ble, 1, 0, b"\x01\x02\x03\x04\x05\x06", role="peripheral")
        box[0] = c
        assert await c.pair(timeout_ms=1000) is True
        assert r.calls == 1
    run_virtual(go)


def test_disconnect_line_says_who_ended_the_link():
    async def go(clock):
        radio = ble_emu.Radio(ble_emu.default_peripherals(lambda: {"hr": 140}, ("hr",)))
        logs = []
        ble = Central(radio, None, log=logs.append)
        per = radio.peripherals[0]
        c = await ble.connect(per.addr_type, per.addr, timeout_ms=3000)
        await c.disconnect(why="sensor forgotten")
        await asyncio.sleep(0.05)
        assert [m for m in logs if m.startswith("ble: h0 c7:06:b1:e0:00:01 sensor down after")
                and m.endswith("by us: sensor forgotten")]
        c2 = await ble.connect(per.addr_type, per.addr, timeout_ms=3000)
        per.dropped = True
        await asyncio.sleep(3.0)
        assert not c2.connected
        assert [m for m in logs if "h1 c7:06:b1:e0:00:01 sensor down" in m
                and m.endswith("by the peer or link loss")]
        ble.stop()
    run_virtual(go)
