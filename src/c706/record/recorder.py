# SPDX-License-Identifier: GPL-3.0-or-later
"""Ride recorder: a FIT activity file per ride, written as the ride goes.

Recorder(tel, ride, root) listens to the Ride's events:
  start            opens <root>/c706/rides/YYYYMMDD-HHMMSS.fit.part (local
                   time) and writes file_id, file_creator, device_info,
                   zones_target, sport, device_info per connected sensor
                   (`devices`), event timer start
  tick             one record per running second: time, position, distance,
                   altitude, speed, HR, cadence, power, temperature, grade,
                   power balance; with an e-bike's values in telemetry also
                   its range, battery, assist level and motor share (the
                   record layout RECORD_E, local message L_RECORD_E)
  type             the ride's type changed (ride.types: a sensor or the
                   rider set it after the start): the sport message at the
                   file's head is changed in place and the laps and the
                   session written from then on carry the new type
  pause/autopause  event timer stop_all;  resume/autoresume: event timer start
  lap              lap message (manual, distance or session end)
  stop             device_info per connected sensor again (end batteries),
                   session and activity, CRC, header; renamed to .fit
gear_change(front, rear, front_changed, rear_changed) (AntManager shift
handler, wired by the app) writes event 42 front_gear_change / 43
rear_gear_change markers, gear numbers and teeth in the event data.
`devices` is fn() -> [dict] (c706.sensors.manager.SensorManager.fit_devices).
`position` is fn() -> (lat_e7, lon_e7), the fix as integers (App.position_e7):
records take their position from it, exact to a semicircle.
Messages are buffered in RAM and appended to the file with an fsync every
`sync_s` recorded seconds and at every event, so a crash or power cut loses
at most that many seconds. A failed append (eMMC full, I/O error) keeps the
messages in RAM and is retried at the next sync, up to MAX_PENDING bytes;
`error`, `write_errors`, `lost` (the ride goes on without a file) and
`stalled` (STALL_N messages in a row could not be built) tell the UI.
recover(root) (called at boot) finishes any
.fit.part it finds: it keeps every complete message, adds the missing lap,
session and activity from the records, and renames it to .fit.

The end of a ride leaves a SaveResult in `result` (decision
261230-121500-120): "complete" only when the finished file was read back
from storage (fit.check: header, CRC, every message) and holds one record
for every second the ride recorded; "partial" when a file is kept that
holds less (records, or a lap or event that could not be written), or that
is not finished (it stays a .part for the repair at the next start); "failed" when nothing is kept; "discarded" after discard()
(the rider's choice: the file, its checkpoint and any earlier part of the
ride are removed). A partial file carries a save note (fit.MESG_SAVE_NOTE)
before its session, so the history and the link can tell.

Message layout follows c606-oss main/tracklog.c (GPL-3.0-or-later, c606-oss
authors): manufacturer 255 (development), sport cycling, invalid values for
missing data. Not written (yet): user_profile, bike_profile, course.

Ride type (c706.telemetry.ridetype, decision 261230-182000-160): the sport
message, every lap and the session carry the FIT sport / sub_sport of the
ride's type, and the sport message's name its label. The type is in every
checkpoint, so a ride cut off by a power loss is finished with the type it
had. An indoor ride's records carry no position. To change the type of a
finished ride: c706.record.retype.
"""

import struct

from c706 import compat
from c706 import VERSION_INT
from c706.record import fit
from c706.record.fit import (Mesg, ENUM, UINT8, UINT16, UINT32, SINT8, SINT16, SINT32,
                             STRING, UINT8Z, UINT16Z, UINT32Z)
from c706.telemetry import ridetype, zones
from c706.telemetry.ride import Acc, LAP_MANUAL, LAP_DISTANCE, LAP_END

RIDES_DIR = "c706/rides"
PART = ".part"
MAX_PENDING = 65536         # bytes of messages kept in RAM while writes fail (~30 min)
CK = ".ckpt"                # checkpoint sidecar: <name>.fit.ckpt (ck_path)
NEW = ".new"                # the corrected copy while a clock correction is written (apply_shift)
MRG = ".mrg"                # <id>.fit.mrg: a merged ride until it has been read back (c706.record.merge)
BAD = ".bad"                # <name>.fit.bad: a .part the repair could not read whole, kept (bad_path)
BAD_KEEP = 4096             # ... when it is larger than this (a smaller one holds no ride)
TAIL_MAX = 131072           # bytes after the checkpoint the repair reads in one piece; more: full repair
HEAD_READ = 512             # bytes at the start that hold the head's messages (the sport message)
CK_SLOT = 4096              # bytes per checkpoint slot (two slots)
CK_MAGIC = b"C7CK"
CLOCK_SLACK_MS = 2500       # the file timeline follows the clock within this
STALL_N = 5                 # failed messages in a row before `stalled` (the "Not recording" alert)
REOPEN_S = 30               # without a file, try to open one this often (s ridden)
SYNC_S = 10                 # recorded seconds between syncs: what a power cut can lose
POS_SLACK_E7 = 2000         # 1e-7 degrees (22 m) between `position` and the lat / lon channels
CHARGE_SYNC_S = 2           # the same while the unit runs from a charger start (nRF state 3),
                            # where pulling the cable may cut power at once (App.charge_started)

# the recording device (file_id and the creator's device_info): manufacturer
# 255 (development), not Magene's 107, because this is not Magene's firmware;
# the product name says it is the MP OSS firmware on a C706 (decision
# 270101-120500-204). Strava names devices from its own table of registered
# manufacturer / product ids, so it shows none for these files.
MANUFACTURER = 255          # development
PRODUCT = 706
PRODUCT_NAME = "C706 MP OSS"
HW_VERSION = 1

# profile enums
FILE_ACTIVITY = 4
EVENT_TIMER = 0
EVENT_LAP = 9
EVENT_SESSION = 8
EVENT_ACTIVITY = 26
EVT_START = 0
EVT_STOP = 1
EVT_STOP_ALL = 4
SPORT_CYCLING = 2
SUB_SPORT_GENERIC = 0
LAP_TRIGGERS = {LAP_MANUAL: 0, LAP_DISTANCE: 2, LAP_END: 7}
SOURCE_LOCAL = 5
_GENERIC = (SPORT_CYCLING, SUB_SPORT_GENERIC)
HR_CALC = {"max": 1, "lthr": 3}
PWR_CALC_FTP = 1
NO_UTC_BASE = 946684800      # 2000-01-01, used when the clock is unknown
EVENT_FRONT_GEAR = 42
EVENT_REAR_GEAR = 43
EVT_MARKER = 3
SOURCE_ANTPLUS = 1
SOURCE_BLE = 3
ANT_NETWORK_ANTPLUS = 1
# FIT ble_device_type per sensor kind (c706.sensors)
BLE_DEVICE_TYPES = {"hr": 1, "power": 2, "csc": 3, "speed": 4, "cadence": 5}
# FIT manufacturer ids for the names BLE device information gives (lowercase
# prefix match, longest first where one name starts another)
FIT_MANUFACTURERS = (("wahoo", 32), ("garmin", 1), ("quarq", 7), ("sram", 268), ("srm", 6),
                     ("saris", 9), ("shimano", 41), ("pioneer", 48), ("4iiii", 51),
                     ("rotor", 60), ("stages", 69), ("elite", 86), ("tacx", 89),
                     ("magene", 107), ("igpsport", 115), ("polar", 123), ("coospo", 135),
                     ("favero", 263), ("bryton", 267))

FILE_ID = Mesg(0, ((0, 1, ENUM), (1, 2, UINT16), (2, 2, UINT16), (3, 4, UINT32Z),
                   (4, 4, UINT32), (8, 16, STRING)))
FILE_CREATOR = Mesg(49, ((0, 2, UINT16), (1, 1, UINT8)))
DEVICE_INFO = Mesg(23, ((253, 4, UINT32), (0, 1, UINT8), (2, 2, UINT16), (3, 4, UINT32Z),
                        (4, 2, UINT16), (5, 2, UINT16), (6, 1, UINT8), (25, 1, ENUM),
                        (27, 16, STRING)))
ZONES_TARGET = Mesg(7, ((1, 1, UINT8), (2, 1, UINT8), (3, 2, UINT16), (5, 1, ENUM), (7, 1, ENUM)))
SPORT = Mesg(12, ((0, 1, ENUM), (1, 1, ENUM), (3, 16, STRING)))
EVENT = Mesg(21, ((253, 4, UINT32), (0, 1, ENUM), (1, 1, ENUM), (3, 4, UINT32), (4, 1, UINT8)))
RECORD = Mesg(20, ((253, 4, UINT32), (0, 4, SINT32), (1, 4, SINT32), (5, 4, UINT32),
                   (2, 2, UINT16), (6, 2, UINT16), (3, 1, UINT8), (4, 1, UINT8),
                   (7, 2, UINT16), (13, 1, SINT8), (9, 2, SINT16), (30, 1, UINT8)))
# a record with an e-bike's values after the same fields: 117 ebike_travel_range
# (km), 118 ebike_battery_level (%), 119 ebike_assist_mode (the bike's level
# number), 120 ebike_assist_level_percent (%). Field numbers, types and units
# from the FIT profile (fitdecode 0.11.0, SDK 21.171). Used only for seconds
# that have such a value, so other rides keep the shorter record.
RECORD_E = Mesg(20, RECORD.fields + ((117, 2, UINT16), (118, 1, UINT8), (119, 1, UINT8),
                                     (120, 1, UINT8)))
_NHZ = zones.HR_ZONES + 1
_NPZ = zones.POWER_ZONES + 1
LAP = Mesg(19, (
    (253, 4, UINT32), (254, 2, UINT16), (0, 1, ENUM), (1, 1, ENUM), (2, 4, UINT32),
    (3, 4, SINT32), (4, 4, SINT32), (5, 4, SINT32), (6, 4, SINT32),
    (7, 4, UINT32), (8, 4, UINT32), (9, 4, UINT32), (11, 2, UINT16),
    (13, 2, UINT16), (14, 2, UINT16), (15, 1, UINT8), (16, 1, UINT8),
    (17, 1, UINT8), (18, 1, UINT8), (19, 2, UINT16), (20, 2, UINT16),
    (21, 2, UINT16), (22, 2, UINT16), (24, 1, ENUM), (25, 1, ENUM), (39, 1, ENUM),
    (33, 2, UINT16), (41, 4, UINT32), (43, 2, UINT16), (62, 2, UINT16),
    (45, 2, SINT16), (50, 1, SINT8), (51, 1, SINT8), (52, 4, UINT32),
    (34, 2, UINT16), (57, 4 * _NHZ, UINT32), (60, 4 * _NPZ, UINT32),
))
SESSION = Mesg(18, (
    (253, 4, UINT32), (254, 2, UINT16), (0, 1, ENUM), (1, 1, ENUM), (2, 4, UINT32),
    (3, 4, SINT32), (4, 4, SINT32), (38, 4, SINT32), (39, 4, SINT32),
    (7, 4, UINT32), (8, 4, UINT32), (9, 4, UINT32), (11, 2, UINT16),
    (14, 2, UINT16), (15, 2, UINT16), (16, 1, UINT8), (17, 1, UINT8),
    (18, 1, UINT8), (19, 1, UINT8), (20, 2, UINT16), (21, 2, UINT16),
    (22, 2, UINT16), (23, 2, UINT16), (5, 1, ENUM), (6, 1, ENUM),
    (25, 2, UINT16), (26, 2, UINT16), (28, 1, ENUM),
    (34, 2, UINT16), (35, 2, UINT16), (36, 2, UINT16), (45, 2, UINT16),
    (48, 4, UINT32), (50, 2, UINT16), (71, 2, UINT16), (52, 2, SINT16),
    (57, 1, SINT8), (58, 1, SINT8), (59, 4, UINT32),
    (37, 2, UINT16), (65, 4 * _NHZ, UINT32), (68, 4 * _NPZ, UINT32),
))
ACTIVITY = Mesg(34, ((253, 4, UINT32), (0, 4, UINT32), (1, 2, UINT16), (2, 1, ENUM),
                     (3, 1, ENUM), (4, 1, ENUM), (5, 4, UINT32)))
# device_info of a sensor: timestamp, device_index, device_type, manufacturer,
# serial_number, product, software_version, hardware_version, battery_voltage,
# battery_status, ant_transmission_type, ant_device_number, ant_network,
# source_type, product_name, battery_level
SENSOR_INFO = Mesg(23, ((253, 4, UINT32), (0, 1, UINT8), (1, 1, UINT8), (2, 2, UINT16),
                        (3, 4, UINT32Z), (4, 2, UINT16), (5, 2, UINT16), (6, 1, UINT8),
                        (10, 2, UINT16), (11, 1, UINT8), (20, 1, UINT8Z), (21, 2, UINT16Z),
                        (22, 1, ENUM), (25, 1, ENUM), (27, 20, STRING), (32, 1, UINT8)))

# records in the file, seconds the ride recorded, failed writes, magic
SAVE_NOTE = Mesg(fit.MESG_SAVE_NOTE, ((253, 4, UINT32), (0, 4, UINT32), (1, 4, UINT32),
                                      (2, 2, UINT16), (3, 4, UINT32)))

L_FILE_ID, L_CREATOR, L_DEVICE, L_ZONES, L_SPORT, L_EVENT, L_RECORD, L_LAP, L_SESSION, L_ACTIVITY = range(10)
L_SENSOR = 10
L_NOTE = 11
L_RECORD_E = 12

SAVE_COMPLETE = "complete"      # the finished file, read back, holds the whole ride
SAVE_PARTIAL = "partial"        # a file is kept that holds less, or is not finished
SAVE_FAILED = "failed"          # nothing of the ride is kept
SAVE_DISCARDED = "discarded"    # the rider discarded the ride


class SaveResult:
    """What the end of a ride left on storage.

    state    SAVE_COMPLETE / SAVE_PARTIAL / SAVE_FAILED / SAVE_DISCARDED
    path     the finished .fit, or None
    part     an unfinished .fit.part that is kept (the start-up repair
             finishes it), or None; after a discard: a file that could not
             be removed
    records  records in the kept file: read back from a finished one, as of
             its last good write for an unfinished one; None when unknown
    seconds  seconds the ride recorded (one record each)
    reason   text saying why the result is not complete, or None
    shift    seconds of clock correction still to do: the file is whole and
             kept as a .part with its journal, and the next start moves it
             onto the clock (0: none)
    """

    def __init__(self, state, path=None, part=None, records=0, seconds=0, reason=None, shift=0):
        self.state = state
        self.path = path
        self.part = part
        self.records = records
        self.seconds = seconds
        self.reason = reason
        self.shift = shift


# ---- value helpers -----------------------------------------------------------

def _clip(v, lo, hi):
    if v is None:
        return None
    v = int(v + 0.5) if v >= 0 else -int(-v + 0.5)
    return lo if v < lo else hi if v > hi else v


def _alt(m):
    return None if m is None or not (-500 < m < 12000) else int((m + 500.0) * 5 + 0.5)


def _spd(ms):
    return None if ms is None or ms < 0 or ms >= 65.0 else int(ms * 1000 + 0.5)


def _ms(s):
    return None if s is None else int(s * 1000 + 0.5)


def _grade(pct):
    if pct is None:
        return None
    return _clip(max(-50.0, min(50.0, pct)) * 100.0, -32767, 32767)


def _bal_rec(right):
    return None if right is None or not (0 <= right <= 100) else 0x80 | int(right + 0.5)


def _bal_100(right):
    return None if right is None or not (0 <= right <= 100) else 0x8000 | int(right * 100 + 0.5)


def civil(unix_s):
    """(year, month, day, hour, minute, second) of UTC seconds (no time module)."""
    s = int(unix_s)
    days = s // 86400
    rem = s - days * 86400
    # Howard Hinnant's civil_from_days
    z = days + 719468
    era = (z if z >= 0 else z - 146096) // 146097
    doe = z - era * 146097
    yoe = (doe - doe // 1460 + doe // 36524 - doe // 146096) // 365
    y = yoe + era * 400
    doy = doe - (365 * yoe + yoe // 4 - yoe // 100)
    mp = (5 * doy + 2) // 153
    d = doy - (153 * mp + 2) // 5 + 1
    m = mp + 3 if mp < 10 else mp - 9
    if m <= 2:
        y += 1
    return (y, m, d, rem // 3600, (rem // 60) % 60, rem % 60)


def ride_name(utc, tz_min=0):
    y, mo, d, h, mi, s = civil(int(utc) + int(tz_min) * 60)
    return "%04d%02d%02d-%02d%02d%02d.fit" % (y, mo, d, h, mi, s)


def lap_values(a, ts_end, t0=None, sport=None):
    """LAP message values from a ride.Acc. t0: the lap's start on the same
    timeline as ts_end (the recorder gives its own, so a clock that stepped
    or arrived late cannot put the start after the end); default: the
    accumulator's start_utc. sport: (sport, sub_sport) of the ride's type;
    default cycling / generic."""
    if sport is None:
        sport = _GENERIC
    if t0 is None:
        t0 = a.start_utc if a.start_utc is not None else ts_end
    hz = list(a.hr_zone_s)
    pz = list(a.power_zone_s)
    return (
        fit.ts(ts_end), a.index, EVENT_LAP, EVT_STOP, fit.ts(t0),
        fit.semicircles(a.start_lat), fit.semicircles(a.start_lon),
        fit.semicircles(a.end_lat), fit.semicircles(a.end_lon),
        a.elapsed_ms, a.timer_ms, (a.dist_mm + 5) // 10, _clip(a.kcal(), 0, 65534),
        _spd(a.speed_avg()), _spd(a.speed_max if a.timer_ms else None),
        _clip(a.hr_avg(), 0, 254), a.hr_max or None,
        _clip(a.cad_avg(), 0, 254), a.cad_max or None,
        _clip(a.pwr_avg(), 0, 65534), a.pwr_max or None,
        _clip(a.ascent, 0, 65534), _clip(a.descent, 0, 65534),
        LAP_TRIGGERS.get(a.trigger, 0), sport[0], sport[1],
        _clip(a.np(), 0, 65534), a.work_j if a.pwr_n else None,
        _alt(a.alt_max), _alt(a.alt_min), _grade(a.avg_grade()),
        _clip(a.temp_avg(), -127, 127), _clip(a.temp_max, -127, 127),
        a.moving_ms, _bal_100(a.balance_avg()),
        [x * 1000 for x in hz] if sum(hz) else None,
        [x * 1000 for x in pz] if sum(pz) else None,
    )


def session_values(a, ts_end, num_laps, profile, t0=None, sport=None):
    if sport is None:
        sport = _GENERIC
    np_ = a.np()
    ftp = profile.ftp if profile is not None else 0
    if_ = np_ / ftp if np_ is not None and ftp else None
    tss = (a.timer_ms / 1000.0 * np_ * if_ / (ftp * 3600.0) * 100.0) if if_ is not None else None
    if t0 is None:                # as lap_values
        t0 = a.start_utc if a.start_utc is not None else ts_end
    hz = list(a.hr_zone_s)
    pz = list(a.power_zone_s)
    return (
        fit.ts(ts_end), 0, EVENT_SESSION, EVT_STOP, fit.ts(t0),
        fit.semicircles(a.start_lat), fit.semicircles(a.start_lon),
        fit.semicircles(a.end_lat), fit.semicircles(a.end_lon),
        a.elapsed_ms, a.timer_ms, (a.dist_mm + 5) // 10, _clip(a.kcal(), 0, 65534),
        _spd(a.speed_avg()), _spd(a.speed_max if a.timer_ms else None),
        _clip(a.hr_avg(), 0, 254), a.hr_max or None,
        _clip(a.cad_avg(), 0, 254), a.cad_max or None,
        _clip(a.pwr_avg(), 0, 65534), a.pwr_max or None,
        _clip(a.ascent, 0, 65534), _clip(a.descent, 0, 65534),
        sport[0], sport[1], 0, num_laps, 0,
        _clip(np_, 0, 65534), _clip(tss * 10 if tss is not None else None, 0, 65534),
        _clip(if_ * 1000 if if_ is not None else None, 0, 65534), ftp or None,
        a.work_j if a.pwr_n else None, _alt(a.alt_max), _alt(a.alt_min),
        _grade(a.avg_grade()), _clip(a.temp_avg(), -127, 127), _clip(a.temp_max, -127, 127),
        a.moving_ms, _bal_100(a.balance_avg()),
        [x * 1000 for x in hz] if sum(hz) else None,
        [x * 1000 for x in pz] if sum(pz) else None,
    )


def sport_values(rtype=None):
    """SPORT message values of a ride type key (None: cycling / generic,
    named "Ride", as files had before ride types)."""
    sp, sub = ridetype.fit(rtype)
    return (sp, sub, ridetype.label(rtype) if rtype is not None else "Ride")


def write_header_messages(w, utc, profile, serial=0, rtype=None):
    """The file's head. -> file offset of the sport message's body (the
    recorder changes it in place when the ride's type changes)."""
    t = fit.ts(utc)
    w.write(L_FILE_ID, FILE_ID, (FILE_ACTIVITY, MANUFACTURER, PRODUCT, serial or None, t, PRODUCT_NAME))
    w.write(L_CREATOR, FILE_CREATOR, (VERSION_INT, HW_VERSION))
    w.write(L_DEVICE, DEVICE_INFO, (t, 0, MANUFACTURER, serial or None, PRODUCT, VERSION_INT,
                                     HW_VERSION, SOURCE_LOCAL, PRODUCT_NAME))
    if profile is not None:
        w.write(L_ZONES, ZONES_TARGET, (_clip(profile.max_hr, 1, 254), _clip(profile.lthr, 1, 254),
                                         _clip(profile.ftp, 1, 65534), HR_CALC.get(profile.hr_zone_mode, 1),
                                         PWR_CALC_FTP))
    w.write(L_SPORT, SPORT, sport_values(rtype))
    return fit.HEADER_SIZE + w.data_size - SPORT.size


def write_end_messages(w, total, ts_end, num_laps, profile, tz_min=0, t0=None, sport=None):
    w.write(L_SESSION, SESSION, session_values(total, ts_end, num_laps, profile, t0, sport))
    w.write(L_ACTIVITY, ACTIVITY, (fit.ts(ts_end), total.timer_ms, 1, 0, EVENT_ACTIVITY, EVT_STOP,
                                    fit.ts(ts_end) + int(tz_min) * 60))


def gear_change_data(front, rear, front_teeth, rear_teeth):
    """Event data of a gear change (FIT gear_change_data components): rear gear
    number, rear teeth, front gear number, front teeth, 8 bits each from the
    least significant; 0 = unknown."""
    return ((rear or 0) & 0xFF) | (((rear_teeth or 0) & 0xFF) << 8) | \
        (((front or 0) & 0xFF) << 16) | (((front_teeth or 0) & 0xFF) << 24)


def fit_manufacturer(name):
    """FIT manufacturer id of a BLE device information name, or None."""
    if not name:
        return None
    n = name.strip().lower()
    for prefix, mid in FIT_MANUFACTURERS:
        if n.startswith(prefix):
            return mid
    return None


def _int_or_none(v, lo, hi):
    if isinstance(v, int) and lo <= v <= hi:
        return v
    if isinstance(v, str) and v.isdigit() and len(v) <= 10:
        x = int(v)
        if lo <= x <= hi:
            return x
    return None


def _version(v):
    """FIT software_version (x100) from an ANT+ revision int or a "1.2.3" string."""
    if isinstance(v, int):
        return v if 0 <= v < 65535 else None
    if not isinstance(v, str):
        return None
    parts = v.strip().lstrip("vV").split(".")
    try:
        major = int(parts[0])
        minor = int(parts[1]) if len(parts) > 1 else 0
    except ValueError:
        return None
    if minor > 99:
        minor = 99
    x = major * 100 + minor
    return x if 0 <= x < 65535 else None


def device_info_values(dev, index, utc):
    """SENSOR_INFO values of one SensorManager.fit_devices() entry."""
    ant = dev.get("radio") == "ant"
    if ant:
        dtype = dev.get("ant_type")
        manuf = _int_or_none(dev.get("manufacturer"), 0, 65534)
        product = _int_or_none(dev.get("product"), 0, 65534)
    else:
        dtype = BLE_DEVICE_TYPES.get(dev.get("kind"))
        manuf = fit_manufacturer(dev.get("manufacturer"))
        product = None
    name = dev.get("product") if not ant and isinstance(dev.get("product"), str) else None
    if not name:
        name = dev.get("name")
    v = dev.get("battery_v")
    st = dev.get("battery_status")
    return (
        fit.ts(utc), index, dtype, manuf, _int_or_none(dev.get("serial"), 1, 0xFFFFFFFE),
        product, _version(dev.get("sw")), _int_or_none(dev.get("hw"), 0, 254),
        int(v * 256 + 0.5) if v is not None and 0 <= v < 255 else None,
        st if isinstance(st, int) and 1 <= st <= 7 else None,
        _int_or_none(dev.get("ant_trans"), 1, 255) if ant else None,
        _int_or_none(dev.get("ant_num"), 1, 65535) if ant else None,
        ANT_NETWORK_ANTPLUS if ant else None,
        SOURCE_ANTPLUS if ant else SOURCE_BLE,
        (name or "")[:19],
        _clip(dev.get("battery_pct"), 0, 100),
    )


class Recorder:
    def __init__(self, tel, ride, root, sync_s=SYNC_S, serial=0):
        self.tel = tel
        self.ride = ride
        self.dir = compat.join(root, RIDES_DIR)
        self.sync_s = sync_s
        self.serial = serial
        self.w = None
        self.path = None          # .part path while recording
        self.last_path = None     # finished file of the last ride
        self.records = 0
        self.error = None         # last write error (kept after a successful retry)
        self.write_errors = 0     # failed writes this ride
        self.lost = False         # True when the ride goes on without a file
        self._since_sync = 0
        self._t_last = 0
        self._tl_ms = None        # file timeline, ms (see _timeline)
        self._tl_tick = 0
        self._start_t = 0
        self._ride_t0 = 0         # start of the ride and of the open lap on the file's
        self._lap_t0 = 0          # timeline: the start_time of the session and lap messages
        self.retimed = 0          # seconds the last file was shifted at its end
        self._ckf = None          # open checkpoint sidecar
        self._ck_seq = 0
        self._want = False        # a ride is on: there should be a file
        self._down_s = 0          # recorded seconds without a file
        self.reopens = 0          # files opened again after a failure
        self.devices = None       # fn() -> [dict]: sensors for device_info (fit_devices)
        self.position = None      # fn() -> (lat_e7, lon_e7) ints of the fix, or (None, None)
        self._dev_index = {}      # sensor id -> device_index in this file
        self.gear_events = 0
        self.result = None        # SaveResult of the last ride (None while one is on)
        self.ticks = 0            # seconds this ride recorded (tick events), file or not
        self._flushed = 0         # records of the open file that are on the medium
        self._parts = []          # .part files this ride opened (a discard removes them all)
        self._kept = None         # (path, records) of a part given up with records on storage
        self._discarded = False
        self.dropped = 0          # messages of this ride that could not be built (lost)
        self._bad = 0             # the same, in a row
        self.urgent = False       # True: no clock correction at the stop (critical battery);
                                  # it is journaled and done at the next start
        self.stalled = False      # True while every message fails (nothing is being recorded)
        self.rtype = None         # the ride type key the open file's head carries
        self._sport_off = 0       # file offset of the head's sport message body
        ride.listeners.append(self.on_event)

    # Timestamps follow a timeline that starts at the clock's UTC when the
    # ride starts (a stand-in from 2000-01-01 when there is none) and advances
    # with the tick counter. It follows the clock while the two agree within
    # CLOCK_SLACK_MS, and ignores a step (the RTC was off and the GNSS time
    # arrived): records never repeat a timestamp, go back or leap forward.
    # A record always gets a later second than the one before it: when the
    # clock steps back inside the slack, the timeline stays ahead of it by
    # that much instead of repeating seconds (external review 21c). Session
    # and lap start times are taken from this timeline too (21a, 21b).
    # At the end of the ride the file is moved onto the clock when the two
    # still disagree: a corrected copy takes its place (apply_shift).
    def _clock_ms(self, strict=True):
        u = self.tel.utc()
        if u is None or u < NO_UTC_BASE + 86400:
            return None
        if isinstance(u, float) and compat.MICROPYTHON:
            # single-precision floats hold today's date in 128 s steps: good
            # enough to start the timeline, not to follow or correct it
            return None if strict else int(u) * 1000
        return int(u * 1000)

    def _timeline(self, advance, record=False):
        now = self.tel.clock.ticks_ms()
        if self._tl_ms is None:
            c = self._clock_ms(False)
            tl = c if c is not None else NO_UTC_BASE * 1000
        else:
            tl = self._tl_ms + compat.ticks_diff(now, self._tl_tick)
            c = self._clock_ms()
            if c is not None and -CLOCK_SLACK_MS <= c - tl <= CLOCK_SLACK_MS:
                tl = c
        t = tl // 1000
        if t <= self._t_last:
            t = self._t_last
            if record and self.records:
                # a second of its own for every record after the first
                t += 1
                tl = t * 1000
        if advance:
            self._tl_ms = tl
            self._tl_tick = now
        return t

    def _utc(self, record=False):
        t = self._timeline(True, record)
        self._t_last = t
        return t

    def _ts_now(self):
        """Timestamp for a message between records."""
        return self._timeline(False)

    def _clock_offset(self):
        """Seconds the clock is ahead of the file's timeline (0 within the slack)."""
        c = self._clock_ms()
        if c is None or self._tl_ms is None:
            return 0
        tl = self._tl_ms + compat.ticks_diff(self.tel.clock.ticks_ms(), self._tl_tick)
        d = c - tl
        if -CLOCK_SLACK_MS <= d <= CLOCK_SLACK_MS:
            return 0
        return (d + 500) // 1000 if d > 0 else -((-d + 500) // 1000)

    def recording(self):
        return self.w is not None

    def gear_change(self, front, rear, front_changed, rear_changed):
        """AntManager shift handler: gear-change event markers while recording."""
        w = self.w
        if w is None or not (front_changed or rear_changed):
            return
        try:
            g = self.tel.get("gears")
            ft = rt = 0
            if g is not None and len(g) >= 4 and g[0] == front and g[1] == rear:
                ft = g[2]
                rt = g[3]
            data = gear_change_data(front, rear, ft, rt)
            t = fit.ts(self._ts_now())
            if front_changed:
                w.write(L_EVENT, EVENT, (t, EVENT_FRONT_GEAR, EVT_MARKER, data, None))
                self.gear_events += 1
            if rear_changed:
                w.write(L_EVENT, EVENT, (t, EVENT_REAR_GEAR, EVT_MARKER, data, None))
                self.gear_events += 1
        except OSError as e:
            self.error = e
        except Exception as e:      # noqa: BLE001 - a lost marker must not stop the shift handler
            self.error = e
            self.write_errors += 1
            self.dropped += 1

    def _write_devices(self, utc):
        if self.devices is None:
            return
        try:
            lst = self.devices()
        except (AttributeError, TypeError, ValueError, KeyError):
            return
        for d in lst:
            sid = d.get("id")
            i = self._dev_index.get(sid)
            if i is None:
                i = len(self._dev_index) + 1        # 0 is this device (the creator)
                if i > 250:
                    continue
                self._dev_index[sid] = i
            self.w.write(L_SENSOR, SENSOR_INFO, device_info_values(d, i, utc))

    def on_event(self, ev, ride):
        try:
            self._on_event(ev, ride)
        except OSError as e:
            self.error = e
            self.write_errors += 1
            w = self.w
            if w is not None and ev not in ("start", "stop") and w.f is not None and \
                    w.pending() <= MAX_PENDING:
                # a failed append (eMMC full, I/O error): the messages stay in
                # RAM and the next sync retries, so a transient error loses
                # nothing; past MAX_PENDING the ride goes on without a file
                return
            # keep riding without a file; the .part (if any) is recovered at boot
            self.lost = True
            if w is not None:
                try:
                    w.abort()
                except OSError:
                    pass
                self.w = None
                if self._flushed > 0 and self.path is not None:
                    self._kept = (self.path, self._flushed)     # for the save result
            if ev == "stop":
                self.result = self._left_behind("Storage error: %s" % (e,))
        except Exception as e:      # noqa: BLE001 - counted, then handed on to the ride
            # a message could not be built (an allocation failure, a value of
            # the wrong type): counted like a failed write, so the save
            # result says the file has a gap; raised again for the ride's
            # listener_error (external review 02b, reliability review R5).
            # The writer adds a message whole or not at all, so the file
            # stays readable; STALL_N in a row and the rider is told.
            self.error = e
            self.write_errors += 1
            self.dropped += 1
            self._bad += 1
            if self._bad >= STALL_N:
                self.stalled = True
            if ev == "stop":
                w = self.w
                self.w = None
                if w is not None:
                    try:
                        w.abort()
                    except OSError:
                        pass
                self.result = self._left_behind("The ride file could not be finished (%r)" % (e,))
            raise

    def _on_event(self, ev, ride):
        if ev == "start":
            self.last_path = None     # this ride has no finished file yet
            self.result = None
            self._discarded = False
            self.ticks = 0
            self.error = None
            self.write_errors = 0
            self.dropped = 0
            self._bad = 0
            self.stalled = False
            self.path = None
            self._parts = []
            self._kept = None
            self.urgent = False
            self._want = True
            self._down_s = 0
            self._open()
            return
        if ev == "stop":
            self._want = False
            if self._discarded:
                return                # discard() left its result
        elif ev == "tick":
            self.ticks += 1
        w = self.w
        if w is None:
            # no file (it could not be opened, or was given up after errors):
            # try a new one at a lap or every REOPEN_S recorded seconds. Not
            # at the lap that ends the ride: a file opened then would hold
            # the ride's totals and not one record (external review 01a).
            if self._want and (ev == "tick" or ev == "lap" and ride.last_lap_trigger != LAP_END):
                self._down_s += 1
                if ev == "lap" or self._down_s >= REOPEN_S:
                    self._down_s = 0
                    self.reopens += 1
                    self._open(True)
            elif ev == "stop":
                e = self.error
                self.result = self._left_behind(
                    "Storage error: %s" % (e,) if e is not None else "The ride file could not be opened")
            return
        p = ride.profile
        if ev == "type":
            self._set_type()
            return
        if ev == "tick":
            self._record(self._utc(True))
            self.records += 1
            self._bad = 0
            self.stalled = False
            self._since_sync += 1
            if self._since_sync >= self.sync_s:
                self._sync()
        elif ev in ("pause", "autopause"):
            w.write(L_EVENT, EVENT, (fit.ts(self._utc()), EVENT_TIMER, EVT_STOP_ALL, 0, 0))
            self._sync()
        elif ev in ("resume", "autoresume"):
            w.write(L_EVENT, EVENT, (fit.ts(self._utc()), EVENT_TIMER, EVT_START, 0, 0))
            self._sync()
        elif ev == "lap":
            t = self._utc()
            if ride.last_lap_trigger == LAP_END:
                w.write(L_EVENT, EVENT, (fit.ts(t), EVENT_TIMER, EVT_STOP_ALL, 0, 0))
            w.write(L_LAP, LAP, lap_values(ride.prev_lap, t, self._lap_t0, self._sport()))
            self._lap_t0 = t
            self._sync(True)
        elif ev == "stop":
            if self._type() != self.rtype:
                # a type change that could not be written when it came (a
                # storage error): once more, before the session says it
                try:
                    self._set_type()
                except (OSError, ValueError) as e:
                    self.error = e
            t = self._utc()
            self._write_devices(t)
            if self.records < self.ticks or self.dropped:
                # the file holds less than the ride (a part of it had no file,
                # or a message could not be written): it says so itself
                w.write(L_NOTE, SAVE_NOTE, (fit.ts(t), self.records, self.ticks,
                                             min(self.write_errors, 65534), fit.SAVE_MAGIC))
            write_end_messages(w, ride.total, t, ride.laps_done, p, p.tz_min, self._ride_t0,
                               self._sport())
            w.close()
            self.w = None
            self._flushed = self.records
            self.result = self._finish(p)

    def _type(self):
        """The ride's type key (ride.types), or None for a ride without one."""
        t = getattr(self.ride, "types", None)
        return getattr(t, "type", None) if t is not None else None

    def _sport(self):
        return ridetype.fit(self.rtype)

    def _set_type(self):
        """The ride's type changed while its file is open: the sport message
        at the head gets the new type in place (fit.Writer.patch: the bytes
        and the CRC), and the change is synced with a checkpoint that says
        the new type. Laps and the session written from here on carry it;
        laps already written keep theirs. A power cut between the patch and
        the checkpoint leaves a checkpoint whose CRC and type are the old
        file's: the repair takes the type from the file's head, which is
        changed first, and reads the file whole when the CRC does not fit."""
        key = self._type()
        w = self.w
        if key == self.rtype:
            return
        if w is None:
            self.rtype = key          # no file now: the next one starts with it
            return
        old = bytes(SPORT.pack(sport_values(self.rtype)))
        new = bytes(SPORT.pack(sport_values(key)))
        w.patch(self._sport_off, old, new)
        self.rtype = key
        self._sync()

    def _finish(self, p):
        """After the writer closed the file: read it back from storage, move
        it onto the clock when that stepped during the ride, give it its
        final name. -> SaveResult. Nothing is called saved that was not read
        back (external review 01a, 03b, 08c)."""
        part = self.path
        res = self._finish_file(p, part)
        # only now: an exception above leaves `path` for _left_behind, which
        # then reports the closed file as kept, not as nothing
        self.path = None
        return res

    def _finish_file(self, p, part):
        final = part[:-len(PART)]
        try:
            n, sessions = fit.check(part)
            if not sessions:
                raise ValueError("fit without a session")
        except (OSError, ValueError) as e:
            # not the file that was written: it stays a .part with its
            # checkpoint, and the repair at the next start keeps every whole
            # message of it
            self.error = e
            self._ck_close(False)
            return SaveResult(SAVE_PARTIAL, None, part, None, self.ticks,
                              "The ride file did not read back (%s)" % (e,))
        if n == 0:
            # nothing was recorded in this file: no file (as the repair does)
            self._ck_close(True, part)
            _remove_quiet(part)
            k = self._kept
            if k is not None and compat.exists(k[0]):
                # an earlier file of this ride, given up after storage
                # errors, holds records and is finished at the next start:
                # the ride is kept in part, not lost (as _left_behind says;
                # fable review 261230 ride-2)
                return SaveResult(SAVE_PARTIAL, None, k[0], k[1], self.ticks,
                                  self._gap_reason(0))
            return SaveResult(SAVE_FAILED, None, None, 0, self.ticks, "Nothing was recorded")
        whole = n >= self.ticks and not self.dropped
        state = SAVE_COMPLETE if whole else SAVE_PARTIAL
        why = None if whole else self._gap_reason(n)
        off = self._clock_offset()
        if off:
            # the clock stepped during the ride (the RTC was off until the
            # GNSS or phone time came): the file goes onto the clock, by a
            # corrected copy that takes its place (decision 261230-124500-121)
            name = ride_name(self._start_t + off, p.tz_min)
            alt = compat.join(self.dir, name)
            if not compat.exists(alt) and not compat.exists(alt + PART):
                final = alt
            # the journal: what is left to do, so a power cut from here on
            # ends with the corrected file and not with two files or none
            try:
                write_checkpoint(self, ck_path(part), {
                    "v": 1, "seq": self._ck_seq, "done": 1, "shift": off,
                    "final": final.rsplit("/", 1)[-1]})
                self._ck_seq += 1
                journal = True
            except (OSError, ValueError) as e:
                self.error = e
                journal = False
            if journal and self.urgent:
                # critical battery: no second copy of the file now. It is
                # whole and read back; the next start corrects it.
                self._ck_close(False)
                return SaveResult(state, None, part, n, self.ticks, why, off)
            if journal:
                try:
                    apply_shift(part, final, off, n)
                except (OSError, ValueError, MemoryError) as e:
                    # the file is as it was; the next start tries once more
                    self.error = e
                    self._ck_close(False)
                    return SaveResult(state, None, part, n, self.ticks,
                                      "The clock correction failed (%s)" % (e,), off)
                self.retimed = off
                self._ck_close(True, part)
                self.last_path = final
                return SaveResult(state, final, None, n, self.ticks, why)
            # no journal could be written: the file keeps its own name and
            # times instead of a correction that a power cut could tear
            final = part[:-len(PART)]
            if why is None:
                why = "Its times are %d s off: the clock correction could not be started" % (
                    off if off > 0 else -off)
        try:
            compat.rename(part, final)
        except OSError as e:
            self.error = e
            self._ck_close(False)
            return SaveResult(SAVE_PARTIAL, None, part, n, self.ticks, "Storage error: %s" % (e,))
        self._ck_close(True, part)
        self.last_path = final
        return SaveResult(state, final, None, n, self.ticks, why)

    def _gap_reason(self, n):
        if n >= self.ticks:
            # every record is there: a lap, an event or a sensor entry is not
            return "%d message%s could not be written" % (self.dropped,
                                                           "" if self.dropped == 1 else "s")
        e = self.error
        return "Storage error: %s" % (e,) if isinstance(e, OSError) else None

    def _left_behind(self, why):
        """The result of a ride that ends without a finished file. An
        unfinished file with records stays for the repair at the next start;
        one without is removed."""
        part = self.path
        self.path = None
        n = self._flushed
        self._ck_close(False)
        if part is not None and compat.exists(part):
            if n > 0:
                return SaveResult(SAVE_PARTIAL, None, part, n, self.ticks, why)
            _remove_quiet(ck_path(part))
            _remove_quiet(part)
        k = self._kept
        if k is not None and compat.exists(k[0]):
            # an earlier file of this ride, given up after storage errors,
            # still holds records
            return SaveResult(SAVE_PARTIAL, None, k[0], k[1], self.ticks, why)
        return SaveResult(SAVE_FAILED, None, None, 0, self.ticks, why)

    def discard(self):
        """The rider discards the ride that is on (call before ride.stop()):
        nothing of it is kept. The open file, its checkpoint and every
        earlier part this ride left after a storage error are removed, so
        the start-up repair cannot bring a discarded ride back (external
        review 10a, 10b). `result.part` names a file that could not be
        removed."""
        self._want = False
        self._discarded = True
        w = self.w
        self.w = None
        if w is not None and w.f is not None:
            try:
                w.f.close()
            except OSError:
                pass
            w.f = None
        self._ck_close(False)
        self.path = None
        self.last_path = None
        left = None
        for part in self._parts:
            _remove_quiet(ck_path(part))
            if not compat.remove(part) and compat.exists(part):
                left = part
        self._parts = []
        self.result = SaveResult(SAVE_DISCARDED, None, left, 0, self.ticks,
                                 None if left is None else "The ride file could not be removed")

    def _sync(self, lap_starts=False):
        self._since_sync = 0
        self.w.flush(True)
        self._flushed = self.records
        self._checkpoint(lap_starts)

    # ---- checkpoint (performance review H1) ----------------------------------
    # After every sync, <file>.fit.ckpt gets the byte offset of the data
    # on the medium, its CRC, the local messages defined so far and the
    # ride's accumulators (total and current lap), in one of two alternating
    # slots (a power cut while writing one leaves the other). repair() then
    # scans only the messages after the offset.

    def _checkpoint(self, lap_starts=False):
        w = self.w
        if w is None or w.pending():
            return
        ride = self.ride
        doc = {"v": 1, "seq": self._ck_seq, "off": w._size, "crc": w.crc,
               "defs": [i for i in range(16) if w._local[i] is not None],
               "first_ts": fit.ts(self._start_t), "last_ts": fit.ts(self._t_last),
               "laps": ride.laps_done, "records": self.records, "type": self.rtype,
               "total": acc_state(ride.total),
               "lap": None if lap_starts else acc_state(ride.lap_acc)}
        try:
            write_checkpoint(self, ck_path(self.path), doc)
            self._ck_seq += 1
        except (OSError, ValueError):
            pass                      # repair falls back to the full scan

    def _ck_close(self, remove, part=None):
        f = self._ckf
        self._ckf = None
        if f is not None:
            try:
                f.close()
            except OSError:
                pass
        if part is None:
            part = self.path
        if remove and part is not None:
            try:
                compat.remove(ck_path(part))
            except OSError:
                pass

    def _open(self, again=False):
        """Open the ride's file; again=True: a new file after the first was
        lost. The ride's failed-write count then carries on (external review
        01b)."""
        if self.w is not None:
            self.w.abort()
            self.w = None
        self._ck_close(False)
        self._ck_seq = 0
        compat.makedirs(self.dir)
        self._tl_ms = None
        self._t_last = 0
        self.retimed = 0
        utc = self._utc()
        self._start_t = utc
        if again:
            # a new file and a new timeline part way through: the ride and
            # the open lap began this long before it
            self._ride_t0 = utc - self.ride.total.elapsed_ms // 1000
            self._lap_t0 = utc - self.ride.lap_acc.elapsed_ms // 1000
        else:
            self._ride_t0 = self._lap_t0 = utc
        p = self.ride.profile
        name = ride_name(utc, p.tz_min)
        path = compat.join(self.dir, name)
        k = 1
        while compat.exists(path) or compat.exists(path + PART):
            path = compat.join(self.dir, name[:-4] + "-%d.fit" % k)
            k += 1
        self.path = path + PART
        self.records = 0
        self._flushed = 0
        if not again:
            self.write_errors = 0
        self.lost = False
        self._since_sync = 0
        self._parts.append(self.path)
        self.w = fit.Writer(self.path)
        self.rtype = self._type()
        self._sport_off = write_header_messages(self.w, utc, p, self.serial, self.rtype)
        self._dev_index = {}
        self.gear_events = 0
        self._write_devices(utc)
        self.w.write(L_EVENT, EVENT, (fit.ts(utc), EVENT_TIMER, EVT_START, 0, 0))
        self._sync()

    def _record(self, t):
        tel = self.tel
        ride = self.ride
        lat = tel.get("lat")
        lon = tel.get("lon")
        if lat is None or lon is None or self.rtype == "indoor":
            la = lo = None            # an indoor ride has no track
        else:
            la = lo = None
            pos = self.position
            if pos is not None:
                # the fix in 1e-7 degrees as the GNSS driver parsed it: the
                # `lat` / `lon` channels are floats, 24 bits on the device
                # (up to 1.7 m in longitude; fable review 261230 ride-5).
                # Taken only when it is the position the channels hold.
                e = pos()
                a = e[0]
                b = e[1]
                if a is not None and b is not None and -POS_SLACK_E7 <= a - int(lat * 1e7) <= \
                        POS_SLACK_E7 and -POS_SLACK_E7 <= b - int(lon * 1e7) <= POS_SLACK_E7:
                    la = fit.semicircles_e7(a)
                    lo = fit.semicircles_e7(b)
            if la is None:
                la = fit.semicircles(lat)
                lo = fit.semicircles(lon)
        eb = tel.get("ebike_battery")
        ea = tel.get("ebike_assist")
        er = tel.get("ebike_range")
        ep = tel.get("ebike_assist_pct")
        if eb is None and ea is None and er is None and ep is None:
            self.w.write(L_RECORD, RECORD, (
                fit.ts(t), la, lo,
                (ride.total.dist_mm + 5) // 10, _alt(tel.get("alt")), _spd(tel.get("speed")),
                _clip(tel.get("hr"), 0, 254), _clip(tel.get("cadence"), 0, 254),
                _clip(tel.get("power"), 0, 65534), _clip(tel.get("temp"), -127, 127),
                _grade(tel.get("grade")), _bal_rec(tel.get("balance")),
            ))
            return
        # an e-bike's system is heard: the same record with its values
        self.w.write(L_RECORD_E, RECORD_E, (
            fit.ts(t), la, lo,
            (ride.total.dist_mm + 5) // 10, _alt(tel.get("alt")), _spd(tel.get("speed")),
            _clip(tel.get("hr"), 0, 254), _clip(tel.get("cadence"), 0, 254),
            _clip(tel.get("power"), 0, 65534), _clip(tel.get("temp"), -127, 127),
            _grade(tel.get("grade")), _bal_rec(tel.get("balance")),
            None if er is None else _clip(er / 1000.0, 0, 65534),
            _clip(eb, 0, 100), _clip(ea, 0, 254), _clip(ep, 0, 100),
        ))

    def close(self):
        """Flush and leave the .part for recover() (e.g. before power-off mid-ride)."""
        if self.w is not None:
            self.w.abort()
            self.w = None
        self._ck_close(False)


# ---- checkpoint ----------------------------------------------------------------

def ck_path(part_path):
    """Checkpoint sidecar of a .fit.part: <name>.fit.ckpt."""
    if part_path.endswith(PART):
        return part_path[:-len(PART)] + CK
    return part_path + CK


ACC_FIELDS = ("start_utc", "end_utc", "index", "elapsed_ms", "timer_ms", "moving_ms", "dist_mm",
              "speed_max", "hr_sum", "hr_n", "hr_max", "hr_min", "cad_sum", "cad_n", "cad_nz",
              "cad_max", "pwr_sum", "pwr_n", "pwr_nz", "pwr_max", "np_mean4", "np_n", "work_j",
              "mkcal", "ascent", "descent", "alt_max", "alt_min", "alt_first", "alt_last",
              "grade_dist0", "temp_sum", "temp_n", "temp_max", "temp_min", "bal_sum", "bal_n",
              "start_lat", "start_lon", "end_lat", "end_lon")


def acc_state(a):
    """An Acc as a JSON-able list (ACC_FIELDS, then the zone seconds)."""
    out = [getattr(a, k) for k in ACC_FIELDS]
    out.append(list(a.hr_zone_s))
    out.append(list(a.power_zone_s))
    return out


def acc_load(a, st):
    n = len(ACC_FIELDS)
    for i in range(n):
        setattr(a, ACC_FIELDS[i], st[i])
    for i in range(min(len(a.hr_zone_s), len(st[n]))):
        a.hr_zone_s[i] = st[n][i]
    for i in range(min(len(a.power_zone_s), len(st[n + 1]))):
        a.power_zone_s[i] = st[n + 1][i]


def write_checkpoint(rec, path, doc):
    """Write doc into slot seq % 2 of the sidecar (kept open by `rec`)."""
    import json
    body = json.dumps(doc).encode()
    if len(body) + 8 > CK_SLOT:
        raise ValueError("checkpoint too large")
    blob = bytearray(8 + len(body))   # only the used part of the slot is written
    blob[0:4] = CK_MAGIC
    blob[4] = len(body) & 0xFF
    blob[5] = len(body) >> 8
    blob[6:6 + len(body)] = body
    c = fit.crc16(0, blob, 4, 6 + len(body))
    blob[6 + len(body)] = c & 0xFF
    blob[7 + len(body)] = c >> 8
    f = rec._ckf
    if f is None:
        f = open(path, "r+b" if compat.exists(path) else "w+b")
        rec._ckf = f
    f.seek((doc["seq"] % 2) * CK_SLOT)
    f.write(blob)
    compat.fsync(f)


def read_checkpoint(path):
    """The newest valid slot of a sidecar as a dict, or None."""
    import json
    try:
        f = open(path, "rb")
    except OSError:
        return None
    try:
        data = f.read(2 * CK_SLOT)
    finally:
        f.close()
    best = None
    for k in range(2):
        b = data[k * CK_SLOT:(k + 1) * CK_SLOT]
        if len(b) < 8 or b[0:4] != CK_MAGIC:
            continue
        n = b[4] | (b[5] << 8)
        if 8 + n > len(b):
            continue
        if fit.crc16(0, b, 4, 6 + n) != (b[6 + n] | (b[7 + n] << 8)):
            continue
        try:
            doc = json.loads(bytes(b[6:6 + n]))
        except ValueError:
            continue
        if best is None or doc.get("seq", -1) > best.get("seq", -1):
            best = doc
    return best


# ---- recovery ------------------------------------------------------------------

class _Rebuild:
    """Rebuilds lap and session accumulators from the records of a cut-off file."""

    HYST = 3.0

    def __init__(self):
        self.total = Acc()
        self.lap = Acc()
        self.laps = 0
        self.session = False
        self.activity = False
        self.last_ts = None
        self.first_ts = None
        self._alt_ref = None
        self._np = []
        self._paused_at = None
        self.sport = None             # (sport, sub_sport) the file says, None: nothing yet
        self._last_dist = 0           # mm, ride distance of the last record
        self.total.dist0 = 0
        self.lap.dist0 = 0

    def seed(self, ck):
        """Start from a checkpoint: the ride's accumulators at its offset."""
        acc_load(self.total, ck["total"])
        if ck.get("lap") is not None:
            acc_load(self.lap, ck["lap"])
        else:
            self.lap.reset(None)      # a lap began at the checkpoint
        self.laps = ck["laps"]
        self.lap.index = self.laps
        k = ck.get("type")
        if ridetype.valid(k):
            self.sport = ridetype.fit(k)
        self.first_ts = ck.get("first_ts")
        self.last_ts = ck.get("last_ts")
        # these starts are start events, not first records: no "+ 1" second
        # in _record (external review 21e). The ride's start is the file's
        # first timestamp, on the records' own timeline.
        self.total.rec0 = False
        self.lap.rec0 = False
        if self.first_ts is not None:
            self.total.start_utc = self.first_ts + fit.EPOCH_UNIX
        self._last_dist = self.total.dist_mm
        self.total.dist0 = 0
        self.lap.dist0 = self.total.dist_mm - self.lap.dist_mm

    def msg(self, g, f):
        t = f.get(253)
        if t is not None:
            if self.first_ts is None:
                self.first_ts = t
            self.last_ts = t
        if g == 12 or g == 19:
            # the head's sport message, then every lap: the last one read is
            # the ride's type when the file was cut off
            sp = f.get(0 if g == 12 else 25)
            if sp is not None:
                sub = f.get(1 if g == 12 else 39)
                self.sport = (sp, SUB_SPORT_GENERIC if sub is None else sub)
        if g == 19:
            self.laps += 1
            self.lap.reset(None)
            self.lap.index = self.laps
            # records carry the ride's distance: the next lap starts where
            # the last record before this lap message was
            self.lap.dist0 = self._last_dist
        elif g == 18:
            self.session = True
        elif g == 34:
            self.activity = True
        elif g == 20 and t is not None:
            self._record(t, f)

    def _record(self, t, f):
        u = t + fit.EPOCH_UNIX
        dist = f.get(5)
        dist_mm = dist * 10 if dist is not None else None
        alt = f.get(2)
        alt = alt / 5.0 - 500.0 if alt is not None else None
        spd = f.get(6)
        spd = spd / 1000.0 if spd is not None else None
        hr = f.get(3)
        cad = f.get(4)
        pwr = f.get(7)
        temp = f.get(13)
        bal = f.get(30)               # left_right_balance: 0x80 | right %
        lat = f.get(0)
        lon = f.get(1)
        lat = lat * (180.0 / 2147483648.0) if lat is not None else None
        lon = lon * (180.0 / 2147483648.0) if lon is not None else None
        up = down = 0.0
        if alt is not None:
            if self._alt_ref is None:
                self._alt_ref = alt
            elif alt >= self._alt_ref + self.HYST:
                up = alt - self._alt_ref
                self._alt_ref = alt
            elif alt <= self._alt_ref - self.HYST:
                down = self._alt_ref - alt
                self._alt_ref = alt
        x4 = None
        if pwr is not None:
            self._np.append(pwr)
            if len(self._np) > 30:
                self._np.pop(0)
            if len(self._np) == 30:
                m = sum(self._np) / 30.0
                x4 = m * m * m * m
        if dist_mm is not None:
            self._last_dist = dist_mm
        for a in (self.total, self.lap):
            if a.start_utc is None:
                a.start_utc = u
                a.rec0 = True         # the start is this record: it counts as a second
                a.start_lat = lat
                a.start_lon = lon
            a.end_utc = u
            if lat is not None:
                a.end_lat = lat
                a.end_lon = lon
            a.timer_ms += 1000
            e = u - a.start_utc + (1 if getattr(a, "rec0", False) else 0)
            a.elapsed_ms = e * 1000 if e > 0 else 0
            if spd is not None and spd >= 0.5:
                a.moving_ms += 1000
            if dist_mm is not None:
                d0 = getattr(a, "dist0", None)
                if d0 is None:
                    a.dist0 = d0 = dist_mm
                # never below zero: a damaged record can carry any distance
                a.dist_mm = dist_mm - d0 if dist_mm > d0 else 0
            if spd is not None and spd > a.speed_max:
                a.speed_max = spd
            if hr:
                a.hr_sum += hr
                a.hr_n += 1
                a.hr_max = max(a.hr_max, hr)
            if cad is not None:
                a.cad_sum += cad
                a.cad_n += 1
                if cad:
                    a.cad_nz += 1
                a.cad_max = max(a.cad_max, cad)
            if pwr is not None:
                a.pwr_sum += pwr
                a.pwr_n += 1
                if pwr:
                    a.pwr_nz += 1
                a.pwr_max = max(a.pwr_max, pwr)
                a.work_j += pwr
                a.mkcal += int(pwr * 1000 / 990.0 + 0.5)
            if x4 is not None:
                a.np_n += 1
                a.np_mean4 += (x4 - a.np_mean4) / a.np_n
            a.ascent += up
            a.descent += down
            if alt is not None:
                if a.alt_max is None or alt > a.alt_max:
                    a.alt_max = alt
                if a.alt_min is None or alt < a.alt_min:
                    a.alt_min = alt
                if a.alt_first is None:
                    a.alt_first = alt
                    a.grade_dist0 = a.dist_mm
                a.alt_last = alt
            if temp is not None:
                a.temp_sum += temp
                a.temp_n += 1
                if a.temp_max is None or temp > a.temp_max:
                    a.temp_max = temp
            if bal is not None and bal & 0x80:
                a.bal_sum += bal & 0x7F
                a.bal_n += 1


LOCAL_MESGS = {L_FILE_ID: FILE_ID, L_CREATOR: FILE_CREATOR, L_DEVICE: DEVICE_INFO,
               L_ZONES: ZONES_TARGET, L_SPORT: SPORT, L_EVENT: EVENT, L_RECORD: RECORD,
               L_LAP: LAP, L_SESSION: SESSION, L_ACTIVITY: ACTIVITY, L_SENSOR: SENSOR_INFO,
               L_NOTE: SAVE_NOTE, L_RECORD_E: RECORD_E}


def _remove_quiet(path):
    try:
        compat.remove(path)
    except OSError:
        pass


def apply_shift(part, final, off, records=None):
    """Move the finished file `part` onto the clock (off seconds): a
    corrected copy is written beside it (fit.retime to <final>.new), read
    back from storage (fit.check: whole, and the same number of records),
    renamed to `final`, and only then is `part` removed. An error or a power
    cut at any point before that leaves `part` as it was; the half-written
    copy is removed here or at the next start (sweep). Raises OSError or
    ValueError."""
    tmp = final + NEW
    try:
        fit.retime(part, tmp, off)
        n, sessions = fit.check(tmp)
        if not sessions or (records is not None and n != records):
            raise ValueError("fit records changed")
        compat.rename(tmp, final)
    except Exception:
        _remove_quiet(tmp)
        raise
    compat.remove(part)


def _repair_done(part_path, ck, profile):
    """A file the recorder closed whole, with a clock correction left to do
    (the journal slot of its checkpoint: the correction failed, was put off
    at a critical battery, or was cut by a power loss). The correction is
    made now, once: when it fails again the file is kept as it is, with its
    own name and times. A file that is no longer whole (damaged since the
    recorder read it back) is finished by the full repair first, which keeps
    the original (_repair_full), and the correction is made on the result.
    -> the finished path, or None."""
    own = part_path[:-len(PART)]
    off = ck.get("shift")
    name = ck.get("final")
    final = None
    if isinstance(off, int) and off and isinstance(name, str) and name.endswith(".fit") \
            and "/" not in name:
        final = compat.join(part_path.rsplit("/", 1)[0], name) if "/" in part_path else name
    try:
        n, sessions = fit.check(part_path)
    except (OSError, ValueError):
        n = sessions = 0
    if not n or not sessions:
        r = _repair_full(part_path, own, profile)
        _remove_quiet(ck_path(part_path))
        if r is not None and final is not None and final != r:
            try:
                n = fit.check(r)[0]
                apply_shift(r, final, off, n)
                return final
            except (OSError, ValueError, MemoryError):
                pass
        return r
    if final is not None:
        try:
            apply_shift(part_path, final, off, n)
            _remove_quiet(ck_path(part_path))
            return final
        except (OSError, ValueError, MemoryError):
            pass
    compat.rename(part_path, own)
    _remove_quiet(ck_path(part_path))
    return own


# names a ride file is renamed from: <id>.fit from <id>.fit.part (Save, the
# repair), .fit.tmp (the repair's copy), .fit.new (the clock correction) and
# .fit.mrg (a merge); <id>.fit.bad from <id>.fit.part; any file from <file>.tmp
# (compat.atomic_write: the index, the history, the merge journal)
_TWINS = (PART, ".tmp", NEW, MRG)


def unshare(root):
    """At start, before anything in the rides folder is removed or renamed
    (merge.recover, sweep, the repair): separate names that a power cut
    inside a rename may have left on the same clusters (compat.unshare; a
    FAT rename is two directory writes). A pair is two names of one rename
    with the same size; the twin goes and the file keeps its content on
    clusters of its own, so the removals that follow cannot free a ride
    under its other name. -> pairs separated."""
    d = compat.join(root, RIDES_DIR)
    names = compat.listdir(d)
    have = set(names)
    todo = {}
    for name in names:
        if name.endswith(compat.CP):
            todo[name[:-len(compat.CP)]] = 1
        elif name.endswith(".fit" + PART):
            todo[name[:-len(PART)]] = 1
            todo[name[:-len(PART)] + BAD] = 1
        else:
            for sfx in _TWINS:
                if name.endswith(sfx):
                    todo[name[:-len(sfx)]] = 1
    n = 0
    for base in todo:
        if base.endswith(".fit" + BAD):
            twins = [base[:-len(BAD)] + PART]
        else:
            twins = [base + sfx for sfx in _TWINS]
        twins = [compat.join(d, t) for t in twins if t in have]
        if (base in have and twins) or (base + compat.CP) in have:
            try:
                if compat.unshare(compat.join(d, base), twins):
                    n += 1
            except OSError:
                pass                  # as it was; the next start tries again
    return n


def sweep(root):
    """Remove what a power cut can leave beside the rides: half-written
    copies (<name>.fit.new of a clock correction, <name>.fit.tmp of a
    repair, <id>.fit.mrg of a merge: one that was read back and journaled
    has been given its name by merge.recover before this runs) and
    checkpoints whose .part has gone. Called once at start, before the
    repair and before a ride can be recorded. -> files removed."""
    d = compat.join(root, RIDES_DIR)
    names = compat.listdir(d)
    have = set(names)
    n = 0
    for name in names:
        if name.endswith(".fit" + NEW) or name.endswith(".fit.tmp") or \
                name.endswith(".fit" + MRG) or \
                name.endswith(".fit" + CK) and (name[:-len(CK)] + PART) not in have:
            if compat.remove(compat.join(d, name)):
                n += 1
    return n


def repair(part_path, final_path=None, profile=None):
    """Finish a cut-off .fit.part; returns the finished path or None.

    With a checkpoint sidecar (<name>.fit.ckpt, written at every sync) only the
    messages after its offset are scanned, the CRC continues from the saved
    one, the totals come from the ride's own accumulators, and the end
    messages are written in place; the finished file is then read back
    (fit.check). Without a checkpoint (or with a bad one, or when the file
    does not read back) the whole file is read and copied, message by
    message, past any damaged region (_repair_full). A file without any
    record is removed; a damaged original is kept as <name>.fit.bad
    (decision 261230-164500-154).

    A sidecar whose newest slot is a journal ("done": the recorder closed
    the file whole and a clock correction is left to do) gets that
    correction instead (_repair_done).
    """
    if final_path is None:
        final_path = part_path[:-len(PART)] if part_path.endswith(PART) else part_path + ".fit"
    ck = read_checkpoint(ck_path(part_path))
    if ck is not None and ck.get("done"):
        return _repair_done(part_path, ck, profile)
    if ck is not None:
        try:
            r = _repair_tail(part_path, final_path, profile, ck)
        except (OSError, ValueError, IndexError, KeyError, TypeError):
            r = None
        if r is not None:
            _remove_quiet(ck_path(part_path))
            return r or None
    r = _repair_full(part_path, final_path, profile)
    _remove_quiet(ck_path(part_path))
    return r


def _finish(w, rb, profile):
    if not rb.session:
        t_end = rb.last_ts + fit.EPOCH_UNIX
        # elapsed runs to the last message (a pause event after the last
        # record counts), from the first timestamped one (the start)
        if rb.first_ts is not None:
            span = (rb.last_ts - rb.first_ts) * 1000
            if span > rb.total.elapsed_ms:
                rb.total.elapsed_ms = span
        w.write(L_EVENT, EVENT, (rb.last_ts, EVENT_TIMER, EVT_STOP_ALL, 0, 0))
        if rb.lap.timer_ms:
            rb.lap.trigger = LAP_END
            rb.lap.index = rb.laps
            w.write(L_LAP, LAP, lap_values(rb.lap, t_end, None, rb.sport))
            rb.laps += 1
        write_end_messages(w, rb.total, t_end, rb.laps, profile, 0, None, rb.sport)
    elif not rb.activity:
        w.write(L_ACTIVITY, ACTIVITY, (rb.last_ts, rb.total.timer_ms, 1, 0, EVENT_ACTIVITY,
                                        EVT_STOP, rb.last_ts))


def _repair_tail(part_path, final_path, profile, ck):
    """The repair from a checkpoint. -> the finished path, "" when the file
    held no ride and was removed, None when the full repair has to do it
    (nothing the full repair needs has been lost by then)."""
    off = ck["off"]
    size = compat.file_size(part_path)
    if size is None or off < fit.HEADER_SIZE or off > size:
        return None
    if size - off > TAIL_MAX:
        return None                   # checkpoints stopped long before the end
    defs = {}
    for loc in ck["defs"]:
        m = LOCAL_MESGS.get(loc)
        if m is None:
            return None
        defs[loc] = fit.mesg_def(m)
    f = open(part_path, "rb")
    try:
        head = f.read(HEAD_READ)
        f.seek(off)
        tail = f.read()
    finally:
        f.close()
    rb = _Rebuild()
    rb.seed(ck)
    # the ride's type as the file's head says it: the head is changed before
    # the checkpoint that names the new type is written, so after a cut
    # between the two the head is right and the checkpoint is not
    sp = _head_sport(head)
    if sp is not None:
        rb.sport = sp
    good = fit.scan(tail, rb.msg, defs)
    if len(tail) - good > BAD_KEEP:
        return None                   # more than a torn write after the last message
    if rb.total.timer_ms == 0 and not rb.session:
        compat.remove(part_path)      # nothing ridden: no file
        return ""
    end = off + good
    w = _TailWriter(part_path, end, fit.crc16(ck["crc"], tail, 0, good))
    del tail
    _finish(w, rb, profile)
    w.close()
    if compat.file_size(part_path) > w.end:
        # bytes of a torn write remain past the new end and this port's files
        # cannot be truncated: copy the finished part
        tmp = final_path + ".tmp"
        try:
            _copy_prefix(part_path, tmp, w.end)
            if not _reads_back(tmp):
                _remove_quiet(tmp)
                return None
            compat.rename(tmp, final_path)
        except OSError:
            _remove_quiet(tmp)
            raise
        compat.remove(part_path)
    else:
        if not _reads_back(part_path):
            # the part before the checkpoint is not what was written (the
            # CRC or a message boundary): the full repair goes through it
            return None
        compat.rename(part_path, final_path)
    return final_path


def _head_sport(head):
    """(sport, sub_sport) of the sport message in the first bytes of a ride
    file, or None."""
    found = []

    def on(g, f):
        if g == 12 and not found and f.get(0) is not None:
            found.append((f[0], SUB_SPORT_GENERIC if f.get(1) is None else f[1]))
    try:
        fit.scan(head, on)
    except (IndexError, ValueError):
        pass
    return found[0] if found else None


def _reads_back(path):
    """True when `path` is a whole FIT file with a record (fit.check)."""
    try:
        return fit.check(path)[0] > 0
    except ValueError:
        return False


def _copy_prefix(src, dst, n):
    fi = open(src, "rb")
    try:
        fo = open(dst, "wb")
        try:
            while n > 0:
                b = fi.read(4096 if n > 4096 else n)
                if not b:
                    break
                fo.write(b)
                n -= len(b)
            compat.fsync(fo)
        finally:
            fo.close()
    finally:
        fi.close()


def bad_path(part_path):
    """Where repair() keeps a .part it could not read whole: <name>.fit.bad."""
    if part_path.endswith(PART):
        return part_path[:-len(PART)] + BAD
    return part_path + BAD


_ASSUMED = []


def _assumed():
    """The layouts this firmware writes, by local number (fit.Salvage)."""
    if not _ASSUMED:
        d = {}
        for loc in LOCAL_MESGS:
            d[loc] = fit.definition(LOCAL_MESGS[loc])
        _ASSUMED.append(d)
    return _ASSUMED[0]


def _repair_full(part_path, final_path, profile):
    """The repair without a checkpoint: every message of the file that can
    be read is copied to <final>.tmp, in pieces (no file-sized buffer), and
    the missing lap, session and activity are added from the records. Where
    the messages stop making sense the reader looks for the place they go on
    (fit.Salvage), so a damaged region costs what lies in it, not the rest
    of the ride. The copy is read back (fit.check) before it gets its name.

    The original is removed only when nothing of it was left out; otherwise
    (bytes skipped inside the file, more than BAD_KEEP unreadable bytes at
    its end, a damaged header, or a copy that does not read back) it is kept
    as <name>.fit.bad, which the repair does not try again and Rides >
    Unreadable parts lists. A file in which no record is found is removed
    when it is smaller than BAD_KEEP and kept as .bad otherwise.
    -> the finished path or None."""
    size = compat.file_size(part_path) or 0
    tmp = final_path + ".tmp"
    rb = _Rebuild()
    w = None
    f = open(part_path, "rb")
    try:
        sv = fit.Salvage(f, size, _assumed())
        w = _CopyWriter(tmp)
        held = None               # an activity message, until its session is known
        while True:
            m = sv.next()
            if m is None:
                break
            local, d, buf, p = m
            if held is not None:
                w.raw(*held)
                rb.activity = True
                held = None
            g = d[0]
            if not w.data_size and g != 0:
                # the file's head was in a damaged region: a reader needs a
                # file_id, so the head is written again, dated by this message
                t = sv.last_ts
                write_header_messages(
                    w, NO_UTC_BASE if t is None else t + fit.EPOCH_UNIX, profile)
            if g == 34:
                held = (local, d[3], bytes(buf[p:p + d[1]]), 0, d[1])
                continue
            rb.msg(g, fit._unpack_fields(d[4], buf, p))
            w.raw(local, d[3], buf, p, d[1])
        if held is not None and rb.session:
            w.raw(*held)
            rb.activity = True
        damaged = (sv.skipped > 0 or sv.tail > BAD_KEEP or not sv.header_ok) and size > BAD_KEEP
        if rb.total.timer_ms == 0 and not rb.session:
            ok = False
        else:
            _finish(w, rb, profile)
            w.close()
            ok = _reads_back(tmp)
            if not ok:
                damaged = True        # a ride was found and its copy is not whole
    except Exception:
        # a storage error, no memory: the part stays as it is for the next
        # start, and no copy is left beside it
        f.close()
        if w is not None and w.f is not None:
            try:
                w.f.close()
            except OSError:
                pass
        _remove_quiet(tmp)
        raise
    f.close()
    if not ok:
        if w.f is not None:
            try:
                w.f.close()
            except OSError:
                pass
        _remove_quiet(tmp)
        if damaged:
            # it may hold a ride a tool can still get at: kept under a name
            # the repair does not try again (reliability review R15)
            compat.rename(part_path, bad_path(part_path))
        else:
            compat.remove(part_path)
        return None
    compat.rename(tmp, final_path)
    if damaged:
        compat.rename(part_path, bad_path(part_path))
    else:
        compat.remove(part_path)
    return final_path


class _RepairWriter(fit.Writer):
    """A Writer of the repair. Its messages are packed in buffers of its
    own: Mesg.pack fills the one buffer of its message type, and Writer.write
    takes the bytes from it a few bytecodes later. The repair runs in its
    own thread on the device while a ride that is on packs the same types
    (EVENT, LAP, SESSION ...), so a thread switch between the two steps could
    put one file's values into the other (fable review 261230 ride-3). A
    copy of each type per repaired file costs the live ride nothing."""

    def _own_init(self):
        self._local = [None] * 16
        self._buf = bytearray()
        self._own = [None] * 16       # per local number: (the type, this writer's copy)

    def _mesg(self, local, mesg):
        o = self._own[local]
        if o is None or o[0] is not mesg:
            o = (mesg, Mesg(mesg.global_num, mesg.fields))
            self._own[local] = o
        return o[1]

    def write(self, local, mesg, values):
        fit.Writer.write(self, local, self._mesg(local, mesg), values)


class _TailWriter(_RepairWriter):
    """Writer that appends at `end` of an existing file, the CRC so far given."""

    def __init__(self, path, end, crc):
        self.path = path
        self.f = open(path, "r+b")
        self.f.seek(end)
        self._own_init()
        self.crc = crc
        self.data_size = end - fit.HEADER_SIZE
        self._size = end
        self.end = end

    def close(self):
        self.flush(False)
        self.f.write(struct.pack("<H", self.crc))
        self.end = fit.HEADER_SIZE + self.data_size + 2
        trunc = getattr(self.f, "truncate", None)
        if trunc is not None:
            trunc()                 # drop what a torn write left past the new end
        self.f.seek(0)
        self.f.write(fit.header(self.data_size))
        compat.fsync(self.f)
        self.f.close()
        self.f = None


class _CopyWriter(_RepairWriter):
    """Writer of the full repair's copy: messages read from the damaged
    file go in as they are (raw), each under the definition it was read
    with, written when it is not the one in force; the end messages are
    added as by any Writer."""

    def __init__(self, path):
        self.path = path
        self.f = open(path, "wb")
        self._own_init()
        self._raw = [None] * 16       # definition bytes in force per local number
        self.crc = 0
        self.data_size = 0
        self._size = fit.HEADER_SIZE
        try:
            self.f.write(fit.header(0))
        except OSError:
            self.f.close()
            self.f = None
            _remove_quiet(path)
            raise

    def raw(self, local, defn, src, start, size):
        """Add the data message src[start:start + size] under `defn`."""
        buf = self._buf
        n = len(buf)
        if self._raw[local] != defn:
            buf.append(0x40 | local)
            buf.extend(defn)
            self._raw[local] = defn
            self._local[local] = None
        buf.append(local)
        buf.extend(memoryview(src)[start:start + size])
        self.crc = fit.crc16(self.crc, buf, n)
        self.data_size += len(buf) - n
        if len(buf) >= 4096:
            self.flush(False)

    def write(self, local, mesg, values):
        m = self._mesg(local, mesg)
        if self._raw[local] == m.definition:
            self._local[local] = m        # the same layout is in force: no second definition
        else:
            self._raw[local] = m.definition
        fit.Writer.write(self, local, m, values)


def recover(root, profile=None):
    """Repair every unfinished ride under <root>/c706/rides; returns their paths."""
    d = compat.join(root, RIDES_DIR)
    out = []
    for name in compat.listdir(d):
        if name.endswith(".fit" + PART):
            p = compat.join(d, name)
            try:
                r = repair(p, None, profile)
            except (OSError, ValueError, IndexError):
                r = None
            if r:
                out.append(r)
    return out


def repair_steps(paths, profile=None):
    """Generator for a background thread or task: repairs the .fit.part
    files in `paths` one at a time, yielding (part path, finished path or
    None) after each, so the caller can stop or yield between them. Errors
    are yielded as (part path, None) too: every exception but MemoryError,
    so one file that cannot be repaired does not block the ones after it at
    every start (reliability review R15)."""
    for p in paths:
        try:
            r = repair(p, None, profile)
        except MemoryError:
            raise                     # the caller collects and goes on (c706.main)
        except Exception:             # noqa: BLE001 - one bad file must not block the rest
            r = None
        yield p, r


async def recover_async(root, profile=None):
    """recover() for a background task: yields to the other tasks before
    each file. With checkpoints each repair reads and scans only about the
    last 10 s of its ride; a .part from before checkpoints (or with a bad
    one) is still scanned whole in one go."""
    import asyncio
    d = compat.join(root, RIDES_DIR)
    out = []
    for name in compat.listdir(d):
        if name.endswith(".fit" + PART):
            await asyncio.sleep(0)
            p = compat.join(d, name)
            try:
                r = repair(p, None, profile)
            except (OSError, ValueError, IndexError):
                r = None
            if r:
                out.append(r)
    return out


def list_rides(root):
    d = compat.join(root, RIDES_DIR)
    return [n for n in compat.listdir(d) if n.endswith(".fit")]
