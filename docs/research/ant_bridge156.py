# SPDX-License-Identifier: GPL-3.0-or-later
"""Exercise the stock N74 1.156 ANT bridge offline. See companion spec §8.

From the repository root with unicorn==2.1.4:
PYTHONPATH=src python -B docs/research/ant_bridge156.py /path/to/N74_V1.156_A.payload
"""
import sys
from pathlib import Path

from unicorn.arm_const import (
    UC_ARM_REG_PC, UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3,
)

from c706.devices import ant, ant_profiles, axs, nrf
from handoff156 import Board, RUN


# Application channels in order, excluding scan channels and special channel 12.
TYPES = (0x23, 0x28, 0x78, 0x0B, 0x11, 0x7B, 0x7A, 0x79, 0x80, 0x22)
EVENT = 0x2000ED00  # scratch above the application stack


class Radio(Board):
    """Mock only the ANT service boundary in addition to Board's device stubs."""

    def svc(self, u, num, data):
        service = self.r(u.reg_read(UC_ARM_REG_PC) - 2, 1)
        if service not in (0xD4, 0xC8):
            return super().svc(u, num, data)
        assert num == 2
        ch, b, c, d = (u.reg_read(reg) for reg in (
            UC_ARM_REG_R0, UC_ARM_REG_R1, UC_ARM_REG_R2, UC_ARM_REG_R3))
        assert 1 <= ch <= len(TYPES)
        if service == 0xD4:  # channel ID query
            self.w(b, 0x1234, 2)
            self.w(c, TYPES[ch - 1], 1)
            self.w(d, 1, 1)
        else:  # observe the application request; no radio or remote action
            assert b == 8
            self.sent.append((ch, bytes(u.mem_read(c, b))))
        u.reg_write(UC_ARM_REG_R0, 0)

    def to_radio(self, ch, page):
        self.sent = []
        self.tx.clear()
        self.receive(nrf.build_frame(2, TYPES[ch - 1], page, 0xF1))
        assert self.sent == [(ch, page)] and not self.tx

    def from_radio(self, ch, page):
        # Broadcast-style message in the application's 48-byte event slot.
        self.tx.clear()
        message = bytes((9, 0x4E, ch)) + page + bytes(33) + bytes((ch, 0x80, 0, 0))
        self.u.mem_write(EVENT, message)
        self.call(0x37A60, EVENT)
        self.call(RUN)
        self.call(0x3C5E8)
        self.call(0x3C5E8)
        frames = nrf.FrameParser().feed(bytes(self.tx))
        typ = TYPES[ch - 1]
        assert [f for f in frames if f[2] == typ] == [(0xF1, 4, typ, page)]
        return frames


def run(app):
    board = Radio(app)
    assert set(TYPES) == set(ant.LABELS)
    for ch in range(1, len(TYPES) + 1):
        for first in range(256):
            page = bytes((first, 1, 2, 3, 4, 5, 6, 7))
            board.to_radio(ch, page)
            frames = board.from_radio(ch, page)
            if first == 0:
                assert len(frames) == 2 and frames[0][2] == TYPES[ch - 1]
                assert frames[1][2] == 1 and frames[1][3][0] == 0x17
    print("10 profiles × 256 first bytes passed in each direction")

    board.to_radio(10, axs.request_page(0x52, 1))
    board.to_radio(4, ant_profiles.BikePower.zero_request())
    for enabled in (True, False):
        board.to_radio(4, ant_profiles.BikePower.auto_zero_request(enabled))

    # Synthetic application fixtures, not captures of a real bike.
    link = nrf.NrfLink(None, None)
    manager = ant.AntManager(link)
    events = []
    manager.add_event_handler(lambda sensor, kind, value:
                              events.append((sensor.dev_type, kind, value)))
    for ch, payload in (
        (10, "02 01 00 00 00 00 00 ff"),
        (10, "02 02 02 00 00 00 00 ff"),
        (10, "02 02 02 00 00 00 00 ff"),
        (4, "01 ac 01 ff ff ff fe ff"),
    ):
        board.from_radio(ch, bytes.fromhex(payload))
        link.feed(bytes(board.tx))
    assert events == [(34, "button", (2, "single")), (11, "calibration", (True, -2, True))]
    print("AXS request, button deduplication and Quarq calibration fixtures passed")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit("Expected a path to the decoded N74 1.156 application")
    run(Path(sys.argv[1]).read_bytes())
