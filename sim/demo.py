# SPDX-License-Identifier: GPL-3.0-or-later
"""Stand-in app for the simulator while c706.main does not exist.

It drives the real protocol code (c706.devices.nrf.NrfLink) against the
emulators and draws plain shapes, no text: battery bar, heart rate, power and
speed bars, a GNSS fix lamp, the five keys (lit while their last event is
recent) and the track so far. Enough to see the byte-level emulation and the
display path working end to end.
"""

import asyncio

from c706.devices.nrf import NrfLink

BG = 0x0000
FG = 0xFFFF
GREY = 0x4208
RED = 0xF800
GREEN = 0x07E0
BLUE = 0x041F
YELLOW = 0xFFE0
ORANGE = 0xFC00


class DemoState:
    def __init__(self):
        self.hr = None
        self.power = None
        self.speed = None
        self.fix = False
        self.lat = None
        self.lon = None
        self.keys = [0, 0, 0, 0, 0]     # ticks of the last event per key
        self.key_evt = [0, 0, 0, 0, 0]
        self.track = []


def _nmea_deg(v, hemi):
    if not v:
        return None
    dot = v.index(".")
    deg = float(v[:dot - 2])
    mins = float(v[dot - 2:])
    x = deg + mins / 60.0
    return -x if hemi in ("S", "W") else x


async def _gnss_reader(hal, st):
    buf = b""
    while True:
        buf += await hal.gnss_uart.read(256)
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            if line.startswith(b"$GNRMC"):
                f = line.decode("ascii", "replace").split(",")
                if len(f) > 7 and f[2] == "A":
                    st.fix = True
                    st.lat = _nmea_deg(f[3], f[4])
                    st.lon = _nmea_deg(f[5], f[6])
                    st.speed = float(f[7] or 0) / 1.943844
                    st.track.append((st.lat, st.lon))
                    if len(st.track) > 4000:
                        del st.track[:1000]
                elif len(f) > 2:
                    st.fix = False


def _bar(s, y, frac, colour):
    s.fill_rect(20, y, 280, 28, GREY)
    w = int(280 * max(0.0, min(1.0, frac)))
    if w:
        s.fill_rect(20, y, w, 28, colour)


async def run(hal):
    st = DemoState()
    link = NrfLink(hal.nrf_uart, clock=hal.clock, utc=hal.clock)

    def on_key(idx, evt):
        st.keys[idx] = hal.clock.ticks_ms()
        st.key_evt[idx] = evt

    def on_frame(type_, cmd, p):
        if cmd == 120 and len(p) == 8:
            st.hr = p[7]
            return True
        if cmd == 11 and len(p) == 8 and p[0] == 0x10:
            st.power = p[6] | (p[7] << 8)
            return True
        return False

    link.add_key_handler(on_key)
    link.add_frame_handler(on_frame)
    asyncio.create_task(link.run())
    asyncio.create_task(_gnss_reader(hal, st))
    await hal.start(link)               # panel reset through the nRF, display ready
    hal.display.backlight(800)
    s = hal.display.surface
    s.fill(BG)
    hal.display.flush(0, 0, 320, 480)
    opened = False
    while True:
        if not opened and link.ant_ready():
            for t in (120, 11):
                link.send_ant(2, 0x01, bytes((0x17, t, 0, 0, 0, 0, 0x19, 0)))
            opened = True
        s.fill_rect(0, 0, 320, 300, BG)
        pct = link.battery_pct if link.battery_pct is not None else 0
        _bar(s, 10, pct / 100.0, GREEN if pct > 20 else RED)
        _bar(s, 60, (st.hr or 0) / 200.0, RED)
        _bar(s, 110, (st.power or 0) / 500.0, ORANGE)
        _bar(s, 160, (st.speed or 0) / 15.0, BLUE)
        s.fill_rect(20, 210, 40, 40, GREEN if st.fix else (YELLOW if link.alive else RED))
        now = hal.clock.ticks_ms()
        for i in range(5):
            lit = st.keys[i] and now - st.keys[i] < 400
            c = (YELLOW if st.key_evt[i] == 4 else FG) if lit else GREY
            s.fill_rect(80 + i * 46, 210, 38, 40, c)
        # track
        s.fill_rect(0, 300, 320, 180, 0x0841)
        pts = st.track[-1500:]
        if len(pts) > 1:
            la = [p[0] for p in pts]
            lo = [p[1] for p in pts]
            la0, la1, lo0, lo1 = min(la), max(la), min(lo), max(lo)
            span = max(la1 - la0, (lo1 - lo0) * 0.72, 1e-5)
            for p in pts[::3]:
                x = 160 + int((p[1] - (lo0 + lo1) / 2) * 0.72 / span * 170)
                y = 390 - int((p[0] - (la0 + la1) / 2) / span * 170)
                s.fill_rect(x - 1, y - 1, 3, 3, FG)
        hal.display.flush(0, 0, 320, 480)
        await asyncio.sleep(0.2)
