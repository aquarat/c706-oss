# SPDX-License-Identifier: GPL-3.0-or-later
"""Generate tests/fixtures/ride_summary/: small FIT files made with the
device's own code and expected.json, the device's own figures for them.

    .venv/bin/python tests/fixtures/ride_summary/make_fixtures.py          write the files
    .venv/bin/python tests/fixtures/ride_summary/make_fixtures.py --check  exit 1 if they differ

(run from the repository root). The iOS app reads synced FIT files with its
own reader and works out a ride's summary, graphs and totals the way Menu >
Rides does on the device; these files and figures are what it is compared
with. tests/test_ride_summary_fixtures.py regenerates everything into a
temporary folder and fails when the committed files differ, so the fixtures
stay in step with the device code.

Synthetic data only: every ride is made up here (no tape, no rider), with
positions around 0 N 0 E ("Null Island"). The rides are recorded through the
real recorder (c706.record.recorder.Recorder) fed second by second, as the
sensor tasks feed it on the device, except where a file is made from such a
recording (devfields.fit is a recorded ride written again with developer
fields; nosession.fit is a recording cut off before its end and given a
valid header and CRC; merged.fit is c706.record.merge of two recordings).
"""

import json
import os
import shutil
import struct
import sys
import tempfile
import zlib

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(HERE)))
SRC = os.path.join(ROOT, "src")
if SRC not in sys.path:
    sys.path.insert(0, SRC)

from c706.compat import ManualClock  # noqa: E402
from c706.link.device import profile_info  # noqa: E402
from c706.record import fit, history, merge, recorder, series  # noqa: E402
from c706.telemetry import ride as ride_mod  # noqa: E402
from c706.telemetry import ridetype, store  # noqa: E402
from c706.telemetry.profile import Profile  # noqa: E402
from c706.ui import ride_graphs  # noqa: E402
from c706.ui.pages import summary as S  # noqa: E402

M_PER_DEG = 111195.0
LAT0 = -0.004               # a few hundred metres south of 0 N 0 E
LON0 = -0.004
EXPECTED = "expected.json"


# ---- a rider ---------------------------------------------------------------------------------

class NoType(ridetype.Selector):
    """A ride without a ride type (cycling / generic), as rides were before
    ride types (2026-12-30)."""

    def _default(self):
        return None


class Rider:
    """Feeds one ride into Telemetry, Ride and Recorder a second at a time,
    as the sensor tasks and the stats tick do on the device. Positions go
    round a 1.2 km square near 0 N 0 E."""

    def __init__(self, root, utc, profile, notype=False, gnss=True, baro=True):
        self.clock = ManualClock(utc=utc, ticks=(1 << 30) - 5000)
        self.tel = store.Telemetry(self.clock)
        self.ride = ride_mod.Ride(self.tel, profile)
        self.ride.raise_listener_errors = True
        if notype:
            self.ride.types = NoType(profile)
        self.rec = recorder.Recorder(self.tel, self.ride, root, serial=706)
        self.profile = profile
        self.gnss = gnss
        self.baro = baro
        self.lat = LAT0
        self.lon = LON0
        self.leg = 0.0              # m along the current side of the square
        self.side = 0
        self.alt = 40.0
        self.revs = 0.0
        self.hr = 96
        self.t = 0

    def start(self):
        self.ride.start()

    def second(self, power, cadence, speed, dalt=0.0, ebike=None):
        tel = self.tel
        t = self.t
        self.t = t + 1
        self.alt += dalt
        tgt = 96 + (power * 3) // 10
        self.hr += (tgt - self.hr) // 6 if tgt != self.hr else 0
        if power is not None:
            tel.put("power", power)
            tel.put("cadence", cadence)
        tel.put("hr", self.hr)
        self.revs += speed / (self.profile.wheel_mm / 1000.0)
        tel.put("wheel_revs", int(self.revs))
        tel.put("wheel_speed", speed)
        self.leg += speed
        if self.leg >= 1200.0:
            self.leg -= 1200.0
            self.side = (self.side + 1) % 4
        d = speed / M_PER_DEG
        if self.side == 0:
            self.lat += d
        elif self.side == 1:
            self.lon += d
        elif self.side == 2:
            self.lat -= d
        else:
            self.lon -= d
        if self.gnss:
            tel.put("lat", self.lat)
            tel.put("lon", self.lon)
            tel.put("gnss_speed", speed)
            tel.put("gnss_alt", self.alt + 3.0)
        if self.baro:
            tel.put("baro_alt", self.alt)
        tel.put("temp", 17 + t // 600)
        if ebike is not None:
            for k in ebike:
                tel.put(k, ebike[k])
        self.clock.advance(1000)
        self.ride.tick()

    def stop(self):
        self.ride.stop()
        return self.rec


def _record(root, utc, prof, seconds, notype=False, gnss=True, baro=True, ebike=False,
            laps=(), power=True):
    """A short ride: steady riding with a little climb, laps at `laps`."""
    r = Rider(root, utc, prof, notype, gnss, baro)
    r.start()
    for i in range(seconds):
        if i in laps:
            r.ride.lap()
        p = 170 + (i % 40) * 2 if power else None
        eb = None
        if ebike:
            eb = {"ebike_battery": 90 - i // 30, "ebike_assist": 2 + (i // 40) % 2,
                  "ebike_range": 52000 - i * 9, "ebike_assist_pct": 40 + i % 20}
        r.second(p, 84 + i % 9, 6.5 + (i % 20) * 0.1, 0.25 if (i // 30) % 2 == 0 else -0.1, eb)
    rec = r.stop()
    if rec.result.state != recorder.SAVE_COMPLETE:
        raise RuntimeError("ride not saved whole: %r" % (rec.result.reason,))
    return rec.last_path


def _profile(**kw):
    d = {"tz_min": 0}
    d.update(kw)
    return Profile(d)


# ---- the rides ---------------------------------------------------------------------------------

def full_ride(root):
    """About 53 minutes, road: warm-up, a manual lap, intervals, a stop (auto
    pause), a climb, a manual pause, a descent, a lap, steady riding."""
    prof = _profile(tz_min=60)                    # 2026-12-29 10:00 UTC, 11:00 local
    r = Rider(root, 1798538400, prof)
    r.start()
    for i in range(600):
        r.second(150 + (i % 10), 85, 7.5)
    r.ride.lap()
    for k in range(5):
        for i in range(90):
            r.second(300 + (i % 7) * 3, 96, 9.6, 0.02)
        for i in range(90):
            r.second(160, 86, 7.4, -0.02)
    for i in range(60):                           # a stop at a junction: auto pause
        r.second(0, 0, 0.0)
    for i in range(600):                          # a climb
        r.second(255 + (i % 11), 74, 4.6, 0.4)
    r.ride.pause()                                # the rider pauses at the top
    for i in range(120):
        r.second(0, 0, 0.0)
    r.ride.resume()
    for i in range(300):                          # the descent, coasting
        r.second(0, 0, 12.4, -0.8)
    r.ride.lap()
    for i in range(620):
        r.second(195 + (i % 13), 90, 8.1 + (i % 5) * 0.1, 0.05 if i % 2 else -0.05)
    rec = r.stop()
    if rec.result.state != recorder.SAVE_COMPLETE:
        raise RuntimeError("full ride not saved whole")
    return rec.last_path


def partial_ride(root):
    """120 s; the records of seconds 40..59 cannot be written (a message
    that could not be built): the file is finished, holds 100 records and
    says so in its save note (decision 261230-121500-120)."""
    r = Rider(root, 1798275600, _profile())       # 2026-12-26 09:00 UTC
    r.ride.raise_listener_errors = False
    r.start()
    w = r.rec.w
    write = w.write
    state = {"fail": False}

    def failing(local, mesg, values):
        if state["fail"] and mesg is recorder.RECORD:
            raise MemoryError("injected")
        return write(local, mesg, values)
    w.write = failing
    for i in range(120):
        state["fail"] = 40 <= i < 60
        r.second(180 + i % 30, 88, 7.0 + (i % 10) * 0.1, 0.1)
    rec = r.stop()
    if rec.result.state != recorder.SAVE_PARTIAL or rec.result.records != 100:
        raise RuntimeError("partial ride: %r" % (rec.result.state,))
    return rec.last_path


def merged_ride(root):
    """Two rides 10 minutes apart merged on the device (c706.record.merge)."""
    prof = _profile(ride_type="gravel")
    a = _record(root, 1798362000, prof, 150, laps=(75,))      # 2026-12-27 09:00 UTC
    b = _record(root, 1798362000 + 750, prof, 120)
    ids = [os.path.basename(a)[:-4], os.path.basename(b)[:-4]]
    rid = merge.Merge(root, ids).run()
    if rid is None:
        raise RuntimeError("merge failed")
    return merge.fit_path(root, rid)


def nosession_ride(root):
    """A recording cut off at 150 s (a power loss) and never repaired, given
    the header and CRC a finished file has: records, a lap, events, no
    session and no activity."""
    r = Rider(root, 1798452000, _profile())       # 2026-12-28 10:00 UTC
    r.start()
    for i in range(150):
        if i == 80:
            r.ride.lap()
        r.second(190 + i % 25, 87, 7.2 + (i % 8) * 0.1, 0.05)
    part = r.rec.path
    r.rec.close()
    with open(part, "rb") as f:
        data = f.read()[fit.HEADER_SIZE:]
    out = part[:-len(recorder.PART)]
    with open(out, "wb") as f:
        f.write(bytes(fit.header(len(data))) + data + struct.pack("<H", fit.crc16(0, data)))
    return out


# ---- developer fields, big-endian, redefinitions -----------------------------------------------

DEV_APP_ID = bytes(range(0xC0, 0xD0))   # a made-up application id


def _def_bytes(local, gnum, fields, arch=0, dev=()):
    """A definition message: fields [(num, size, base type)], dev [(num, size, index)]."""
    h = 0x40 | local | (0x20 if dev else 0)
    b = bytearray((h, 0, arch))
    b += struct.pack(">H" if arch else "<H", gnum)
    b.append(len(fields))
    for num, size, bt in fields:
        b += bytes((num, size, bt))
    if dev:
        b.append(len(dev))
        for num, size, idx in dev:
            b += bytes((num, size, idx))
    return bytes(b)


def _swap(fields, body):
    """The body of a little-endian message with every multi-byte value turned big-endian."""
    out = bytearray()
    p = 0
    for num, size, bt, _arch in fields:
        base = fit._BASE.get(bt & 0x9F)
        v = body[p:p + size]
        if base is not None and bt != fit.STRING and base[1] > 1:
            n = base[1]
            for k in range(0, size, n):
                out += v[k:k + n][::-1]
        else:
            out += v
        p += size
    return bytes(out)


def devfields_ride(root):
    """A recorded ride (90 s) written again as another device's file could
    be: a developer_data_id (207) and two field_description (206) messages
    after file_id; records with two developer fields (definition flag 0x20)
    for their first half; the device_info messages defined big-endian
    (architecture 1); local message 6 defined again mid-file as a record
    without developer fields, and local 4 (device_info at the head) defined
    again for the timer events. Session and activity stay as the recorder
    wrote them (little-endian, no developer fields)."""
    src = _record(root, 1798621200, _profile(ride_type="mtb"), 90, laps=(45,))
    with open(src, "rb") as f:
        data = f.read()
    msgs = []

    def on(g, d, off, fields):
        size = 0
        for x in fields:
            size += x[1]
        msgs.append((g, fields, bytes(d[off:off + size])))
    fit.scan(data, on, None, True)
    out = bytearray()
    defined = {}

    def put(local, gnum, fields, body, arch=0, dev=()):
        key = (gnum, tuple((x[0], x[1], x[2]) for x in fields), arch, tuple(dev))
        if defined.get(local) != key:
            out.extend(_def_bytes(local, gnum, [(x[0], x[1], x[2]) for x in fields], arch, dev))
            defined[local] = key
        out.append(local)
        out.extend(body)
    U8, U16, STR = fit.UINT8, fit.UINT16, fit.STRING
    nrec = sum(1 for m in msgs if m[0] == 20)
    k = 0
    for g, fields, body in msgs:
        if g == 0:
            put(0, 0, fields, body)
            put(1, 207, [(1, 16, 0x0D, 0), (3, 1, U8, 0)], DEV_APP_ID + b"\x00")
            for num, bt, name, unit in ((0, U16, b"Tyre pressure", b"kPa"),
                                        (1, U8, b"Effort", b"")):
                put(2, 206, [(0, 1, U8, 0), (1, 1, U8, 0), (2, 1, U8, 0), (3, 16, STR, 0),
                             (8, 8, STR, 0)],
                    bytes((0, num, bt)) + name.ljust(16, b"\x00") + unit.ljust(8, b"\x00"))
        elif g == 23:
            put(4, 23, fields, _swap(fields, body), arch=1)
        elif g == 21:
            put(4, 21, fields, body)
        elif g == 20:
            if k < nrec // 2:
                extra = struct.pack("<HB", 410 + k % 7, 5 + k % 4)
                put(6, 20, fields, body + extra, dev=((0, 2, 0), (1, 1, 0)))
            else:
                put(6, 20, fields, body)
            k += 1
        else:
            put({12: 3, 7: 5, 49: 7, 19: 8, 18: 9, 34: 10}.get(g, 11), g, fields, body)
    rid = "20261230-090000"
    path = os.path.join(os.path.dirname(src), rid + ".fit")
    d = bytes(out)
    with open(path, "wb") as f:
        f.write(bytes(fit.header(len(d))) + d + struct.pack("<H", fit.crc16(0, d)))
    return path


# ---- an independent reader (counts the Swift reader should reproduce) ------------------------

_CRC = (0x0000, 0xCC01, 0xD801, 0x1400, 0xF001, 0x3C00, 0x2800, 0xE401,
        0xA001, 0x6C00, 0x7800, 0xB401, 0x5000, 0x9C01, 0x8801, 0x4400)


def _crc16(data):
    crc = 0
    for b in data:
        t = _CRC[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ t ^ _CRC[b & 0xF]
        t = _CRC[crc & 0xF]
        crc = (crc >> 4) & 0x0FFF
        crc = crc ^ t ^ _CRC[(b >> 4) & 0xF]
    return crc


# base type -> (struct code, size, invalid)
_TYPES = {0x00: ("B", 1, 0xFF), 0x01: ("b", 1, 0x7F), 0x02: ("B", 1, 0xFF),
          0x83: ("h", 2, 0x7FFF), 0x84: ("H", 2, 0xFFFF), 0x85: ("i", 4, 0x7FFFFFFF),
          0x86: ("I", 4, 0xFFFFFFFF), 0x0A: ("B", 1, 0), 0x8B: ("H", 2, 0), 0x8C: ("I", 4, 0),
          0x0D: ("B", 1, 0xFF), 0x8E: ("q", 8, 0x7FFFFFFFFFFFFFFF),
          0x8F: ("Q", 8, 0xFFFFFFFFFFFFFFFF), 0x90: ("Q", 8, 0)}


def read_fit(data):
    """A plain walk over a whole FIT file: [(global, {num: value or [values]},
    developer bytes)] plus file facts. Invalid values read as None; strings
    and floats are not decoded (not needed here)."""
    hs = data[0]
    size = struct.unpack_from("<I", data, 4)[0]
    if data[8:12] != b".FIT":
        raise ValueError("not FIT")
    end = hs + size
    facts = {"header_size": hs, "data_size": size,
             "crc_ok": _crc16(data[:end + 2]) == 0 and len(data) == end + 2,
             "header_crc_ok": hs < 14 or struct.unpack_from("<H", data, 12)[0] in
             (0, _crc16(data[:12])),
             "definitions": 0, "big_endian_definitions": 0, "redefined_locals": 0}
    defs = {}
    seen = set()
    out = []
    p = hs
    last_ts = None
    while p < end:
        h = data[p]
        p += 1
        if h & 0x80:                       # compressed timestamp header
            local = (h >> 5) & 3
            off = h & 0x1F
            ts = last_ts - (last_ts & 0x1F) + off + (32 if off < (last_ts & 0x1F) else 0)
            g, fields, dev, arch = defs[local]
            vals, p, dv = _fields(data, p, fields, dev, arch)
            vals[253] = ts
            last_ts = ts
            out.append((g, vals, dv))
            continue
        local = h & 0x0F
        if h & 0x40:
            arch = data[p + 1]
            g = struct.unpack_from(">H" if arch else "<H", data, p + 2)[0]
            nf = data[p + 4]
            p += 5
            fields = []
            for _ in range(nf):
                fields.append((data[p], data[p + 1], data[p + 2]))
                p += 3
            dev = []
            if h & 0x20:
                nd = data[p]
                p += 1
                for _ in range(nd):
                    dev.append((data[p], data[p + 1], data[p + 2]))
                    p += 3
            facts["definitions"] += 1
            if arch:
                facts["big_endian_definitions"] += 1
            if local in seen and defs[local][:2] != (g, fields) or \
                    local in seen and defs[local][2] != dev:
                facts["redefined_locals"] += 1
            seen.add(local)
            defs[local] = (g, fields, dev, arch)
            continue
        g, fields, dev, arch = defs[local]
        vals, p, dv = _fields(data, p, fields, dev, arch)
        if vals.get(253) is not None:
            last_ts = vals[253]
        out.append((g, vals, dv))
    return out, facts


def _fields(data, p, fields, dev, arch):
    vals = {}
    e = ">" if arch else "<"
    for num, size, bt in fields:
        t = _TYPES.get(bt)
        if t is None or size % t[1]:
            vals[num] = None
        else:
            n = size // t[1]
            xs = struct.unpack_from(e + "%d%s" % (n, t[0]), data, p)
            xs = [None if x == t[2] else x for x in xs]
            vals[num] = xs[0] if n == 1 else xs
        p += size
    dv = None
    if dev:
        dv = []
        for num, size, idx in dev:
            dv.append((idx, num, bytes(data[p:p + size])))
            p += size
    return vals, p, dv


def counts(data):
    msgs, facts = read_fit(data)
    by = {}
    for g, v, dv in msgs:
        by[g] = by.get(g, 0) + 1
    recs = [v for g, v, dv in msgs if g == 20]
    sport = [v for g, v, dv in msgs if g == 12]
    sess = [v for g, v, dv in msgs if g == 18]
    note = [v for g, v, dv in msgs if g == fit.MESG_SAVE_NOTE]
    timer = [[v.get(253), v.get(0), v.get(1)] for g, v, dv in msgs if g == 21 and v.get(0) == 0]
    out = {
        "crc_ok": facts["crc_ok"], "header_size": facts["header_size"],
        "data_size": facts["data_size"],
        "messages": dict((str(g), by[g]) for g in sorted(by)),
        "records": by.get(20, 0), "laps": by.get(19, 0), "events": by.get(21, 0),
        "sessions": by.get(18, 0), "activities": by.get(34, 0),
        "records_with_position": sum(1 for v in recs
                                     if v.get(0) is not None and v.get(1) is not None),
        "records_with_ebike": sum(1 for v in recs if any(v.get(k) is not None
                                                         for k in (117, 118, 119, 120))),
        "first_record_ts": recs[0].get(253) if recs else None,
        "last_record_ts": recs[-1].get(253) if recs else None,
        "timer_events": timer,
        "sport": None if not sport else {"sport": sport[0].get(0), "sub_sport": sport[0].get(1)},
        "session_sport": [[x.get(5), x.get(6)] for x in sess],
        "save_note": None if not note else {
            "timestamp": note[-1].get(253), "records": note[-1].get(0),
            "seconds": note[-1].get(1), "write_errors": note[-1].get(2),
            "magic": note[-1].get(3)},
        "definitions": facts["definitions"],
        "big_endian_definitions": facts["big_endian_definitions"],
        "redefined_locals": facts["redefined_locals"],
        "developer": None,
    }
    ndesc = by.get(206, 0)
    nrec_dev = sum(1 for g, v, dv in msgs if g == 20 and dv)
    if ndesc or by.get(207) or nrec_dev:
        out["developer"] = {"data_ids": by.get(207, 0), "field_descriptions": ndesc,
                            "records_with_dev_data": nrec_dev,
                            "fields": [[v.get(0), v.get(1), v.get(2)]
                                       for g, v, dv in msgs if g == 206]}
    z = None
    if sess:
        hz = sess[-1].get(65)
        pz = sess[-1].get(68)
        if hz is not None or pz is not None:
            z = {"hr": None if hz is None else [None if x is None else x / 1000.0 for x in hz],
                 "power": None if pz is None else [None if x is None else x / 1000.0 for x in pz]}
    return out, z


# ---- the device's figures ------------------------------------------------------------------------

class FakeApp:
    def __init__(self, profile):
        self.profile = profile


def _jsonable(v):
    if isinstance(v, tuple):
        v = list(v)
    if isinstance(v, list):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        return dict((k, _jsonable(v[k])) for k in v)
    try:
        from array import array
        if isinstance(v, array):
            return list(v)
    except ImportError:
        pass
    return v


def device_figures(path, rid):
    """Everything the device works out for one finished file."""
    with open(path, "rb") as f:
        data = f.read()
    size = len(data)
    # as the device derives it (history.Derive: tail_summary, else the records)
    d = history.Derive(path, rid, size)
    while d.step():
        pass
    derived = d.result
    # as Menu > Rides gets it: the history record of the ride
    tmp = tempfile.mkdtemp(prefix="c706sum-")
    try:
        rd = os.path.join(tmp, history.RIDES_DIR)
        os.makedirs(rd)
        shutil.copyfile(path, os.path.join(rd, rid + ".fit"))
        h = history.History(tmp)
        h.hold()
        for _ in range(100000):
            if h.step(1000) == 0:
                break
        s = h.find(rid)
        h.unhold()
    finally:
        shutil.rmtree(tmp)
    if s is None:
        raise RuntimeError("no summary for " + rid)
    metric = FakeApp(Profile())
    imperial = FakeApp(Profile({"units": "imperial"}))
    ser = series.build_all(path, rid, size, s["timer"], s["dist"], series.W)
    sj = None
    if ser is not None:
        sj = {"w": ser.w, "records": ser.records, "n": ser.n, "dist": ser.dist,
              "channels": {}, "t_dist": _jsonable(ser.t_dist), "d_time": _jsonable(ser.d_time)}
        for c in range(len(series.CHANNELS)):
            sj["channels"][series.CHANNELS[c]] = {
                "stats": _jsonable(ser.stats[c]), "t": _jsonable(ser.t[c]),
                "d": _jsonable(ser.d[c])}
    cn, zones_s = counts(data)
    try:
        chk = list(fit.check(path))       # the read-back the recorder, merge and retype use
    except ValueError as e:
        chk = {"error": str(e)}
    return {
        "id": rid, "size": size, "crc32": zlib.crc32(data) & 0xFFFFFFFF,
        "summary": _jsonable(s), "derived": _jsonable(derived),
        "tiles_metric": _jsonable(S.tiles(metric, s)),
        "tiles_imperial": _jsonable(S.tiles(imperial, s)),
        "head_metric": _jsonable(S.head_texts(metric, s)),
        "head_imperial_12h": _jsonable(S.head_texts(FakeApp(Profile({"units": "imperial",
                                                                    "clock": "12h"})), s)),
        "channels": ride_graphs.channels(s),
        "series": sj, "fit": cn, "zones_s": zones_s, "check": chk,
    }


# ---- totals ---------------------------------------------------------------------------------

def _utc(y, mo, d, h=0, mi=0, tz=0):
    """UTC seconds of a local time with offset tz (min)."""
    return history.days_from_civil(y, mo, d) * 86400 + h * 3600 + mi * 60 - tz * 60


def _ride(y, mo, d, h, mi, tz, dist=20000, moving=3600, ascent=150, rtype="road"):
    st = _utc(y, mo, d, h, mi, tz)
    return {"id": "%04d%02d%02d-%02d%02d00" % (y, mo, d, h, mi), "start": st, "tz": tz,
            "moving": moving, "dist": dist, "ascent": ascent, "type": rtype}


def totals_cases():
    dst = [   # Europe/London: BST from Sun 29 Mar 2026 01:00 UTC
        _ride(2026, 3, 23, 18, 0, 0, 15000, 2700, 60),          # Mon, the week's first day
        _ride(2026, 3, 28, 9, 0, 0, 52000, 7200, 480),          # Sat, GMT
        _ride(2026, 3, 29, 0, 30, 0, 8000, 1500, 20),           # Sun 00:30 GMT, before the change
        _ride(2026, 3, 29, 10, 0, 60, 61000, 8100, 620, "gravel"),  # Sun, BST
        _ride(2026, 3, 29, 23, 30, 60, 5000, 900, 10),          # Sun 23:30 BST = 22:30 UTC
        _ride(2026, 3, 30, 0, 30, 60, 4000, 800, 5),            # Mon 00:30 BST = Sun 23:30 UTC
        _ride(2026, 3, 30, 17, 0, 60, 30000, 4000, 200, "mtb"),  # Mon, BST
        _ride(2026, 4, 5, 8, 0, 60, 42000, 5400, 300),          # Sun of the next week
        _ride(2026, 2, 27, 12, 0, 0, 25000, 3600, 100),         # the month before
    ]
    year = [
        _ride(2026, 12, 21, 9, 0, 0, 33000, 4400, 210),         # the week before
        _ride(2026, 12, 28, 9, 0, 0, 40000, 5000, 300),         # Mon
        _ride(2026, 12, 31, 14, 0, 0, 25000, 3300, 120),        # Thu, the year's last day
        _ride(2026, 12, 31, 23, 50, 0, 3000, 600, 0),           # ... ten minutes before midnight
        _ride(2027, 1, 1, 10, 0, 0, 50000, 6800, 410, "gravel"),  # Fri, New Year's Day
        _ride(2027, 1, 3, 9, 0, 0, 70000, 9900, 800),           # Sun, the week's last day
        _ride(2027, 1, 4, 9, 0, 0, 20000, 2600, 90),            # Mon, the next week
    ]
    late = [
        _ride(2026, 12, 27, 21, 0, -300, 18000, 2500, 40),      # Sun 21:00 at UTC-5 = Mon 02:00 UTC
        _ride(2026, 12, 28, 0, 30, 60, 6000, 1100, 15),         # Mon 00:30 at UTC+1 = Sun 23:30 UTC
        _ride(2026, 12, 27, 23, 45, 60, 7000, 1300, 25),        # Sun 23:45 at UTC+1
        _ride(2026, 12, 29, 8, 0, 330, 21000, 3000, 100),       # Tue at UTC+5:30
    ]
    missing = [
        _ride(2026, 12, 28, 9, 0, 0, None, 3000, 200),           # no distance
        _ride(2026, 12, 29, 9, 0, 0, 22000, None, 150),          # no moving time
        _ride(2026, 12, 30, 9, 0, 0, 25000, 3400, None, None),   # no ascent, no type
        dict(_ride(2026, 12, 30, 12, 0, 0, 9000, 1200, 30), start=None, tz=0),  # no date
    ]
    cases = []

    def case(name, rides, now, tz):
        cases.append({"name": name, "now_utc": now, "tz_min": tz, "rides": rides})
    case("DST week: Sun 29 Mar 2026 12:00 BST, phone tz 60", dst, _utc(2026, 3, 29, 12, 0, 60), 60)
    case("DST week: Sun 29 Mar 2026 12:00 UTC, phone tz 0", dst, _utc(2026, 3, 29, 12, 0, 0), 0)
    case("DST week: Sun 29 Mar 2026 23:59 BST, phone tz 60", dst,
         _utc(2026, 3, 29, 23, 59, 60), 60)
    case("DST week: the same instant with phone tz 0 (Sun 22:59 UTC)", dst,
         _utc(2026, 3, 29, 23, 59, 60), 0)
    case("DST: Mon 30 Mar 2026 00:10 BST (Sun 23:10 UTC), phone tz 60", dst,
         _utc(2026, 3, 30, 0, 10, 60), 60)
    case("DST: Mon 30 Mar 2026 00:10 BST, phone tz 0 (still Sunday)", dst,
         _utc(2026, 3, 30, 0, 10, 60), 0)
    case("DST: Sat 28 Mar 2026 20:00 GMT, phone tz 0", dst, _utc(2026, 3, 28, 20, 0, 0), 0)
    case("DST: Wed 1 Apr 2026 12:00 BST: next week, new month", dst,
         _utc(2026, 4, 1, 12, 0, 60), 60)
    case("DST: Sun 5 Apr 2026 20:00 BST", dst, _utc(2026, 4, 5, 20, 0, 60), 60)
    case("Year: Thu 31 Dec 2026 18:00 UTC", year, _utc(2026, 12, 31, 18, 0, 0), 0)
    case("Year: Thu 31 Dec 2026 23:55 UTC", year, _utc(2026, 12, 31, 23, 55, 0), 0)
    case("Year: Sat 2 Jan 2027 12:00 UTC", year, _utc(2027, 1, 2, 12, 0, 0), 0)
    case("Year: Sat 2 Jan 2027 12:00 at UTC-5", year, _utc(2027, 1, 2, 12, 0, -300), -300)
    case("Year: Mon 4 Jan 2027 12:00 UTC", year, _utc(2027, 1, 4, 12, 0, 0), 0)
    case("Late Sunday: Sun 27 Dec 2026 23:59 at UTC+1", late, _utc(2026, 12, 27, 23, 59, 60), 60)
    case("Late Sunday: Mon 28 Dec 2026 12:00 UTC", late, _utc(2026, 12, 28, 12, 0, 0), 0)
    case("Late Sunday: Mon 28 Dec 2026 12:00 at UTC-5", late, _utc(2026, 12, 28, 12, 0, -300), -300)
    case("Missing figures: Wed 30 Dec 2026 18:00 UTC", missing, _utc(2026, 12, 30, 18, 0, 0), 0)
    case("No time: now_utc null", missing, None, 0)
    case("No time: before 2000", missing, 946684800, 0)
    tmp = tempfile.mkdtemp(prefix="c706tot-")
    try:
        for c in cases:
            root = tempfile.mkdtemp(dir=tmp)
            h = history.History(root)
            h.hold()
            for r in c["rides"]:
                s = dict(r)
                s["partial"] = False
                h.add(s)
            c["expected"] = _jsonable(h.totals(c["now_utc"], c["tz_min"]))
            h.unhold()
    finally:
        shutil.rmtree(tmp)
    return cases


# ---- all of it ----------------------------------------------------------------------------------

FILES = (
    # name, ride id, maker
    ("full.fit", "20261229-110000", full_ride),
    ("type_road.fit", "20261220-090000",
     lambda root: _record(root, 1797757200, _profile(ride_type="road"), 90)),
    ("type_gravel.fit", "20261221-090000",
     lambda root: _record(root, 1797843600, _profile(ride_type="gravel"), 90)),
    ("type_mtb.fit", "20261222-040000",
     lambda root: _record(root, 1797930000, _profile(ride_type="mtb", tz_min=-300), 90)),
    ("type_ebike.fit", "20261223-090000",
     lambda root: _record(root, 1798016400, _profile(ride_type="ebike"), 90, ebike=True)),
    ("type_emtb.fit", "20261224-090000",
     lambda root: _record(root, 1798102800, _profile(ride_type="emtb"), 90, ebike=True)),
    ("type_indoor.fit", "20261225-090000",
     lambda root: _record(root, 1798189200, _profile(ride_type="indoor"), 90, gnss=False,
                          baro=False)),
    ("type_none.fit", "20261219-090000",
     lambda root: _record(root, 1797670800, _profile(), 90, notype=True)),
    ("partial.fit", "20261226-090000", partial_ride),
    ("merged.fit", "20261227-090000-1", merged_ride),
    ("devfields.fit", "20261230-090000", devfields_ride),
    ("nosession.fit", "20261228-100000", nosession_ride),
)


def build(out_dir):
    """Write every FIT file and expected.json into out_dir."""
    files = {}
    tmp = tempfile.mkdtemp(prefix="c706fix-")
    try:
        for name, rid, make in FILES:
            root = tempfile.mkdtemp(dir=tmp)
            path = make(root)
            if os.path.basename(path) != rid + ".fit":
                raise RuntimeError("%s: the recorder named it %s" % (name, path))
            dst = os.path.join(out_dir, name)
            shutil.copyfile(path, dst)
            files[name] = device_figures(dst, rid)
    finally:
        shutil.rmtree(tmp)
    doc = {
        "about": ABOUT,
        "files": files,
        "totals": totals_cases(),
        "profile": profile_info(Profile()),
    }
    with open(os.path.join(out_dir, EXPECTED), "w", encoding="utf-8") as f:
        f.write(dumps(doc))
    return doc


ABOUT = (
    "The C706's own figures for the FIT files in this folder, for the iOS app's FIT reader and "
    "ride summary. Generated by tests/fixtures/ride_summary/make_fixtures.py from the device "
    "code; tests/test_ride_summary_fixtures.py checks they are in step. Synthetic rides near "
    "0 N 0 E. Per file: size, crc32 (zlib), summary (the history record Menu > Rides shows: "
    "history.Derive of the file, packed and unpacked as history.bin keeps it), derived (the "
    "Derive result before packing), tiles_metric / tiles_imperial ([label, text, suffix] of "
    "ui/pages/summary.tiles), head_metric / head_imperial_12h (summary.head_texts), channels "
    "(ui/ride_graphs.channels: 0 hr, 1 power, 2 alt, 3 temp, 4 speed), series "
    "(record/series.Build with W columns: stats [min, mean, max] and t / d columns in stored "
    "units: hr bpm, power W, alt 0.5 m, temp 0.1 degC, speed cm/s; t_dist in 10 m, d_time "
    "in 10 s; -32768 = no data; null = not recorded / no distance), fit (counts by an "
    "independent reader; timestamps are FIT seconds since 1989-12-31 00:00 UTC), zones_s "
    "(session fields 65 and 68 in s), check (fit.check, the device's read-back of its own "
    "files: [records, sessions], or the error for a file it would not take as its own). totals: History.totals(now_utc, tz_min) cases, "
    "[key, rides, dist m, moving s, ascent m]. profile: the profile.get answer of the default "
    "profile (the one tiles_metric uses).")


def dumps(doc):
    """JSON with lists of plain values on one line (the columns stay readable)."""
    return _dump(doc, 0) + "\n"


def _dump(v, ind):
    pad = " " * ind
    if isinstance(v, dict):
        if not v:
            return "{}"
        items = [pad + " " + json.dumps(k, ensure_ascii=False) + ": " + _dump(v[k], ind + 1)
                 for k in v]
        return "{\n" + ",\n".join(items) + "\n" + pad + "}"
    if isinstance(v, list):
        if all(not isinstance(x, (dict, list)) for x in v):
            return json.dumps(v, ensure_ascii=False)
        items = [pad + " " + _dump(x, ind + 1) for x in v]
        return "[\n" + ",\n".join(items) + "\n" + pad + "]"
    return json.dumps(v, ensure_ascii=False)


def main(argv):
    if "--check" in argv:
        tmp = tempfile.mkdtemp(prefix="c706chk-")
        try:
            build(tmp)
            bad = []
            for name in sorted(os.listdir(tmp)):
                with open(os.path.join(tmp, name), "rb") as f:
                    a = f.read()
                try:
                    with open(os.path.join(HERE, name), "rb") as f:
                        b = f.read()
                except OSError:
                    b = None
                if a != b:
                    bad.append(name)
        finally:
            shutil.rmtree(tmp)
        if bad:
            sys.stderr.write("differ from the generator's output: %s\n" % ", ".join(bad))
            return 1
        return 0
    build(HERE)
    print("wrote", HERE)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
