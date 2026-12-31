#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""Decode and analyse the C706 sensor debug log (c706.diag.sensorlog).

    tools/sensorlog.py FILE...                 summary, gap histogram, gaps > 2.5 s
    tools/sensorlog.py --gap 2.0 FILE...       explain gaps longer than 2 s
    tools/sensorlog.py --dump FILE...          every record as a line of text
    tools/sensorlog.py --dump --from 5100 --to 5130 FILE...   a time window (s)
    tools/sensorlog.py --coast FILE...         an ANT+ power meter's coasts: the
                                               cadence byte it sends while the
                                               crank stands (review finding 22d')

FILE: sensors.slg and its older files (sensors.1.slg .. sensors.3.slg, any
order: they are read oldest first) or a directory holding them (a copy of
c706/logs from `tools/bringup.py pull`, or the files downloaded from the Wi-Fi
web app's Device tab).

What it prints:
  - per sensor (ANT+ device type, BLE connection and value handle): pages,
    page rate, median interval, gaps over 1, 2 and 3 s;
  - nRF UART health over the whole log (frames, CRC errors, dropped bytes,
    expired partial frames, longest time between two reads, event-loop lag),
    GC pauses, records the log itself dropped;
  - for every gap longer than --gap: what happened from 1 s before it to
    0.5 s after it (nRF channel status frames, the ANT manager's decisions,
    pages that arrived but were discarded, UART health, GC, telemetry
    lines) and whether the other sensors and the UART kept going, with a
    one-line reading of where the silence came from.

Times are seconds of device uptime (ticks), and UTC when the log knew it.
"""

import argparse
import os
import struct
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))

from c706.diag import sensorlog as SL  # noqa: E402

try:
    from c706.devices import ant as _ant  # noqa: E402
    LABELS = dict(_ant.LABELS)
    COUNT_KEYS = _ant.COUNT_KEYS
except ImportError:        # pragma: no cover
    LABELS = {}
    COUNT_KEYS = ()

ST_NAMES = {3: "tracking", 4: "lost/closed", 5: "closed"}


class Rec:
    __slots__ = ("t", "seg", "utc", "kind", "v")

    def __init__(self, t, seg, utc, kind, v):
        self.t = t          # ms, device ticks
        self.seg = seg      # 0, 1, ... (a new one after a restart)
        self.utc = utc      # seconds (float) or None
        self.kind = kind
        self.v = v          # tuple, by kind (see decode)


class Decoded:
    def __init__(self):
        self.recs = []
        self.skipped = 0        # bytes skipped to find a SYNC
        self.resyncs = 0
        self.files = 0


def _ordered(paths):
    """Files oldest first: sensors.3.slg .. sensors.slg; directories expanded."""
    out = []
    for p in paths:
        if os.path.isdir(p):
            for n in SL.NAMES:
                q = os.path.join(p, n)
                if os.path.exists(q):
                    out.append(q)
        else:
            out.append(p)

    def age(p):
        b = os.path.basename(p)
        for i, n in enumerate(SL.NAMES):
            if b.endswith(n):
                return -i
        return 0
    return sorted(out, key=age)


def decode_bytes(data, dec=None):
    """Records of one file's bytes (HEADER optional) appended to dec."""
    if dec is None:
        dec = Decoded()
    dec.files += 1
    n = len(data)
    pos = len(SL.HEADER) if data[:4] == SL.HEADER[:4] else 0
    t = None
    base_utc = None
    base_t = None
    seg = dec.recs[-1].seg if dec.recs else 0
    last_t = dec.recs[-1].t if dec.recs else None
    synced = False
    end = n                 # records may not cross this (the end of a chunk cut short)

    def resync(p):
        q = data.find(SL.SYNC_MAGIC, p)
        return n if q < 0 else q

    while pos < n:
        if pos >= end:
            end = n
            synced = False
        k = data[pos]
        if k == SL.K_SYNC:
            if data[pos:pos + 4] != SL.SYNC_MAGIC or pos + 16 > n:
                q = resync(pos + 1)
                dec.skipped += q - pos
                dec.resyncs += 1
                pos = q
                continue
            ticks, utc, clen = struct.unpack_from("<III", data, pos + 4)
            if last_t is not None and ticks < last_t - 5000:
                seg += 1                       # ticks went back: a restart
            t = ticks
            base_t = ticks
            base_utc = utc or None
            synced = True
            if clen:
                ce = pos + clen
                if ce < n and data[ce:ce + 4] != SL.SYNC_MAGIC and data[ce:ce + 4] != SL.HEADER[:4]:
                    # cut short (power cut): it ends where the next chunk begins
                    end = resync(pos + 16)
                    dec.resyncs += 1
            pos += 16
            continue
        if not synced:
            q = resync(pos)
            dec.skipped += q - pos
            pos = q
            continue
        if pos + 3 > end:
            dec.skipped += end - pos
            pos = end
            continue
        dt = data[pos + 1] | (data[pos + 2] << 8)
        body = pos + 3
        v = None
        size = 0
        if k == SL.K_PAGE:
            size = 12
            if pos + size <= n:
                v = (data[body], bytes(data[body + 1:body + 9]))
        elif k == SL.K_STATUS:
            size = 8
            if pos + size <= n:
                v = (data[body], data[body + 1] | (data[body + 2] << 8), data[body + 3], data[body + 4])
        elif k == SL.K_ANT:
            size = 7
            if pos + size <= n:
                v = (data[body], data[body + 1], data[body + 2] | (data[body + 3] << 8))
        elif k == SL.K_BLE:
            if pos + 7 <= n:
                m = data[body + 3]
                size = 7 + m
                if pos + size <= n:
                    v = (data[body], data[body + 1] | (data[body + 2] << 8), bytes(data[body + 4:body + 4 + m]))
        elif k == SL.K_HEALTH:
            size = 3 + 2 * SL.H_FIELDS
            if pos + size <= n:
                v = struct.unpack_from("<%dH" % SL.H_FIELDS, data, body)
        elif k == SL.K_GC:
            size = 5
            if pos + size <= n:
                v = (data[body] | (data[body + 1] << 8),)
        elif k == SL.K_TEXT:
            if pos + 4 <= n:
                m = data[body]
                size = 4 + m
                if pos + size <= n:
                    v = (bytes(data[body + 1:body + 1 + m]).decode("utf-8", "replace"),)
        if v is not None and pos + size > end:
            v = None                           # the record cut in half
        if v is None:
            # unknown kind or a chunk cut short (power cut): find the next SYNC
            q = resync(pos + 1)
            dec.skipped += q - pos
            if end == n:
                dec.resyncs += 1
            synced = False
            pos = q
            continue
        t += dt
        utc = None if base_utc is None else base_utc + (t - base_t) / 1000.0
        dec.recs.append(Rec(t, seg, utc, k, v))
        last_t = t
        pos += size
    return dec


def decode_files(paths):
    dec = Decoded()
    for p in _ordered(paths):
        with open(p, "rb") as f:
            decode_bytes(f.read(), dec)
    return dec


# ---- text -----------------------------------------------------------------------


def label(dt):
    return LABELS.get(dt, "ANT %d" % dt)


def sensor_name(key):
    if key[0] == "ant":
        return "%s (ANT+ %d)" % (label(key[1]), key[1])
    return "BLE h%d vh%d" % (key[1], key[2])


def ev_text(code, dt, arg):
    if code >= SL.EV_COUNT:
        i = code - SL.EV_COUNT
        name = COUNT_KEYS[i] if i < len(COUNT_KEYS) else "count %d" % i
        return "%s: %s (counted)" % (label(dt) if dt else "ANT", name)
    name = SL.EV_NAMES.get(code, "event %d" % code)
    if code == SL.EV_TEL_GAP:
        return "%s accepted %.2f s after the one before" % (SL.TEL_CODES.get(dt, "?"), arg / 1000.0)
    if code == SL.EV_ARB_REJECT:
        return "arbiter refused a %s value; the owner's is %d ms old" % (SL.TEL_CODES.get(dt, "?"), arg)
    who = label(dt) if dt else "ANT"
    if code in (SL.EV_LOST_STATUS, SL.EV_LOST_SILENT):
        return "%s %s, last data %s ms before" % (who, name, "?" if arg == 0xFFFF else arg)
    if code in (SL.EV_ENDED_STATUS, SL.EV_ENDED_DEADLINE):
        return "%s %s, reopen in %d s" % (who, name, arg)
    if code == SL.EV_TX_PAGE:
        return "%s %s %02X %02X" % (who, name, arg >> 8, arg & 255)
    if code == SL.EV_OPEN_Q:
        return "%s %s (fails %d)" % (who, name, arg)
    if code == SL.EV_OPEN_TX:
        return "%s %s (open #%d)" % (who, name, arg)
    if code == SL.EV_SCAN:
        return "scan %s" % ("stop" if arg == 0 else "%d s" % arg)
    if code == SL.EV_PULLED_IN:
        return "%s %s to %d s" % (who, name, arg)
    return "%s %s" % (who, name)


def health_text(v, only_odd=False):
    parts = []
    for i, name in enumerate(SL.H_NAMES):
        x = v[i]
        if only_odd and not _odd(i, x):
            continue
        parts.append("%s %d" % (name, x))
    return ", ".join(parts)


def _odd(i, x):
    """A HEALTH field value worth showing next to a gap."""
    name = SL.H_NAMES[i]
    if name in ("bad_crc", "dropped_bytes", "expired", "handler_errors", "ble_qdrop", "log_dropped"):
        return x > 0
    if name == "max_read_gap_ms":
        return x >= 250
    if name == "loop_lag_ms":
        return x >= 100
    if name == "max_pending":
        return x >= 512
    if name == "ant_txq":
        return x >= 4
    return False


def rec_text(r):
    k, v = r.kind, r.v
    if k == SL.K_PAGE:
        return "page %s %s" % (label(v[0]), v[1].hex(" "))
    if k == SL.K_STATUS:
        return "nRF status %s %d-%d: %d (%s)" % (label(v[0]), v[1], v[2], v[3], ST_NAMES.get(v[3], "?"))
    if k == SL.K_ANT:
        return ev_text(v[0], v[1], v[2])
    if k == SL.K_BLE:
        return "ble h%d vh%d %s" % (v[0], v[1], v[2].hex(" "))
    if k == SL.K_HEALTH:
        return "health " + health_text(v)
    if k == SL.K_GC:
        return "gc.collect %d ms" % v[0]
    if k == SL.K_TEXT:
        return "text " + v[0]
    return "?"


def when(r):
    s = "%10.3f" % (r.t / 1000.0)
    if r.utc is not None:
        import time
        s += " " + time.strftime("%H:%M:%S", time.gmtime(int(r.utc))) + ".%03d" % (int(r.utc * 1000) % 1000)
    return s


# ---- analysis ---------------------------------------------------------------------


def sensor_key(r):
    if r.kind == SL.K_PAGE:
        return ("ant", r.v[0])
    if r.kind == SL.K_BLE:
        return ("ble", r.v[0], r.v[1])
    return None


def analyse(dec, gap_s=2.5):
    """dict: sensors {key: {pages, span_s, rate_hz, median_ms, gaps {1,2,3}}},
    health totals, gc, gaps [ {key, t0, t1, seg, len_ms, context [...],
    others {key: pages}, frames, verdict} ]."""
    recs = dec.recs
    times = {}
    for i, r in enumerate(recs):
        k = sensor_key(r)
        if k is not None:
            times.setdefault(k, []).append(i)
    sensors = {}
    gaps = []
    for key, idx in times.items():
        ivals = []
        g = {1: 0, 2: 0, 3: 0}
        span = 0
        for a, b in zip(idx, idx[1:]):
            ra, rb = recs[a], recs[b]
            if ra.seg != rb.seg:
                continue
            d = rb.t - ra.t
            ivals.append(d)
            span += d
            for s in (1, 2, 3):
                if d > s * 1000:
                    g[s] += 1
            if d > gap_s * 1000:
                gaps.append({"key": key, "i0": a, "i1": b, "t0": ra.t, "t1": rb.t, "seg": ra.seg,
                             "len_ms": d})
        ivals.sort()
        sensors[key] = {"pages": len(idx), "span_s": span / 1000.0,
                        "rate_hz": (len(idx) - 1) / (span / 1000.0) if span else 0.0,
                        "median_ms": ivals[len(ivals) // 2] if ivals else None,
                        "gaps": g, "hist": _hist(ivals)}
    tot = [0] * SL.H_FIELDS
    mx = [0] * SL.H_FIELDS
    gcs = []
    for r in recs:
        if r.kind == SL.K_HEALTH:
            for i in range(SL.H_FIELDS):
                tot[i] += r.v[i]
                if r.v[i] > mx[i]:
                    mx[i] = r.v[i]
        elif r.kind == SL.K_GC:
            gcs.append(r.v[0])
    gaps.sort(key=lambda x: (x["seg"], x["t0"]))
    for g in gaps:
        _explain(recs, g, times)
    return {"sensors": sensors, "health_total": tot, "health_max": mx, "gc": gcs,
            "gaps": gaps, "records": len(recs), "skipped": dec.skipped, "resyncs": dec.resyncs,
            "span_s": _span(recs), "page_ids": _page_ids(recs), "tel_gaps": _tel_gaps(recs, gap_s)}


def _page_ids(recs):
    """{device type: {page number (byte 0, toggle bit off): [count, longest interval ms]}}."""
    out = {}
    last = {}
    for r in recs:
        if r.kind != SL.K_PAGE:
            continue
        dt = r.v[0]
        pg = r.v[1][0] & 0x7F
        d = out.setdefault(dt, {})
        e = d.setdefault(pg, [0, 0])
        e[0] += 1
        k = (dt, pg)
        p = last.get(k)
        if p is not None and p.seg == r.seg and r.t - p.t > e[1]:
            e[1] = r.t - p.t
        last[k] = r
    return out


TEL_TYPE = {1: 11, 2: 11, 3: 120}       # channel code -> the ANT+ type that usually feeds it


def _tel_gaps(recs, gap_s):
    """Arbiter telemetry gaps (EV_TEL_GAP) of gap_s or more: [{t, seg, chan, len_ms,
    pages (of the channel's usual ANT+ type in the window), refused}]."""
    out = []
    for i, r in enumerate(recs):
        if r.kind != SL.K_ANT or r.v[0] != SL.EV_TEL_GAP or r.v[2] < gap_s * 1000:
            continue
        t0 = r.t - r.v[2]
        typ = TEL_TYPE.get(r.v[1])
        pages = 0
        refused = 0
        j = i - 1
        while j >= 0 and recs[j].seg == r.seg and recs[j].t > t0:
            x = recs[j]
            if x.kind == SL.K_PAGE and x.v[0] == typ and x.t < r.t:
                pages += 1                     # (not the page that ended the gap)
            elif x.kind == SL.K_ANT and x.v[0] == SL.EV_ARB_REJECT and x.v[1] == r.v[1]:
                refused += 1
            j -= 1
        out.append({"i": i, "t": r.t, "seg": r.seg, "chan": SL.TEL_CODES.get(r.v[1], "?"),
                    "len_ms": r.v[2], "pages": pages, "refused": refused})
    return out


def _span(recs):
    if not recs:
        return 0.0
    tot = 0
    first = recs[0]
    prev = recs[0]
    for r in recs[1:]:
        if r.seg != prev.seg:
            tot += prev.t - first.t
            first = r
        prev = r
    tot += prev.t - first.t
    return tot / 1000.0


HIST_EDGES = (1000, 2000, 3000, 4000, 5000, 10000)


def _hist(ivals):
    """Counts of intervals in (1-2, 2-3, 3-4, 4-5, 5-10, >10 s]."""
    out = [0] * len(HIST_EDGES)
    for d in ivals:
        for j in range(len(HIST_EDGES) - 1, -1, -1):
            if d > HIST_EDGES[j]:
                out[j] += 1
                break
    return out


def _explain(recs, g, times):
    key = g["key"]
    t0, t1, seg = g["t0"], g["t1"], g["seg"]
    lo, hi = t0 - 1000, t1 + 500
    ctx = []
    others = {}
    frames = 0
    health = []
    dropped_here = 0
    my_status = []
    my_events = []
    # scan from a little before the gap's first page
    i = g["i0"]
    while i > 0 and recs[i - 1].seg == seg and recs[i - 1].t >= lo:
        i -= 1
    while i < len(recs) and recs[i].seg == seg and recs[i].t <= hi:
        r = recs[i]
        k = sensor_key(r)
        if k is not None:
            if k != key and t0 < r.t < t1:
                others[k] = others.get(k, 0) + 1
        elif r.kind == SL.K_HEALTH:
            health.append(r)
            if t0 < r.t <= t1 + 1000:
                frames += r.v[0]
            if any(_odd(j, r.v[j]) for j in range(SL.H_FIELDS)):
                ctx.append(r)
        else:
            ctx.append(r)
            if key[0] == "ant":
                if r.kind == SL.K_STATUS and r.v[0] == key[1]:
                    my_status.append(r)
                elif r.kind == SL.K_ANT and r.v[1] == key[1]:
                    my_events.append(r)
                    if r.v[0] >= SL.EV_COUNT and COUNT_KEYS[r.v[0] - SL.EV_COUNT] in (
                            "stale_pages", "early", "stray"):
                        dropped_here += 1
        i += 1
    g["context"] = ctx
    g["others"] = others
    g["frames"] = frames
    g["slots"] = _slot_offsets(recs, g, times)
    g["verdict"] = _verdict(g, key, others, frames, ctx, my_status, my_events, dropped_here, times)


def _slot_offsets(recs, g, times):
    """{other sensor: median ms between this sensor's expected page times
    during the gap (last page + k * its median interval) and the nearest page
    of the other sensor}. Pages of another channel that keep landing on this
    channel's slots point at the two channels' radio windows colliding."""
    key = g["key"]
    idx = times[key]
    ivals = sorted(recs[b].t - recs[a].t for a, b in zip(idx, idx[1:])
                   if recs[a].seg == recs[b].seg)
    if not ivals:
        return {}
    per = ivals[len(ivals) // 2]
    if per <= 0:
        return {}
    slots = []
    t = g["t0"] + per
    while t < g["t1"] - per // 2:
        slots.append(t)
        t += per
    out = {}
    if not slots:
        return out
    for k, ix in times.items():
        if k == key:
            continue
        ts = [recs[i].t for i in ix if recs[i].seg == g["seg"] and g["t0"] < recs[i].t < g["t1"]]
        if not ts:
            continue
        offs = sorted(min(abs(x - s) for x in ts) for s in slots)
        out[k] = offs[len(offs) // 2]
    return out


def _verdict(g, key, others, frames, ctx, my_status, my_events, dropped, times):
    notes = []
    odd = {}
    for r in ctx:
        if r.kind == SL.K_HEALTH:
            for j in range(SL.H_FIELDS):
                if _odd(j, r.v[j]):
                    name = SL.H_NAMES[j]
                    odd[name] = max(odd.get(name, 0), r.v[j])
    gcs = [r.v[0] for r in ctx if r.kind == SL.K_GC]
    other_ant = [k for k in times if k != key and k[0] == "ant"]
    alive = [k for k in other_ant if others.get(k)]
    if dropped:
        notes.append("%d pages of it arrived and were discarded by the ANT manager" % dropped)
    if odd.get("bad_crc") or odd.get("dropped_bytes") or odd.get("expired"):
        notes.append("UART errors near the gap (%s)" % ", ".join(
            "%s %d" % (k, odd[k]) for k in ("bad_crc", "dropped_bytes", "expired") if odd.get(k)))
    stall = max(odd.get("max_read_gap_ms", 0), odd.get("loop_lag_ms", 0))
    if stall >= 1000:
        notes.append("the ESP32 event loop stalled for up to %d ms" % stall)
    if gcs and max(gcs) >= 200:
        notes.append("gc.collect took %d ms" % max(gcs))
    if odd.get("log_dropped"):
        notes.append("the log itself dropped records (buffer full): the gap may be the log's")
    sts = ["%d" % r.v[3] for r in my_status]
    evs = [SL.EV_NAMES.get(r.v[0], "") for r in my_events if r.v[0] < SL.EV_COUNT]
    if sts:
        notes.append("nRF status %s for this channel" % "/".join(sts))
    if evs:
        notes.append("ANT manager: " + ", ".join(e for e in evs if e))
    opens = [r for r in ctx if r.kind == SL.K_ANT and r.v[0] in (SL.EV_OPEN_TX, SL.EV_SCAN)
             and r.v[1] != (key[1] if key[0] == "ant" else -1)]
    if opens:
        notes.append("other channel opens / scans near it: " + ", ".join(
            ev_text(r.v[0], r.v[1], r.v[2]) for r in opens))
    if frames == 0:
        where = "nothing at all came from the nRF (UART silent)"
    elif other_ant and not alive:
        where = "the other ANT+ sensors stopped too: the nRF / its radio, or the frames, not one sensor"
    elif alive or frames:
        where = "UART frames kept coming%s: this channel's pages stopped at the nRF or on air" % (
            " and other ANT+ sensors kept arriving" if alive else "")
    else:
        where = "?"
    if dropped:
        where = "pages arrived but were discarded on our side (ant.py)"
    return where + ("; " + "; ".join(notes) if notes else "")


# ---- output ---------------------------------------------------------------------


def report(dec, res, out=print, gap_s=2.5, max_gaps=200):
    out("records %d over %.0f s (%.2f h), %d file(s)%s"
        % (res["records"], res["span_s"], res["span_s"] / 3600.0, dec.files,
           ", %d bytes skipped in %d resyncs" % (dec.skipped, dec.resyncs) if dec.skipped else ""))
    out("")
    out("%-28s %7s %7s %8s %6s %6s %6s   intervals 1-2/2-3/3-4/4-5/5-10/>10 s"
        % ("sensor", "pages", "Hz", "median", ">1s", ">2s", ">3s"))
    for key in sorted(res["sensors"], key=lambda k: (k[0], k[1:])):
        s = res["sensors"][key]
        out("%-28s %7d %7.2f %6s ms %6d %6d %6d   %s"
            % (sensor_name(key), s["pages"], s["rate_hz"],
               "-" if s["median_ms"] is None else s["median_ms"],
               s["gaps"][1], s["gaps"][2], s["gaps"][3], "/".join(str(x) for x in s["hist"])))
    out("")
    tot, mx = res["health_total"], res["health_max"]
    out("UART / app health: frames %d, bad CRC %d, dropped bytes %d, expired partial frames %d, "
        "handler errors %d; longest read gap %d ms, largest backlog %d B, event-loop lag max %d ms; "
        "BLE notifications %d, BLE queue drops %d; log records dropped %d"
        % (tot[0], tot[1], tot[2], tot[3], tot[4], mx[8], mx[7], mx[9], tot[10], tot[11], tot[12]))
    for dt in sorted(res["page_ids"]):
        ids = res["page_ids"][dt]
        out("pages of %s by number (count, longest interval): %s" % (label(dt), ", ".join(
            "%02X %d %.1f s" % (pg, ids[pg][0], ids[pg][1] / 1000.0) for pg in sorted(ids))))
    tg = res["tel_gaps"]
    if tg:
        out("")
        out("%d telemetry gaps of %.1f s or more (a value accepted that long after the one before):"
            % (len(tg), gap_s))
        for g in tg[:max_gaps]:
            why = ("no pages of its sensor in between" if not g["pages"] else
                   "%d pages of its sensor arrived in between%s" % (
                       g["pages"], ", the arbiter refused %d values" % g["refused"] if g["refused"]
                       else ", none of them gave a value"))
            out("   %s %s %.2f s: %s" % (when(dec.recs[g["i"]]).strip(), g["chan"], g["len_ms"] / 1000.0, why))
    out("")
    gcs = res["gc"]
    if gcs:
        out("gc.collect: %d runs, longest %d ms, mean %.1f ms" % (len(gcs), max(gcs), sum(gcs) / len(gcs)))
    out("")
    gaps = res["gaps"]
    out("%d gaps longer than %.1f s" % (len(gaps), gap_s))
    for g in gaps[:max_gaps]:
        out("")
        r0 = dec.recs[g["i0"]]
        out("== %s: %.2f s without pages, from %s" % (sensor_name(g["key"]), g["len_ms"] / 1000.0, when(r0).strip()))
        out("   " + g["verdict"])
        if g["others"]:
            out("   other sensors during the gap: " + ", ".join(
                "%s %d" % (sensor_name(k), n) for k, n in sorted(g["others"].items())))
        else:
            out("   no other sensor's pages during the gap")
        out("   UART frames during the gap: %d" % g["frames"])
        if g.get("slots"):
            out("   other pages vs this channel's expected slots (median ms): " + ", ".join(
                "%s %d" % (sensor_name(k), v) for k, v in sorted(g["slots"].items())))
        for r in g["context"]:
            mark = "  " if r.t < g["t0"] else ("> " if r.t <= g["t1"] else "  ")
            txt = rec_text(r) if r.kind != SL.K_HEALTH else "health " + health_text(r.v, True)
            out("   %s%+7.3f %s" % (mark, (r.t - g["t0"]) / 1000.0, txt))
    if len(gaps) > max_gaps:
        out("")
        out("(%d more gaps not shown; --max-gaps)" % (len(gaps) - max_gaps))


COAST_PAGES = (0x10, 0x11, 0x12)


def coasts(dec, min_s=3.0):
    """Coasts of an ANT+ power meter (device type 11), per page number 0x10,
    0x11 and 0x12: runs of pages whose event count did not move, or (0x10)
    whose instantaneous power was 0, for min_s or longer. Each: {"page",
    "i0", "t0", "len_ms", "pages", "moved" (the event count moved during it),
    "cad" (cadence bytes in order), "late" (cadence bytes after its first
    3 s, 0xFF left out)}. Review finding 22d': does a meter that stops
    pedalling go on sending its last cadence?"""
    found = []
    state = {}          # page number -> [last event count, segment, run or None]

    def close(run):
        if run is not None and run["len_ms"] >= min_s * 1000:
            found.append(run)

    for i, r in enumerate(dec.recs):
        if r.kind != SL.K_PAGE or r.v[0] != 11:
            continue
        p = r.v[1]
        pg = p[0]
        if pg not in COAST_PAGES:
            continue
        st = state.get(pg)
        if st is not None and st[1] != r.seg:
            close(st[2])
            st = None
        if st is None:
            st = state[pg] = [p[1], r.seg, None]
            continue
        moved = p[1] != st[0]
        still = not moved or (pg == 0x10 and (p[6] | (p[7] << 8)) == 0)
        run = st[2]
        if still:
            if run is None:
                run = st[2] = {"page": pg, "i0": i, "t0": r.t, "len_ms": 0, "pages": 0,
                               "moved": False, "cad": [], "late": []}
            run["len_ms"] = r.t - run["t0"]
            run["pages"] += 1
            run["moved"] = run["moved"] or moved
            run["cad"].append(p[3])
            if run["len_ms"] >= 3000 and p[3] != 0xFF:
                run["late"].append(p[3])
        else:
            close(run)
            st[2] = None
        st[0] = p[1]
    for pg in state:
        close(state[pg][2])
    found.sort(key=lambda x: x["t0"])
    return found


def coast_text(c):
    vals = {}
    for v in c["cad"]:
        vals[v] = vals.get(v, 0) + 1
    seen = ", ".join("%s x%d" % ("FF" if v == 0xFF else str(v), vals[v]) for v in sorted(vals))
    late = [v for v in c["late"] if v]
    if not c["late"]:
        reading = "no cadence byte after 3 s (all FF)"
    elif not late:
        reading = "the cadence byte is 0 after 3 s: the meter zeroes it itself"
    else:
        reading = "the cadence byte is still %d after 3 s without pedalling (22d': the decoder " \
                  "repeats it)" % late[-1]
    return "page %02X, %.1f s, %d pages, event count %s; cadence bytes %s; %s" % (
        c["page"], c["len_ms"] / 1000.0, c["pages"], "moving" if c["moved"] else "still",
        seen, reading)


def dump(dec, out=print, t_from=None, t_to=None):
    for r in dec.recs:
        s = r.t / 1000.0
        if t_from is not None and s < t_from:
            continue
        if t_to is not None and s > t_to:
            continue
        out("%s %d %s" % (when(r), r.seg, rec_text(r)))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("files", nargs="+")
    ap.add_argument("--gap", type=float, default=2.5, help="explain gaps longer than this (s)")
    ap.add_argument("--max-gaps", type=int, default=200)
    ap.add_argument("--dump", action="store_true", help="print every record")
    ap.add_argument("--from", dest="t_from", type=float, default=None, help="dump from (uptime s)")
    ap.add_argument("--to", dest="t_to", type=float, default=None, help="dump to (uptime s)")
    ap.add_argument("--coast", action="store_true",
                    help="list an ANT+ power meter's coasts and the cadence it sent in them")
    a = ap.parse_args(argv)
    dec = decode_files(a.files)
    if a.coast:
        cs = coasts(dec)
        print("%d coasts of 3 s or more (ANT+ power pages 10, 11, 12)" % len(cs))
        for c in cs:
            print("   %s %s" % (when(dec.recs[c["i0"]]).strip(), coast_text(c)))
        return 0
    if a.dump:
        dump(dec, t_from=a.t_from, t_to=a.t_to)
        return 0
    res = analyse(dec, a.gap)
    report(dec, res, gap_s=a.gap, max_gaps=a.max_gaps)
    return 0


if __name__ == "__main__":
    sys.exit(main())
