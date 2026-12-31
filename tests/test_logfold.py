# SPDX-License-Identifier: GPL-3.0-or-later
"""Log lines that repeat while nothing changes are folded (c706.logfold,
decision 261230-182600-166): ANT+ channels searching for sensors that are
not there, and a phone that comes and goes. The first line and every change
of state are logged; the repeats are counted."""

import asyncio
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from c706.compat import ManualClock  # noqa: E402
from c706.logfold import HOUR_MS, Fold  # noqa: E402
from c706.phone import link as phone_link  # noqa: E402

from c706.devices import nrf  # noqa: E402

from test_ant_channels import REASON, Rig  # noqa: E402

NUMS = {11: 1111, 34: 2222, 35: 3333, 40: 4444, 120: 5555}     # made-up device numbers


# ---- Fold -------------------------------------------------------------------------------

def test_fold_first_then_one_line_an_hour_with_the_count():
    c = ManualClock(ticks=1000)
    out = []
    f = Fold(out.append, c.ticks_ms)
    for i in range(120):                                 # one a minute for two hours
        f.line("k", "search ended")
        c.advance(60000)
    assert out == ["search ended",
                   "search ended [59 more like this in the last 60 min]",
                   ]
    assert f.pending("k") == 59 and f.folded == 118
    assert f.reset("k") == 59                            # a change of state
    assert f.line("k", "search ended") and out[-1] == "search ended"
    assert f.pending("other") == 0 and f.reset("other") == 0


def test_fold_keys_are_apart_and_free_lines_pass():
    c = ManualClock(ticks=1000)
    out = []
    f = Fold(out.append, c.ticks_ms, free=3)
    for i in range(5):
        f.line("a", "a%d" % i)
        f.line("b", "b%d" % i)
    assert out == ["a0", "b0", "a1", "b1", "a2", "b2"]
    c.advance(HOUR_MS)
    f.line("a", "a5")
    assert out[-1] == "a5 [2 more like this in the last 60 min]"
    f.reset_all()
    assert f.line("b", "again") and out[-1] == "again"


def test_fold_survives_the_tick_counter_wrapping():
    c = ManualClock(ticks=(1 << 30) - 100000)
    out = []
    f = Fold(out.append, c.ticks_ms)
    for i in range(130):
        f.line("k", "x")
        c.advance(60000)
    assert len(out) == 3


# ---- ANT+ channels without their sensors ---------------------------------------------------

def test_five_channels_without_sensors_log_a_few_lines_not_thousands(tmp_path):
    """The owner's ride log: five paired sensors, none nearby, 6,948 "open"
    and "channel ended" lines in a few hours."""
    lines = []
    r = Rig(root=str(tmp_path))
    r.ant.log = lines.append
    for t in NUMS:
        assert r.ant.pair(t, NUMS[t], 1)
    r.drain()
    r.later(4 * 3600 * 1000)                             # four hours, nothing answers
    ant_lines = [x for x in lines if x.startswith("ant: ")]
    opens = [x for x in ant_lines if x.startswith("ant: open ")]
    ended = [x for x in ant_lines if "channel ended" in x]
    # each sensor's first open (and the one after the rig's first power-on
    # exchange): not one per search
    assert 5 <= len(opens) <= 6
    # per sensor: the first end, then one line an hour
    assert 5 * 4 <= len(ended) <= 5 * 6
    assert len(ant_lines) < 60
    assert [x for x in ended if "more like this in the last" in x]
    for t in NUMS:
        s = r.ant.find(t)
        assert s.quiet > 100 and s.opens > 100           # the searches went on all the time


def test_a_state_change_is_logged_at_once_with_the_count(tmp_path):
    lines = []
    r = Rig(root=str(tmp_path))
    r.ant.log = lines.append
    r.ant.pair(120, 5555, 1)
    r.drain()
    r.later(30 * 60 * 1000)
    n = len(lines)
    s = r.ant.find(120)
    assert s.quiet > 10
    # the sensor is switched on: an open is pending or the search runs
    r.later(61000)
    r.status(120, 5555, 1, 3)
    r.page(120, bytes((0, 0, 0, 0, 0, 4, 1, 70)))
    said = lines[n:]
    assert any("Heart rate connected (after " in x and "searches that ended without it" in x
               for x in said), said
    assert s.quiet == 0
    # lost again: said, and its first failed search is said again
    n = len(lines)
    r.later(120000)
    said = lines[n:]
    assert any("Heart rate lost" in x for x in said)
    assert len([x for x in said if "channel ended" in x]) == 1
    assert not [x for x in said if x.startswith("ant: open ")]   # the reopen is not a line


def test_pairing_forgetting_and_a_teardown_are_always_logged(tmp_path):
    lines = []
    r = Rig(root=str(tmp_path))
    r.ant.log = lines.append
    r.ant.pair(11, 1111, 1)
    r.drain()
    r.later(20 * 60 * 1000)
    n = len(lines)
    r.link.feed(REASON)                                  # a power-on exchange: every
    r.c.advance(nrf.ANT_HOLDOFF_MS)                      # channel on the nRF is closed
    r.later(5000)
    said = lines[n:]
    assert any("bindings expired" in x for x in said)
    assert any(x.startswith("ant: open Power") for x in said)    # opened again: a new state
    n = len(lines)
    r.status(11, 1111, 1, 3)
    r.page(11, bytes((0x10, 1, 0xFF, 80, 10, 0, 10, 0)))
    assert r.ant.forget(11)
    r.drain()
    said = lines[n:]
    assert any("Power connected" in x for x in said) and any("close Power" in x for x in said)
    assert r.ant._fold._k == {}                          # nothing kept for a forgotten sensor


def test_a_single_failed_search_reads_as_before(tmp_path):
    lines = []
    r = Rig(root=str(tmp_path))
    r.ant.log = lines.append
    r.ant.pair(120, 5555, 1)
    r.drain()
    r.later(35000)
    assert [x for x in lines if "channel ended" in x] == [
        "ant: Heart rate channel ended (search deadline), opening again in 1 s"]


# ---- the phone link ------------------------------------------------------------------------

class Conn:
    def __init__(self, h):
        self.handle = h
        self.key = "peer"
        self.connected = True
        self.encrypted = True
        self.up_ms = 0

    def describe_down(self):
        return "by the peer or link loss, reason 0x13"


class Per:
    def __init__(self):
        self.c = {}

    def connection(self, h):
        return self.c.get(h)


class Media:
    class state:
        connected = False

    def detach(self):
        pass


class Store:
    phones = {}

    def peer_addrs(self):
        return []


def test_a_phone_that_comes_and_goes_is_folded():
    async def body():
        c = ManualClock(ticks=5000)
        lines = []
        per = Per()
        pl = phone_link.PhoneLink(None, None, per, Store(), Media(), c, lines.append)

        async def session(conn, bonded):
            return None
        pl._session = session
        pl._adv_stopped = lambda: None
        for i in range(60):                              # a link every two minutes, 20 s each
            conn = Conn(1)
            per.c[1] = conn
            pl.on_connect(1, True, True)
            c.advance(20000)
            conn.connected = False
            pl.on_disconnect(1)
            c.advance(100000)
            await asyncio.sleep(0)
        up = [x for x in lines if x.startswith("phone: connected")]
        down = [x for x in lines if x.startswith("phone: disconnected")]
        assert pl.sessions == 60 and pl.disconnects == 60
        # four of each kind in an hour, the rest counted: 8 lines for 60 links
        # in two hours, not 60
        assert 4 <= len(up) <= 8 and 4 <= len(down) <= 8
        assert [x for x in up if "more like this in the last" in x]
        # a link that differs is another line: not encrypted
        n = len(lines)
        conn = Conn(1)
        per.c[1] = conn
        pl.on_connect(1, False, False)
        assert lines[n].startswith("phone: connected h1") and "encrypted False" in lines[n]
    asyncio.run(body())
