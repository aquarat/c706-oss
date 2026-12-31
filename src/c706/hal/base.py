# SPDX-License-Identifier: GPL-3.0-or-later
"""The HAL contract as code (docs/design/architecture.md, "HAL contract").

The app receives one `hal` object:

  hal.board           "c706" | "sim" | "null"
  hal.display         .surface   gfx.Surface(320, 480) (None in NullHAL without gfx)
                      .flush(x, y, w, h) -> ms taken; pushes that rectangle,
                                 rounded out to 4 px on the C706 (round_rect)
                      .backlight(level)  0..1023
  hal.touch           .read() -> None or (x, y) of the current contact (~30 Hz poll)
  hal.nrf_uart        byte stream: async read(n) -> 1..n bytes, write(b)
  hal.gnss_uart       same, plus set_baud(b)
  hal.clock           ticks_ms(); utc() -> Unix seconds (an int: a float32
                      holds today's date in 128 s steps) or None while no
                      time source has delivered; set_rtc / set_gnss / set_net
                      feed it (UtcClock below)
  hal.storage_root    data volume ("/sd" on the device, a work dir in the
                      simulator); None when the eMMC did not mount. Firmware
                      files live under <root>/c706/.
  hal.ble             c706.ble.central.Central (docs/design/ble.md), radio off
                      until started; None without Bluetooth (NullHAL, tests)
  hal.net             Wi-Fi access point for the hotspot (docs/design/wifi-admin.md),
                      None without Wi-Fi: .ip, .http_host, .http_port,
                      .dns_port (None: no DNS responder), .active, .mac() ->
                      bytes or None, .ap_start(ssid, password) -> ip (WPA2;
                      OSError when it does not start), .ap_stop() (AP and
                      radio off), .ap_clients() -> stations joined.
                      Station mode for the map installer (never while the
                      access point is on): .sta_start(), .sta_scan(),
                      .sta_connect(ssid, password), .sta_status(),
                      .sta_linked(), .sta_rssi(), .sta_ip(), .sta_stop(),
                      .set_clock(utc), and optionally .sta_channel(),
                      .sta_pinned, .sta_unpin(ssid) (the strongest access
                      point of a name); details in c706/hal/net.py.
                      C706: c706.hal.net.WlanAp; simulator: sim.hal_sim.SimNet
  hal.reset()         software reset
  hal.power_off_ready()  sync and unmount storage before the nRF cuts power;
                      waits first (storage_idle, at most STORAGE_WAIT_MS)
                      for a writer on another thread
  hal.storage_busy    True while another thread writes to storage (the
                      start-up ride repair's step, c706.main): the unmount
                      waits for it
  hal.import_busy     the same for the route import's thread step
                      (c706.route.nav); one flag per writer
  await hal.start(link)  bring-up once the NrfLink task runs (device: panel
                      reset through the nRF, lcd.init(), touch init; backlight
                      after the first flush). No-op in NullHAL.
  hal.safe_mode       True when the boot check asked for the REPL only

Helpers here are shared by every implementation: round_rect, UtcClock,
ByteStream (in-memory stream for tests and emulators), NullHAL.
"""

import asyncio

from c706 import compat
from c706.compat import ticks_diff

W = 320
H = 480
ALIGN = 4


def round_rect(x, y, w, h, sw=W, sh=H, align=ALIGN):
    """Rectangle rounded out to `align` px and clipped to sw x sh, or None if empty."""
    x0 = x
    y0 = y
    x1 = x + w
    y1 = y + h
    if x0 < 0:
        x0 = 0
    if y0 < 0:
        y0 = 0
    if x1 > sw:
        x1 = sw
    if y1 > sh:
        y1 = sh
    if x1 <= x0 or y1 <= y0:
        return None
    m = align - 1
    x0 &= ~m
    y0 &= ~m
    x1 = (x1 + m) & ~m
    y1 = (y1 + m) & ~m
    if x1 > sw:
        x1 = sw
    if y1 > sh:
        y1 = sh
    return x0, y0, x1 - x0, y1 - y0


class UtcClock:
    """hal.clock: ticks_ms() plus UTC from the best available source.

    Best first (c606-oss main/utc.c): GNSS with a fix, fresh within 2 s;
    network time for 6 h after a sync; the nRF RTC plus the offset to GNSS
    time learned while both were available (the RTC can be minutes off and
    cannot be written yet); a GNSS date without a fix. .source names the one
    the last utc() call used.

    Every time is whole seconds as an int (decision 261230-114500-119): the
    setters convert what they are given, so no source can make utc() a float.
    """

    def __init__(self, ticks=None):
        self._ticks = ticks
        self._rtc = None
        self._rtc_ms = 0
        self._gps_off = 0
        self._gnss = None
        self._gnss_ms = 0
        self._gnss_fix = False
        self._net = None
        self._net_ms = 0
        self.source = None

    def ticks_ms(self):
        if self._ticks is not None:
            return self._ticks()
        return compat.ticks_ms()

    def set_rtc(self, t):
        t = int(t)
        now = self.ticks_ms()
        if self._rtc is not None:
            expect = self._rtc + ticks_diff(now, self._rtc_ms) // 1000
            jump = t - expect
            if jump > 2 or jump < -2:
                self._gps_off = 0        # the RTC itself was set: the learned offset is void
        self._rtc = t
        self._rtc_ms = now

    def set_gnss(self, t, fix=True):
        self._gnss = int(t)
        self._gnss_ms = self.ticks_ms()
        self._gnss_fix = fix

    def gnss_utc(self):
        """GNSS time from a fix less than 2 s old, or None."""
        if self._gnss is None or not self._gnss_fix:
            return None
        age = ticks_diff(self.ticks_ms(), self._gnss_ms)
        if 0 <= age < 2000:
            return self._gnss + age // 1000
        return None

    def set_net(self, t):
        self._net = int(t)
        self._net_ms = self.ticks_ms()

    def utc(self):
        now = self.ticks_ms()
        g = None
        if self._gnss is not None:
            age = ticks_diff(now, self._gnss_ms)
            if self._gnss_fix and 0 <= age < 2000:
                g = self._gnss + age // 1000      # ints: a float32 epoch has 128 s steps
        if self._net is not None:
            el = ticks_diff(now, self._net_ms)
            if 0 <= el < 6 * 3600 * 1000:
                if g is not None:
                    self.source = "gnss"
                    return g
                self.source = "net"
                return self._net + el // 1000
        if self._rtc is not None:
            el = ticks_diff(now, self._rtc_ms)
            rtc = self._rtc + (el // 1000 if el > 0 else 0)
            if g is not None:
                d = (g - rtc) - self._gps_off
                if d > 2 or d < -2:
                    self._gps_off = g - rtc
                self.source = "gnss"
                return g
            self.source = "rtc"
            return rtc + self._gps_off
        if g is not None:
            self.source = "gnss"
            return g
        if self._gnss is not None:
            self.source = "gnss_nofix"
            return self._gnss + ticks_diff(now, self._gnss_ms) // 1000
        self.source = None
        return None


class ByteStream:
    """In-memory byte stream with the HAL stream methods.

    feed(data) makes bytes readable; written bytes collect in .tx (and go to
    on_write(b) when set). Used by tests and by emulators.
    """

    def __init__(self, on_write=None):
        self.rx = bytearray()
        self.tx = bytearray()
        self.on_write = on_write
        self.baud = None
        self.bauds = []

    def feed(self, data):
        self.rx.extend(data)

    async def read(self, n):
        while not self.rx:
            await asyncio.sleep(0.005)
        k = n if n < len(self.rx) else len(self.rx)
        d = bytes(self.rx[:k])
        self.rx = self.rx[k:]
        return d

    def any(self):
        return len(self.rx)

    def write(self, b):
        self.tx.extend(b)
        if self.on_write is not None:
            self.on_write(b)
        return len(b)

    def set_baud(self, b):
        self.baud = b
        self.bauds.append(b)
        self.rx = bytearray()

    def take(self):
        d = bytes(self.tx)
        self.tx = bytearray()
        return d


class NullDisplay:
    def __init__(self):
        self.surface = None
        try:
            import gfx
            self.surface = gfx.Surface(W, H)
        except ImportError:
            pass
        self.level = 0
        self.flushes = 0

    def flush(self, x, y, w, h):
        self.flushes += 1
        return 0

    def backlight(self, level):
        self.level = max(0, min(1023, int(level)))


class NullTouch:
    def __init__(self):
        self.point = None

    def read(self):
        return self.point


STORAGE_WAIT_MS = 5000      # the unmount waits this long for a writer on another thread


class HAL:
    board = "null"
    safe_mode = False
    storage_busy = False        # True while the ride repair's thread writes to storage
    import_busy = False         # True while the route import's thread does

    def __init__(self):
        self.display = None
        self.touch = None
        self.nrf_uart = None
        self.gnss_uart = None
        self.clock = None
        self.storage_root = None
        self.ble = None
        self.net = None

    async def start(self, link):
        pass

    def reset(self):
        pass

    def storage_idle(self, limit_ms=STORAGE_WAIT_MS, sleep_ms=None):
        """Wait until no other thread is writing to storage (`storage_busy`,
        set around the ride repair's thread step, and `import_busy`, around
        the route import's), at most limit_ms; -> True when it is idle.
        Called before storage is unmounted (power-off, a reset, USB
        maintenance), so neither is cut in the middle of a write (external
        review 11a, independent review 261230 sens-6). The sleep lets the
        other thread run."""
        if sleep_ms is None:
            sleep_ms = compat.sleep_ms
        waited = 0
        while (self.storage_busy or self.import_busy) and waited < limit_ms:
            sleep_ms(50)
            waited += 50
        return not (self.storage_busy or self.import_busy)

    def power_off_ready(self):
        pass


class NullHAL(HAL):
    """Everything in memory; for tests. ticks: optional ticks_ms function."""

    def __init__(self, root=None, ticks=None):
        HAL.__init__(self)
        self.display = NullDisplay()
        self.touch = NullTouch()
        self.nrf_uart = ByteStream()
        self.gnss_uart = ByteStream()
        self.clock = UtcClock(ticks)
        self.storage_root = root
        self.resets = 0

    def reset(self):
        self.resets += 1
