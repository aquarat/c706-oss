# SPDX-License-Identifier: GPL-3.0-or-later
"""The simulator's HAL: the same members as the device HAL
(docs/design/architecture.md, "HAL contract").

  hal.board          "sim"
  hal.display        .surface (gfx.Surface 320x480), .flush(x, y, w, h), .backlight(level)
  hal.touch          .read() -> None or (x, y)   (mouse in the browser, scripted in tests)
  hal.nrf_uart       byte stream to the nRF emulator (sim.nrf_emu)
  hal.gnss_uart      byte stream to the GNSS emulator (sim.gnss_emu), plus set_baud(b)
  hal.clock          .utc(), .ticks_ms(), .set_rtc(t) on the simulator's virtual clock
  hal.storage_root   sim/workdir/sd (or --workdir)
  hal.ble            c706.ble.central.Central over sim.ble_emu.Radio (always;
                     the radio has no peripherals until sim.ble_emu.attach()
                     adds the emulated sensors), rebuilt after every reboot
  hal.net            SimNet: the hotspot's access point on loopback and the
                     map installer's station (a made-up scan; joined = the
                     host's network)
  hal.audio          SimAudio: records every cue played (name, samples,
                     volume, completed) and takes its virtual time; with
                     wav_dir set (--wav DIR in sim.run) each cue is also
                     written as a WAV file to listen to
  hal.reset(), hal.power_off_ready()

Display: `flush` copies the rectangle, rounded out to 4 px like the C706's
panel driver, from the surface into `Panel.gram` (the panel's own memory, which
is what the browser and screenshots show) and notifies listeners. The panel
module can be switched off / reset through the nRF (`E2 02 09`); flushes
while it is off or within 150 ms of a reset pulse are dropped and counted.
"""

import os

W = 320
H = 480
# The vendor waits 150 ms after sending the reset pulse command; the module is
# taken to be ready 120 ms after the command reaches the nRF (UART latency and
# margin), so an app that waits less than ~120 ms loses its first flushes.
PANEL_RESET_S = 0.12


class SimReset(BaseException):
    """Raised by hal.reset() to unwind the app (not caught by `except Exception`)."""


class _BufferSurface:
    """Stand-in used only when the host gfx library is not built: holds the
    pixels and supports fill/fill_rect, enough for the simulator's own demo
    and tests. The app needs the real gfx (tools/hostlib.sh)."""

    def __init__(self, w, h):
        self.width = w
        self.height = h
        self._buf = bytearray(w * h * 2)

    def buffer(self):
        return memoryview(self._buf)

    def fill(self, c):
        self.fill_rect(0, 0, self.width, self.height, c)

    def fill_rect(self, x, y, w, h, c):
        x0 = max(0, x)
        y0 = max(0, y)
        x1 = min(self.width, x + w)
        y1 = min(self.height, y + h)
        if x1 <= x0 or y1 <= y0:
            return
        row = bytes((c & 0xFF, c >> 8)) * (x1 - x0)
        for yy in range(y0, y1):
            o = (yy * self.width + x0) * 2
            self._buf[o:o + len(row)] = row


def make_surface(w=W, h=H):
    """A gfx.Surface from sim/hostmods (host build of the C core), else the stand-in."""
    try:
        import gfx
        return gfx.Surface(w, h), True
    except (ImportError, OSError, AttributeError):
        return _BufferSurface(w, h), False


class Panel:
    """The LCD module: its memory, power state and backlight."""

    def __init__(self, clock):
        self.clock = clock
        self.gram = bytearray(W * H * 2)
        self.on = True
        self.display_on = True
        self.ready_at = 0.0
        self.level = 0
        self.listeners = []        # callables(x, y, w, h) on every change
        self.flushes = 0
        self.flush_px = 0
        self.dropped = 0
        self.resets = 0

    def _notify(self, x, y, w, h):
        for cb in list(self.listeners):
            cb(x, y, w, h)

    def blank(self):
        self.gram[:] = bytes(len(self.gram))
        self._notify(0, 0, W, H)

    def module_power(self, val):
        if val == 0:
            self.on = False
            self.blank()
        elif val == 1:
            self.on = True
        elif val == 2:
            self.on = True
            self.resets += 1
            self.ready_at = self.clock.monotonic() + PANEL_RESET_S
            self.blank()

    def set_display(self, on):
        """Display on/off (DISPON/DISPOFF): memory is kept, the glass goes dark."""
        if on != self.display_on:
            self.display_on = on
            self._notify(0, 0, 0, 0)

    def accepts(self):
        return self.on and self.clock.monotonic() >= self.ready_at

    def write(self, buf, x, y, w, h):
        """Copy a rectangle of a 320-wide RGB565 buffer into the panel memory."""
        mv = memoryview(buf).cast("B") if not isinstance(buf, (bytes, bytearray)) else buf
        stride = W * 2
        if x == 0 and w == W:
            o = y * stride
            self.gram[o:o + h * stride] = mv[o:o + h * stride]
        else:
            n = w * 2
            for yy in range(y, y + h):
                o = yy * stride + x * 2
                self.gram[o:o + n] = mv[o:o + n]
        self.flushes += 1
        self.flush_px += w * h
        self._notify(x, y, w, h)


class SimDisplay:
    """Like the device's display: not ready until hal.start() has brought the
    panel up (flushes before that are dropped, a backlight level set before it
    is applied after the first flush)."""

    def __init__(self, panel, surface):
        self.panel = panel
        self.surface = surface
        self.width = W
        self.height = H
        self.ready = False
        self.level = 0
        self.pending_level = None
        self.flushes = 0
        self.not_ready = 0         # flushes dropped before init

    def init(self):
        self.ready = True

    def power(self, on):
        if self.ready:
            self.panel.set_display(bool(on))

    def flush(self, x=0, y=0, w=W, h=H):
        if not self.ready:
            self.not_ready += 1
            return 0
        r = self._flush(x, y, w, h)
        self.flushes += 1
        if self.pending_level is not None:
            lvl = self.pending_level
            self.pending_level = None
            self.backlight(lvl)
        return r

    def _flush(self, x, y, w, h):
        # round out to 4 px (the panel's CASET/RASET windows are 4-aligned)
        x0 = max(0, int(x)) & ~3
        y0 = max(0, int(y)) & ~3
        x1 = min(W, (int(x) + int(w) + 3) & ~3)
        y1 = min(H, (int(y) + int(h) + 3) & ~3)
        if x1 <= x0 or y1 <= y0:
            return 0
        if not self.panel.accepts():
            self.panel.dropped += 1
            return 0
        self.panel.write(self.surface.buffer(), x0, y0, x1 - x0, y1 - y0)
        return 0

    def backlight(self, level):
        level = max(0, min(1023, int(level)))
        self.level = level
        if not self.ready:
            self.pending_level = level
            return
        if level != self.panel.level:
            self.panel.level = level
            self.panel._notify(0, 0, 0, 0)


class SimTouch:
    def __init__(self):
        self.point = None
        self.enabled = True

    def read(self):
        return self.point if self.enabled else None

    def press(self, x, y):
        self.point = (max(0, min(W - 1, int(x))), max(0, min(H - 1, int(y))))

    def release(self):
        self.point = None


class SimHalClock:
    """hal.clock on the virtual clock. The device's clock is fed by set_rtc /
    set_gnss / set_net; here the virtual clock is the truth and those calls are
    only recorded (the emulators send the same time)."""

    source = "sim"

    def __init__(self, clock):
        self._c = clock
        self.rtc_set = None
        self.gnss_set = None
        self.net_set = None

    def utc(self):
        return int(self._c.utc())

    def ticks_ms(self):
        return self._c.ticks_ms()

    def set_rtc(self, t):
        self.rtc_set = t

    def set_gnss(self, t, fix=True):
        self.gnss_set = (t, fix)

    def set_net(self, t):
        self.net_set = t


BACKLIGHT_DEFAULT = 716      # as the device HAL (c606-oss default, ~70 %)
NRF_WAIT_MS = 1500


class SimAudio:
    """hal.audio in the simulator (contract in c706.sound): no sound card,
    a record of what would have played. play() sleeps for the cue's length in
    PIECE-sized steps on the (virtual) loop, checking stop() between them as
    the device driver does, so pre-emption and idle timing behave the same."""

    PIECE = 512

    def __init__(self, rate=16000, wav_dir=None):
        self.rate = rate
        self.tail_ms = 64
        self.wav_dir = wav_dir
        self.is_open = False
        self.opens = 0
        self.closes = 0
        self.db = None
        self.played = []          # [name, samples, dB, completed]
        self.fail_open = False    # tests: open() refuses
        self._n = 0

    def open(self):
        if self.fail_open:
            return False
        self.is_open = True
        self.opens += 1
        return True

    def close(self):
        self.is_open = False
        self.closes += 1

    def volume(self, db):
        self.db = db

    def names(self):
        return [p[0] for p in self.played]

    async def play(self, pcm, name, stop):
        import asyncio
        rec = [name, len(pcm) // 2, self.db, False]
        self.played.append(rec)
        if self.wav_dir:
            self._wav(pcm, name)
        n = len(pcm)
        off = 0
        while off < n:
            if stop():
                return False
            k = min(self.PIECE, n - off)
            await asyncio.sleep(k / (2.0 * self.rate))
            off += k
        rec[3] = True
        return True

    def _wav(self, pcm, name):
        import wave
        os.makedirs(self.wav_dir, exist_ok=True)
        self._n += 1
        path = os.path.join(self.wav_dir, "%03d-%s.wav" % (self._n, name))
        with wave.open(path, "wb") as w:
            w.setnchannels(1)
            w.setsampwidth(2)
            w.setframerate(self.rate)
            w.writeframes(bytes(pcm))


class SimNet:
    """hal.net in the simulator: the hotspot's "access point" is the loopback
    interface. The web server binds http_host:http_port (0: any free port;
    the hotspot shows the one it got), there is no DNS responder, and
    `stations` stands in for the phones joined (tests set it)."""

    dns_port = None

    def __init__(self, port=0, host="127.0.0.1"):
        self.http_host = host
        self.http_port = port
        self.ip = host
        self.active = False
        self.stations = 0
        self.starts = 0
        self.fail = None          # an OSError to raise from ap_start (tests)
        self.any_host = False     # --host 0.0.0.0: accept any Host header (development)
        # the map installer fetches over HTTPS only; C706_SIM_PLAIN_HTTP=1 lets
        # the simulator use a plain local server (the device's HAL has no such
        # attribute: docs/design/map-install.md "Transport")
        self.plain_http = os.environ.get("C706_SIM_PLAIN_HTTP") == "1"
        self.last_ssid = None
        # station mode
        self.networks = {"Simulated Wi-Fi": (-52, "psk", "simulator"),
                         "Open network": (-71, "open", "")}
        self.sta_active = False
        self.sta_code = 0
        self.sta_fail = None
        self.join_polls = 2       # status polls until a join completes
        self.scans = 0
        self.joins = []
        self.clock_set = None
        self._sta = "off"
        self._ssid = None
        self._polls = 0

    def mac(self):
        return b"\x02\xc7\x06\x00\x1a\x2b"

    def ap_start(self, ssid, password):
        if self.fail is not None:
            raise self.fail
        if self.sta_active:
            raise OSError("Wi-Fi is joined to a network")
        self.starts += 1
        self.last_ssid = ssid
        self.active = True
        return self.ip

    def ap_stop(self):
        self.active = False

    def ap_clients(self):
        return self.stations if self.active else 0

    # ---- station (map downloads, docs/design/map-install.md) -----------------
    # "Joined" means the host's own network: downloads then use real sockets.
    # `networks` is what a scan finds: {ssid: (rssi, kind, password)}; tests
    # replace it and set sta_fail ("no_address": joined without an address).

    def sta_start(self):
        if self.active:
            raise OSError("the hotspot is on")
        if self.fail is not None:
            raise self.fail
        self.sta_active = True
        self.sta_code = 0
        self._sta = "idle"

    def sta_scan(self):
        if not self.sta_active:
            raise OSError("station is off")
        self.scans += 1
        rows = [(n, self.networks[n][0], self.networks[n][1]) for n in self.networks]
        rows.sort(key=lambda t: -t[1])
        return rows

    def sta_connect(self, ssid, password):
        if not self.sta_active:
            raise OSError("station is off")
        self.joins.append(ssid)
        self._polls = 0
        net = self.networks.get(ssid)
        if net is None:
            self._sta = "no_network"
            self.sta_code = 201
        elif net[1] == "psk" and password != net[2]:
            self._sta = "wrong_password"
            self.sta_code = 202
        elif self.sta_fail == "no_address":
            self._sta = "linked"
        else:
            self._sta = "joining"
        self._ssid = ssid

    def sta_status(self):
        if not self.sta_active:
            return "off"
        if self._sta == "joining":
            self._polls += 1
            if self._polls >= self.join_polls:
                self._sta = "connected"
            return "connecting" if self._sta == "joining" else "connected"
        if self._sta == "linked":
            return "connecting"
        return self._sta

    def sta_linked(self):
        return self.sta_active and self._sta in ("linked", "connected")

    def sta_rssi(self):
        if not self.sta_linked():
            return None
        net = self.networks.get(self._ssid)
        return net[0] if net is not None else None

    def sta_channel(self):
        return 6 if self.sta_linked() else None

    def sta_ip(self):
        return "127.0.0.1" if self.sta_active and self._sta == "connected" else None

    def sta_drop(self):
        """Tests: the network went away."""
        if self._sta == "connected":
            self._sta = "failed"
            self.sta_code = 200

    def sta_stop(self):
        self.sta_active = False
        self._sta = "off"

    def set_clock(self, utc):
        self.clock_set = utc
        return False


class SimHal:
    board = "sim"
    safe_mode = False

    def __init__(self, display, touch, nrf_uart, gnss_uart, clock, storage_root,
                 on_reset=None, on_power_off_ready=None, log=None):
        self.display = display
        self.touch = touch
        self.nrf_uart = nrf_uart
        self.gnss_uart = gnss_uart
        self.clock = clock
        self.storage_root = storage_root
        # the ESP32's internal flash (NVS on the device: BLE bond keys,
        # c706.ble.bonds), beside the emulated eMMC
        self.flash_root = os.path.join(os.path.dirname(os.path.abspath(storage_root)), "flash")
        # BLE (sim/ble_emu.py; docs/design/ble.md): the radio outlives reboots
        # (the emulated peripherals keep advertising), the Central does not
        self.log = log
        self._ble = None
        self.ble_radio = None      # sim.ble_emu.Radio, created on first use (radio())
        self.ble_factory = None    # optional fn() -> Central replacing the default
        self.net = SimNet()        # the hotspot (docs/design/wifi-admin.md) on loopback
        self.audio = SimAudio()        # the speaker (records cues; WAV files with wav_dir)
        self._on_reset = on_reset
        self._on_pof = on_power_off_ready
        self.link = None
        os.makedirs(os.path.join(storage_root, "c706"), exist_ok=True)

    def radio(self):
        """The emulated BLE radio (sim.ble_emu.Radio) under hal.ble."""
        if self.ble_radio is None:
            from sim import ble_emu
            self.ble_radio = ble_emu.Radio((), log=self.log)
        return self.ble_radio

    def _make_ble(self):
        # the app's current module: the simulator re-imports c706 on a reboot
        from c706.ble.central import Central
        path = os.path.join(self.storage_root, "c706", "config", "ble_secrets.json")
        return Central(self.radio(), None, secrets_path=path, log=self.log)

    @property
    def ble(self):
        """A Central of the app's current c706.ble.central over the emulated
        radio, as c706.hal.device.make_ble() builds one over NimBLE. Rebuilt
        after a reboot (the simulator re-imports c706), as the device starts a
        fresh stack after a reset."""
        import sys
        mod = sys.modules.get("c706.ble.central")
        if self._ble is None or mod is None or not isinstance(self._ble, mod.Central):
            make = self.ble_factory if self.ble_factory is not None else self._make_ble
            self._ble = make()
        return self._ble

    @ble.setter
    def ble(self, value):
        self._ble = value

    async def start(self, link, backlight=BACKLIGHT_DEFAULT):
        """Bring-up as on the device: bounded wait for the nRF, panel reset pulse
        through it, display ready; backlight after the first flush."""
        self.link = link
        wait = getattr(link, "wait_alive", None)
        if wait is not None:
            await wait(NRF_WAIT_MS)
        reset_panel = getattr(link, "reset_panel", None)
        if reset_panel is not None:
            await reset_panel()
        self.display.init()
        if self.display.pending_level is None:
            # the app's level (set before the panel was up) wins over the default
            self.display.pending_level = backlight

    def reset(self):
        if self._on_reset is not None:
            self._on_reset()
        raise SimReset()

    def power_off_ready(self):
        if self._on_pof is not None:
            self._on_pof()
