# SPDX-License-Identifier: GPL-3.0-or-later
"""Offline C706 N74 1.156 handoff tests. No transport or device interface.

Usage: python -B handoff156.py /path/to/N74_V1.156_A.payload
Dependency: unicorn==2.1.4. Use the decoded application with the SHA-256 in §1.
Runs selected application paths up to a synthetic, non-executable entry. See the
specification for scope. Use ordinary Python with assertions enabled.
"""
from binascii import crc_hqx
from hashlib import sha256
from pathlib import Path
from struct import pack
import sys

from unicorn import (Uc, UC_ARCH_ARM, UC_MODE_THUMB, UC_MODE_MCLASS, UC_HOOK_CODE,
                     UC_HOOK_INTR, UC_HOOK_MEM_WRITE, UC_PROT_READ, UC_PROT_EXEC)
from unicorn.arm_const import (UC_CPU_ARM_CORTEX_M4, UC_ARM_REG_R0, UC_ARM_REG_R1,
                               UC_ARM_REG_LR, UC_ARM_REG_PC, UC_ARM_REG_SP,
                               UC_ARM_REG_BASEPRI, UC_ARM_REG_FAULTMASK,
                               UC_ARM_REG_PRIMASK, UC_ARM_REG_CONTROL)

SHA = '7f42af626ea4877162b3c219e29b5c1673d971cbe3b53d5f1392df56e4364fc7'
RTC = 0x40011000
GPIO = 0x50000000
RETAIN = 0x2000ff08
ENTRY = 0x400
RETURN = 0x42ffe
RUN = 0x33200
IRQ = 0x315dc
TIMER = 0x2000bbc0
MASK = 0xffffff
MAGIC = 0xa5a5a5a5
REQ = bytes.fromhex("24 00 ff 00 00 ff 00 ff")
QUERY = bytes.fromhex("24 01 ff ff 00 ff ff ff")
POWER = bytes.fromhex("e2 02 00 00 00 01 00 00")
INITIAL = bytes(range(60))


def frame(payload, cmd=1):
    head = bytes((165, len(payload)+4, 111, 0xf1, 2, cmd)) + payload
    return head + pack('<H', crc_hqx(head, 0))


class Board:
    def __init__(self, app, start=2, initial=0):
        if not __debug__ or sha256(app).hexdigest() != SHA:
            raise ValueError("requires assertions and the exact 1.156 decoded image")
        self.t = initial
        self.log = []
        self.tx = bytearray()
        self.ret = 0
        self.fail = None
        self.reason = 0
        self.u = u = Uc(UC_ARCH_ARM, UC_MODE_THUMB | UC_MODE_MCLASS)
        u.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_M4)
        u.mem_map(0, 4096, UC_PROT_READ)
        u.mem_write(0, pack('<II', 0x20001000, ENTRY+1))
        u.mem_map(0x30000, 0x13000, UC_PROT_READ | UC_PROT_EXEC)
        u.mem_write(0x30000, app)
        for a, n in ((0x20000000, 65536), (GPIO, 4096), (0x40010000, 8192), (0x40000000, 4096),
                     (0xe000e000, 4096), (0x10000000, 4096)):
            u.mem_map(a, n)
        self.w(0x10000060, 0xabcd1234)  # synthetic FICR
        self.w(GPIO+0x510, 0xffffffff)
        self.w(RTC+0x504, self.t & MASK)
        self.sp = self.r(0x30000)
        self.u.mem_write(0x20007220, b'\xcc' * (self.sp - 0x20007220))
        self.call(0x30200, until=0x36fd0)
        assert sha256(u.mem_read(0x20007220, 0x32f4)).hexdigest() == (
            'cfd5780d298cec6bb73456d4fba6a4eae31684c902d5f28a2b71eeaba1c4be4b')
        assert not any(u.mem_read(0x2000a514, 0x471c))
        u.hook_add(UC_HOOK_INTR, self.svc)
        u.hook_add(UC_HOOK_MEM_WRITE, self.write)
        # External devices, blocking delays, radio shutdown, critical sections.
        for pc in (0x333a0, 0x33344, 0x33444, 0x33498, 0x334e0, 0x37a00,
                   0x380f8, 0x384a0, 0x38888, 0x38b54, 0x390e8, 0x396a8,
                   0x39988, 0x3a5c4, 0x3a92c, 0x3b902, 0x3ba82, 0x3dbf0,
                   0x3dc50, 0x3e800):
            u.hook_add(UC_HOOK_CODE, self.stub, begin=pc, end=pc)
        for pc in (0x3cd0c, 0x3c050, 0x3a9e4, 0x40588, 0x40234, 0x3aa08,
                   0x3c2fc, 0x3e4f0, 0x3e64c, 0x33330, 0x3c410, 0x3c370,
                   0x33032, 0x399b8):
            u.hook_add(UC_HOOK_CODE, self.track, begin=pc, end=pc)
        self.w(0x20007274, 60, 1)
        self.w(0x2000a2e4, 0x68000000)
        u.mem_write(0x2000726c, pack('<f', 3900.0))
        self.call(0x39b34)  # watchdog configuration, start and feed
        assert self.r(0x40010000) == 1 and self.r(0x40010504) == 0x50000
        assert self.r(0x40010508) == 1 and self.r(0x40010600) == 0x6e524635
        self.w(0x40010400, 1)  # model RUNSTATUS; no autonomous countdown
        self.call(0x3c3bc)  # RTC timer library
        self.call(0x3c39c)  # scheduler
        self.w(0x2000740c, 1, 1)  # model an enabled stack; no radio emulation
        self.call(0x402c4, 1)  # notify stack observers (clock reference)
        self.call(0x39442)  # create timers
        self.call(0x38b08)  # power state machine
        assert self.r(RTC+0x508) == 1 and self.r(0x20007400) == 0x4003d
        assert self.r(TIMER+20) == 0x3aa09
        if start:
            self.call(0x38b34, start)
            self.call(RUN)
            assert self.state == {2: 5, 6: 3}[start]
            self.u.mem_write(RETAIN, INITIAL)

    def r(self, a, n=4):
        return int.from_bytes(self.u.mem_read(a, n), 'little')

    def w(self, a, value, n=4):
        self.u.mem_write(a, value.to_bytes(n, 'little'))

    @property
    def state(self):
        return self.r(0x2000dea0, 1)

    def track(self, u, pc, size, _):
        self.log.append((self.t, 'pc', pc))

    def stub(self, u, pc, size, _):
        if pc == 0x33444:
            self.tx.append(u.reg_read(UC_ARM_REG_R0) & 255)
        u.reg_write(UC_ARM_REG_R0, 0)
        u.reg_write(UC_ARM_REG_PC, u.reg_read(UC_ARM_REG_LR))

    def svc(self, u, num, _):
        assert num == 2
        s = self.r(u.reg_read(UC_ARM_REG_PC)-2, 1)
        x, y = u.reg_read(UC_ARM_REG_R0), u.reg_read(UC_ARM_REG_R1)
        self.log.append((self.t, 'svc', s))
        if s == self.fail:
            u.reg_write(UC_ARM_REG_R0, 8)
            return
        if s == 0x3d:
            assert x == 0 and y == 0xffffffff
            self.ret = 0
        elif s == 0x3c:
            assert x == 0 and y == 0xb1
            self.ret |= y
        elif s == 0x34:
            self.w(x, self.reason)
        elif s == 0x35:
            self.reason &= ~x
        elif s == 0x6d:
            u.mem_write(x, bytes(range(7)))
        else:
            assert s == 0x11, hex(s)
        u.reg_write(UC_ARM_REG_R0, 0)

    def write(self, u, kind, a, n, v, _):
        if a in (GPIO+0x508, GPIO+0x50c):
            old = self.r(GPIO+0x504)
            self.w(GPIO+0x504, old | v if a == GPIO+0x508 else old & ~v)
        if a == 0xe000ed0c:
            raise AssertionError('unexpected AIRCR')
        if a >= 0x40000000 or 0x2000ff00 <= a < 0x20010000:
            self.log.append((self.t, a, v))

    def call(self, pc, arg=0, until=RETURN):
        u = self.u
        u.reg_write(UC_ARM_REG_SP, self.sp)
        u.reg_write(UC_ARM_REG_LR, RETURN+1)
        u.reg_write(UC_ARM_REG_R0, arg)
        try:
            u.emu_start(pc+1, until, count=300000)
        except Exception:
            print("emulation stopped", hex(pc), hex(u.reg_read(UC_ARM_REG_PC)),
                  hex(u.reg_read(UC_ARM_REG_LR)))
            raise
        end = u.reg_read(UC_ARM_REG_PC)
        assert end == until, hex(end)

    def irq(self, tick=None, compare=False):
        # Supply RTC1 events only. Firmware services its own op queue and CC0.
        if tick is not None:
            assert self.t <= tick < self.t + 0x1000000
            if tick >> 24 != self.t >> 24:
                self.w(RTC+0x104, 1)
            self.t = tick
            self.w(RTC+0x504, tick & MASK)
        if compare:
            assert self.r(RTC+0x540) == self.t & MASK
            self.w(RTC+0x140, 1)
        self.call(IRQ)

    def receive(self, data):
        for i, x in enumerate(data):
            self.call(0x39a50, x)
            if i == 0:
                self.irq()
        self.irq()
        self.call(0x3c5e8)
        self.call(RUN)
        self.irq()

    def request(self):
        self.tx.clear()
        self.log.clear()
        self.before = self.r(GPIO+0x504)
        assert self.r(0x2000a2d8) == 0x40c89
        self.receive(frame(REQ))
        assert not self.tx and not self.ret
        assert self.r(0x2000a2d8) == 0 and self.r(GPIO+0x720) == self.r(GPIO+0x724) == 2
        assert self.r(TIMER+8, 8) == self.t + 4096
        assert self.r(0x2000ff00) == 0x68000002
        assert self.r(0x2000ff58) == 3900000
        assert bytes(self.u.mem_read(RETAIN, 60)) == INITIAL

    def jump(self):
        self.call(RUN, until=ENTRY)
        assert self.u.reg_read(UC_ARM_REG_SP) == 0x20001000
        for reg in (UC_ARM_REG_BASEPRI, UC_ARM_REG_FAULTMASK, UC_ARM_REG_PRIMASK,
                    UC_ARM_REG_CONTROL):
            assert self.u.reg_read(reg) == 0
        assert self.r(GPIO+0x504) == self.before
        expected = INITIAL[:4] + pack('<II', MAGIC, 255) + INITIAL[12:]
        assert bytes(self.u.mem_read(RETAIN, 60)) == expected
        for off in (0x180, 0x280):
            assert all(self.r(0xe000e000+off+4*i) == 0xffffffff for i in range(8))
        assert [v for _, k, v in self.log if k == 'svc'] == [0x3d, 0x3c, 0x11]
        assert self.r(0x2000a848) == int(self.fail == 0x11)
        assert not self.tx


def timed(app, start, when, delay=0):
    b = Board(app, start)
    b.call(0x39a18)  # one-second recurring service
    b.irq()
    b.receive(frame(QUERY))
    assert b.tx == bytes.fromhex('a50c6ff104012401ffff0001ffffada6')
    b.irq(when)
    b.request()
    due = when + 4096
    if due > 16384:
        b.irq(16384, True)
        b.call(RUN)
    b.irq(due-1)
    b.call(RUN)
    assert not b.ret and bytes(b.u.mem_read(RETAIN, 60)) == INITIAL
    b.irq(due, True)
    assert not b.ret and bytes(b.u.mem_read(RETAIN, 60)) == INITIAL
    if delay:
        b.irq(due+delay)
    b.jump()
    assert b.ret == 0xb1
    assert [(t, v) for t, k, v in b.log if k == 0x40010600] == (
        [(16384, 0x6e524635)] if due >= 16384 else [])
    assert [t for t, k, v in b.log if k == 'pc' and v == 0x3aa08] == [due+delay]
    assert not any(k == 'pc' and v == 0x33032 for _, k, v in b.log)


def failure(app, svc, expected):
    b = Board(app)
    b.fail = svc
    b.request()
    b.ret = 2  # unrelated bit: GPREGRET set is an OR operation
    b.irq(4096, True)
    b.jump()
    assert b.ret == expected
    errors = sum(k == 'pc' and v == 0x33032 for _, k, v in b.log)
    assert errors == int(svc != 0x11)


def reentry(app, magic):
    # Conditional: assume something else started the app with RAM intact.
    b = Board(app, start=0)
    b.w(RETAIN+4, magic)
    b.w(RETAIN+8, 255)
    b.reason = 4
    b.u.mem_write(0x2000ffb0, b'\x55' * 64)
    b.call(0x394c6)
    b.call(RUN)
    if magic == MAGIC:
        assert b.state == 5 and not b.reason
        assert not any(b.u.mem_read(0x2000ffb0, 64))
        assert b.r(RETAIN+4) == MAGIC
        b.receive(frame(POWER, 16))
        assert b.r(RETAIN+4) == 0 and b.r(RETAIN+8) == 255
    else:
        assert b.state == 1 and b.reason == 4
        assert bytes(b.u.mem_read(0x2000ffb0, 64)) == b'\x55' * 64


def run(app):
    for start in (2, 6):
        for when in (0, 12288, 15000):
            timed(app, start, when)
        timed(app, start, 0, delay=4096)
        b = Board(app, start, initial=0xfff800)
        b.request()
        b.irq(0x1000000)
        b.irq(0x1000800, True)
        b.jump()
        assert b.ret == 0xb1
    print('10 timing cases passed: two power states, periodic feed, delayed dispatch, wrap')
    for svc, expected in ((0x3d, 0xb3), (0x3c, 0), (0x11, 0xb1)):
        failure(app, svc, expected)
    print('3 simulated service failures passed; all reached the synthetic vector')
    for marker in (MAGIC, 0):
        reentry(app, marker)
    print('2 conditional application re-entry cases passed; no loader executed')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit("Usage: python -B handoff156.py /path/to/N74_V1.156_A.payload")
    run(Path(sys.argv[1]).read_bytes())
