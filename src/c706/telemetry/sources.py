# SPDX-License-Identifier: GPL-3.0-or-later
"""Data-field sources: what a page field can show.

SOURCES is an ordered, dict-like registry: SOURCES['power_3s'] is a Source,
iteration gives the ids in display order, SOURCES.values() the Sources,
SOURCES.category(name) the Sources of one chooser category (CATEGORIES).

Source members:
  id, label (long name, chooser), short (cell caption), quantity (units.UNITS
  key), units (allowed units, first = default; units.default_unit picks the
  imperial one when the profile says so), history (store channel graphed
  behind the value, or None), zone ('hr' | 'power' | None), category,
  read(tel, ride) -> value in base units or None.

Zone-unit sources (hr_zone, power_zone, hr_pct_max ...) return the raw bpm/W
so that zones.zone_of(src.zone, value) colours them; the unit does the
conversion when formatting.
"""

from c706.telemetry import units as _units

CATEGORIES = ("Power", "Heart rate", "Speed", "Cadence", "Distance", "Time", "Lap",
              "Elevation", "Energy", "Environment", "Gears", "Navigation", "E-bike",
              "Sensors", "Other")


class Source:
    def __init__(self, id_, label, short, quantity, read, history=None, zone=None,
                 units=None, category="Other"):
        self.id = id_
        self.label = label
        self.short = short
        self.quantity = quantity
        self.read = read
        self.history = history
        self.zone = zone
        self.units = units if units is not None else _units.UNITS[quantity]
        self.category = category

    def default_unit(self, profile=None):
        """First allowed unit, or its imperial counterpart for imperial profiles."""
        u = _units.default_unit(self.quantity, profile)
        # short distances (units[0] 'm') stay in metres
        if u != _units.UNITS[self.quantity][0] and u in self.units and self.units[0] != "m":
            return u
        return self.units[0]

    def format(self, tel, ride, unit=None, profile=None):
        """(text, suffix) of the current value."""
        if unit is None or unit not in self.units:
            unit = self.default_unit(profile)
        return _units.format(self.quantity, self.read(tel, ride), unit, profile)

    def __repr__(self):
        return "<Source %s>" % self.id


class Registry:
    def __init__(self):
        self._map = {}
        self._ids = []

    def add(self, src):
        if src.id in self._map:
            raise ValueError("duplicate source " + src.id)
        self._map[src.id] = src
        self._ids.append(src.id)
        return src

    def __getitem__(self, k):
        return self._map[k]

    def get(self, k, default=None):
        return self._map.get(k, default)

    def __contains__(self, k):
        return k in self._map

    def __iter__(self):
        return iter(self._ids)

    def __len__(self):
        return len(self._ids)

    def keys(self):
        return list(self._ids)

    def values(self):
        return [self._map[k] for k in self._ids]

    def items(self):
        return [(k, self._map[k]) for k in self._ids]

    def category(self, name):
        return [self._map[k] for k in self._ids if self._map[k].category == name]


SOURCES = Registry()


def _add(id_, label, short, quantity, read, history=None, zone=None, units=None,
         category="Other"):
    SOURCES.add(Source(id_, label, short, quantity, read, history, zone, units, category))


def _ch(name):
    return lambda tel, ride: tel.get(name)


# Sources whose reading tells a driver the value is on screen: id -> callable()
# with no arguments. c706.main sets "sats_view" to Gnss.want_view, so GSV
# comes from the receiver only while something shows it (decision 261231-198).
ON_READ = {}


def _ch_shown(name):
    def read(tel, ride):
        f = ON_READ.get(name)
        if f is not None:
            f()
        return tel.get(name)
    return read


def _rd(name):
    return lambda tel, ride: ride.get(name) if ride is not None else None


def _mean(ch, window):
    def f(tel, ride):
        if tel.get(ch) is None:
            return None
        h = tel.history(ch)
        return h.mean(window) if h is not None else None
    return f


def _sun(which):
    def f(tel, ride):
        if ride is None:
            return None
        if not ride.sun.has_position():
            ride.sun.set_position(tel.last("lat"), tel.last("lon"))
        r = ride.sun.today(tel.utc(), ride.profile.tz_min)
        if r is None:
            return None
        return r[which]
    return f


def _sun_left(tel, ride):
    """Seconds of daylight left (to sunset), 0 after sunset."""
    s = _sun(1)(tel, ride)
    now = tel.utc()
    if s is None or now is None:
        return None
    return s - now if s > now else 0


def _time_to_go(tel, ride):
    eta = tel.get("route_eta")
    now = tel.utc()
    if eta is None or now is None:
        return None
    return eta - now if eta > now else 0


def _gear_ratio(tel, ride):
    g = tel.get("gears")
    if g is None or len(g) < 4 or not g[2] or not g[3]:
        return None
    return g[2] / g[3]


def _gear(i):
    def f(tel, ride):
        g = tel.get("gears")
        if g is None or len(g) < 2 or not g[i]:
            return None
        return g[i]
    return f


# shift_batteries keys (c706.devices.axs.COMPONENTS) -> short names for the text field
_COMP_SHORT = {"rd": "RD", "fd": "FD", "left": "L", "right": "R", "shifter": "SH",
               "ext_left": "EL", "ext_right": "ER", "ext": "E", "system": "SYS"}


def _shift_bats(tel):
    b = tel.get("shift_batteries")
    return b if b else None


def _axs_lowest(tel, ride):
    """Lowest battery % of the shifting components (from shift_batteries)."""
    b = _shift_bats(tel)
    if b is None:
        return None
    low = None
    for e in b:
        if e[2] is not None and (low is None or e[2] < low):
            low = e[2]
    return low


def _axs_text(tel, ride):
    """'RD 80 FD 80 L 50 R 80': % per shifting component."""
    b = _shift_bats(tel)
    if b is None:
        return None
    parts = []
    for e in b:
        parts.append("%s %s" % (_COMP_SHORT.get(e[0], e[0][:3].upper()),
                                "--" if e[2] is None else "%d" % e[2]))
    return " ".join(parts)


def _shift_failures(tel, ride):
    f = tel.get("shift_failures")
    if f is None or len(f) < 2:
        return None
    return f[0] + f[1]


def _clock(tel, ride):
    return tel.utc()


# ---- Power ---------------------------------------------------------------
P = "Power"
_add("power", "Power", "PWR", "power", _ch("power"), "power", "power", category=P)
_add("power_3s", "Power 3s", "PWR 3s", "power", _mean("power", 3), "power", "power", category=P)
_add("power_10s", "Power 10s", "PWR 10s", "power", _mean("power", 10), "power", "power", category=P)
_add("power_30s", "Power 30s", "PWR 30s", "power", _mean("power", 30), "power", "power", category=P)
_add("power_avg", "Avg power", "AVG PWR", "power", _rd("power_avg"), None, "power", category=P)
_add("power_avg_nz", "Avg power (no zeros)", "AVG PWR>0", "power", _rd("power_avg_nz"), None, "power", category=P)
_add("power_max", "Max power", "MAX PWR", "power", _rd("power_max"), None, "power", category=P)
_add("np", "Normalized power", "NP", "power", _rd("np"), None, "power", category=P)
_add("if", "Intensity factor", "IF", "ratio", _rd("if"), category=P)
_add("tss", "Training stress score", "TSS", "count", _rd("tss"), category=P)
_add("kj", "Work", "WORK", "energy", lambda tel, ride: (ride.get("kj") / 4.184) if ride is not None and ride.get("kj") is not None else None,
     units=("kJ", "kcal"), category=P)
_add("power_zone", "Power zone", "PWR ZONE", "power", _ch("power"), "power", "power", units=("zone",), category=P)
_add("power_ftp", "Power %FTP", "%FTP", "power", _mean("power", 3), "power", "power", units=("%FTP",), category=P)
_add("power_wkg", "Power W/kg", "W/KG", "power", _mean("power", 3), "power", "power", units=("W/kg",), category=P)
_add("power_zone_time", "Time in power zone", "PWR Z TIME", "duration", _rd("power_zone_time"), category=P)
_add("balance", "Power balance", "BAL", "balance", _ch("balance"), category=P)
_add("balance_avg", "Avg balance", "AVG BAL", "balance", _rd("balance_avg"), category=P)
_add("torque_eff", "Torque effectiveness", "TE", "percent", _ch("torque_eff"), category=P)
_add("pedal_smooth", "Pedal smoothness", "PS", "percent", _ch("pedal_smooth"), category=P)

# ---- Heart rate ----------------------------------------------------------
H = "Heart rate"
_add("hr", "Heart rate", "HR", "hr", _ch("hr"), "hr", "hr", category=H)
_add("hr_avg", "Avg heart rate", "AVG HR", "hr", _rd("hr_avg"), None, "hr", category=H)
_add("hr_max", "Max heart rate", "MAX HR", "hr", _rd("hr_max"), None, "hr", category=H)
_add("hr_zone", "Heart rate zone", "HR ZONE", "hr", _ch("hr"), "hr", "hr", units=("zone",), category=H)
_add("hr_pct_max", "Heart rate %max", "HR %MAX", "hr", _ch("hr"), "hr", "hr", units=("%max",), category=H)
_add("hr_pct_lthr", "Heart rate %LTHR", "HR %LTHR", "hr", _ch("hr"), "hr", "hr", units=("%LTHR",), category=H)
_add("hr_pct_hrr", "Heart rate %HRR", "HR %HRR", "hr", _ch("hr"), "hr", "hr", units=("%HRR",), category=H)
_add("hr_zone_time", "Time in HR zone", "HR Z TIME", "duration", _rd("hr_zone_time"), category=H)

# ---- Speed ---------------------------------------------------------------
S = "Speed"
_add("speed", "Speed", "SPD", "speed", _ch("speed"), "speed", category=S)
_add("speed_avg", "Avg speed", "AVG SPD", "speed", _rd("speed_avg"), category=S)
_add("speed_avg_moving", "Avg moving speed", "AVG MOV", "speed", _rd("speed_avg_moving"), category=S)
_add("speed_max", "Max speed", "MAX SPD", "speed", _rd("speed_max"), category=S)
_add("speed_3s", "Speed 3s", "SPD 3s", "speed", _mean("speed", 3), "speed", category=S)
_add("vam", "Vertical speed (VAM)", "VAM", "vspeed", _rd("vam"), category=S)

# ---- Cadence -------------------------------------------------------------
C = "Cadence"
_add("cadence", "Cadence", "CAD", "cadence", _ch("cadence"), "cadence", category=C)
_add("cadence_avg", "Avg cadence", "AVG CAD", "cadence", _rd("cadence_avg"), category=C)
_add("cadence_avg0", "Avg cadence (with zeros)", "AVG CAD0", "cadence", _rd("cadence_avg0"), category=C)
_add("cadence_max", "Max cadence", "MAX CAD", "cadence", _rd("cadence_max"), category=C)

# ---- Distance ------------------------------------------------------------
D = "Distance"
_add("distance", "Distance", "DIST", "distance", _rd("distance"), category=D)

# ---- Time ----------------------------------------------------------------
T = "Time"
_add("ride_time", "Timer", "TIME", "duration", _rd("ride_time"), category=T)
_add("elapsed", "Elapsed time", "ELAPSED", "duration", _rd("elapsed"), category=T)
_add("moving_time", "Moving time", "MOVING", "duration", _rd("moving_time"), category=T)
_add("clock", "Time of day", "CLOCK", "clock", _clock, category=T)
_add("sunrise", "Sunrise", "SUNRISE", "clock", _sun(0), category=T)
_add("sunset", "Sunset", "SUNSET", "clock", _sun(1), category=T)
_add("daylight_left", "Time to sunset", "TO SUNSET", "duration", _sun_left, category=T)

# ---- Lap -----------------------------------------------------------------
L = "Lap"
_add("laps", "Laps", "LAPS", "count", _rd("laps"), category=L)
_add("lap_time", "Lap time", "LAP TIME", "duration", _rd("lap_time"), category=L)
_add("distance_lap", "Lap distance", "LAP DIST", "distance", _rd("lap_distance"), category=L)
_add("speed_lap", "Lap avg speed", "LAP SPD", "speed", _rd("lap_speed_avg"), category=L)
_add("power_lap", "Lap avg power", "LAP PWR", "power", _rd("lap_power_avg"), None, "power", category=L)
_add("np_lap", "Lap normalized power", "LAP NP", "power", _rd("lap_np"), None, "power", category=L)
_add("hr_lap", "Lap avg heart rate", "LAP HR", "hr", _rd("lap_hr_avg"), None, "hr", category=L)
_add("cadence_lap", "Lap avg cadence", "LAP CAD", "cadence", _rd("lap_cadence_avg"), category=L)
_add("ascent_lap", "Lap ascent", "LAP ASC", "altitude", _rd("lap_ascent"), category=L)
_add("prev_lap_time", "Last lap time", "LL TIME", "duration", _rd("prev_lap_time"), category=L)
_add("prev_lap_distance", "Last lap distance", "LL DIST", "distance", _rd("prev_lap_distance"), category=L)
_add("prev_lap_speed", "Last lap avg speed", "LL SPD", "speed", _rd("prev_lap_speed_avg"), category=L)
_add("prev_lap_power", "Last lap avg power", "LL PWR", "power", _rd("prev_lap_power_avg"), None, "power", category=L)
_add("prev_lap_hr", "Last lap avg heart rate", "LL HR", "hr", _rd("prev_lap_hr_avg"), None, "hr", category=L)

# ---- Elevation -----------------------------------------------------------
E = "Elevation"
_add("alt", "Altitude", "ALT", "altitude", _ch("alt"), "alt", category=E)
_add("ascent", "Total ascent", "ASCENT", "altitude", _rd("ascent"), category=E)
_add("descent", "Total descent", "DESCENT", "altitude", _rd("descent"), category=E)
_add("grade", "Grade", "GRADE", "grade", _ch("grade"), "grade", category=E)
_add("alt_max", "Max altitude", "MAX ALT", "altitude", _rd("alt_max"), category=E)
_add("alt_min", "Min altitude", "MIN ALT", "altitude", _rd("alt_min"), category=E)

# ---- Energy --------------------------------------------------------------
N = "Energy"
_add("calories", "Calories", "KCAL", "energy", _rd("calories"), units=("kcal",), category=N)
_add("kcal_h", "Calories per hour", "KCAL/H", "count", _rd("kcal_h"), category=N)

# ---- Environment ---------------------------------------------------------
V = "Environment"
_add("temp", "Temperature", "TEMP", "temperature", _ch("temp"), "temp", category=V)
_add("temp_avg", "Avg temperature", "AVG TEMP", "temperature", _rd("temp_avg"), category=V)
_add("temp_max", "Max temperature", "MAX TEMP", "temperature", _rd("temp_max"), category=V)
_add("temp_min", "Min temperature", "MIN TEMP", "temperature", _rd("temp_min"), category=V)

# ---- Gears ---------------------------------------------------------------
G = "Gears"
_add("gears", "Gears", "GEARS", "gears", _ch("gears"), category=G)
_add("gear_combo", "Gear teeth", "TEETH", "gears", _ch("gears"), units=("teeth", "index"), category=G)
_add("gear_ratio", "Gear ratio", "RATIO", "ratio", _gear_ratio, category=G)
_add("gear_front", "Front gear", "FRONT", "count", _gear(0), category=G)
_add("gear_rear", "Rear gear", "REAR", "count", _gear(1), category=G)
_add("bat_shift", "Shifting battery", "DI2 BAT", "percent", _ch("bat_shift"), category=G)
# SRAM AXS (c706.devices.axs): % per component from its battery status
_add("bat_axs", "AXS battery (lowest)", "AXS BAT", "percent", _axs_lowest, category=G)
_add("bat_axs_rd", "Rear derailleur battery", "RD BAT", "percent", _ch("bat_axs_rd"), category=G)
_add("bat_axs_fd", "Front derailleur battery", "FD BAT", "percent", _ch("bat_axs_fd"), category=G)
_add("bat_axs_left", "Left shifter battery", "LSHIFT BAT", "percent", _ch("bat_axs_left"), category=G)
_add("bat_axs_right", "Right shifter battery", "RSHIFT BAT", "percent", _ch("bat_axs_right"), category=G)
_add("shift_batteries", "Shifting batteries", "SHIFT BATS", "text", _axs_text, category=G)
_add("shift_failures", "Shift failures", "FAILS", "count", _shift_failures, category=G)

# ---- Navigation ----------------------------------------------------------
R = "Navigation"
_add("heading", "Heading", "HEADING", "heading", _ch("heading"), category=R)
_add("dist_to_go", "Distance to go", "TO GO", "distance", _ch("route_left"), category=R)
_add("time_to_go", "Time to go", "TIME TO GO", "duration", _time_to_go, category=R)
_add("eta", "Arrival time", "ETA", "clock", _ch("route_eta"), category=R)
_add("dist_next", "Distance to next turn", "NEXT", "distance", _ch("route_next"), units=("m", "km", "mi"), category=R)
_add("turn_next", "Next turn", "TURN", "text", _ch("route_turn"), category=R)
_add("off_route", "Off-course distance", "OFF", "distance", _ch("route_off"), units=("m", "km", "mi"), category=R)
# the straight line to the destination, or to the end of a loaded route
# (c706.route.guide; docs/design/routing.md, "Telemetry fields")
_add("dest_dist", "Distance to destination", "DEST", "distance", _ch("dest_dist"), category=R)
_add("dest_bearing", "Bearing to destination", "DEST BRG", "heading", _ch("dest_bearing"), category=R)
# routes and climbs (c706.route.nav puts the channels; docs/design/routes.md);
# route_profile and climb are drawn by c706.ui.route_view
_add("asc_to_go", "Ascent to go", "ASC TO GO", "altitude", _ch("route_asc_left"), category=R)
_add("climb_to_top", "Distance to top", "TO TOP", "distance", _ch("climb_left"), units=("m", "km", "mi"), category=R)
_add("climb_asc_to_top", "Ascent to top", "ASC TO TOP", "altitude", _ch("climb_asc_left"), category=R)
_add("route_profile", "Route profile", "PROFILE", "text", lambda tel, ride: None, category=R)
_add("climb", "Climb", "CLIMB", "text", lambda tel, ride: None, category=R)

# ---- E-bike --------------------------------------------------------------
# an e-bike's own system over ANT+ LEV (c706.devices.ant_profiles.LightEV,
# docs/design/ebike.md)
def _ebike_mode(tel, ride):
    """"Off", "2/3" (the second of three assist modes) or the bike's level."""
    m = tel.get("ebike_mode")
    if m is None:
        return None
    if m[0] == 0:
        return "Off"
    if m[1]:
        return "%d/%d" % (m[1], m[2])
    return "%d" % m[0]


def _motor_power(tel, ride):
    """Motor power worked out from the rider's power and the share the bike
    reports (motor of motor plus rider, whole percent): an estimate, coarse
    at high shares, and only right when `power` is this bike's rider power."""
    p = tel.get("power")
    a = tel.get("ebike_assist_pct")
    if p is None or a is None or a >= 100:
        return None
    w = p * a / (100.0 - a)
    return w if w <= 2000 else None


B = "E-bike"
_add("ebike_battery", "E-bike battery", "E-BIKE BAT", "percent", _ch("ebike_battery"), category=B)
_add("ebike_mode", "Assist mode", "ASSIST", "text", _ebike_mode, category=B)
_add("ebike_range", "E-bike range", "RANGE", "distance", _ch("ebike_range"), category=B)
_add("ebike_assist_pct", "Motor share", "MOTOR %", "percent", _ch("ebike_assist_pct"), category=B)
_add("ebike_motor_power", "Motor power (estimate)", "MOTOR", "power", _motor_power, category=B)
_add("ebike_speed", "E-bike speed", "E-BIKE SPD", "speed", _ch("ebike_speed"), category=B)
_add("ebike_odo", "E-bike odometer", "E-BIKE ODO", "distance", _ch("ebike_odo"), category=B)

# ---- Sensors -------------------------------------------------------------
X = "Sensors"
_add("battery", "Battery", "BATT", "percent", _ch("battery"), category=X)
_add("bat_hr", "HR strap battery", "HR BAT", "percent", _ch("bat_hr"), category=X)
_add("bat_power", "Power meter battery", "PWR BAT", "percent", _ch("bat_power"), category=X)
_add("bat_speed", "Speed sensor battery", "SPD BAT", "percent", _ch("bat_speed"), category=X)
_add("bat_cadence", "Cadence sensor battery", "CAD BAT", "percent", _ch("bat_cadence"), category=X)
_add("bat_radar", "Radar battery", "RDR BAT", "percent", _ch("bat_radar"), category=X)
_add("sats", "Satellites", "SATS", "count", _ch("sats"), category=X)
# GNSS diagnostics (docs/design/gnss-view.md); gnss_sky is drawn by c706.ui.gnss_view
_FIX_LABELS = ("No fix", "No fix", "2D", "3D", "DGPS", "RTK float", "RTK", "DR")


def _fix_type(tel, ride):
    v = tel.get("fix_type")
    return _FIX_LABELS[v] if v is not None and 0 <= v < 8 else None


_add("gnss_sky", "GNSS sky view", "GNSS", "text", _fix_type, category=X)
_add("sats_view", "Satellites in view", "IN VIEW", "count", _ch_shown("sats_view"), category=X)
_add("fix_type", "GNSS fix", "FIX", "text", _fix_type, category=X)
_add("hdop", "HDOP", "HDOP", "ratio", _ch("hdop"), category=X)
_add("pdop", "PDOP", "PDOP", "ratio", _ch("pdop"), category=X)
_add("gnss_acc", "GNSS accuracy", "GPS ACC", "distance", _ch("gnss_acc"), units=("m",), category=X)
_add("ttff", "Time to first fix", "TTFF", "duration", _ch("ttff"), category=X)
_add("radar","Vehicles behind", "RADAR", "count", _ch("radar"), category=X)
_add("radar_range", "Nearest vehicle", "VEH DIST", "distance", _ch("radar_range"), units=("m", "km", "mi"), category=X)

# ---- Other ---------------------------------------------------------------
_add("music", "Now playing", "MUSIC", "text", _ch("music"), category="Other")
