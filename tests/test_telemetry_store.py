# SPDX-License-Identifier: GPL-3.0-or-later
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from c706 import compat  # noqa: E402
from c706.compat import ManualClock  # noqa: E402
from c706.telemetry import store  # noqa: E402
from c706.telemetry.profile import Profile  # noqa: E402


def mk(ticks=0):
    c = ManualClock(ticks=ticks)
    return c, store.Telemetry(c)


def test_put_get_and_staleness():
    c, t = mk()
    assert t.get("hr") is None and t.age_ms("hr") is None
    t.put("hr", 140)
    assert t.get("hr") == 140
    c.advance(4999)
    assert t.get("hr") == 140 and t.age_ms("hr") == 4999
    c.advance(1)
    assert t.get("hr") is None
    assert t.last("hr") == 140


def test_timeouts_per_channel():
    c, t = mk()
    for ch in ("hr", "power", "cadence", "speed", "lat"):
        t.put(ch, 1)
    c.advance(3000)
    assert t.get("power") is None and t.get("cadence") is None and t.get("lat") is None
    assert t.get("speed") == 1 and t.get("hr") == 1
    c.advance(1000)
    assert t.get("speed") is None and t.get("hr") == 1


def test_never_stale_and_unknown_channels():
    c, t = mk()
    t.put("music", "A - B")
    t.put("my_channel", 3)
    c.advance(10 ** 6)
    assert t.get("music") == "A - B"
    assert t.get("my_channel") is None   # default 5 s timeout


def test_ticks_wrap():
    c, t = mk(ticks=compat.TICKS_MAX - 500)
    t.put("hr", 120)
    c.advance(1000)
    assert c.ticks_ms() < 1000
    assert t.get("hr") == 120 and t.age_ms("hr") == 1000


def test_expire_prevents_wraparound_resurrection():
    c, t = mk()
    t.put("hr", 120)
    c.advance(6000)
    t.expire()
    c.advance(compat.TICKS_PERIOD - 6000)   # ticks back to where it was set
    assert t.get("hr") is None


def test_speed_fusion_prefers_wheel():
    c, t = mk()
    t.put("gnss_speed", 5.0)
    assert t.get("speed") == 5.0
    t.put("wheel_speed", 6.0)
    t.put("gnss_speed", 5.0)
    assert t.get("speed") == 6.0
    c.advance(4000)        # wheel silent past its timeout
    t.put("gnss_speed", 5.5)
    assert t.get("speed") == 5.5
    t.put("baro_alt", 100.0)
    t.put("gnss_alt", 110.0)
    assert t.get("alt") == 100.0


def test_history_ring():
    h = store.History(5, scale=100)
    assert h.at(0) == store.NO_DATA and h.mean(5) is None
    for v in (1.0, 2.0, None, 4.0, 5.0, 6.0):
        h.push(v, 1)
    assert h.count == 6 and h.values[h.head] == 600
    assert h.at(0) == 600 and h.at(3) == store.NO_DATA
    assert h.mean(5) == (2 + 4 + 5 + 6) / 4.0
    assert h.minmax(5) == (200, 600)
    h.push(1000.0)
    assert h.values[h.head] == 32767


def test_sample_fills_history_with_zones():
    c, t = mk()
    p = Profile()
    h = t.history("power")
    assert h.n == store.HISTORY_LEN and h.scale == 1
    t.put("power", 250)          # 125 % FTP: zone 6
    t.put("hr", 170)             # 92 % max: zone 5
    t.put("speed", 8.123)
    t.sample(p)
    assert h.values[h.head] == 250 and h.zones[h.head] == 6
    hh = t.history("hr")
    assert hh.zones[hh.head] == 5
    hs = t.history("speed")
    assert hs.values[hs.head] == 812 and hs.zones[hs.head] == 0
    c.advance(10000)
    t.sample(p)
    assert h.values[h.head] == store.NO_DATA
    assert t.history("lat") is None


def test_sample_does_not_reallocate():
    c, t = mk()
    p = Profile()
    h = t.history("hr")
    vals, zs = h.values, h.zones
    for i in range(1300):
        t.put("hr", 100 + i % 50)
        t.sample(p)
    assert h.values is vals and h.zones is zs and len(vals) == 600


def test_utc_from_clock_or_channel():
    c, t = mk()
    assert t.utc() == c.utc()

    class TicksOnly:
        def ticks_ms(self):
            return 0
    t2 = store.Telemetry(TicksOnly())
    assert t2.utc() is None
    t2.put("utc", 1767225600)
    assert t2.utc() == 1767225600
