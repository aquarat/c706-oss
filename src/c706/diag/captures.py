# SPDX-License-Identifier: GPL-3.0-or-later
"""Capture modes for the open hardware questions. Each writes timestamped
text to <root>/c706/diag/cap/<kind>-<stamp>.txt (size-capped), or prints the
lines with the C706DIAG-CAP prefix when the eMMC is not mounted.

  nrf    raw UART bytes both ways: "<ms> < hex" from the nRF, "<ms> > hex"
         to it (decode on the host: tools/bringup.py decode-nrf FILE).
         Press keys, plug the charger in and out, hold the power key at
         power-on for the IMU stream while it runs.
  gnss   every received line "<ms> <NMEA>", non-text bytes as "<ms> ! hex",
         our commands as "<ms> > text".
  ant    scan, then open the strongest device of each wanted type (default:
         34 shifting and 11 power, or given device numbers) and log every
         page "<ms> P <type> hex", pages we send "<ms> > <type> hex", channel
         status "<ms> S hex" and decoder events "<ms> E <type> <kind> <data>".
         With calibrate (default on for power): a manual zero request after
         CAL_DELAY_S and again every CAL_EVERY_S.
  ble    adverts as JSON lines (first sighting of each device and each change
         of its payload), then for each target (address or name prefix) a
         GATT dump without bonding: services, characteristics, properties,
         descriptors and the value of every readable characteristic.

Every capture stops at `seconds` or at the size cap, whichever comes first.
"""

import asyncio
import json

from c706 import compat
from c706.compat import ticks_diff
from c706.diag import core
from c706.diag.tap import CapFile, hexs

CAPS = {"nrf": 4 * 1024 * 1024, "gnss": 4 * 1024 * 1024, "ant": 2 * 1024 * 1024,
        "ble": 1024 * 1024}
CAL_DELAY_S = 15
CAL_EVERY_S = 60
KINDS = ("nrf", "gnss", "ant", "ble")


class ConsoleCap:
    """CapFile stand-in when there is no storage: prints the lines."""

    def __init__(self, kind, cap, log=print):
        self.kind = kind
        self.cap = cap
        self.size = 0
        self.lines = 0
        self.dropped = 0
        self.full = False
        self.log = log
        self.path = None

    def write(self, line):
        if self.size + len(line) > self.cap:
            self.full = True
            self.dropped += 1
            return False
        self.log("%s %s %s" % (core.MARK_CAP, self.kind, line))
        self.size += len(line) + 1
        self.lines += 1
        return True

    def flush(self):
        pass

    def close(self, footer=None):
        if footer:
            self.log("%s %s # %s" % (core.MARK_CAP, self.kind, footer))

    def info(self):
        return {"path": None, "bytes": self.size, "lines": self.lines,
                "dropped": self.dropped, "cap": self.cap}


def open_cap(hal, kind, cap=None, header=None, log=print):
    cap = cap or CAPS.get(kind, 1024 * 1024)
    root = getattr(hal, "storage_root", None)
    clock = getattr(hal, "clock", None)
    hdr = ["c706 capture %s, started %s" % (kind, core.stamp(clock))]
    if header:
        hdr.extend(header)
    if root is None:
        c = ConsoleCap(kind, cap, log)
        for h in hdr:
            c.write("# " + h)
        return c
    path = compat.join(root, "%s/%s-%s.txt" % (core.CAP_DIR, kind, core.stamp(clock)))
    return CapFile(path, cap, clock, hdr)


async def _run_for(rig, cap, seconds, poll=None):
    t0 = rig.ticks()
    while ticks_diff(rig.ticks(), t0) < seconds * 1000 and not cap.full:
        if poll is not None:
            await poll()
        await asyncio.sleep(0.2)


async def nrf(hal, rig, seconds, cap, opts, log):
    tap = rig.nrf_tap
    if tap is None:
        return "no nRF UART"
    tap.on_rx.append(lambda t, d: cap.write("%d < %s" % (ticks_diff(t, rig.t0), hexs(d))))
    tap.on_tx.append(lambda t, d: cap.write("%d > %s" % (ticks_diff(t, rig.t0), hexs(d))))
    log("capturing nRF traffic for %d s: press keys, plug the charger in and out" % seconds)
    rig.start()
    await asyncio.sleep(2)
    if rig.link is not None and rig.link.alive:
        from c706.devices import nrf as N
        rig.link.send(N.TYPE_QUERY, N.CMD_SYS, bytes((0xE2, 2, 0, 0, 0, 1, 0, 0)))
    await _run_for(rig, cap, seconds)
    return None


class _GnssLines:
    """rx tap: one capture line per received line."""

    def __init__(self, rig, cap):
        self.rig = rig
        self.cap = cap
        self.buf = bytearray()

    def __call__(self, t, data):
        buf = self.buf
        for c in data:
            if c == 10:
                line = bytes(buf)
                self.buf = buf = bytearray()
                ms = ticks_diff(t, self.rig.t0)
                try:
                    s = line.decode().rstrip("\r")
                    if all(32 <= ord(ch) < 127 for ch in s):
                        self.cap.write("%d %s" % (ms, s))
                        continue
                except UnicodeError:
                    pass
                self.cap.write("%d ! %s" % (ms, hexs(line[:64])))
            elif len(buf) < 256:
                buf.append(c)

    def baud_changed(self, b):
        self.buf = bytearray()
        self.cap.write("%d # baud %d" % (self.rig.since(), b))


async def gnss(hal, rig, seconds, cap, opts, log):
    tap = rig.gnss_tap
    if tap is None:
        return "no GNSS UART"
    tap.on_rx.append(_GnssLines(rig, cap))
    tap.on_tx.append(lambda t, d: cap.write("%d > %s" % (ticks_diff(t, rig.t0),
                                                          bytes(d).decode().strip())))
    log("capturing GNSS for %d s" % seconds)
    rig.start()
    await _run_for(rig, cap, seconds)
    if rig.gnss is not None:
        cap.write("# baud %s, sentences %d, fix %d" % (rig.gnss.baud, rig.gnss.sentences, rig.gnss.fix))
    return None


async def ant(hal, rig, seconds, cap, opts, log):
    m = rig.ant
    if m is None:
        return "no ANT manager (nRF link missing)"
    from c706.devices import nrf as N
    from c706.devices.ant_profiles import BikePower
    types = tuple(opts.get("types") or (34, 11))
    nums = opts.get("nums") or {}
    calibrate = opts.get("calibrate", True)
    m.page_tap = lambda t, p, now: cap.write("%d P %d %s" % (ticks_diff(now, rig.t0), t, hexs(p)))
    m.add_event_handler(lambda s, kind, data: cap.write(
        "%d E %d %s %r" % (rig.since(), s.dev_type, kind, data)))
    parser = N.FrameParser()

    def tx(t, d):
        for f in parser.feed(d):
            if f[2] == N.CMD_ANT or f[2] in types or (f[2] == N.CMD_SYS and f[3][:1] == b"\xe1"):
                cap.write("%d > c%02X %s" % (ticks_diff(t, rig.t0), f[2], hexs(f[3])))

    rig.nrf_tap.on_tx.append(tx)

    def status(type_, cmd, p):
        if cmd == N.CMD_ANT and len(p) >= 8 and p[0] == 0x17:
            cap.write("%d S %s" % (rig.since(), hexs(p)))
        elif cmd == N.CMD_SYS and len(p) >= 8 and p[0] == 0xF3:
            cap.write("%d R %s" % (rig.since(), hexs(p)))
        return False

    rig.link._frame_cbs.insert(0, status)
    rig.start()
    log("ANT+ capture: waiting for the nRF (8 s rule), then scanning for types %s" % (types,))
    while not m.ready():
        await asyncio.sleep(0.1)
    pending = [t for t in types if str(t) not in nums and t not in nums]
    for t in types:
        n = nums.get(str(t), nums.get(t))
        if n is not None:
            m.pair(t, int(n), 0)
            cap.write("# open %d device %s (given)" % (t, n))
    if pending:
        m.scan(int(opts.get("scan_s", 20)))
        t0 = rig.ticks()
        while not m.scan_done and ticks_diff(rig.ticks(), t0) < 25000:
            await asyncio.sleep(0.2)
        for t in pending:
            best = None
            for r in m.scan_results:
                if r.dev_type == t and (best is None or r.rssi > best.rssi):
                    best = r
            if best is None:
                cap.write("# no device of type %d found" % t)
                continue
            cap.write("# open %d device %d trans %d rssi %d" % (t, best.num, best.trans, best.rssi))
            m.pair(t, best.num, best.trans)
    log("ANT+ capture running for %d s: press every AXS button short, long and double; "
        "zero the power meter from here (automatic)" % seconds)
    state = {"next_cal": None}

    async def poll():
        if not calibrate or 11 not in types:
            return
        s = m.find(11)
        if s is None or s.state != "connected":
            return
        now = rig.since()
        if state["next_cal"] is None:
            state["next_cal"] = now + CAL_DELAY_S * 1000
        elif now >= state["next_cal"]:
            state["next_cal"] = now + CAL_EVERY_S * 1000
            ok = m.send_page(11, BikePower.zero_request())
            cap.write("%d # zero request %s" % (now, "sent" if ok else "not sent"))

    await _run_for(rig, cap, seconds, poll)
    for t in types:
        s = m.find(t)
        if s is not None:
            d = s.decoder
            cap.write("# type %d: %d pages, state %s, manufacturer %s, model %s, sw %s, cal %s/%s"
                      % (t, s.pages, s.state, getattr(d, "manufacturer", None),
                         getattr(d, "model", None), getattr(d, "sw_rev", None),
                         getattr(d, "cal_ok", None), getattr(d, "cal_offset", None)))
            m.forget(t)
    await asyncio.sleep(1)
    return None


async def ble(hal, rig, seconds, cap, opts, log):
    b = getattr(hal, "ble", None)
    if b is None:
        return "no hal.ble"
    from c706.ble import adv as A
    from c706.ble import central as C
    from c706.ble import uuids
    targets = list(opts.get("targets") or ())
    last = {}

    def cb(a):
        sig = (bytes(a.adv or b""), bytes(a.rsp or b""))
        if last.get(a.key) == sig:
            return
        last[a.key] = sig
        cap.write(json.dumps({"ms": rig.since(), "addr": A.addr_str(a.addr), "type": a.addr_type,
                              "rssi": a.rssi, "name": a.name, "adv": hexs(sig[0]),
                              "rsp": hexs(sig[1]), "connectable": a.connectable}))

    log("BLE capture: scanning for %d s" % seconds)
    b.scan_start("diag-cap", cb, active=True, fast=True)
    t0 = rig.ticks()
    while ticks_diff(rig.ticks(), t0) < seconds * 1000 and not cap.full:
        await asyncio.sleep(0.2)
    b.scan_stop("diag-cap")
    for tg in targets:
        adv = None
        for a in b.adverts.values():
            if A.addr_str(a.addr) == tg.lower() or (a.name and a.name.startswith(tg)):
                adv = a
                break
        if adv is None:
            cap.write(json.dumps({"gatt": tg, "error": "not seen"}))
            continue
        dump = {"gatt": tg, "addr": A.addr_str(adv.addr), "name": adv.name, "services": []}
        conn = None
        try:
            conn = await b.connect(adv.addr_type, adv.addr, timeout_ms=8000)
            try:
                dump["mtu"] = await conn.exchange_mtu()
            except OSError:
                pass
            g = await conn.discover(timeout_ms=8000)
            for s in g.services:
                sd = {"uuid": uuids.text(s.uuid), "start": s.start, "end": s.end, "chars": []}
                for ch in s.chars:
                    cd = {"uuid": uuids.text(ch.uuid), "handle": ch.value_handle,
                          "props": ch.props, "cccd": ch.cccd}
                    if ch.can(C.PROP_READ):
                        try:
                            v = await conn.read(ch)
                            cd["value"] = hexs(v)
                            try:
                                txt = bytes(v).decode()
                                if txt and all(32 <= ord(c) < 127 for c in txt):
                                    cd["text"] = txt
                            except UnicodeError:
                                pass
                        except OSError as e:
                            cd["read_error"] = repr(e)
                    try:
                        cd["descriptors"] = [[h, uuids.text(u)] for h, u in
                                             (await conn.descriptors(ch))]
                    except (OSError, TypeError, ValueError):
                        pass
                    sd["chars"].append(cd)
                dump["services"].append(sd)
        except OSError as e:
            dump["error"] = repr(e)
        finally:
            if conn is not None:
                try:
                    await conn.disconnect()
                except OSError:
                    pass
        cap.write(json.dumps(dump))
    return None


FUNCS = {"nrf": nrf, "gnss": gnss, "ant": ant, "ble": ble}


async def acapture(hal, kind, seconds=60, cap=None, log=print, **opts):
    """Run one capture; returns {"kind", "file", "bytes", "lines", "dropped", "error"}."""
    if kind not in FUNCS:
        raise ValueError("capture kind must be one of %s" % (KINDS,))
    rig = core.Rig(hal, log=None)
    c = open_cap(hal, kind, cap, log=log)
    err = None
    try:
        err = await FUNCS[kind](hal, rig, seconds, c, opts, log)
    finally:
        rig.stop()
        c.close("end of capture" if err is None else "error: %s" % err)
    out = c.info()
    out["kind"] = kind
    out["error"] = err
    log("%s %s done %s" % (core.MARK_CAP, kind, json.dumps(out)))
    return out
