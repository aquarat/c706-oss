# SPDX-License-Identifier: GPL-3.0-or-later
"""ANT+ channel handling against stock N74 1.156 (companion spec §4, §8;
offline analysis of N74 1.156, 2026-12-28, unverified on hardware): full
identities, one binding per type, data before status, status 4 for loss and
close (1.156) and 5 (1.142), intentional close, backoff, scan deadline and
terminators, teardown on a power-on exchange, host-only reset, the loader
phase, and the AXS / Quarq / radar regressions over the manager."""

import asyncio
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from c706.compat import ManualClock  # noqa: E402
from c706.devices import ant, nrf  # noqa: E402
from c706.hal.base import ByteStream  # noqa: E402
from c706.sensors import ant_bridge  # noqa: E402
from c706.sensors.manager import SensorManager  # noqa: E402
from c706.telemetry.store import Telemetry  # noqa: E402


def h(s):
    return bytes.fromhex(s.replace(" ", ""))


REASON = nrf.build_frame(4, 0x10, h("E2 02 00 00 FF 04 00 FF"))


class Rig:
    def __init__(self, root=None, profile=None, ready=True, link=None, clock=None):
        self.c = clock or ManualClock(ticks=1000)
        self.tel = Telemetry(self.c)
        self.s = ByteStream()
        self.link = link or nrf.NrfLink(self.s, self.tel, clock=self.c)
        self.ant = ant.AntManager(self.link, self.tel, root=root, clock=self.c, profile=profile)
        if ready:
            self.link.feed(REASON)
            self.c.advance(nrf.ANT_HOLDOFF_MS)

    def rx(self, payload, cmd=0x01, type_=4):
        self.link.feed(nrf.build_frame(type_, cmd, payload))

    def status(self, t, num, trans, st):
        self.rx(bytes((0x17, t, num & 0xFF, num >> 8, trans, st, 0xFF, 0xFF)))

    def page(self, t, payload):
        self.rx(payload, cmd=t)

    def raw(self):
        return self.s.take()

    def sent(self):
        return [(f[1], f[2], f[3]) for f in nrf.FrameParser().feed(self.s.take())]

    def drain(self):
        out = self.sent()
        self.ant.pump()
        out += self.sent()
        n = 0
        while self.ant._txq and self.ant.ready() and n < 100:
            n += 1
            self.c.advance(ant.CLOSE_GAP_MS)
            self.ant.pump()
            out += self.sent()
        return out

    def later(self, ms, step=1000):
        """Let time pass with the manager's 1 s tick."""
        out = []
        while ms > 0:
            d = min(step, ms)
            self.c.advance(d)
            ms -= d
            self.ant.tick()
            out += self.drain()
        return out


def open_cmd(t, num, trans):
    return (2, 0x01, bytes((0x17, t, num & 0xFF, num >> 8, trans, 0, 0x19, 0)))


def close_cmd(t):
    return (2, 0x01, bytes((0x17, t, 0, 0, 0, 1, 0, 0)))


def hr_page(n, bpm=70):
    bt = (1024 * n) & 0xFFFF
    return bytes((0x04, 0xFF, 0xFF, 0xFF, bt & 0xFF, bt >> 8, n & 0xFF, bpm))


def write_sensors(root, entries):
    os.makedirs(os.path.join(root, "c706", "config"), exist_ok=True)
    with open(os.path.join(root, "c706", "config", "sensors.json"), "w") as f:
        json.dump({"version": 2, "imported": True, "sensors": entries}, f)


# ---- identities ------------------------------------------------------------------


def test_golden_open_status_and_scan_frames_with_high_byte(tmp_path):
    r = Rig(root=str(tmp_path))
    assert r.ant.scan(10)
    # spec §9 golden vectors: scan request, HR open (full number 0x1234)
    assert r.raw() == h("A5 0C 6F F1 02 10 E1 02 00 0A 00 FF 00 00 40 5B")
    r.link.feed(h("A5 0C 6F F1 04 10 F3 03 78 34 12 01 D8 01 27 2B"))
    res = r.ant.scan_results[0]
    assert (res.dev_type, res.num, res.trans, res.rssi) == (120, 0x1234, 1, -40)
    r.ant.stop_scan()
    r.drain()
    assert r.ant.pair_result(res)
    r.c.advance(ant.CONNECT_GAP_MS)
    r.ant.pump()
    assert r.raw() == h("A5 0C 6F F1 02 01 17 78 34 12 01 00 19 00 92 76")
    r.link.feed(h("A5 0C 6F F1 04 01 17 78 34 12 01 03 FF FF 99 F8"))
    s = r.ant.find(120)
    assert s.state == ant.ST_CONNECTED and s.confirmed and (s.num, s.trans) == (0x1234, 1)
    r.link.feed(h("A5 0C 6F F1 04 78 00 01 02 03 04 05 06 07 52 01"))
    assert s.pages == 1


def test_two_hr_straps_sharing_a_low_byte_stay_distinct(tmp_path):
    root = str(tmp_path)
    r = Rig(root=root)
    r.ant.scan(30)
    r.drain()
    r.rx(h("F3 03 78 F2 01 01 C0 01"), cmd=0x10)      # HR 0x01F2
    r.rx(h("F3 03 78 F2 02 01 D0 01"), cmd=0x10)      # HR 0x02F2: same low byte
    assert sorted(x.num for x in r.ant.scan_results) == [0x01F2, 0x02F2]
    write_sensors(root, [{"type": 120, "num": 0x01F2, "trans": 1},
                         {"type": 120, "num": 0x02F2, "trans": 1}])
    r2 = Rig(root=root)
    a, b = r2.ant.sensors
    assert a.active and not b.active and b.state == ant.ST_STANDBY
    r2.ant.start()
    assert r2.drain() == [open_cmd(120, 0x01F2, 1)]   # only one channel per type
    r2.status(120, 0x02F2, 1, 3)                      # the other strap's identity: ignored
    assert a.state == ant.ST_SEARCHING and r2.ant.counts["id_mismatch"] == 1
    r2.status(120, 0x01F2, 1, 3)
    r2.page(120, hr_page(1, 71))
    assert a.state == ant.ST_CONNECTED and a.pages == 1 and b.pages == 0
    assert r2.tel.get("hr") == 71
    # the sensor manager shows the second one as not connected, with the reason
    sm = SensorManager(r2.tel, root, r2.c)
    sm.attach_ant(r2.ant)
    st = dict((d["id"], d["state"]) for d in sm.paired())
    assert st == {"ant:120:498:1": "connected", "ant:120:754:1": "standby"}
    rows = dict(sm.detail("ant:120:754:1"))
    assert rows["Channel"] == "Used by Heart rate 498"
    assert sm.rename("ant:120:754:1", "Spare strap")
    assert sm.sensor("ant:120:498:1").display_name == "Heart rate 498"
    # switch: close the first, then open the second; nothing is merged
    assert sm.activate("ant:120:754:1")
    out = r2.drain()
    assert out == [close_cmd(120), open_cmd(120, 0x02F2, 1)]
    assert a.state == ant.ST_STANDBY and b.active
    r2.status(120, 0x01F2, 1, 4)                      # the close of the first: no effect on b
    r2.page(120, hr_page(2, 90))
    assert b.pages == 1 and a.pages == 1 and r2.tel.get("hr") == 90
    doc = json.load(open(os.path.join(root, "c706", "config", "sensors.json")))
    ants = [(e["num"], e.get("name")) for e in doc["sensors"] if e.get("radio") == "ant"]
    assert ants == [(0x02F2, "Spare strap"), (0x01F2, None)]   # the active one first


def test_store_keeps_full_numbers_and_drops_impossible_ones(tmp_path):
    from c706.sensors import store
    root = str(tmp_path)
    write_sensors(root, [{"type": 120, "num": 0x1AF2, "trans": 1}, {"type": 120, "num": 70000},
                         {"type": 0, "num": 5}, {"type": 11, "num": 0x00F2, "trans": 5}])
    _, a, _ = store.load(root)
    assert [(e["type"], e["num"]) for e in a] == [(120, 0x1AF2), (11, 0x00F2)]


def test_wildcard_open_learns_the_full_identity(tmp_path):
    root = str(tmp_path)
    r = Rig(root=root)
    assert r.ant.pair(11, 0, 0)
    assert r.drain() == [open_cmd(11, 0, 0)]
    r.status(11, 0xBEEF, 5, 3)
    s = r.ant.find(11)
    assert (s.num, s.trans) == (0xBEEF, 5)
    doc = json.load(open(ant.sensors_path(root)))
    assert doc["sensors"] == [{"type": 11, "num": 0xBEEF, "trans": 5}]


# ---- data and status ---------------------------------------------------------------


def test_data_before_status_three_is_kept(tmp_path):
    r = Rig(root=str(tmp_path))
    r.ant.pair(11, 2001, 5)
    r.ant.pair(120, 6898, 1)                          # its open waits 50 ms behind the first
    r.page(120, hr_page(0))                           # open not sent yet: not ours
    assert r.ant.counts["stale_pages"] == 1
    r.drain()
    r.page(120, hr_page(1, 66))                       # data first (stock schedule)
    s = r.ant.find(120)
    assert s.state == ant.ST_CONNECTED and not s.confirmed and r.tel.get("hr") == 66
    r.status(120, 6898, 1, 3)
    assert s.confirmed
    t = s.last_rx_ms
    r.c.advance(500)
    r.status(120, 6898, 1, 3)                         # again (an open while tracking): not a sample
    assert s.last_rx_ms == t and r.ant.counts["dup3"] == 1
    assert r.drain() == []


def test_silent_connected_channel_is_lost_then_reopened(tmp_path):
    r = Rig(root=str(tmp_path))
    r.ant.pair(120, 6898, 1)
    r.drain()
    r.page(120, hr_page(1))
    s = r.ant.find(120)
    r.later(ant.SILENT_MS + 1000)                    # no status at all, no data
    assert s.state == ant.ST_SEARCHING and s.losses == 1
    r.page(120, hr_page(2))                           # back before the deadline: no reopen
    assert s.state == ant.ST_CONNECTED
    out = r.later(ant.SILENT_MS + 1000)
    assert out == [] and s.state == ant.ST_SEARCHING
    out = r.later(ant.LOSS_SEARCH_MS + 2000)          # search deadline: closed, reopen after 1 s
    assert out == [open_cmd(120, 6898, 1)]


def test_156_status_4_after_close_and_after_loss(tmp_path):
    r = Rig(root=str(tmp_path))
    assert r.ant.nrf_profile() == ant.PROFILE_156
    r.ant.pair(120, 6898, 1)
    r.ant.pair(11, 2001, 5)
    r.ant.start()
    r.drain()
    for t, n, tr in ((120, 6898, 1), (11, 2001, 5)):
        r.status(t, n, tr, 3)
    r.page(120, hr_page(1))
    # loss: 4 with stale data
    r.c.advance(ant.LOST_MS + 1)
    r.status(120, 6898, 1, 4)
    hr = r.ant.find(120)
    assert hr.state == ant.ST_SEARCHING and hr.losses == 1
    # intentional close: the 4 that follows confirms it, nothing reopens
    assert r.ant.close_all() == 2
    assert sorted(x[2][1] for x in r.drain()) == [11, 120]
    r.status(120, 6898, 1, 4)
    r.status(11, 2001, 5, 4)
    assert not r.ant.find(11).closing and not r.ant.find(11).bound
    assert r.later(90000, step=5000) == []


def test_156_status_4_while_opening_means_closed_with_backoff(tmp_path):
    r = Rig(root=str(tmp_path))
    r.ant.pair(120, 6898, 1)
    r.drain()
    s = r.ant.find(120)
    sent = []
    for k, delay in enumerate(ant.BACKOFF_S[:4]):
        r.status(120, 6898, 1, 4)                     # search ended, channel closed
        assert s.state == ant.ST_TIMEOUT and s.fails == k + 1
        assert r.later(delay * 1000 - 1000) == []
        sent.append(r.later(1000))
    assert sent == [[open_cmd(120, 6898, 1)]] * 4     # 1, 2, 5, 10 s apart
    r.status(120, 6898, 1, 3)
    assert s.fails == 0


def test_142_profile_reports_close_as_5(tmp_path):
    r = Rig(root=str(tmp_path), profile=None)
    r.link.identity = {"version": "1.142"}            # as NrfLink fills it from 01/01
    assert r.ant.nrf_profile() == ant.PROFILE_142
    r.ant.pair(122, 0x1234, 1)
    r.drain()
    s = r.ant.find(122)
    r.status(122, 0x1234, 1, 4)                       # 1.142: only "searching"
    assert s.state == ant.ST_SEARCHING and r.later(3000) == []
    r.status(122, 0x1234, 1, 5)                       # closed: reopen after the backoff
    assert s.state == ant.ST_TIMEOUT
    assert r.later(1000) == [open_cmd(122, 0x1234, 1)]
    r.status(122, 0x1234, 1, 3)
    r.page(122, h("00 FF FF FF 00 04 10 00"))
    # intentional close: 4 is not a close confirmation in 1.142, 5 is
    assert r.ant.close_all() == 1
    assert r.drain() == [close_cmd(122)]
    r.status(122, 0x1234, 1, 4)
    assert s.closing
    r.status(122, 0x1234, 1, 5)
    assert not s.closing and not s.bound
    assert r.later(60000, step=5000) == []


def test_status_for_a_closed_identity_does_not_touch_the_new_one(tmp_path):
    r = Rig(root=str(tmp_path))
    r.ant.pair(120, 6898, 1)
    r.drain()
    r.status(120, 6898, 1, 3)
    r.ant.pair(120, 7000, 1)                          # re-pair: close, then open
    assert r.drain() == [close_cmd(120), open_cmd(120, 7000, 1)]
    r.status(120, 6898, 1, 4)                         # the old channel's close report
    s = r.ant.find(120)
    assert s.num == 7000 and s.state == ant.ST_SEARCHING and r.ant.counts["id_mismatch"] == 1


# ---- scans -------------------------------------------------------------------------


def test_scan_validation_terminators_and_deadline(tmp_path):
    r = Rig(root=str(tmp_path))
    assert r.ant.scan(2)                              # stock clamps to 5 s
    assert r.drain() == [(2, 0x10, h("E1 02 00 05 00 FF 00 00"))]
    bad = ("F3 03 78 00 00 01 C0 01",                 # number 0
           "F3 03 78 34 12 00 C0 01",                 # transmission type 0
           "F3 03 78 34 12 06 C0 01",                 # transmission type 6 (stock skips it)
           "F3 03 55 34 12 01 C0 01",                 # no such channel
           "F3 03 78 34 12 01 C0 02")                 # unknown flag
    for b in bad:
        r.rx(h(b), cmd=0x10)
    assert r.ant.scan_results == [] and r.ant.counts["scan_bad"] == 5
    r.rx(h("F3 03 01 10 00 01 B0 01"), cmd=0x10)      # Di2 as type 01: listed as 80
    assert [(x.dev_type, x.num) for x in r.ant.scan_results] == [(0x80, 0x10)]
    # end markers: flag 0 with any padding, an all-zero identity, a short frame
    for end in ("F3 03 00 00 00 00 00 00", "F3 03 7B 11 22 01 C5 00",
                "F3 03 00 00 00 00 00 01", "F3 03"):
        assert r.ant.scan(30)
        r.drain()
        r.rx(h(end), cmd=0x10)
        assert not r.ant.scanning and r.ant.scan_end == "terminator", end
        assert r.ant.scan_end_raw == h(end)
    r.rx(h("F3 03 78 34 12 01 C0 01"), cmd=0x10)      # after the end: not listed
    assert r.ant.counts["scan_late"] == 1
    # no terminator: the host deadline (T + 1 s + margin) ends it and sends a stop
    assert r.ant.scan(10)
    r.drain()
    assert r.later(12000) == [] and r.ant.scanning
    out = r.later(2000)
    assert not r.ant.scanning and r.ant.scan_end == "deadline"
    assert out == [(2, 0x10, h("E1 02 00 00 00 FF 00 00"))]


def test_scan_selector_and_teardown_end(tmp_path):
    r = Rig(root=str(tmp_path))
    assert r.ant.scan(10, selector=0x22)
    assert r.drain() == [(2, 0x10, h("E1 02 22 0A 00 FF 00 00"))]
    r.ant.teardown("test")
    assert not r.ant.scanning and r.ant.scan_end == "teardown"


# ---- link phases, exchanges, host-only reset ------------------------------------------


def test_power_on_exchange_expires_bindings_and_reopens_after_guard(tmp_path):
    r = Rig(root=str(tmp_path))
    r.ant.pair(120, 6898, 1)
    r.ant.start()
    r.drain()
    r.status(120, 6898, 1, 3)
    r.page(120, hr_page(1))
    s = r.ant.find(120)
    r.ant.scan(30)
    r.drain()
    r.link.feed(REASON)                               # a second exchange: the nRF closed everything
    assert not s.bound and s.state == ant.ST_IDLE and not r.ant.scanning
    r.status(120, 6898, 1, 3)                         # during the guard: ignored
    r.page(120, hr_page(2))
    assert s.pages == 1 and r.ant.counts["early"] == 2
    assert r.later(7000) == []
    assert r.later(1000) == [open_cmd(120, 6898, 1)]
    r.page(120, hr_page(3))
    assert s.state == ant.ST_CONNECTED and s.pages == 2


def test_rebinding_after_host_only_reset(tmp_path):
    root = str(tmp_path)
    r = Rig(root=root)
    r.ant.pair(120, 6898, 1)
    r.ant.start()
    r.drain()
    r.status(120, 6898, 1, 3)
    # the ESP restarts; the nRF keeps running. New link and manager, same files.
    r2 = Rig(root=root, ready=False, clock=r.c)
    r2.status(120, 6898, 1, 3)                        # stale, before any exchange
    r2.page(120, hr_page(5))
    r2.link.feed(REASON)                              # the new exchange closes the channel
    r2.status(120, 6898, 1, 4)
    r2.ant.start()
    s = r2.ant.find(120)
    assert not s.bound and s.pages == 0
    assert r2.later(7000) == []
    assert r2.later(1000) == [open_cmd(120, 6898, 1)]
    r2.page(120, hr_page(6, 77))
    r2.status(120, 6898, 1, 3)
    assert s.state == ant.ST_CONNECTED and s.confirmed and r2.tel.get("hr") == 77


class FakeLink:
    """A link with only the pre-1.156 interface (ant_ready, alive_ms), or with
    ready() / phase / exchanges when the test sets them."""

    def __init__(self, clock):
        self.c = clock
        self.alive_ms = 0
        self.ok = False
        self.accept = True
        self.tx = []
        self.cbs = []

    def ticks(self):
        return self.c.ticks_ms()

    def add_frame_handler(self, cb):
        self.cbs.append(cb)

    def ant_ready(self):
        return self.ok

    def send_ant(self, type_, cmd, payload):
        if not self.ok or not self.accept:
            return False
        self.tx.append((type_, cmd, bytes(payload)))
        return True

    def feed(self, frame):
        for f in nrf.FrameParser().feed(frame):
            for cb in self.cbs:
                if cb(f[1], f[2], f[3]):
                    break


def test_fallback_link_guard_and_loader_phase():
    c = ManualClock(ticks=1000)
    link = FakeLink(c)
    r = Rig(link=link, clock=c, ready=False)
    r.ant.pair(120, 6898, 1)
    r.ant.pump()
    assert link.tx == []                              # ant_ready() False: nothing
    link.ok = True
    link.alive_ms = 500                               # epoch changes with the first answer
    r.ant.pump()
    assert link.tx == [open_cmd(120, 6898, 1)]
    r.status(120, 6898, 1, 3)
    # the loader phase stops everything, even when ready() says yes
    link.phase = "loader"
    link.ready = lambda: True
    assert not r.ant.ready()
    r.ant.pump()
    s = r.ant.find(120)
    assert not s.bound and s.state == ant.ST_IDLE
    r.ant.scan(10)
    assert not r.ant.scanning and len(link.tx) == 1
    link.phase = "ready"
    r.ant.pump()
    assert link.tx[-1] == open_cmd(120, 6898, 1)


def test_refused_sends_stay_queued_and_the_queue_is_bounded():
    c = ManualClock(ticks=1000)
    link = FakeLink(c)
    link.ok = True
    r = Rig(link=link, clock=c, ready=False)
    r.ant.pair(11, 2001, 5)
    r.ant.pump()
    r.status(11, 2001, 5, 3)
    link.accept = False
    c.advance(ant.CONNECT_GAP_MS)
    for i in range(40):
        r.ant.send_page(11, bytes((0x46, 0xFF, 0xFF, 0xFF, 0xFF, 4, 0x52, 1)))
    assert len(r.ant._txq) == ant.MAX_TXQ and r.ant.counts["tx_dropped"] == 40 - ant.MAX_TXQ
    assert r.ant.counts["tx_refused"] > 0
    link.accept = True
    for _ in range(40):
        c.advance(ant.CONNECT_GAP_MS)
        r.ant.pump()
    assert r.ant._txq == [] and len(link.tx) == 1 + ant.MAX_TXQ


# ---- profile regressions through the manager --------------------------------------------


def test_axs_repeated_events_one_function_2_press_and_battery_request(tmp_path):
    r = Rig(root=str(tmp_path))
    ev = []
    r.ant.add_event_handler(lambda s, kind, data: ev.append((kind, data)))
    r.ant.pair(34, 5001, 5)
    r.drain()
    r.page(34, bytes((0x01, 3, 0xFF, 6 | (1 << 5), 12 | (2 << 5), 0, 0, 0)))
    r.status(34, 5001, 5, 3)
    r.page(34, bytes((0x02, 9, 0x01, 0, 0, 0, 0, 0xFF)))      # counter 9: history only
    r.page(34, bytes((0x02, 10, 0x02, 0x01, 0, 0, 0, 0xFF)))  # counter 10: Function 2 single
    r.page(34, bytes((0x02, 10, 0x02, 0x01, 0, 0, 0, 0xFF)))  # the same page repeated
    assert [e for e in ev if e[0] == "button"] == [("button", (2, "single"))]
    r.ant.tick()
    out = r.drain()
    assert out == [(2, 34, bytes((0x46, 0xFF, 0xFF, 2, 0xFF, 4, 0x52, 1)))]   # page 70 for 0x52, RD
    r.page(34, bytes((0x52, 0xFF, 0x24, 0, 0, 0, 0xE6, 0x27)))
    assert r.tel.get("bat_axs_rd") == 80


def test_quarq_zero_auto_zero_payloads_and_minus_two_offset(tmp_path):
    r = Rig(root=str(tmp_path))
    r.ant.pair(11, 2002, 5)
    r.drain()
    r.status(11, 2002, 5, 3)
    r.page(11, bytes((0x10, 1, 0xB2, 90, 0xC8, 0, 0xC8, 0)))
    d = r.ant.find(11).decoder
    assert r.ant.send_page(11, d.zero_request())
    assert not r.ant.send_page(11, d.zero_request())          # one in flight
    assert r.ant.counts["cal_refused"] == 1
    assert r.drain() == [(2, 11, h("01 AA FF FF FF FF FF FF"))]
    r.page(11, h("01 AC FF FF FF FF FE FF"))                  # success, offset -2
    assert d.cal_ok is True and d.cal_offset == -2
    assert r.ant.send_page(11, d.auto_zero_request(True))
    r.page(11, h("01 AC 01 FF FF FF FE FF"))
    assert r.ant.send_page(11, d.auto_zero_request(False))
    assert r.drain() == [(2, 11, h("01 AB 01 FF FF FF FF FF")), (2, 11, h("01 AB 00 FF FF FF FF FF"))]


def _calibrate(r, script, timeout_ms=3000):
    async def go():
        t = asyncio.ensure_future(ant_bridge.calibrate(r.ant, 11, timeout_ms=timeout_ms))
        await asyncio.sleep(0)
        for step in script:
            step()
            await asyncio.sleep(0.11)
        return await t
    return asyncio.run(go())


def _meter(tmp_path):
    r = Rig(root=str(tmp_path))
    r.ant.pair(11, 2002, 5)
    r.drain()
    r.status(11, 2002, 5, 3)
    r.page(11, bytes((0x10, 1, 0xB2, 90, 0xC8, 0, 0xC8, 0)))
    return r


def test_quarq_calibration_needs_a_fresh_answer_and_never_repeats(tmp_path):
    r = _meter(tmp_path)
    d = r.ant.find(11).decoder
    r.page(11, h("01 AC FF FF FF FF 10 00"))                  # an old answer, before the request
    got = _calibrate(r, [r.drain, lambda: r.page(11, h("01 AC FF FF FF FF FE FF"))])
    assert got == (True, -2, "Offset -2")
    # no answer: times out once, nothing sent again
    r.c.advance(ant.CAL_HOLD_MS)
    r.drain()
    got = _calibrate(r, [r.drain] + [lambda: r.c.advance(1000)] * 4)
    assert got == (False, None, "No answer")
    assert r.drain() == []
    assert d.cal_offset == -2


def test_quarq_answer_after_rebinding_is_not_accepted(tmp_path):
    r = _meter(tmp_path)

    def rebind():
        r.link.feed(REASON)                           # exchange: the binding expires
        r.c.advance(nrf.ANT_HOLDOFF_MS)
        r.drain()
        r.page(11, h("01 AC FF FF FF FF FE FF"))

    got = _calibrate(r, [r.drain, rebind])
    assert got == (False, None, "No answer")


def test_radar_light_trainer_keep_raw_pages_and_send_nothing(tmp_path):
    r = Rig(root=str(tmp_path))
    raw = []
    r.ant.page_tap = lambda t, p, now: raw.append((t, bytes(p)))
    for t, n in ((40, 4001), (35, 3501), (17, 1701)):
        r.ant.pair(t, n, 1)
    r.ant.start()
    r.drain()
    pages = ((40, h("30 05 00 20 00 00 02 00")), (35, h("01 02 03 04 05 06 07 08")),
             (17, h("19 01 02 03 04 05 06 07")), (17, h("F0 F1 F2 F3 F4 F5 F6 F7")))
    for t, p in pages:
        r.page(t, p)
    assert raw == list(pages)
    assert r.later(9000, step=500) == []              # no control pages, no requests
    assert all(r.ant.find(t).state == ant.ST_CONNECTED for t in (40, 35, 17))


def test_moving_caps_the_reopen_backoff(tmp_path):
    # first evening on the owner's C706: sleeping sensors' searches end after
    # ~15 s and the backoff grew to 30-60 s; once the bike moves, reopen within 3 s
    r = Rig(root=str(tmp_path))
    r.ant.pair(120, 6898, 1)
    r.drain()
    s = r.ant.find(120)
    for _ in range(6):                                # parked: the backoff grows to 60 s
        r.status(120, 6898, 1, 4)
        r.later(ant.BACKOFF_S[min(s.fails, len(ant.BACKOFF_S)) - 1] * 1000)
    r.status(120, 6898, 1, 4)
    assert ticks_left(r, s) > 30000
    r.tel.put("speed", 5.0)                           # riding off
    assert r.later(ant.MOVING_BACKOFF_S * 1000 + 1000) == [open_cmd(120, 6898, 1)]
    r.tel.put("speed", 5.0)                           # speed keeps arriving while riding
    r.status(120, 6898, 1, 4)                         # still asleep: 3 s, not 60
    assert ticks_left(r, s) <= ant.MOVING_BACKOFF_S * 1000


def test_quick_searches_stop_for_a_sensor_that_stays_away(tmp_path):
    # owner's ride, 2026-12-29: a search every ~18 s while riding is suspected of
    # costing the power meter messages; a sensor gets FAST_TRIES quick reopens,
    # then the normal backoff, and hearing it again restores the quick ones
    r = Rig(root=str(tmp_path))
    r.ant.pair(120, 6898, 1)
    r.drain()
    s = r.ant.find(120)
    while s.fast < ant.FAST_TRIES:                   # the first backoffs are short anyway
        r.tel.put("speed", 5.0)
        r.status(120, 6898, 1, 4)
        assert ticks_left(r, s) <= ant.MOVING_BACKOFF_S * 1000
        r.tel.put("speed", 5.0)
        assert r.later(ant.MOVING_BACKOFF_S * 1000 + 500) == [open_cmd(120, 6898, 1)]
    r.tel.put("speed", 5.0)
    r.status(120, 6898, 1, 4)                         # quick budget spent
    assert ticks_left(r, s) > ant.MOVING_BACKOFF_S * 1000
    r.tel.put("speed", 5.0)
    r.ant.tick()                                      # moving does not pull it in again
    assert ticks_left(r, s) > ant.MOVING_BACKOFF_S * 1000
    r.later(ant.BACKOFF_S[-1] * 1000 + 1000)
    r.status(120, 6898, 1, 3)                         # heard again
    assert s.state == ant.ST_CONNECTED and s.fast == 0


def ticks_left(r, s):
    from c706.compat import ticks_diff
    return ticks_diff(s.next_open, r.c.ticks_ms())
