# SPDX-License-Identifier: GPL-3.0-or-later
"""GSV output rate (decision 261230-110, performance review L2): run() sets
$PAIR062,3,5 after the baud lock, a sky view on screen (GnssView.poll ->
Gnss.want_sky) brings GSV back to every fix until it has been gone for
SKY_HOLD_MS, a refusal or silence is not retried forever, a wake or hard
reset sends the rate again, and the sky table keeps its satellites between
GSV cycles 5 s apart. Synthetic NMEA only."""

import asyncio
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (os.path.join(ROOT, "src"), os.path.join(ROOT, "tests")):
    if p not in sys.path:
        sys.path.insert(0, p)

from c706.compat import ManualClock  # noqa: E402
from c706.devices import gnss, gnss_aid  # noqa: E402
from c706.hal.base import ByteStream  # noqa: E402


def nmea(body):
    return gnss_aid.pair_frame(body)


def rig(result=0, logs=None):
    c = ManualClock(ticks=0)
    s = ByteStream()
    g = gnss.Gnss(s, None, clock=c, log=(logs.append if logs is not None else None))
    sent = []

    def on_write(b):
        sent.append(bytes(b))
        if b.startswith(b"$PAIR062") and result is not None:
            s.feed(nmea("PAIR001,062,%d" % result))
    s.on_write = on_write
    return c, s, g, sent


def rates(sent):
    return [w[:12].decode() for w in sent if w.startswith(b"$PAIR062")]


def drive(g, s, coro_fn):
    async def main():
        t = asyncio.create_task(g.reader())
        try:
            return await coro_fn()
        finally:
            t.cancel()
    return asyncio.run(main())


def test_slow_after_lock_then_every_fix_while_the_sky_is_shown():
    c, s, g, sent = rig()
    g.feed(nmea("GNGGA,,,,,,0,00,99.9,,M,,M,,"))          # baud known

    async def body():
        assert await g.apply_gsv_rate() == 0
        assert g.gsv_rate == 5
        assert await g.apply_gsv_rate() is None              # nothing to change
        g.want_sky()
        assert g.gsv_rate_wanted() == 1
        assert await g.apply_gsv_rate() == 0 and g.gsv_rate == 1
        c.advance(2000)
        g.want_sky()                                          # still on screen
        c.advance(2900)
        assert await g.apply_gsv_rate() is None and g.gsv_rate == 1
        c.advance(200)                                        # gone for SKY_HOLD_MS
        assert g.gsv_rate_wanted() == 5
        assert await g.apply_gsv_rate() == 0 and g.gsv_rate == 5
    drive(g, s, body)
    assert rates(sent) == ["$PAIR062,3,5", "$PAIR062,3,1", "$PAIR062,3,5"]


def test_not_while_probing_parked_or_disabled():
    c, s, g, sent = rig()

    async def body():
        assert await g.apply_gsv_rate() is None              # baud unknown
        g.feed(nmea("GNGGA,,,,,,0,00,99.9,,M,,M,,"))
        g.park()
        assert await g.apply_gsv_rate() is None
        g.wake()
        assert g.parked is False
        g.gsv_slow = 0                                        # leave the receiver alone
        assert g.gsv_rate_wanted() is None
        assert await g.apply_gsv_rate() is None
    drive(g, s, body)
    assert rates(sent) == []


def test_refusal_and_silence_are_not_retried_forever():
    logs = []
    c, s, g, sent = rig(result=None, logs=logs)               # never acked
    g.feed(nmea("GNGGA,,,,,,0,00,99.9,,M,,M,,"))
    # set_nmea_rate uses the default ack timeout: shorten it through command()
    orig = g.command

    async def short(body, ack=None, timeout_ms=None, frame=None):
        return await orig(body, ack, 60, frame)
    g.command = short

    async def body2():
        for _ in range(6):
            await g.apply_gsv_rate()
        assert g.gsv_rate is None and g.gsv_rate_result is None
        g.want_sky()                                          # a new wish: tried again
        for _ in range(6):
            await g.apply_gsv_rate()
    drive(g, s, body2)
    assert rates(sent) == ["$PAIR062,3,5"] * 3 + ["$PAIR062,3,1"] * 3

    c, s, g, sent = rig(result=3, logs=logs)                  # refused
    g.feed(nmea("GNGGA,,,,,,0,00,99.9,,M,,M,,"))

    async def body3():
        for _ in range(4):
            await g.apply_gsv_rate()
    drive(g, s, body3)
    assert rates(sent) == ["$PAIR062,3,5"]
    assert g.gsv_rate is None and g.gsv_rate_result == 3
    assert any("GSV rate 5: result 3" in m for m in logs)


def test_wake_and_hard_reset_send_it_again():
    c, s, g, sent = rig()
    g.feed(nmea("GNGGA,,,,,,0,00,99.9,,M,,M,,"))

    async def body():
        await g.apply_gsv_rate()
        g.wake()
        await g.apply_gsv_rate()
        g.hard_reset()
        await g.apply_gsv_rate()
    drive(g, s, body)
    assert rates(sent) == ["$PAIR062,3,5"] * 3


def test_run_sets_the_rate_after_the_baud_lock():
    c, s, g, sent = rig()

    async def main():
        t = asyncio.create_task(g.run())
        await asyncio.sleep(0.05)
        assert rates(sent) == []
        s.feed(nmea("GNGGA,,,,,,0,00,99.9,,M,,M,,"))
        for _ in range(100):
            await asyncio.sleep(0.02)
            if g.gsv_rate is not None:
                break
        t.cancel()
        try:
            await t
        except asyncio.CancelledError:
            pass
    asyncio.run(main())
    assert g.gsv_rate == 5 and rates(sent) == ["$PAIR062,3,5"]


def test_sky_table_kept_between_slow_gsv_cycles():
    import test_gnss_helpers as H
    r = H.Rig(fix_delay_s=24.0)
    r.emu.rates[3] = gnss.GSV_SLOW
    r.step(40)
    n = r.dev.sky.n
    assert n >= 20
    used = r.dev.sats_used()
    for _ in range(gnss.GSV_SLOW * 3):
        r.step(1)
        # epochs without GSV: nothing ages out, the used flags stay (GSA every fix)
        assert r.dev.sky.n >= n - 3
        assert abs(r.dev.sats_used() - used) <= 3
        assert r.dev.sats_view >= 20


def test_sky_on_demand_fills_the_table_only_while_shown():
    import test_gnss_helpers as H
    r = H.Rig(fix_delay_s=24.0)
    r.dev.sky_on_demand = True
    r.step(40)
    full = H.Rig(fix_delay_s=24.0)
    full.step(40)
    # without a view: the in-view count still comes from GSV, the table only
    # holds what GSA lists as used (no elevation, azimuth or C/N0)
    assert r.dev.sats_view == full.dev.sats_view >= 20
    assert r.dev.sky.n == r.dev.sats_used() < full.dev.sky.n
    assert r.dev.sky.count_tracked() == 0
    # a view appears: the next epoch's GSV fills it
    r.dev.want_sky(r.clock.ticks_ms())
    r.step(1)
    full.step(1)
    assert r.dev.sky.n == full.dev.sky.n
    assert r.dev.sky.count_tracked() == full.dev.sky.count_tracked() > 10
    # gone for SKY_HOLD_MS: the table keeps what it had, then ages to the used set
    r.step(4)
    r.step(gnss.NO_GSV_EPOCHS + 2)
    assert r.dev.sky.n == r.dev.sats_used()
