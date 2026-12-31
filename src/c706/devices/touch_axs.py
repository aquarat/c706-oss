# SPDX-License-Identifier: GPL-3.0-or-later
"""AXS15231 touch controller (part of the C706 panel) at I2C 0x3B.

Ported from c606-oss main/touch.c (GPL-3.0-or-later, c606-oss authors),
modified for the C706 MicroPython firmware. Bus: I2C0, SDA 21, SCL 12,
400 kHz, no interrupt pin (polled at ~30 Hz).

Every poll is the vendor's three-step handshake over 11/12-byte commands:
  1. write STATUS, read 1 byte: 0x05 = a new record is pending (idle: once
     every ~630 ms; during a touch: every poll); anything else = nothing new
  2. write READ, read 15 bytes
  3. write ACK (12 bytes, "consumed"), always after step 2
Record: [1] points (1 or 2), [2] >> 4 event (4 = lift-off),
x = ([2] & 0x0F) << 8 | [3], y = ([4] & 0x0F) << 8 | [5] (1:1 on 320 x 480),
[14] = sum of bytes 0..13 mod 256; 00 FF x 13 F3 = idle.

Faults: a poll fails when the bus errors or the status is neither 0x00
(nothing new) nor 0x05; more than ESD_LIMIT failures in a row count as an
ESD event, as in c606-oss. "Nothing new" is not a failure: an idle controller
answers 0x00 on most polls and 0x05 for its idle record about every 650 ms
(5 to 8 per 5 s at a 33 ms poll; measured on the owner's C706, 2026-12-29),
so counting 0x00 made a run of quiet polls look like a fault at any poll
rate above ~25 Hz. A controller that stops sending records at all (seen on
the owner's C706 after a flash, 2026-12-29: status never 0x05, touch dead
until the next start) is caught by time instead: no 0x05 for STUCK_MS is a
stuck event (.stuck_events, logged once per event).

Both events call the optional `on_esd` callback. The vendor then
power-cycles the module through the nRF (E2 02 09: 0, 2 ms, 1, 150 ms),
re-enables the ESD firmware and redraws; that blanks the panel for a moment,
so the device HAL leaves it to c706.main's touch recovery (rate-limited),
which resets the panel, starts the LCD and this driver again and redraws.

read() returns None whenever the status is not 0x05 (during a contact the
controller reports 0x05 on every poll, measured by c606-oss), after a
lift-off and for the idle record; a record with a bad checksum keeps the
previous point.
"""

from c706 import compat

ADDR = 0x3B
W = 320
H = 480
ESD_LIMIT = 56
STUCK_MS = 10000     # no record for this long: the controller has stopped (idle gaps ~0.65 s, seen up to ~2 s)

STATUS = b"\xab\xb5\x5a\xa5\x00\x00\x00\x01\x00\x80\x1f"
READ = b"\xb5\xab\xa5\x5a\x00\x00\x00\x0f\x00\x00\x00"
ACK = b"\xab\xb5\x5a\xa5\x00\x01\x00\x00\x00\x80\x1f\x0a"
FWVER = b"\x5a\xa5\xab\xb5\x00\x00\x00\x01\x00\x80\x89"
ESD_ON = b"\xb5\xab\x5a\xa5\x00\x02\x00\x00\x00\x00\x00\x21\x00"
IDLE = b"\x00" + b"\xff" * 13 + b"\xf3"

R_IDLE = 0      # idle record
R_POINT = 1     # contact at (x, y)
R_LIFT = 2      # lift-off / no point
R_BAD = -1      # checksum or range error


def parse_record(buf):
    """(kind, x, y) for a 15-byte record."""
    if bytes(buf[:15]) == IDLE:
        return R_IDLE, 0, 0
    s = 0
    for i in range(14):
        s += buf[i]
    if (s & 0xFF) != buf[14]:
        return R_BAD, 0, 0
    n = buf[1]
    if n < 1 or n > 2 or (buf[2] >> 4) == 4:
        return R_LIFT, 0, 0
    x = ((buf[2] & 0x0F) << 8) | buf[3]
    y = ((buf[4] & 0x0F) << 8) | buf[5]
    if x > W or y > H:
        return R_BAD, 0, 0
    if x == W:
        x = W - 1
    if y == H:
        y = H - 1
    return R_POINT, x, y


class TouchAxs:
    def __init__(self, i2c, addr=ADDR, on_esd=None, log=None, ticks=None):
        self.i2c = i2c
        self._ticks = ticks if ticks is not None else compat.ticks_ms
        self.last_rec = None      # ticks of the last 0x05 status (set by init())
        self.stuck_events = 0
        self.addr = addr
        self.on_esd = on_esd
        self.log = log
        self.fw = None
        self.present = False
        self.bad = 0
        self.esd_events = 0
        self.polls = 0
        self._st = bytearray(1)
        self._rec = bytearray(15)
        self._pt = None

    def _log(self, msg):
        if self.log is not None:
            self.log("touch: " + msg)

    def init(self):
        """Probe, read the firmware version (3 tries), enable the ESD firmware."""
        try:
            self.i2c.readfrom_into(self.addr, bytearray(4))
        except OSError:
            self.present = False
            return False
        b = bytearray(1)
        for i in range(3):
            self.fw = 0
            try:
                self.i2c.writeto(self.addr, FWVER)
                self.i2c.readfrom_into(self.addr, b)
                self.fw = b[0]
            except OSError:
                pass
            if self.fw > 0x12:
                break
            self._log("fw version %d, retry %d" % (self.fw, i))
            compat.sleep_ms(100)
        self.esd_enable()
        self.present = True
        self.last_rec = self._ticks()
        self._log("AXS15231 at 0x%02X, fw %d" % (self.addr, self.fw))
        return True

    def esd_enable(self):
        try:
            self.i2c.writeto(self.addr, ESD_ON)
            return True
        except OSError:
            self._log("ESD firmware enable failed")
            return False

    def _fail(self):
        self.bad += 1
        if self.bad > ESD_LIMIT:
            self.esd_events += 1
            self._log("%d bad polls" % self.bad)
            self.bad = 0
            if self.on_esd is not None:
                self.on_esd()

    def _check_stuck(self):
        """A stuck event when no record came for STUCK_MS."""
        now = self._ticks()
        if self.last_rec is None:
            self.last_rec = now
            return
        quiet = compat.ticks_diff(now, self.last_rec)
        if quiet < STUCK_MS:
            return
        self.stuck_events += 1
        self.last_rec = now          # the next event only after another STUCK_MS
        self._log("no record for %d ms" % quiet)
        if self.on_esd is not None:
            self.on_esd()

    def poll(self):
        """One handshake; (kind, x, y) or None when nothing new is pending."""
        self.polls += 1
        i2c = self.i2c
        a = self.addr
        try:
            i2c.writeto(a, STATUS)
            i2c.readfrom_into(a, self._st)
        except OSError:
            self._fail()
            self._check_stuck()
            return None
        st = self._st[0]
        if st != 0x05:
            if st == 0x00:
                self.bad = 0         # a sane answer: nothing new pending
            else:
                self._fail()
            self._check_stuck()
            return None
        self.last_rec = self._ticks()
        ok = True
        try:
            i2c.writeto(a, READ)
            i2c.readfrom_into(a, self._rec)
        except OSError:
            ok = False
        try:
            i2c.writeto(a, ACK)
        except OSError:
            pass
        if not ok:
            self._fail()
            return None
        r = parse_record(self._rec)
        if r[0] == R_BAD:
            self.bad += 1
        else:
            self.bad = 0
        return r

    def read(self):
        """HAL touch.read(): None or (x, y) of the current contact."""
        if not self.present:
            return None
        r = self.poll()
        if r is None:
            self._pt = None
            return None
        if r[0] == R_POINT:
            self._pt = (r[1], r[2])
        elif r[0] != R_BAD:
            self._pt = None
        return self._pt
