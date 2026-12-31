# SPDX-License-Identifier: GPL-3.0-or-later
"""In-memory UART links between the app and the emulators.

A `Wire` carries bytes in one direction at a baud rate: bytes put on it become
readable only after their transmission time (10 bits per byte, 8N1) on the
virtual clock, the receive buffer has a fixed size and drops what does not fit
(counted in `overruns`), like a real UART RX FIFO + driver ring.

`SimUart` is what the HAL hands the app: `async read(n)` returns 1..n bytes,
`write(b)` sends towards the emulator, `set_baud(b)` changes the ESP side's
rate. When the two ends disagree on the baud rate the bytes arrive garbled,
as on real hardware.
"""

import asyncio
import collections
import contextvars


def _garble(data, seed):
    # deterministic noise standing in for bytes sampled at the wrong rate
    out = bytearray(len(data))
    x = seed & 0xFF
    for i, b in enumerate(data):
        x = (x * 73 + 41 + b) & 0xFF
        out[i] = x ^ 0x5A
    return bytes(out)


class Wire:
    def __init__(self, clock, baud=115200, rx_buffer=4096, name=""):
        self.clock = clock
        self.baud = baud
        self.rx_buffer = rx_buffer
        self.name = name
        self._q = collections.deque()      # (ready_at, bytes)
        self._queued = 0
        self._line_free_at = 0.0
        self._event = None
        self.bytes_total = 0
        self.overruns = 0                  # bytes dropped (buffer full)
        self.garbled = 0                   # bytes received at a mismatched baud
        self.enabled = True                # False: the line is dead (power off)

    def _ev(self):
        if self._event is None:
            self._event = asyncio.Event()
        return self._event

    def put(self, data, baud=None):
        """Transmit bytes. `baud` is the sender's rate (None = same as receiver)."""
        if not data or not self.enabled:
            return
        data = bytes(data)
        line_baud = baud or self.baud
        if baud is not None and baud != self.baud:
            data = _garble(data, len(data) + baud // 100)
            self.garbled += len(data)
        room = self.rx_buffer - self._queued
        if room <= 0:
            self.overruns += len(data)
            return
        if len(data) > room:
            self.overruns += len(data) - room
            data = data[:room]
        now = self.clock.monotonic()
        start = max(now, self._line_free_at)
        ready = start + len(data) * 10.0 / line_baud
        self._line_free_at = ready
        self._q.append((ready, data))
        self._queued += len(data)
        self.bytes_total += len(data)
        self._ev().set()

    def clear(self):
        self._q.clear()
        self._queued = 0

    def pending(self):
        return self._queued

    def read_ready(self, n):
        """Non-blocking: up to n bytes whose transmission has completed."""
        now = self.clock.monotonic()
        out = bytearray()
        while self._q and len(out) < n:
            ready, chunk = self._q[0]
            if ready > now:
                break
            take = n - len(out)
            if take >= len(chunk):
                out += chunk
                self._q.popleft()
            else:
                out += chunk[:take]
                self._q[0] = (ready, chunk[take:])
        self._queued -= len(out)
        return bytes(out)

    async def read(self, n):
        """Wait for and return 1..n bytes."""
        if n <= 0:
            return b""
        while True:
            out = self.read_ready(n)
            if out:
                return out
            if self._q:
                wait = self._q[0][0] - self.clock.monotonic()
                await asyncio.sleep(max(wait, 0.0))
            else:
                ev = self._ev()
                ev.clear()
                await ev.wait()


class SimUart:
    """ESP-side UART: reads from `rx` (a Wire), writes go to `on_tx(bytes, baud)`.

    Written bytes reach the emulator after their transmission time, in order,
    from a context of their own (so tasks the emulator starts in response are
    not counted as the app's).
    """

    def __init__(self, rx, on_tx, baud=115200):
        self.rx = rx
        self._on_tx = on_tx
        self.baud = baud
        self.tx_bytes = 0
        self._line_free = 0.0
        self._ctx = contextvars.Context()

    async def read(self, n):
        return await self.rx.read(n)

    def any(self):
        return self.rx.pending()

    def write(self, b):
        b = bytes(b)
        if not b:
            return 0
        self.tx_bytes += len(b)
        loop = asyncio.get_running_loop()
        now = loop.time()
        self._line_free = max(now, self._line_free) + len(b) * 10.0 / self.baud
        loop.call_at(self._line_free, self._on_tx, b, self.baud, context=self._ctx)
        return len(b)

    def set_baud(self, baud):
        self.baud = int(baud)
        self.rx.baud = self.baud      # the receive side samples at the ESP's rate
        self.rx.clear()               # a baud switch loses what was in flight
