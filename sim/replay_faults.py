# SPDX-License-Identifier: GPL-3.0-or-later
"""Real-ride replay, part 2: fault injection.

A fault is written `kind[:arg]@start[+duration]`, times in tape seconds
(the simulator's virtual seconds), e.g. "antdrop:hr@600+120". Kinds:

  antdrop:hr|power|speed   ANT+ sensor silent for the duration, then back
  bledrop:hr|power|csc|all BLE peripheral away for the duration (link loss)
  gnssloss                 no fix for the duration (tunnel, tree cover)
  gnsscold                 GNSS cold restart (fix lost, full acquisition)
  gnssreset                GNSS hard reset through the nRF line (baud back
                           to 115200, as after a brown-out of the module)
  nmeadup                  every NMEA sentence sent twice for the duration
  nmeagarble               garbage on the GNSS line every second: noise,
                           truncated and bad-checksum sentences, long lines
  nrfdup                   every nRF frame sent twice for the duration
  nrfgarble                garbage on the nRF line every 0.5 s: noise, frames
                           with a bad check byte, truncated frames
  bleflood:hr|power[:hz]   notifications at `hz` (default 200) from a
                           connected BLE sensor for the duration
  emmcfull                 writes and new files fail with ENOSPC from start
                           (for the duration, or to the end without one)
  writeerr                 the next write fails once with EIO
  powercut[:off_s]         power lost: RAM buffers lost, a torn last write,
                           all chips off for off_s (default 5) s, then the
                           device boots (recovering the .fit.part) and the
                           rider starts a new ride 45 s after power returns

Faults act on a sim.world.Simulator from the outside (attributes and
methods of the emulators; gnss_emu is wrapped per instance, not edited).
"""

import asyncio
import errno
import random

from sim import ant_pages

SENSOR_TYPES = {"hr": (ant_pages.T_HR,), "power": (ant_pages.T_POWER,),
                "speed": (ant_pages.T_SPDCAD, ant_pages.T_SPD, ant_pages.T_CAD)}
KINDS = ("antdrop", "bledrop", "gnssloss", "gnsscold", "gnssreset", "nmeadup", "nmeagarble",
         "nrfdup", "nrfgarble", "bleflood", "emmcfull", "writeerr", "powercut")


class Fault:
    def __init__(self, kind, arg, start, dur, arg2=None):
        self.kind = kind
        self.arg = arg
        self.arg2 = arg2
        self.start = start
        self.dur = dur
        self.done = False
        self.notes = []

    def __repr__(self):
        a = (":" + self.arg) if self.arg else ""
        d = ("+%g" % self.dur) if self.dur else ""
        return "%s%s@%g%s" % (self.kind, a, self.start, d)


def parse(spec):
    """'kind[:arg[:arg2]]@start[+dur]' -> Fault (ValueError when malformed)."""
    spec = spec.strip()
    if "@" not in spec:
        raise ValueError("fault needs @start: %r" % spec)
    head, when = spec.split("@", 1)
    parts = head.split(":")
    kind = parts[0]
    if kind not in KINDS:
        raise ValueError("unknown fault kind %r" % kind)
    arg = parts[1] if len(parts) > 1 else None
    arg2 = parts[2] if len(parts) > 2 else None
    if "+" in when:
        st, du = when.split("+", 1)
        start, dur = float(st), float(du)
    else:
        start, dur = float(when), 0.0
    return Fault(kind, arg, start, dur, arg2)


def parse_list(text):
    if not text:
        return []
    if isinstance(text, (list, tuple)):
        return [f if isinstance(f, Fault) else parse(f) for f in text]
    return [parse(x) for x in text.split(",") if x.strip()]


# ---- storage faults ------------------------------------------------------------

class StorageFaults:
    """open() for the app's file-writing modules, failing on demand.

    install(sim) shadows the builtin `open` in c706.record.fit,
    c706.record.recorder and c706.compat (re-done after every reboot, since
    the simulator re-imports c706) and wraps the recorder's open file.
    """

    MODULES = ("c706.record.fit", "c706.record.recorder", "c706.compat")

    def __init__(self):
        self.full = False
        self.eio_once = False
        self.failures = 0
        self._mods = set()

    def _err(self):
        if self.eio_once:
            self.eio_once = False
            self.failures += 1
            return OSError(errno.EIO, "injected I/O error")
        if self.full:
            self.failures += 1
            return OSError(errno.ENOSPC, "injected: no space left")
        return None

    def open(self, path, mode="r", *a, **kw):
        if any(c in mode for c in "wax+"):
            e = self._err()
            if e is not None:
                raise e
            return _FaultFile(open(path, mode, *a, **kw), self)
        return open(path, mode, *a, **kw)

    def install(self, s):
        import sys
        for name in self.MODULES:
            m = sys.modules.get(name)
            if m is not None and id(m) not in self._mods:
                m.open = self.open
                self._mods.add(id(m))
        app = getattr(s.hal, "app", None)
        rec = getattr(app, "recorder", None) if app is not None else None
        w = getattr(rec, "w", None) if rec is not None else None
        if w is not None and w.f is not None and not isinstance(w.f, _FaultFile):
            w.f = _FaultFile(w.f, self)


class _FaultFile:
    def __init__(self, f, ctl):
        self._f = f
        self._ctl = ctl

    def write(self, b):
        e = self._ctl._err()
        if e is not None:
            raise e
        return self._f.write(b)

    def flush(self):
        return self._f.flush()

    def __getattr__(self, name):
        return getattr(self._f, name)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self._f.close()


# ---- line noise ----------------------------------------------------------------

def nmea_noise(rnd):
    """One second's worth of bad GNSS bytes."""
    out = []
    out.append(bytes(rnd.randrange(256) for _ in range(rnd.randrange(5, 40))))
    out.append(b"$GNRMC,1234")                         # truncated, no line end
    out.append(b"$GNGGA,120000.000,5240.000000,N,00043.000000,W,1,12,0.9,100.0,M,47.0,M,,*00\r\n")
    out.append(b"$" + b"A" * 300 + b"\r\n")           # overlong line
    out.append(b"\x00\x00\xff\r\n\r\n")
    out.append(b"$GNRMC,,V,,,,,,,,,,N,V*" + b"\r\n")   # empty checksum
    rnd.shuffle(out)
    return b"".join(out[:rnd.randrange(2, len(out) + 1)])


def nrf_noise(rnd):
    """Bad bytes on the nRF line: noise, a frame with a broken byte, a cut frame."""
    from c706.devices.nrf import build_frame
    good = bytearray(build_frame(2, 0x00, bytes((0x52, 0xFF, 0xFF, 0xFF, 0x10, 0x0E, 50, 0xFF)), 0xF1))
    bad = bytearray(good)
    bad[len(bad) // 2] ^= 0x5A
    out = [bytes(rnd.randrange(256) for _ in range(rnd.randrange(3, 30))), bytes(bad),
           bytes(good[:len(good) // 2])]
    rnd.shuffle(out)
    return b"".join(out)


# ---- the injector --------------------------------------------------------------

class Injector:
    def __init__(self, s, faults, log, on_powercut=None, seed=11):
        self.s = s
        self.faults = list(faults)
        self.log = log
        self.storage = StorageFaults()
        self.rnd = random.Random(seed)
        self.on_powercut = on_powercut
        self.applied = []

    async def run(self):
        loop_tasks = []
        for f in sorted(self.faults, key=lambda x: x.start):
            await asyncio.sleep(max(0.0, f.start - self.s.clock.monotonic()))
            self.log("fault: %r" % (f,))
            self.applied.append(repr(f))
            t = asyncio.ensure_future(self._apply(f))
            loop_tasks.append(t)
        if loop_tasks:
            await asyncio.gather(*loop_tasks, return_exceptions=True)

    async def _apply(self, f):
        s = self.s
        k = f.kind
        if k == "antdrop":
            types = SENSOR_TYPES.get(f.arg or "hr", ())
            sens = [x for x in s.nrf.sensors if x.devtype in types]
            for x in sens:
                x.dropped = True
            await asyncio.sleep(f.dur)
            for x in sens:
                x.dropped = False
        elif k == "bledrop":
            s.ble_drop(f.arg or "all", True)
            await asyncio.sleep(f.dur)
            s.ble_drop(f.arg or "all", False)
        elif k == "gnssloss":
            s.gnss.loss = True
            await asyncio.sleep(f.dur)
            s.gnss.loss = False
        elif k == "gnsscold":
            s.gnss.restart("cold")
        elif k == "gnssreset":
            s.gnss.power(2)
        elif k == "nmeadup":
            g = s.gnss
            orig = g._send

            def twice(text, orig=orig):
                orig(text)
                orig(text)
            g._send = twice
            await asyncio.sleep(f.dur)
            del g._send                       # back to the class method
        elif k == "nmeagarble":
            end = s.clock.monotonic() + f.dur
            while s.clock.monotonic() < end:
                s.gnss_wire.put(nmea_noise(self.rnd))
                await asyncio.sleep(1.0)
        elif k == "nrfdup":
            n = s.nrf
            orig = n.send

            def twice(type_, cmd, payload, orig=orig):
                orig(type_, cmd, payload)
                orig(type_, cmd, payload)
            n.send = twice
            await asyncio.sleep(f.dur)
            del n.send
        elif k == "nrfgarble":
            end = s.clock.monotonic() + f.dur
            while s.clock.monotonic() < end:
                s.nrf_wire.put(nrf_noise(self.rnd))
                await asyncio.sleep(0.5)
        elif k == "bleflood":
            await self._flood(f)
        elif k == "emmcfull":
            self.storage.full = True
            self.storage.install(s)
            if f.dur:
                await asyncio.sleep(f.dur)
                self.storage.full = False
        elif k == "writeerr":
            self.storage.eio_once = True
            self.storage.install(s)
        elif k == "powercut":
            if self.on_powercut is not None:
                await self.on_powercut(float(f.arg or 5.0))
        f.done = True

    async def _flood(self, f):
        from c706.ble import cps, hrs
        s = self.s
        kind = f.arg or "hr"
        hz = float(f.arg2 or 200.0)
        per = s.ble_radio.find(kind)
        if per is None:
            f.notes.append("no BLE %s peripheral" % kind)
            return
        end = s.clock.monotonic() + f.dur
        sent = 0
        while s.clock.monotonic() < end:
            link = per.link
            smp = per.sample()
            if link is not None:
                # the rider's current values, so only the rate is abnormal
                if kind == "hr" and smp.get("hr"):
                    link.notify(per.meas, hrs.build(int(round(smp["hr"])), contact=True))
                    sent += 1
                elif kind == "power" and smp.get("power") is not None:
                    link.notify(per.meas, cps.build_measurement(int(round(smp["power"]))))
                    sent += 1
            await asyncio.sleep(1.0 / hz)
        f.notes.append("%d notifications" % sent)
