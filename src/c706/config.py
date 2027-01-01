# SPDX-License-Identifier: GPL-3.0-or-later
"""Page configuration (pages.json) and display settings (settings.json).

Both live in `<storage_root>/c706/config/`. pages.json follows the schema in
docs/design/architecture.md ("Page and field configuration"); settings.json
holds only the values that differ from SETTINGS_DEFAULTS, so a later change
of a default reaches devices that never touched that setting.

Writes are atomic: a temp file is written and renamed over the old one
(MicroPython/FatFS cannot rename onto an existing name, so it removes first).

Validation never raises on bad input: unknown pages, sources, units and styles
are dropped or replaced so that what loads is always drawable.
"""

import json

from c706 import compat
from c706.ui import layouts

VERSION = 1
MAX_PAGES = 12
WINDOW_MIN = 30
WINDOW_MAX = 600
WINDOW_DEFAULT = 120
WINDOWS = (30, 60, 120, 300, 600)
STYLES = ("plain", "graph", "solid")
PAGE_TYPES = ("data", "map", "music", "gnss")
ORIENTS = ("heading", "north")
# map labels per map page (decision 261229-172445-72): "on" (default, absent:
# at most 8), "few" (at most 4), "off"
MAP_LABELS = ("on", "few", "off")
ZOOM_MIN = 8
ZOOM_MAX = 18
ZOOM_DEFAULT = 15
# chart scale of the climb and route profile fields (field key "scale", metres
# shown ahead; absent = the automatic scale: to the top of the climb, or the
# whole route). Hold D / E on the page to change it (c706.ui.route_view).
CLIMB_SCALES = (500, 1000, 2000, 5000, 10000)
PROFILE_SCALES = (5000, 10000, 20000, 50000, 100000)

# filler sources used when a layout grows, in order of preference
FILLERS = ("speed", "distance", "ride_time", "hr", "power", "cadence", "alt",
           "clock", "speed_avg", "ascent", "calories", "elapsed")


def _f(src, style=None, window=None):
    d = {"src": src}
    if style is not None:
        d["style"] = style
    if window is not None:
        d["window"] = window
    return d


def default_pages():
    """The pages a fresh device starts with (fresh objects on every call)."""
    return {
        "version": VERSION,
        "pages": [
            {"type": "data", "layout": "6", "fields": [
                _f("power_3s", "graph", 120), _f("hr", "solid"),
                _f("speed"), _f("distance"),
                _f("ride_time"), _f("cadence"),
            ]},
            {"type": "data", "layout": "8", "fields": [
                _f("speed"), _f("speed_avg"),
                _f("distance"), _f("ride_time"),
                _f("power_avg"), _f("np"),
                _f("hr_avg"), _f("calories"),
            ]},
            {"type": "map", "zoom": ZOOM_DEFAULT, "orient": "heading", "fields": [
                _f("speed"), _f("distance"),
            ]},
            # the climb page (decision 261228-181031-01): the climb and the route
            # profile; hold D / E to change their scale
            {"type": "data", "layout": "2", "fields": [
                _f("climb"), _f("route_profile"),
            ]},
            {"type": "data", "layout": "3", "fields": [
                _f("power_10s", "graph", 300), _f("hr", "graph", 300), _f("speed"),
            ]},
            {"type": "data", "layout": "5", "fields": [
                _f("alt", "graph", 600),
                _f("grade"), _f("ascent"),
                _f("descent"), _f("distance"),
            ]},
        ],
    }


# Display settings. Rider and ride settings (units, clock format, time zone,
# auto-pause, auto-lap) live in the rider profile (telemetry.profile).
SETTINGS_DEFAULTS = {
    "theme": "day",            # day | night
    "palette": "standard",     # colour vision: standard | redgreen | blueyellow | contrast (c706.ui.palette)
    "backlight": 60,           # percent, BACKLIGHT_MIN..100
    # HR and power bars (c706.ui.bars, decision 20): a thin zone-coloured line
    # under the status bar (HR) and near the bottom edge (power)
    "hr_bar": False,
    "power_bar": False,
    "hr_bar_scale": "rest_max",   # rest_max: resting..max HR; zones: zone 1 floor..zone 5 top
    "power_bar_max": 150,      # bar end in % of FTP
    "power_bar_avg": "3s",     # 0s (instant) | 3s | 10s
    "bar_labels": True,        # value at the end of each bar
    "bar_size": "thin",        # thin | medium
    # ANT+ radar bar (c706.ui.radar, decision 261229-070000-46): approaching
    # vehicles on a strip along one edge, shown only while there are any
    "radar_bar": True,
    "radar_side": "right",     # right | left
    # status-bar battery (c706.ui.statusbar, decision 140): the percentage with
    # a small battery mark, or the battery gauge alone
    "battery_show": "percent", # percent | icon
    # riding safety and alerts (UX review fixes, decision 26)
    "zone_badge": True,        # "Z4" badge in zone-coloured cells
    "touch_ride": "map",       # touch while riding: on | map (map +/- only) | off
    "menu_timeout_s": 30,      # menus close after this long without input while riding; 0 = never
    "moving_prompt": True,     # "Moving, ride not started" banner (c706.ui.alerts)
    "pause_warning": True,     # "Ride paused" banner while moving with the ride paused by hand
    "alert_sensors": True,     # sensor lost / back banners
    "alert_gnss": True,        # GNSS lost / back banners while riding
    "alert_battery": True,     # device battery 20 / 10 / 5 %
    "setup_done": False,       # first-run setup finished or skipped
    # power policy (battery review fixes, decision 27; c706.power)
    "backlight_timeout": 15,   # s without input or alert before dimming; 0 = always on
    "backlight_dim": 15,       # dimmed level, percent (not off: the panel may not be transflective)
    "backlight_night": 30,     # level between sunset and sunrise, percent (never above "backlight")
    "auto_night": True,        # night level from sunset / sunrise at the GNSS position
    "auto_off_min": 15,        # stopped, no input, no movement, on battery: power off; 0 = never
    "gnss_power": "normal",    # normal | save ($PAIR732 adaptive low power, untested)
    # constellations the receiver searches besides GPS (always on); Menu > GNSS,
    # c706.ui.gnss_menu, decision 261231-197 ($PAIR066; the receiver takes only
    # some sets: SEARCH_SETS in c706.devices.gnss). Default GPS + Galileo +
    # BeiDou (decision 261231-200): GLONASS is L1-only on this receiver and
    # QZSS serves Asia-Oceania, not the UK, the EU or the Canaries.
    "gnss_glonass": False,
    "gnss_galileo": True,
    "gnss_beidou": True,
    "gnss_qzss": False,
    # the switches above were set by the rider (or by a settings file written
    # before decision 261231-200, migrated at load): absent ones mean today's
    # defaults. Set by Settings.set(); not shown anywhere.
    "gnss_chosen": False,
    "cpu_power_save": True,    # CPU 80..240 MHz frequency scaling (device)
    "power_log": True,         # one line a minute to c706/logs/power.csv
    # sensor debug log (c706.diag.sensorlog, decision 261229-165547-79): every
    # ANT+ page, channel event, BLE notification and UART health second to
    # c706/logs/sensors.slg (Menu > Sensors)
    "sensor_log": False,
    # routes and climbs (c706.route, docs/design/routes.md)
    "climb_auto": False,       # switch to the climb page when a climb of the route starts (Menu > Routes)
    "climb_size": "all",       # climbs shown: all (score 1500+) | medium (3500+) | large (8000+)
    # navigation (c706.route.guide, docs/design/routing.md; Menu > Navigation)
    "nav_routing": True,       # find routes on the device; off: straight-line guidance
    "nav_reroute": True,       # find a way back when off the route
    "nav_big": 1,              # road preferences: 0 None, 1 Less, 2 More (c706.routing.profile)
    "nav_small": 2,
    "nav_paths": 1,            # paths and tow paths
    "nav_cycle": 2,            # cycle lanes
    "nav_gravel": 0,
    "nav_offroad": 0,
    "nav_steps": False,        # allow steps and ferries
    # phone link (c706.phone, docs/design/media.md)
    "track_popup": True,       # small banner when the phone's track changes
    # sounds (c706.sound, docs/design/audio.md, decision 261229-084205-54):
    # the master switch, the volume, radar cues while silenced, one switch
    # per category (c706.sound.cues.CATEGORIES)
    "sounds": True,
    "sound_volume": "medium",  # quiet | low | medium | high
    "sound_radar_keep": False, # radar vehicle cues even with "sounds" off
    "sound_nav": True,         # route end (turn cues when routes have them)
    "sound_ride": True,        # start, pause, resume, auto pause / resume, end
    "sound_lap": True,
    "sound_climb": False,      # climb start and top on a loaded route
    "sound_radar": True,       # vehicle approaching, fast vehicle
    "sound_radar_clear": True, # the last vehicle passed
    "sound_reminder": True,    # moving while paused or not started
    "sound_device": True,      # battery low / empty, storage, GNSS lost
    "sound_sensor": False,     # sensor lost (debounced), sensor battery low
    "sound_keys": False,       # a click on every key press
    # map installer (c706.maps.install): the catalogue's address; "" = the
    # firmware's default (install.CATALOG_URL)
    "map_catalog_url": "",
}

SETTINGS_CHOICES = {
    "theme": ("day", "night"),
    "palette": ("standard", "redgreen", "blueyellow", "contrast"),
    "hr_bar_scale": ("rest_max", "zones"),
    "power_bar_avg": ("0s", "3s", "10s"),
    "bar_size": ("thin", "medium"),
    "radar_side": ("right", "left"),
    "battery_show": ("percent", "icon"),
    "touch_ride": ("on", "map", "off"),
    "gnss_power": ("normal", "save"),
    "climb_size": ("all", "medium", "large"),
    "sound_volume": ("quiet", "low", "medium", "high"),
}

BACKLIGHT_MIN = 5              # percent: day and night level never go dark (a stored 0 loads as this)
SETTINGS_RANGES = {
    "backlight": (BACKLIGHT_MIN, 100),
    "power_bar_max": (100, 300),
    "menu_timeout_s": (0, 600),
    "backlight_timeout": (0, 600),
    "backlight_dim": (0, 100),
    "backlight_night": (BACKLIGHT_MIN, 100),
    "auto_off_min": (0, 240),
    "nav_big": (0, 2),
    "nav_small": (0, 2),
    "nav_paths": (0, 2),
    "nav_cycle": (0, 2),
    "nav_gravel": (0, 2),
    "nav_offroad": (0, 2),
}
NAV_KEYS = ("nav_routing", "nav_reroute", "nav_big", "nav_small", "nav_paths", "nav_cycle",
            "nav_gravel", "nav_offroad", "nav_steps")
POWER_BAR_MAX = (100, 120, 150, 200, 250, 300)
BAR_KEYS = ("hr_bar", "power_bar", "hr_bar_scale", "power_bar_max", "power_bar_avg",
            "bar_labels", "bar_size")
RADAR_KEYS = ("radar_bar", "radar_side")
# settings key -> c706.devices.gnss SYS_* bit (GPS is always searched)
GNSS_SYS_KEYS = (("gnss_glonass", 2), ("gnss_galileo", 3), ("gnss_beidou", 4), ("gnss_qzss", 5))
# the switches' defaults before decision 261231-200 (every system on): a
# settings file without "gnss_chosen" that stores some switch was written
# then, and the switches it leaves out had these values
GNSS_OLD_DEFAULTS = {"gnss_glonass": True, "gnss_galileo": True, "gnss_beidou": True,
                     "gnss_qzss": True}
SOUND_KEYS = ("sounds", "sound_volume", "sound_radar_keep", "sound_nav", "sound_ride",
              "sound_lap", "sound_climb", "sound_radar", "sound_radar_clear", "sound_reminder",
              "sound_device", "sound_sensor", "sound_keys")

# defaults that differ per board (hal.board); the simulator shows the bars
# (setup_done: the simulator and the tests start without the first-run setup;
# it is in the menu under Rider profile)
BOARD_DEFAULTS = {
    "sim": {"hr_bar": True, "power_bar": True, "setup_done": True},
    "test": {"setup_done": True},
}


# ---------------------------------------------------------------- registries

def _registries(sources, units):
    if sources is None:
        try:
            from c706.telemetry.sources import SOURCES as sources
        except ImportError:
            sources = None
    if units is None:
        try:
            from c706.telemetry.units import UNITS as units
        except ImportError:
            units = None
    return sources, units


def source_ok(sources, sid):
    if sources is None:
        return isinstance(sid, str) and len(sid) > 0
    try:
        return sources[sid] is not None
    except (KeyError, TypeError):
        return False


def styles_for(src):
    """Styles a source supports (src: Source object or None when unknown)."""
    if src is None:
        return STYLES
    out = ["plain"]
    if getattr(src, "history", None):
        out.append("graph")
    if getattr(src, "zone", None):
        out.append("solid")
    return tuple(out)


# ---------------------------------------------------------------- validation

def validate_field(f, sources=None, units=None):
    """Return a cleaned copy of a field dict, or None if it cannot be shown."""
    if not isinstance(f, dict):
        return None
    sid = f.get("src")
    if not isinstance(sid, str) or not source_ok(sources, sid):
        return None
    out = {"src": sid}
    src = None
    if sources is not None:
        src = sources[sid]
    unit = f.get("unit")
    if isinstance(unit, str):
        if units is not None and src is not None:
            allowed = units.get(src.quantity, ())
            if unit in allowed:
                out["unit"] = unit
        elif units is None:
            out["unit"] = unit
    style = f.get("style", "plain")
    if style in styles_for(src) and style != "plain":
        out["style"] = style
    if out.get("style") == "graph":
        w = f.get("window", WINDOW_DEFAULT)
        if not isinstance(w, int) or isinstance(w, bool):
            w = WINDOW_DEFAULT
        if w < WINDOW_MIN:
            w = WINDOW_MIN
        if w > WINDOW_MAX:
            w = WINDOW_MAX
        out["window"] = w
    # the GNSS sky plot's orientation (c706.ui.gnss_view); north up when absent
    if sid == "gnss_sky" and f.get("orient") in ORIENTS:
        out["orient"] = f["orient"]
    sc = f.get("scale")
    if (sid == "climb" and sc in CLIMB_SCALES) or (sid == "route_profile" and sc in PROFILE_SCALES):
        if isinstance(sc, int) and not isinstance(sc, bool):
            out["scale"] = sc
    return out


def _fit_fields(fields, n, sources):
    """Pad or truncate a field list to n entries."""
    out = fields[:n]
    used = []
    for f in out:
        used.append(f["src"])
    for sid in FILLERS:
        if len(out) >= n:
            break
        if sid not in used and source_ok(sources, sid):
            out.append({"src": sid})
            used.append(sid)
    while len(out) < n:
        # registry smaller than the layout: repeat the first filler that exists
        sid = "speed"
        for cand in FILLERS:
            if source_ok(sources, cand):
                sid = cand
                break
        out.append({"src": sid})
    return out


def validate_page(p, sources=None, units=None):
    if not isinstance(p, dict):
        return None
    t = p.get("type")
    if t not in PAGE_TYPES:
        return None
    raw = p.get("fields")
    if not isinstance(raw, list):
        raw = []
    fields = []
    for f in raw:
        g = validate_field(f, sources, units)
        if g is not None:
            fields.append(g)
    if t == "data":
        layout = p.get("layout")
        if layout not in layouts.LAYOUTS:
            layout = "6"
        out = {"type": "data", "layout": layout,
               "fields": _fit_fields(fields, layouts.count(layout), sources)}
    elif t == "map":
        zoom = p.get("zoom", ZOOM_DEFAULT)
        if not isinstance(zoom, int) or isinstance(zoom, bool):
            zoom = ZOOM_DEFAULT
        zoom = min(max(zoom, ZOOM_MIN), ZOOM_MAX)
        orient = p.get("orient", "heading")
        if orient not in ORIENTS:
            orient = "heading"
        out = {"type": "map", "zoom": zoom, "orient": orient,
               "fields": fields[:layouts.MAP_FIELDS_MAX]}
        if p.get("labels") in ("few", "off"):
            out["labels"] = p["labels"]
    elif t == "gnss":
        # the GNSS page (c706.ui.pages.gnss): sky plot north up unless "heading"
        out = {"type": "gnss"}
        if p.get("orient") == "heading":
            out["orient"] = "heading"
    else:
        out = {"type": t}
    # "bars": false hides the HR / power bars on this page (default: shown
    # when they are on in the settings)
    if p.get("bars") is False:
        out["bars"] = False
    return out


def validate(data, sources=None, units=None):
    """Return a cleaned pages document; defaults when nothing usable remains."""
    sources, units = _registries(sources, units)
    if not isinstance(data, dict) or data.get("version") != VERSION:
        return _defaults_checked(sources, units)
    pages = data.get("pages")
    out = []
    if isinstance(pages, list):
        for p in pages:
            q = validate_page(p, sources, units)
            if q is not None:
                out.append(q)
            if len(out) >= MAX_PAGES:
                break
    if not out:
        return _defaults_checked(sources, units)
    return {"version": VERSION, "pages": out}


def _defaults_checked(sources, units):
    d = default_pages()
    out = []
    for p in d["pages"]:
        q = validate_page(p, sources, units)
        if q is not None:
            out.append(q)
    return {"version": VERSION, "pages": out}


# ---------------------------------------------------------------- files

def config_dir(root):
    return root + "/c706/config"


def pages_path(root):
    return config_dir(root) + "/pages.json"


def settings_path(root):
    return config_dir(root) + "/settings.json"


def atomic_write(path, text):
    """Write text to path through a temp file and a rename."""
    if "/" in path:
        compat.makedirs(path.rsplit("/", 1)[0])
    compat.atomic_write(path, text)


def read_json(path):
    text = compat.read_text(path)
    if not text:
        return None
    try:
        return json.loads(text)
    except ValueError:
        return None


def load_pages(root, sources=None, units=None):
    """Load and validate pages.json; defaults when absent or unreadable, or
    without storage (root None)."""
    data = read_json(pages_path(root)) if root is not None else None
    if data is None:
        return _defaults_checked(*_registries(sources, units))
    return validate(data, sources, units)


def save_pages(root, doc):
    if root is None:            # no storage: changes last until power-off
        return
    atomic_write(pages_path(root), json.dumps(doc))


def gnss_mask(get):
    """The constellation mask (bit SYS_*) the settings ask for; get(key) reads
    a setting. GPS (bit 1) is always in it."""
    m = 1 << 1
    for k, bit in GNSS_SYS_KEYS:
        if get(k):
            m |= 1 << bit
    return m


def new_page(kind):
    """A fresh page of the given type for the page editor."""
    if kind == "map":
        return {"type": "map", "zoom": ZOOM_DEFAULT, "orient": "heading",
                "fields": [_f("speed"), _f("distance")]}
    if kind == "music":
        return {"type": "music"}
    if kind == "gnss":
        return {"type": "gnss"}
    return {"type": "data", "layout": "4", "fields": [
        _f("speed"), _f("distance"), _f("ride_time"), _f("hr")]}


# ---------------------------------------------------------------- settings

def settings_defaults(board=None):
    """SETTINGS_DEFAULTS with the board's own defaults (BOARD_DEFAULTS) applied."""
    d = {}
    for k in SETTINGS_DEFAULTS:
        d[k] = SETTINGS_DEFAULTS[k]
    over = BOARD_DEFAULTS.get(board)
    if over:
        for k in over:
            d[k] = over[k]
    return d


def _migrate_gnss(values, stored):
    """Constellation switches of a settings file from before decision
    261231-200. A file that stores none of them had the old default (every
    system) and gets today's default. One that stores some was the rider's
    choice: the switches it leaves out keep their old default (on), and
    "gnss_chosen" marks the file as migrated. Returns True when it changed
    anything."""
    if not isinstance(stored, dict) or "gnss_chosen" in stored:
        return False
    keys = [k for k in GNSS_OLD_DEFAULTS if k in stored]
    if not keys:
        return False
    for k in GNSS_OLD_DEFAULTS:
        if k not in stored:
            values[k] = GNSS_OLD_DEFAULTS[k]
    values["gnss_chosen"] = True
    return True


class Settings:
    """Device settings with defaults; saves only changed values."""

    def __init__(self, root=None, values=None, board=None):
        self.root = root
        self.defaults = settings_defaults(board)
        self.values = {}
        for k in self.defaults:
            self.values[k] = self.defaults[k]
        self.migrated = False
        if values:
            self._merge(values)
            self.migrated = _migrate_gnss(self.values, values)
        # a migrated file is written back at the next save
        self.dirty = self.migrated

    def _merge(self, d):
        if not isinstance(d, dict):
            return
        for k in d:
            if k not in SETTINGS_DEFAULTS:
                continue
            v = d[k]
            dv = SETTINGS_DEFAULTS[k]
            if isinstance(dv, bool):
                if isinstance(v, bool):
                    self.values[k] = v
            elif isinstance(dv, (int, float)):
                if isinstance(v, (int, float)) and not isinstance(v, bool):
                    self.values[k] = type(dv)(v)
            elif k in SETTINGS_CHOICES:
                if v in SETTINGS_CHOICES[k]:
                    self.values[k] = v
            elif isinstance(v, type(dv)):
                self.values[k] = v
        for k in SETTINGS_RANGES:
            lo, hi = SETTINGS_RANGES[k]
            self.values[k] = min(max(self.values[k], lo), hi)

    @classmethod
    def load(cls, root, board=None):
        if root is None:        # no storage: defaults, save() does nothing
            return cls(None, None, board)
        return cls(root, read_json(settings_path(root)), board)

    def get(self, key):
        return self.values[key]

    def set(self, key, value):
        if self.values.get(key) != value:
            self.values[key] = value
            self.dirty = True
            if key in GNSS_OLD_DEFAULTS:
                self.values["gnss_chosen"] = True

    def delta(self):
        out = {}
        for k in self.values:
            if self.values[k] != self.defaults[k]:
                out[k] = self.values[k]
        return out

    def save(self):
        if self.root is None:
            self.dirty = False
            return
        atomic_write(settings_path(self.root), json.dumps(self.delta()))
        self.dirty = False
