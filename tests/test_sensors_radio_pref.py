# SPDX-License-Identifier: GPL-3.0-or-later
"""ANT+ is preferred to BLE between two sources of the same kind (owner,
decision 261230-182300-163), BLE is the fallback when the ANT+ source is
silent, and a single meter of either radio is read exactly as before the
rule existed."""

import os
import random
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from c706.compat import ManualClock, ticks_diff  # noqa: E402
from c706.devices import ant_profiles as prof  # noqa: E402
from c706.sensors import arbiter as A  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402

ANT = "ant:11"
BLE = "ble:c7:06:00:00:00:01"
BLE2 = "ble:c7:06:00:00:00:02"


def rig():
    c = ManualClock(ticks=1000)
    tel = Telemetry(c)
    return c, tel, A.Arbiter(tel, c.ticks_ms)


# ---- the rule -------------------------------------------------------------------------

def test_ant_power_takes_over_from_ble_at_once_and_holds():
    c, tel, arb = rig()
    assert arb.put(BLE, "power", 200, 3)
    assert arb.owner("power") == BLE
    c.advance(250)
    assert arb.put(ANT, "power", 210, 3)             # the same kind of source: ANT+ wins
    assert arb.owner("power") == ANT and tel.get("power") == 210 and arb.radio_wins == 1
    for i in range(40):                              # both keep sending: BLE never gets it back
        c.advance(250)
        assert not arb.put(BLE, "power", 300, 3)
        assert arb.put(ANT, "power", 211 + i, 3)
    assert arb.owner("power") == ANT and tel.get("power") == 250


def test_ant_wins_whatever_page_it_sends():
    """A crank-torque-only ANT+ meter (prio 2) against a BLE meter (prio 3):
    every power prio is a power meter, the prio only ranks one meter's pages."""
    c, tel, arb = rig()
    arb.put(BLE, "power", 200, 3)
    c.advance(250)
    assert arb.put(ANT, "power", 180, prof.PRIO_POWER_CT)
    assert not arb.put(BLE, "power", 200, 3)
    assert arb.owner("power") == ANT and tel.get("power") == 180
    # within the ANT+ meter its own page ranks still hold
    assert arb.put(ANT, "power", 185, prof.PRIO_POWER_STD)
    assert not arb.put(ANT, "power", 170, prof.PRIO_POWER_CT)
    assert tel.get("power") == 185


def test_ble_is_the_fallback_when_ant_goes_silent_and_ant_takes_it_back():
    c, tel, arb = rig()
    arb.put(ANT, "power", 210, 3)
    for _ in range(11):                              # 2.75 s of ANT+ silence: still held
        c.advance(250)
        assert not arb.put(BLE, "power", 200, 3)
    assert tel.get("power") == 210
    c.advance(500)                                   # past the 3 s hold
    assert arb.put(BLE, "power", 201, 3)
    assert arb.owner("power") == BLE and tel.get("power") == 201
    c.advance(250)
    assert arb.put(ANT, "power", 215, 3)             # heard again: back to ANT+ at once
    assert arb.owner("power") == ANT and tel.get("power") == 215


def test_ble_alone_is_used():
    c, tel, arb = rig()
    for i in range(20):
        assert arb.put(BLE, "power", 100 + i, 3)
        assert arb.put(BLE, "cadence", 80, 1)
        assert arb.put(BLE, "hr", 140, 0)
        c.advance(1000)
    assert arb.radio_wins == 0 and arb.rejected == 0


def test_heart_rate_cadence_and_speed_follow_the_same_rule():
    c, tel, arb = rig()
    arb.put(BLE, "hr", 140, 0)
    arb.put(BLE, "cadence", 80, 2)                   # a BLE cadence sensor
    arb.put(BLE, "wheel_speed", 8.0, 2)
    arb.put(BLE, "wheel_revs_delta", 3, 2)
    c.advance(200)
    assert arb.put("ant:120", "hr", 141, 0)
    assert arb.put("ant:122", "cadence", 81, 2)      # an ANT+ cadence sensor
    assert arb.put("ant:123", "wheel_speed", 8.1, 2)
    assert arb.put("ant:123", "wheel_revs_delta", 2, 2)
    assert (tel.get("hr"), tel.get("cadence")) == (141, 81)
    assert abs(tel.get("wheel_speed") - 8.1) < 1e-6
    assert arb.owner("wheel_revs") == "ant:123"
    c.advance(200)
    for ch, v, p in (("hr", 150, 0), ("cadence", 90, 2), ("wheel_speed", 9.0, 2),
                     ("wheel_revs_delta", 1, 2)):
        assert not arb.put(BLE, ch, v, p)


def test_a_dedicated_ble_sensor_still_beats_an_ant_power_meters_cadence():
    """The kind of source ranks first: a cadence sensor measures cadence, a
    power meter derives it. The radio decides between two of one kind."""
    c, tel, arb = rig()
    arb.put(ANT, "cadence", 85, prof.PRIO_FROM_POWER)
    c.advance(200)
    assert arb.put(BLE, "cadence", 88, 2)
    c.advance(200)
    assert not arb.put(ANT, "cadence", 85, prof.PRIO_FROM_POWER)
    assert arb.owner("cadence") == BLE and tel.get("cadence") == 88
    assert arb.radio_wins == 0


def test_two_ble_meters_do_not_flip():
    c, tel, arb = rig()
    arb.put(BLE, "power", 200, 3)
    for _ in range(20):
        c.advance(250)
        assert not arb.put(BLE2, "power", 300, 3)
        assert arb.put(BLE, "power", 200, 3)
    assert arb.owner("power") == BLE


def test_a_silent_ble_meters_assumed_zero_never_displaces_ant():
    c, tel, arb = rig()
    arb.put(ANT, "power", 220, 3)
    c.advance(500)
    assert not arb.put(BLE, "power", 0, A.SILENT)
    assert tel.get("power") == 220
    # and an ANT+ meter takes over from a BLE meter that only assumes
    c2, tel2, arb2 = rig()
    arb2.put(BLE, "power", 150, 3)
    c2.advance(3500)
    arb2.put(BLE, "power", 0, A.SILENT)
    assert tel2.get("power") == 0
    assert arb2.put(ANT, "power", 230, 3) and tel2.get("power") == 230


def test_real_ant_decoder_against_a_ble_meter():
    """A Quarq heard over both radios: its ANT+ pages through the real
    decoder, its BLE notifications as the CPS client puts them."""
    c, tel, arb = rig()
    d = prof.make_decoder(prof.POWER, lambda ch, v, p: arb.put(ANT, ch, v, p))
    evt = 0
    acc = 0
    for i in range(40):
        arb.put(BLE, "power", 205, 3)
        arb.put(BLE, "cadence", 89, 1)
        if i >= 8:                                   # ANT+ is found two seconds later
            evt = (evt + 1) & 0xFF
            acc = (acc + 250) & 0xFFFF
            d.page(bytes((0x10, evt, 0xFF, 90, acc & 0xFF, acc >> 8, 250, 0)), c.ticks_ms())
            assert tel.get("power") == 250 and tel.get("cadence") == 90
        else:
            assert tel.get("power") == 205
        c.advance(250)
    assert arb.owner("power") == ANT and arb.owner("cadence") == ANT


# ---- a single meter is unchanged ----------------------------------------------------------

class OldArbiter(A.Arbiter):
    """accept() as it was before the radio preference (integration d64a085)."""

    def accept(self, src, ch, prio, now):
        e = self.own.get(ch)
        if prio < 0:
            if e is None or e[0] == src or ticks_diff(now, e[2]) > A.HOLD_MS:
                return True
            self.rejected += 1
            return False
        if e is None:
            self.own[ch] = [src, prio, now]
            return True
        if prio > e[1] or (prio == e[1] and e[0] == src) or ticks_diff(now, e[2]) > A.HOLD_MS:
            e[0] = src
            e[1] = prio
            e[2] = now
            return True
        self.rejected += 1
        return False


class Rec:
    """A telemetry stand-in that records every put with its time."""

    def __init__(self, clock):
        self.c = clock
        self.puts = []

    def put(self, ch, v):
        self.puts.append((self.c.ticks_ms(), ch, v))

    def get(self, ch):
        return None


def _one_meter(src, seed):
    """Everything one meter can put, in a random order with random gaps
    (some longer than the hold), through both arbiters."""
    rnd = random.Random(seed)
    out = []
    for cls in (A.Arbiter, OldArbiter):
        rnd.seed(seed)
        c = ManualClock(ticks=5000)
        tel = Rec(c)
        arb = cls(tel, c.ticks_ms)
        res = []
        for _ in range(4000):
            c.advance(rnd.choice((50, 250, 250, 250, 1000, 2900, 3100, 8000)))
            ch = rnd.choice(("power", "power", "cadence", "wheel_speed", "wheel_revs_delta",
                             "balance", "hr", "torque_eff"))
            prio = rnd.choice((3, 2, 1, 0, A.SILENT)) if ch != "wheel_revs_delta" else \
                rnd.choice((2, 1))
            v = rnd.randint(0, 400)
            res.append(arb.put(src, ch, v, prio))
        out.append((res, tel.puts, arb.rejected, arb.revs_total,
                    sorted((k, tuple(v)) for k, v in arb.own.items())))
    return out


def test_one_meter_alone_is_read_as_before_ant():
    for seed in range(6):
        new, old = _one_meter(ANT, seed)
        assert new == old


def test_one_meter_alone_is_read_as_before_ble():
    for seed in range(6):
        new, old = _one_meter(BLE, seed)
        assert new == old


def test_one_ant_meter_through_its_decoder_is_read_as_before():
    """The same pages (0x10 with dropped events, 0x12, 0x13, a coast and a
    silence) through the real decoder and both arbiters: the same telemetry,
    second for second."""
    outs = []
    for cls in (A.Arbiter, OldArbiter):
        rnd = random.Random(7)
        c = ManualClock(ticks=5000)
        tel = Rec(c)
        arb = cls(tel, c.ticks_ms)
        d = prof.make_decoder(prof.POWER, lambda ch, v, p: arb.put(ANT, ch, v, p))
        evt = acc = per = tq = 0
        for i in range(3000):
            c.advance(250)
            if 1200 <= i < 1260:
                continue                              # 15 s out of range
            coast = 800 <= i < 840
            if not coast and rnd.random() > 0.1:
                evt = (evt + 1) & 0xFF
                w = rnd.randint(120, 320)
                acc = (acc + w) & 0xFFFF
                per = (per + 1365) & 0xFFFF
                tq = (tq + rnd.randint(600, 900)) & 0xFFFF
            k = i % 5
            if k < 3:
                d.page(bytes((0x10, evt, 0x80 | 51, 88, acc & 0xFF, acc >> 8, 200, 0)), c.ticks_ms())
            elif k == 3:
                d.page(bytes((0x12, evt, evt, 0xFF, per & 0xFF, per >> 8, tq & 0xFF, tq >> 8)),
                       c.ticks_ms())
            else:
                d.page(bytes((0x13, 0xFF, 160, 150, 40, 42, 0xFF, 0xFF)), c.ticks_ms())
        outs.append((tel.puts, arb.rejected))
    assert outs[0] == outs[1] and len(outs[0][0]) > 5000


def test_a_meter_with_no_other_source_never_meets_the_radio_rule():
    for src in (ANT, BLE):
        c, tel, arb = rig()
        for i in range(500):
            arb.put(src, "power", i, 3)
            arb.put(src, "cadence", 80, 1)
            c.advance(250 if i % 50 else 5000)
        assert arb.radio_wins == 0


# ---- signs of riding (for the ride type) ----------------------------------------------------

def test_watch_notes_riding_even_when_the_value_loses_its_channel():
    c, tel, arb = rig()
    arb.watch(BLE)
    assert not arb.moved(BLE)
    arb.put(ANT, "power", 200, 3)
    assert not arb.put(BLE, "power", 150, 3)         # refused: ANT+ owns power
    assert arb.moved(BLE) and not arb.moved(ANT)     # ANT is not watched
    c.advance(3500)
    assert not arb.moved(BLE)
    for ch, v in (("power", 0), ("cadence", 0), ("wheel_speed", 0.5), ("ebike_speed", 0.3),
                  ("hr", 150), ("balance", 50)):
        arb.put(BLE, ch, v, 1)
    assert not arb.moved(BLE)                        # a standing bike, a heart beat
    arb.put(BLE, "cadence", 0.0, A.SILENT)
    arb.put(BLE, "power", 50, A.SILENT)              # assumed values are not signs
    assert not arb.moved(BLE)
    arb.put(BLE, "wheel_speed", 2.5, 1)
    assert arb.moved(BLE)
    arb.watch(BLE, False)
    assert not arb.moved(BLE)
    arb.watch(BLE)
    arb.put(BLE, "wheel_revs_delta", 2, 2)
    assert arb.moved(BLE)
    arb.forget(BLE)
    assert not arb.moved(BLE)
