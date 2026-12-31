# SPDX-License-Identifier: GPL-3.0-or-later
"""The HAL on the Magene C706 (MicroPython, ESP32-S3).

Pins and settings: docs/hardware/c706.md (from c606-oss, verified on a C706
there unless marked); boot order from c606-oss main/main.c and main/lcd.c.

    nRF      UART2 TX 42 / RX 41, 115200 8N1, 6 KB RX / 1 KB TX buffers
    GNSS     UART0 TX 1 / RX 0, starts at 115200 (the GNSS driver probes),
             12 KB RX buffer. The REPL must not be on UART0 (USB-Serial-JTAG).
    display  gfx.Surface(320, 480) in PSRAM + native `lcd` (i80, mod_lcd.c)
    ble      c706.ble.central.Central over bluetooth.BLE() (NimBLE), radio off
             until the sensor manager starts it (docs/design/ble.md)
    touch    AXS15231 at 0x3B on I2C0 SDA 21 / SCL 12, 400 kHz
    eMMC     machine.SDCard(slot=1, width=4, CLK 13, CMD 14, D0..D3 16, 17,
             18, 15) at 40 MHz, 20 MHz fallback, VfsFat at /sd; never
             formatted (decision 261227-232436-15)
    GPIO43/44  driven high (vendor does it on its HW-variant flag; c606-oss
             does not on the C706: DeviceHAL(aux_high=False) skips it); the
             speaker's I2S takes them over when a sound plays
    audio    ES8311 at 0x18 on the touch bus (I2C0), I2S0 TX BCLK 46, WS 44,
             DOUT 43, no MCLK line (the codec clocks from BCLK), amplifier
             enable GPIO8 active high: AUDIO below, from vendor firmware
             analysis (2026-12-29, unverified on hardware); hal.audio is None
             when AUDIO is None or the codec does not answer

Boot (c706.main.device_main, started by the frozen c706_boot, which owns the
REPL policy and RTC memory):
    hal = device.build()
    link = NrfLink(hal.nrf_uart, tel, utc=hal.clock); task(link.run())
    await hal.start(link)   # bounded wait for the nRF -> panel reset (E2 02 09
                            # .. 02, 150 ms) -> lcd.init() -> touch init; the
                            # backlight comes on after the first flush
    ... app ...; device.mark_ok() once it runs (c706_boot.mark_ok)

REPL access from the keys: holding key B (index 1) during the first
SAFE_WINDOW_MS after the nRF answers makes start() call
c706_boot.request_repl() and reset, so the next boot stays in the REPL.
"""

import asyncio

from c706 import compat
from c706.hal import base

NRF_UART = 2
NRF_TX = 42
NRF_RX = 41
NRF_BAUD = 115200
GNSS_UART = 0
GNSS_TX = 1
GNSS_RX = 0
GNSS_BAUD = 115200
I2C_ID = 0
I2C_SDA = 21
I2C_SCL = 12
I2C_HZ = 400000
SD_SLOT = 1
SD_CLK = 13
SD_CMD = 14
SD_DATA = (16, 17, 18, 15)
SD_FREQS = (40000000, 20000000)
SD_MOUNT = "/sd"
AUX_HIGH = (43, 44)
# Speaker path (docs/hardware/c706.md, docs/research/c706-audio.md; from vendor
# firmware analysis 2026-12-29, unverified on hardware). None: no hal.audio.
# GPIO45 is the codec's ASDOUT and the VDD_SPI strap: never configured here.
AUDIO = {"i2s": 0, "sck": 46, "ws": 44, "sd": 43, "pa": 8, "rate": 16000}
AUDIO_IBUF = 2048                # I2S DMA bytes: 64 ms at 16 kHz mono 16-bit
AUDIO_PIECE = 512                # bytes per write: a pre-empted cue stops within ~80 ms
PA_SETTLE_MS = 20                # silence after the amplifier comes on (vendor: 20 ticks)
BACKLIGHT_DEFAULT = 716          # ~70 %, c606-oss default
NRF_WAIT_MS = 1500               # bounded wait for the nRF before the panel reset

SAFE_KEY = 1                     # key B held after power-on -> REPL only
DIAG_KEY = 4                     # key E held after power-on -> self-test
SAFE_WINDOW_MS = 3000

# UART RX rings (internal RAM), sized to ride out a 4 s stall of the Python
# side at the worst expected rate, plus 50 % (docs/design/devices.md is the
# rate source; numbers in docs/reviews/261228-performance-review.md M3):
#   nRF   ~1.6 KB/s worst: stock N74 1.156 sends the magnetometer and
#         accelerometer at up to 50 Hz, pressure ~10 Hz, light ~9.5 Hz (companion
#         spec section 7, unverified), plus 8 ANT+ sensors at 4 Hz in ~20 B
#         frames and scan bursts -> 6.4 KB + 25 % = 8 KB (the 20 KB internal RAM
#         budget for both rings leaves no room for +50 %)
#   GNSS  ~2.0 KB/s worst at 1 Hz with every GSV (1.1 KB/s measured with the
#         default set) -> 8 KB + 50 % = 12 KB
NRF_RXBUF = 8192
UART_RX_THRESHOLD = 64             # RX FIFO bytes per interrupt (UartStream)
GNSS_RXBUF = 12288


class UartStream:
    """machine.UART as a HAL byte stream (asyncio)."""

    def __init__(self, uid, tx, rx, baud, rxbuf, txbuf):
        from machine import UART
        # timeout_char=0 made MicroPython set the RX FIFO threshold to 1: one
        # interrupt per byte, 2,400-3,300 a second from the nRF and GNSS (review
        # 261228-efficiency-review-2 E3). timeout_char=2 ends a burst after a
        # 2-symbol gap; the threshold then goes to 64 of the 128-byte FIFO
        # (64 bytes, 5.5 ms of headroom at 115200, against the IDF's 8 bytes).
        self._u = UART(uid, baudrate=baud, tx=tx, rx=rx, rxbuf=rxbuf, txbuf=txbuf,
                       timeout=0, timeout_char=2)
        self.rx_threshold = None
        try:
            import c706sys
            if c706sys.uart_rx_threshold(uid, UART_RX_THRESHOLD):
                self.rx_threshold = UART_RX_THRESHOLD
        except (ImportError, AttributeError, ValueError, OSError):
            pass
        self._r = asyncio.StreamReader(self._u)
        self.baud = baud

    async def read(self, n):
        while True:
            d = await self._r.read(n)
            if d:
                return d

    def write(self, b):
        return self._u.write(b)

    def any(self):
        """Bytes waiting in the RX ring."""
        return self._u.any()

    def set_baud(self, b):
        self._u.init(baudrate=b)
        self.baud = b
        while self._u.any():
            self._u.read()


class Display:
    """hal.display on the C706: PSRAM surface flushed by the native lcd module."""

    def __init__(self):
        import gfx
        self.surface = gfx.Surface(base.W, base.H)
        self.ready = False
        self.level = 0
        self.pending_level = None
        self.last_ms = 0
        self.flushes = 0

    def init(self):
        import lcd
        lcd.init()
        self.ready = True

    def splash(self, text="Starting"):
        """A first picture right after lcd.init(): dark screen, one line of text."""
        s = self.surface
        s.fill(0)
        try:
            from c706 import fonts
            f = fonts.get("ui24b")
            s.text(f, text, (base.W - f.measure(text)) // 2, base.H // 2 - 12, 0xFFFF)
        except (ImportError, OSError, ValueError, AttributeError):
            pass
        try:
            self.flush(0, 0, base.W, base.H)
        except OSError:
            pass

    def flush(self, x, y, w, h):
        if not self.ready:
            return 0
        import lcd
        self.last_ms = lcd.flush(self.surface, x, y, w, h)
        self.flushes += 1
        if self.pending_level is not None:
            lvl = self.pending_level
            self.pending_level = None
            self.backlight(lvl)
        return self.last_ms

    def backlight(self, level):
        level = max(0, min(1023, int(level)))
        self.level = level
        if self.ready:
            import lcd
            lcd.backlight(level)
        else:
            self.pending_level = level

    def power(self, on):
        if self.ready:
            import lcd
            lcd.display(on)


class Touch:
    """hal.touch: None until the panel is up. .i2c is the I2C0 bus it made
    (shared with the ES8311 codec). .fault is set when the controller stops
    answering or stops sending records (c706.devices.touch_axs); c706.main's
    touch recovery then resets the panel and calls init() again."""

    def __init__(self):
        self.dev = None
        self.i2c = None
        self.fault = False         # set on an ESD or stuck event; c706.main's touch recovery clears it

    def _on_fault(self):
        self.fault = True

    def init(self, on_esd=None, log=None):
        from machine import I2C, Pin
        from c706.devices.touch_axs import TouchAxs
        if self.i2c is None:
            # one bus object for the life of the app (the codec shares it)
            self.i2c = I2C(I2C_ID, scl=Pin(I2C_SCL), sda=Pin(I2C_SDA), freq=I2C_HZ,
                           timeout=100000)
        i2c = self.i2c
        self.fault = False
        dev = TouchAxs(i2c, on_esd=on_esd if on_esd is not None else self._on_fault, log=log)
        if dev.init():
            self.dev = dev
        return self.dev is not None

    def read(self):
        if self.dev is None:
            return None
        return self.dev.read()


class Audio:
    """hal.audio on the C706: ES8311 codec + I2S0 + speaker amplifier
    (contract in c706.sound and docs/design/architecture.md).

    open(): I2S first (it streams zeros, which also clocks the codec), then
    the codec (muted, lowest volume), volume, unmute, amplifier on with the
    vendor's high-low-high pulse; the first play() starts with PA_SETTLE_MS of
    silence. close(): mute, amplifier off, codec standby, I2S released (no
    clocks, no DMA, the amplifier draws nothing)."""

    def __init__(self, i2c, cfg, log=None):
        from c706.devices.es8311 import ES8311
        self.cfg = cfg
        self.rate = cfg.get("rate", 16000)
        self.tail_ms = AUDIO_IBUF * 1000 // (2 * self.rate)
        self.codec = ES8311(i2c)
        self.log = log
        self.i2s = None
        self._sw = None
        self._pa = None
        self._db = -30
        self._settle = 0

    def _amp(self, on):
        from machine import Pin
        if self._pa is None:
            self._pa = Pin(self.cfg["pa"], Pin.OUT, value=0)
        p = self._pa
        if not on:
            p.off()
            return
        # the vendor's enable: high, ~1 us low, high (a one-wire mode pulse of
        # the amplifier, part unknown); kept short with interrupts off
        import machine
        hi = p.on
        lo = p.off
        st = machine.disable_irq()
        try:
            hi()
            lo()
            hi()
        finally:
            machine.enable_irq(st)

    def open(self):
        import asyncio
        from machine import I2S, Pin
        cfg = self.cfg
        self._amp(False)
        try:
            self.i2s = I2S(cfg.get("i2s", 0), sck=Pin(cfg["sck"]), ws=Pin(cfg["ws"]),
                           sd=Pin(cfg["sd"]), mode=I2S.TX, bits=16, format=I2S.MONO,
                           rate=self.rate, ibuf=AUDIO_IBUF)
            self._sw = asyncio.StreamWriter(self.i2s)
            self.codec.start()
            self.codec.volume(self._db)
            self.codec.mute(False)
        except OSError as e:
            if self.log is not None:
                self.log("audio: open: %r" % (e,))
            self.close()
            return False
        self._amp(True)
        self._settle = PA_SETTLE_MS * self.rate * 2 // 1000
        return True

    def close(self):
        try:
            self.codec.mute(True)
        except OSError:
            pass
        self._amp(False)
        try:
            self.codec.stop()
        except OSError:
            pass
        if self.i2s is not None:
            try:
                self.i2s.deinit()
            except OSError:
                pass
        self.i2s = None
        self._sw = None

    def volume(self, db):
        self._db = db
        if self.i2s is not None:
            self.codec.volume(db)

    async def play(self, pcm, name, stop):
        sw = self._sw
        if sw is None:
            return False
        n = self._settle
        if n:
            self._settle = 0
            z = bytes(AUDIO_PIECE)
            while n > 0:
                sw.write(z if n >= AUDIO_PIECE else z[:n])
                await sw.drain()
                n -= AUDIO_PIECE
        total = len(pcm)
        off = 0
        while off < total:
            if stop():
                return False
            end = off + AUDIO_PIECE
            sw.write(pcm[off:end if end < total else total])
            await sw.drain()
            off = end
        return True


def make_audio(i2c, log=None, cfg=None):
    """hal.audio: None without a speaker configuration, without the bus, or
    when the ES8311 does not answer with its chip id."""
    if cfg is None:
        cfg = AUDIO
    if cfg is None or i2c is None:
        return None
    try:
        a = Audio(i2c, cfg, log)
        cid = a.codec.chip_id()
    except (OSError, ImportError) as e:
        if log is not None:
            log("audio: no codec: %r" % (e,))
        return None
    if cid != (0x83, 0x11):
        if log is not None:
            log("audio: unexpected codec id %02X %02X" % cid)
        return None
    return a


def aux_pins_high():
    from machine import Pin
    for p in AUX_HIGH:
        Pin(p, Pin.OUT, value=1)


def mount_storage(log=None):
    """Mount the eMMC at /sd (40 MHz, then 20 MHz); returns (path, freq) or (None, 0).

    MicroPython's machine.SDCard does not enable the internal pull-ups the
    vendor uses (SDMMC_SLOT_FLAG_INTERNAL_PULLUP is commented out in
    machine_sdcard.c), so they are switched on per pin after the slot is set
    up and before the card is first accessed (untested).
    """
    import machine
    import vfs
    from machine import Pin
    if _mounted(SD_MOUNT):
        # already mounted (an app stopped with Ctrl-C keeps its mount): a second
        # SDCard on the same slot fails, and its deinit() pulled the host from
        # under the live mount, whose next read panicked (LoadProhibited in
        # sdmmc_host_do_transaction, on the owner's C706, 2026-12-29)
        if log is not None:
            log("storage: %s already mounted" % SD_MOUNT)
        return SD_MOUNT, 0
    for freq in SD_FREQS:
        sd = None
        try:
            sd = machine.SDCard(slot=SD_SLOT, width=4, sck=SD_CLK, cmd=SD_CMD,
                                data=SD_DATA, freq=freq)
            for p in (SD_CMD,) + SD_DATA:
                Pin(p, pull=Pin.PULL_UP)
            vfs.mount(vfs.VfsFat(sd), SD_MOUNT)
            if log is not None:
                log("storage: eMMC at %s, %d MHz" % (SD_MOUNT, freq // 1000000))
            return SD_MOUNT, freq
        except OSError as e:
            if log is not None:
                log("storage: mount at %d MHz failed: %s" % (freq // 1000000, e))
            if sd is not None:
                try:
                    sd.deinit()
                except OSError:
                    pass
    return None, 0


def _mounted(path):
    """True when a filesystem is mounted at path (a top-level mount point)."""
    import os
    try:
        return path.strip("/") in os.listdir("/")
    except OSError:
        return False


def make_ble(root=None, log=None):
    """hal.ble: c706.ble.central.Central over NimBLE (bluetooth.BLE()), bond
    keys in <root>/c706/config/ble_secrets.json. Creating it does not switch
    the radio on (the sensor manager's start() does). None without BLE."""
    try:
        import bluetooth
        from c706.ble.central import Central
    except ImportError:
        return None
    path = compat.join(root, "c706/config/ble_secrets.json") if root else None
    try:
        return Central(bluetooth.BLE(), bluetooth.UUID, secrets_path=path, log=log)
    except (OSError, AttributeError) as e:
        if log is not None:
            log("ble: not available: %r" % (e,))
        return None


class DeviceHAL(base.HAL):
    board = "c706"

    def __init__(self, log=None, aux_high=True):
        base.HAL.__init__(self)
        self.log = log
        if aux_high:
            aux_pins_high()
        self.clock = base.UtcClock()
        self.nrf_uart = UartStream(NRF_UART, NRF_TX, NRF_RX, NRF_BAUD, NRF_RXBUF, 1024)
        self.gnss_uart = UartStream(GNSS_UART, GNSS_TX, GNSS_RX, GNSS_BAUD, GNSS_RXBUF, 1024)
        self.display = Display()
        self.touch = Touch()
        self.storage_root, self.sd_freq = mount_storage(log)
        self.ble = make_ble(self.storage_root, log)
        self.audio = None              # after the touch bus is up (start)
        # Wi-Fi access point for the hotspot (c706.hal.net): no radio until
        # the rider starts the hotspot (docs/design/wifi-admin.md)
        from c706.hal.net import WlanAp
        self.net = WlanAp(log)
        self.link = None
        self.boot_ms = {}

    async def start(self, link, backlight=BACKLIGHT_DEFAULT):
        """nRF (bounded wait) -> panel reset -> lcd.init() -> touch; backlight after the first flush."""
        self.link = link
        link.add_key_handler(self._boot_key)
        t0 = compat.ticks_ms()
        self.nrf_ok = await link.wait_alive(NRF_WAIT_MS)
        self.boot_ms["nrf"] = compat.ticks_diff(compat.ticks_ms(), t0)
        if not self.nrf_ok and self.log is not None:
            # surfaced, not fatal: the handshake keeps trying with back-off
            self.log("nrf: no answer in %d ms (panel power, keys and battery need it)"
                     % NRF_WAIT_MS)
        await link.reset_panel()
        self.display.init()
        self.boot_ms["lcd"] = compat.ticks_diff(compat.ticks_ms(), t0)
        if self.display.pending_level is None:
            # the app's level (set before the panel was up) wins over the default
            self.display.pending_level = backlight
        self.display.splash()          # first picture before touch init and the app's frame
        self.touch.init(on_esd=None, log=self.log)
        self.audio = make_audio(self.touch.i2c, self.log)

    def _boot_key(self, idx, evt):
        """Key B held within SAFE_WINDOW_MS of the nRF answering -> REPL on the
        next boot; key E -> self-test on the next boot (c706_boot.request_diag)."""
        link = self.link
        if idx not in (SAFE_KEY, DIAG_KEY) or evt != 4 or link is None or not link.alive:
            return
        if getattr(self, "_boot_key_done", False):
            return              # hold repeats: act once (a repeat after the link came up
                                # still counts, since the first 4 can precede it)
        if compat.ticks_diff(link.ticks(), link.alive_ms) > SAFE_WINDOW_MS:
            return
        self._boot_key_done = True
        if idx == DIAG_KEY:
            if self.log is not None:
                self.log("key E held at start: rebooting into the self-test")
            request_diag(self)
            return
        self.safe_mode = True
        if self.log is not None:
            self.log("key B held at start: rebooting into the REPL")
        request_repl(self)

    def reset(self):
        import machine
        self.power_off_ready()
        try:
            import c706_boot
            c706_boot.planned_reset()       # asked for by the app: not a failed start
        except (ImportError, AttributeError):
            pass
        machine.reset()

    # power (c706.power; optional HAL members, absent elsewhere)

    def cpu_pm(self, max_mhz, min_mhz):
        """CPU frequency scaling through c706sys.pm_configure; False when the
        firmware has no c706sys or the IDF refuses."""
        try:
            import c706sys
            c706sys.pm_configure(max_mhz, min_mhz)
            return True
        except (ImportError, OSError, ValueError) as e:
            if self.log is not None:
                self.log("power: pm_configure(%d, %d): %r" % (max_mhz, min_mhz, e))
            return False

    def usb_host(self):
        """True while a USB host talks to the USB-Serial-JTAG port (c706sys)."""
        try:
            import c706sys
            return bool(c706sys.usb_host())
        except (ImportError, AttributeError, OSError):
            return False

    def power_off_ready(self):
        import os
        # a ride repair or route import step in its thread finishes first (bounded)
        f = getattr(self, "storage_idle", None)
        idle = f() if f is not None else True
        try:
            from c706.diag import evlog
            if not idle:
                evlog.log("storage: unmounting while a %s is still writing" %
                          ("ride repair" if self.storage_busy else "route import"))
            evlog.close()            # the buffered event log lines, before the unmount
        except Exception:       # the shutdown path must not raise
            pass
        try:
            from c706.diag import sensorlog
            sensorlog.close()        # the sensor debug log, when it is on
        except Exception:       # the shutdown path must not raise
            pass
        try:
            from c706.diag import crashlog
            cl = crashlog.get()
            if cl is not None:
                cl.clean_shutdown()
        except Exception:       # the shutdown path must not raise
            pass
        try:
            os.sync()
        except (AttributeError, OSError):
            pass
        if self.storage_root is not None:
            try:
                import vfs
                vfs.umount(self.storage_root)
            except OSError:
                pass
            self.storage_root = None


def build(log=None):
    return DeviceHAL(log=log)


# ---- REPL access (c706_boot owns the policy and the RTC memory) ----------------


def mark_ok():
    """The app is up. -> True when c706_boot has cleared its start-failure
    count, False when it is too early for that (call again later), None
    without c706_boot."""
    try:
        import c706_boot
    except ImportError:
        return None
    return c706_boot.mark_ok() is not False


def request_repl(hal=None):
    """Next boot stays in the REPL (c706_boot.request_repl), then reset now."""
    try:
        import c706_boot
    except ImportError:
        return False
    c706_boot.request_repl()
    if hal is not None:
        hal.power_off_ready()
    import machine
    machine.reset()
    return True


def request_diag(hal=None):
    """Next boot runs the self-test (c706_boot.request_diag), then reset now.
    False (nothing done) when this firmware's c706_boot has no such hook."""
    try:
        import c706_boot
    except ImportError:
        return False
    if not hasattr(c706_boot, "request_diag"):
        return False
    c706_boot.request_diag()
    if hal is not None:
        hal.power_off_ready()
    import machine
    machine.reset()
    return True


def key_a_seen(ms, uart=None):
    """Listen to the nRF for ms (nothing is sent) and return True when a key A
    frame (click or hold) arrives: c706_boot's soft-off wake (the nRF ignored
    the power-off and still forwards keys)."""
    import time
    from c706.devices import nrf
    if uart is None:
        from machine import UART
        uart = UART(NRF_UART, baudrate=NRF_BAUD, tx=NRF_TX, rx=NRF_RX, rxbuf=1024,
                    timeout=0, timeout_char=2)
    p = nrf.FrameParser()
    t0 = time.ticks_ms()
    while time.ticks_diff(time.ticks_ms(), t0) < ms:
        b = uart.read(256)
        if b:
            for f in p.feed(b):
                q = f[3]
                if f[2] == nrf.CMD_SYS and len(q) == 8 and q[0] == 0x49 and q[1] == 0 \
                        and q[2] == 0 and (q[6] | (q[7] << 8)) - 0x8000 in (1, 4):
                    return True
        else:
            time.sleep_ms(20)
    return False


def power_off_now(uart=None):
    """Power-off frame to the nRF without the app (c706_boot's crash-loop
    timeout). Opens UART2 itself unless given a stream with write()."""
    from c706.devices import nrf
    if uart is None:
        from machine import UART
        uart = UART(NRF_UART, baudrate=NRF_BAUD, tx=NRF_TX, rx=NRF_RX)
    park_gnss()                 # power review H3: never leave the receiver tracking
    try:
        import lcd
        lcd.backlight(0)
    except (ImportError, OSError, RuntimeError):
        pass
    try:
        import os
        os.sync()
    except (AttributeError, OSError):
        pass
    uart.write(nrf.POWER_OFF_FRAME)
    return True


def park_gnss(uart=None, baud=GNSS_BAUD):
    """$PAIR650,0 to the GNSS without the app (c706.power.shutdown does it
    through the running driver). Sent at the C706's power-on rate; a receiver
    that was switched to another rate misses it."""
    from c706.devices import gnss_aid
    try:
        if uart is None:
            from machine import UART
            uart = UART(GNSS_UART, baudrate=baud, tx=GNSS_TX, rx=GNSS_RX)
        uart.write(gnss_aid.pair_frame("PAIR650,0"))
        import time
        time.sleep_ms(50)
        return True
    except (ImportError, OSError, AttributeError):
        return False
