# SPDX-License-Identifier: GPL-3.0-or-later
"""Real-ride replay, part 4: checks on a replay's result and its FIT files.

decode(path) reads a FIT file with fitdecode (CRC checked) into session,
laps, records and events. check(result, expect) returns a list of
(name, ok, measured, expected, tolerance text) rows:

  - the app did not crash, no app task died, no listener / recorder error
    (unless the faults make one expected: expect["recorder_error_ok"]);
  - the ride files: the expected number of .fit files, no .fit.part left;
  - every file decodes; record timestamps never go backwards and do not
    repeat; laps add up to the session (distance, timer time);
  - session totals against the reference (expect: the source summary,
    Strava's where there is one, else sim.replay.reference()), each with its
    tolerance (TOL below, chosen from what a correct device must meet given
    the differences in method: Strava's own moving-time and elevation
    algorithms, 1 Hz sampling of the tape by the device);
  - memory: the gc object count does not grow over the ride (after the
    first hour) by more than MEM_GROWTH objects;
  - FIT size per hour of elapsed time.
"""

import datetime

# name: (relative tolerance, absolute tolerance); a value passes when it is
# within either
TOL = {
    "elapsed_s": (0.005, 30.0),
    "timer_vs_moving_s": (0.04, 120.0),
    "distance_m": (0.02, 50.0),
    "ascent_m": (0.15, 30.0),
    "hr_avg": (0.0, 2.0),
    "hr_max": (0.0, 2.0),
    "power_avg": (0.05, 5.0),
    # a one-sample spike in a 1 Hz source is smeared by the 4 Hz ANT+ pages
    # and the 1 Hz ride tick (their phase decides how much of it is seen)
    "power_max": (0.20, 30.0),
    "np": (0.04, 5.0),
    "cadence_avg": (0.0, 3.0),
    "calories": (0.15, 50.0),
    "speed_max": (0.05, 0.5),
}
MEM_GROWTH = 3000            # gc objects, first hour to the end of the ride
FIT_EPOCH = 631065600


def _ts(v):
    if isinstance(v, datetime.datetime):
        if v.tzinfo is None:
            v = v.replace(tzinfo=datetime.timezone.utc)
        return v.timestamp()
    return None if v is None else float(v) + FIT_EPOCH


def decode(path):
    import fitdecode
    out = {"path": path, "session": None, "laps": [], "records": [], "events": [],
           "devices": 0, "size": 0}
    with open(path, "rb") as f:
        out["size"] = len(f.read())
    with fitdecode.FitReader(path, check_crc=fitdecode.CrcCheck.RAISE) as fr:
        for fr_ in fr:
            if not isinstance(fr_, fitdecode.FitDataMessage):
                continue
            vals = {}
            for fld in fr_.fields:
                vals[fld.name] = fld.value
            if fr_.name == "session":
                out["session"] = vals
            elif fr_.name == "lap":
                out["laps"].append(vals)
            elif fr_.name == "record":
                out["records"].append((_ts(vals.get("timestamp")), vals.get("distance"),
                                       vals.get("heart_rate"), vals.get("power"),
                                       vals.get("position_lat") is not None))
            elif fr_.name == "event":
                out["events"].append((_ts(vals.get("timestamp")), vals.get("event"),
                                      vals.get("event_type")))
            elif fr_.name == "device_info":
                out["devices"] += 1
    return out


def _within(v, ref, tol):
    rel, ab = tol
    if v is None or ref is None:
        return False
    d = abs(v - ref)
    return d <= ab or (ref and d <= rel * abs(ref))


def _tol_text(tol):
    rel, ab = tol
    parts = []
    if rel:
        parts.append("%g %%" % (rel * 100))
    if ab:
        parts.append("%g" % ab)
    return " or ".join(parts)


def session_figures(fits):
    """Totals over one or more decoded files (a power cut splits a ride)."""
    tot = {"elapsed_s": 0.0, "timer_s": 0.0, "distance_m": 0.0, "ascent_m": 0.0, "calories": 0.0,
           "hr_max": None, "power_max": None, "speed_max": None}
    w_hr = w_pw = w_cad = w_np = 0.0
    s_hr = s_pw = s_cad = s_np4 = 0.0
    for d in fits:
        s = d["session"] or {}
        t = float(s.get("total_timer_time") or 0.0)
        tot["elapsed_s"] += float(s.get("total_elapsed_time") or 0.0)
        tot["timer_s"] += t
        tot["distance_m"] += float(s.get("total_distance") or 0.0)
        tot["ascent_m"] += float(s.get("total_ascent") or 0.0)
        tot["calories"] += float(s.get("total_calories") or 0.0)
        for k, name in (("hr_max", "max_heart_rate"), ("power_max", "max_power"),
                        ("speed_max", "enhanced_max_speed")):
            v = s.get(name)
            if v is None and name == "enhanced_max_speed":
                v = s.get("max_speed")
            if v is not None and (tot[k] is None or v > tot[k]):
                tot[k] = float(v)
        if s.get("avg_heart_rate") is not None:
            s_hr += s["avg_heart_rate"] * t
            w_hr += t
        if s.get("avg_power") is not None:
            s_pw += s["avg_power"] * t
            w_pw += t
        if s.get("avg_cadence") is not None:
            s_cad += s["avg_cadence"] * t
            w_cad += t
        if s.get("normalized_power") is not None:
            s_np4 += float(s["normalized_power"]) ** 4 * t
            w_np += t
    tot["hr_avg"] = s_hr / w_hr if w_hr else None
    tot["power_avg"] = s_pw / w_pw if w_pw else None
    tot["cadence_avg"] = s_cad / w_cad if w_cad else None
    tot["np"] = (s_np4 / w_np) ** 0.25 if w_np else None
    return tot


def check(res, expect):
    """-> (rows, figures). expect: reference figures plus options:
    n_files (default 1 + power cuts), recorder_error_ok, check_totals (default True)."""
    rows = []

    def row(name, ok, measured=None, expected=None, tol=""):
        rows.append((name, bool(ok), measured, expected, tol))

    row("app did not crash", res.get("app_error") is None, (res.get("app_error") or "")[-300:])
    row("no app task died", not res.get("task_errors"),
        [e["task"] + ": " + e["error"] for e in res.get("task_errors", [])])
    row("no app task restarted", not res.get("task_restarts"), res.get("task_restarts"))
    row("no loop errors", not res.get("loop_errors"), res.get("loop_errors"))
    row("no ride listener error", res.get("listener_error") is None, res.get("listener_error"))
    if not expect.get("recorder_error_ok"):
        row("no recorder error", res.get("recorder_error") is None, res.get("recorder_error"))
    row("ride started", bool(res.get("ride_started_at")), res.get("ride_started_at"))
    if expect.get("saved_by_keys", True):
        row("ride saved with the keys", res.get("saved_by_keys") is True, res.get("saved_by_keys"))
    n_files = expect.get("n_files", 1 + len(res.get("powercuts") or []))
    fits = res.get("fit_files") or []
    row("ride files", len(fits) == n_files, len(fits), n_files)
    row("no .fit.part left", not res.get("parts_left"), res.get("parts_left"))
    decoded = []
    for p in fits:
        try:
            decoded.append(decode(p))
        except Exception as e:  # noqa: BLE001 - reported as a failed check
            row("decodes: %s" % p.rsplit("/", 1)[-1], False, repr(e))
    row("all files decode (CRC checked)", len(decoded) == len(fits), len(decoded), len(fits))
    figs = {}
    if not decoded:
        return rows, figs
    back = dup = 0
    recs = 0
    size = 0
    for d in decoded:
        last = None
        for r in d["records"]:
            recs += 1
            if last is not None and r[0] is not None:
                if r[0] < last:
                    back += 1
                elif r[0] == last:
                    dup += 1
            if r[0] is not None:
                last = r[0]
        size += d["size"]
        if d["session"] is None:
            row("session in %s" % d["path"].rsplit("/", 1)[-1], False)
            continue
        s = d["session"]
        ld = sum(float(x.get("total_distance") or 0.0) for x in d["laps"])
        lt = sum(float(x.get("total_timer_time") or 0.0) for x in d["laps"])
        row("laps add up: distance", abs(ld - float(s.get("total_distance") or 0)) <= 1.0,
            round(ld, 1), s.get("total_distance"), "1 m")
        row("laps add up: timer", abs(lt - float(s.get("total_timer_time") or 0)) <= 1.0,
            round(lt, 1), s.get("total_timer_time"), "1 s")
        row("laps in session = lap messages", s.get("num_laps") == len(d["laps"]),
            len(d["laps"]), s.get("num_laps"))
    row("record timestamps never go back", back == 0, back, 0)
    row("record timestamps do not repeat", dup <= expect.get("dup_ok", 0), dup,
        expect.get("dup_ok", 0))
    tot = session_figures(decoded)
    figs = dict(tot)
    figs["records"] = recs
    figs["fit_bytes"] = size
    figs["laps"] = sum(len(d["laps"]) for d in decoded)
    figs["gear_events"] = sum(1 for d in decoded for e in d["events"]
                              if e[1] in ("rear_gear_change", "front_gear_change"))
    figs["device_infos"] = sum(d["devices"] for d in decoded)
    if tot["elapsed_s"]:
        figs["fit_bytes_per_h"] = size * 3600.0 / tot["elapsed_s"]
    row("records = timer seconds", abs(recs - tot["timer_s"]) <= max(3, 0.002 * tot["timer_s"]),
        recs, round(tot["timer_s"]), "0.2 %")
    if expect.get("gears"):
        row("AXS gear changes recorded", figs["gear_events"] > 0, figs["gear_events"])
    if expect.get("laps") is not None:
        # a power cut ends a lap in the recovered file
        want = expect["laps"] + len(res.get("powercuts") or [])
        row("lap count", figs["laps"] == want, figs["laps"], want)
    if expect.get("check_totals", True):
        pairs = (("elapsed_s", "elapsed_s", "elapsed_s"), ("timer_s", "moving_s", "timer_vs_moving_s"),
                 ("distance_m", "distance_m", "distance_m"), ("ascent_m", "ascent_m", "ascent_m"),
                 ("hr_avg", "hr_avg", "hr_avg"), ("hr_max", "hr_max", "hr_max"),
                 ("power_avg", "power_avg", "power_avg"), ("power_max", "power_max", "power_max"),
                 ("np", "np", "np"), ("cadence_avg", "cadence_avg", "cadence_avg"),
                 ("calories", "calories", "calories"), ("speed_max", "speed_max", "speed_max"))
        tols = dict(TOL)
        tols.update(expect.get("tol") or {})
        for mine, ref, tk in pairs:
            rv = expect.get(ref)
            if rv is None:
                continue
            if mine == "elapsed_s" and res.get("powercuts"):
                # the time from the last message before a cut to the new
                # ride's start is in no file (a pause before the cut too)
                continue
            v = tot.get(mine)
            row("total %s" % mine, _within(v, rv, tols[tk]),
                None if v is None else round(v, 1), round(rv, 1), _tol_text(tols[tk]))
    mem = [m for m in res.get("mem") or [] if m["t"] >= 3600]
    if len(mem) >= 2:
        g = mem[-1]["objects"] - mem[0]["objects"]
        figs["objects_growth"] = g
        row("gc objects bounded (1 h to end)", g <= expect.get("mem_growth", MEM_GROWTH), g,
            "<= %d" % expect.get("mem_growth", MEM_GROWTH))
        if "traced_c706" in mem[0]:
            gt = mem[-1]["traced_c706"] - mem[0]["traced_c706"]
            figs["traced_c706_growth"] = gt
            row("c706 allocations bounded (tracemalloc)", gt <= 256 * 1024, gt, "<= 256 KB")
    return rows, figs


def failed(rows):
    return [r for r in rows if not r[1]]


def format_rows(rows):
    out = []
    for name, ok, m, e, tol in rows:
        s = "%s %s" % ("ok  " if ok else "FAIL", name)
        if m is not None or e is not None:
            s += ": %s" % (m,)
            if e is not None:
                s += " (expected %s%s)" % (e, (" +- " + tol) if tol else "")
        out.append(s)
    return "\n".join(out)
