# SPDX-License-Identifier: GPL-3.0-or-later
"""AXS15231 touch: record parsing, the three-step handshake, ESD counting."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "src"))

from c706.devices import touch_axs as t  # noqa: E402


def h(s):
    return bytes.fromhex(s.replace(" ", ""))


# c606-oss-HARDWARE.md logs `00 01 80 78 01 5d 01 02 ff ff ff ff ff ff 56` (1 point at
# (0x078, 0x15d) = (120, 349)), but bytes 0..13 of it sum to 0x54, not 0x56, while the
# idle record does fit the sum rule that c606-oss's working code uses. The logged byte
# is probably a transcription slip; the vector below carries the sum (check on our unit).
LOGGED = h("00 01 80 78 01 5d 01 02 ff ff ff ff ff ff 56")
REC_POINT = LOGGED[:14] + b"\x54"


def with_sum(b):
    b = bytearray(b)
    b[14] = sum(b[:14]) & 0xFF
    return bytes(b)


def test_parse_hardware_record():
    assert sum(t.IDLE[:14]) & 0xFF == t.IDLE[14]
    assert t.parse_record(REC_POINT) == (t.R_POINT, 120, 349)
    assert t.parse_record(LOGGED)[0] == t.R_BAD


def test_parse_idle_lift_bad_and_range():
    assert t.parse_record(t.IDLE) == (t.R_IDLE, 0, 0)
    lift = with_sum(h("00 01 40 78 01 5d 01 02 ff ff ff ff ff ff 00"))
    assert t.parse_record(lift)[0] == t.R_LIFT
    nopt = with_sum(h("00 00 80 78 01 5d 01 02 ff ff ff ff ff ff 00"))
    assert t.parse_record(nopt)[0] == t.R_LIFT
    bad = bytearray(REC_POINT)
    bad[14] ^= 1
    assert t.parse_record(bad)[0] == t.R_BAD
    far = with_sum(h("00 01 81 41 01 5d 01 02 ff ff ff ff ff ff 00"))   # x = 0x141 = 321
    assert t.parse_record(far)[0] == t.R_BAD
    edge = with_sum(h("00 02 81 40 01 e0 01 02 ff ff ff ff ff ff 00"))  # (320, 480) -> clamped
    assert t.parse_record(edge) == (t.R_POINT, 319, 479)


class FakeI2C:
    """Plays the controller: replies by the last command written."""

    def __init__(self, fw=0x13):
        self.fw = fw
        self.status = 0x05
        self.record = REC_POINT
        self.log = []
        self.fail = False

    def writeto(self, addr, buf):
        assert addr == 0x3B
        if self.fail:
            raise OSError(19)
        self.log.append(bytes(buf))

    def readfrom_into(self, addr, buf):
        if self.fail:
            raise OSError(19)
        last = self.log[-1] if self.log else None
        if last == t.STATUS:
            buf[0] = self.status
        elif last == t.READ:
            buf[:] = self.record
        elif last == t.FWVER:
            buf[0] = self.fw
        else:
            for i in range(len(buf)):
                buf[i] = 0


def test_init_and_poll_handshake():
    i2c = FakeI2C()
    dev = t.TouchAxs(i2c)
    assert dev.init() and dev.fw == 0x13
    assert i2c.log == [t.FWVER, t.ESD_ON]
    i2c.log.clear()
    assert dev.read() == (120, 349)
    assert i2c.log == [t.STATUS, t.READ, t.ACK]
    i2c.log.clear()
    i2c.status = 0x00                       # nothing new pending: no read, no ack
    assert dev.read() is None
    assert i2c.log == [t.STATUS]
    i2c.status = 0x05
    i2c.record = t.IDLE
    assert dev.read() is None and dev.bad == 0


def test_bad_checksum_keeps_previous_point():
    i2c = FakeI2C()
    dev = t.TouchAxs(i2c)
    dev.init()
    assert dev.read() == (120, 349)
    bad = bytearray(REC_POINT)
    bad[14] ^= 0x55
    i2c.record = bytes(bad)
    assert dev.read() == (120, 349) and dev.bad == 1


def test_esd_counter_and_callback():
    i2c = FakeI2C()
    calls = []
    dev = t.TouchAxs(i2c, on_esd=lambda: calls.append(1))
    dev.init()
    i2c.status = 0x0A
    for _ in range(t.ESD_LIMIT):
        dev.read()
    assert calls == [] and dev.bad == t.ESD_LIMIT
    dev.read()
    assert calls == [1] and dev.esd_events == 1 and dev.bad == 0
    i2c.fail = True
    for _ in range(t.ESD_LIMIT + 1):
        assert dev.read() is None
    assert dev.esd_events == 2


def test_absent_controller():
    i2c = FakeI2C()
    i2c.fail = True
    dev = t.TouchAxs(i2c)
    assert not dev.init()
    assert dev.read() is None


def test_low_firmware_version_retries(monkeypatch):
    monkeypatch.setattr(t.compat, "sleep_ms", lambda ms: None)
    i2c = FakeI2C(fw=0x12)
    dev = t.TouchAxs(i2c)
    assert dev.init()
    assert i2c.log.count(t.FWVER) == 3 and i2c.log[-1] == t.ESD_ON


class Ticks:
    def __init__(self):
        self.t = 0

    def __call__(self):
        return self.t


def test_quiet_polls_are_not_faults():
    """Status 0x00 (nothing new) on most polls is an idle controller: never an
    ESD event, however fast it is polled (the "57 bad polls" console lines)."""
    i2c = FakeI2C()
    calls = []
    clk = Ticks()
    dev = t.TouchAxs(i2c, on_esd=lambda: calls.append(1), ticks=clk)
    dev.init()
    i2c.status = 0x00
    for i in range(10 * t.ESD_LIMIT):
        clk.t += 10
        if i % 60 == 0:                     # an idle record every 600 ms
            i2c.status = 0x05
            i2c.record = t.IDLE
            dev.read()
            i2c.status = 0x00
        assert dev.read() is None
    assert calls == [] and dev.esd_events == 0 and dev.stuck_events == 0 and dev.bad == 0


def test_stuck_controller_is_an_event_once_per_period():
    i2c = FakeI2C()
    calls = []
    clk = Ticks()
    logs = []
    dev = t.TouchAxs(i2c, on_esd=lambda: calls.append(1), log=logs.append, ticks=clk)
    dev.init()
    i2c.status = 0x00                       # no record ever again
    while clk.t < t.STUCK_MS - 33:
        clk.t += 33
        dev.read()
    assert calls == []
    clk.t += 33
    dev.read()
    assert calls == [1] and dev.stuck_events == 1
    assert any("no record" in m for m in logs)
    for _ in range(10):                     # not again until another STUCK_MS
        clk.t += 33
        dev.read()
    assert calls == [1]
    clk.t += t.STUCK_MS
    dev.read()
    assert calls == [1, 1] and dev.stuck_events == 2


def test_bus_errors_also_count_as_stuck():
    i2c = FakeI2C()
    calls = []
    clk = Ticks()
    dev = t.TouchAxs(i2c, on_esd=lambda: calls.append(1), ticks=clk)
    dev.init()
    i2c.fail = True
    clk.t += t.STUCK_MS
    dev.read()
    assert dev.stuck_events == 1 and calls == [1]
