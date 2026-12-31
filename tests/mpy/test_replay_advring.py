# SPDX-License-Identifier: GPL-3.0-or-later
"""Scan results in the BLE IRQ allocate nothing (performance review M4):
c706.ble.central copies them into a preallocated ring, the pump parses them.
Runs under the MicroPython unix port (tests/test_build_mpunix.py, with
micropython.heap_lock() proving no allocation) and under CPython (pytest)."""

import sys

_here = __file__.rsplit("/", 1)[0] if "/" in __file__ else "."
_root = _here.rsplit("/", 2)[0] if _here.count("/") >= 2 else "../.."
if _root + "/src" not in sys.path:
    sys.path.append(_root + "/src")
MICROPYTHON = sys.implementation.name == "micropython"

from c706.ble import adv, central  # noqa: E402


class _Radio:
    def irq(self, fn):
        self.fn = fn

    def active(self, on=None):
        return True

    def config(self, *a, **k):
        pass

    def gap_scan(self, *a):
        pass


def _central():
    c = central.Central(_Radio())
    c.active(True)
    seen = []
    c._owners["t"] = [lambda a: seen.append((a.key, a.name, a.rssi)), None, None, True, False]
    return c, seen


def _drain(c):
    while c._q:
        c._dispatch(c._q.pop(0))


def test_ring_dedups_parses_in_the_pump_and_drops_when_full():
    c, seen = _central()
    payload = adv.build(name="HRM", services=(0x180D,))
    a1 = bytes((0xC7, 6, 0xB1, 0xE0, 0, 1))
    for i in range(5):                          # one advertiser, five results: one slot
        c._irq(5, (1, memoryview(a1), 0, -60 - i, memoryview(payload)))
    assert c._rw - c._rr == 1 and not seen and not c.adverts
    _drain(c)
    assert seen == [("c7:06:b1:e0:00:01", "HRM", -64)]
    for i in range(central.ADV_RING + 5):       # many advertisers: the ring fills
        addr = memoryview(bytes((1, 2, 3, 4, 5, i)))
        c._irq(5, (0, addr, 0, -70, memoryview(payload)))
    assert c.adv_dropped == 5
    _drain(c)
    assert len(seen) == 1 + central.ADV_RING and c._rr == c._rw


def test_irq_allocates_nothing():
    c, seen = _central()
    payload = memoryview(adv.build(name="Phone 12345678", services=(0x180F,)))
    addrs = [memoryview(bytes((9, 9, 9, 9, 9, i))) for i in range(8)]
    for i in range(8):                          # warm up the queue list
        c._irq(5, (0, addrs[i], 0, -50, payload))
    _drain(c)
    events = [(0, addrs[i], 0, -50, payload) for i in range(8)]
    if MICROPYTHON:
        import micropython
        micropython.heap_lock()
        try:
            for ev in events:
                c._irq(5, ev)
        finally:
            micropython.heap_unlock()
    else:
        for ev in events:
            c._irq(5, ev)
    _drain(c)
    assert len(seen) == 16


if __name__ == "__main__":
    test_ring_dedups_parses_in_the_pump_and_drops_when_full()
    test_irq_allocates_nothing()
    print("ok")
