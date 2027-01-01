# SPDX-License-Identifier: GPL-3.0-or-later
"""The application: wires telemetry, ride, recorder, pages, menus and input.

    app = App(hal)
    app.on_key(idx, evt)       raw nRF key event (devices layer callback)
    app.frame(now_ms)          poll touch, handle input, draw, flush (UI task)
    await app.ui_task()        frames at up to 10 Hz, touch polled at ~30 Hz
    await app.stats_task()     ride.tick() once a second

Rendering: the current page (or the top of the menu stack) draws only what
changed and records dirty rectangles; the status bar and any popup or banner
are drawn over it, then the dirty rectangles are pushed with
hal.display.flush(). Field values are read every POLL_MS (4 Hz, the rate the
sensors deliver at); frames in between only handle input and animations.

Optional collaborators the app looks for (None when absent):
  app.media     phone media control (c706.phone.media.Media); NoMedia stub
  app.sensors   sensor pairing (interface in docs/design/ui.md, "Sensors")
  app.devices   object with power_off() (nRF power-off command)
  app.track / app.route   passed to the map view

Sounds: app.sound(cue) asks app.audio (c706.sound.Sound: settings gate,
priority queue, the "audio" task that plays through hal.audio); the cue
names are in c706.sound.cues. app.toggle_sounds() is the quick switch (top
of the page menu, the remote's "Sounds on / off" action).

The radar bar (ui/radar.py) is read on the poll frames and drawn over the
page after the pause frame, before the status bar, banners and popups; when
it hides, the page redraws only what lay under it (Page.uncover).

The page hint (ui/pagehint.py) shows the page position under the status bar
for 2 s after set_page() changed the page; it is drawn after the radar bar
and given back through Page.uncover in the same way.
"""

from c706 import compat
from c706 import config
from c706 import input as I
from c706.phone.media import NoMedia
from c706.telemetry import profile as P
from c706.telemetry.ride import Ride
from c706.telemetry.store import Telemetry
from c706.ui import pages as pagesmod
from c706.ui import theme as themes
from c706.ui import palette
from c706.ui.bars import Bars
from c706.ui.layouts import CONTENT_Y, SCREEN_H, SCREEN_W
from c706.ui.screen import Dirty
from c706.ui.statusbar import StatusBar

FRAME_MS = 100
TOUCH_MS = 33
TOUCH_MIN_SLEEP_MS = 8    # the UI task sleeps at least this long between touch polls
POLL_MS = 250
TRACK_S = 2
# decision 26 (UX review fixes)
FREE_WARN_BYTES = 16 * 1024 * 1024   # warn at ride start below this much free storage
POWER_HOLD_MS = 1500      # while riding, A must be held this long after the first hold
BOOT_HOLD_MS = 4000       # an A hold that starts this soon after start-up is the power-on hold
                          # event (about 0.5 s) before the power-off popup: 2 s in all
STATE_BANNER_MS = 2000    # "Ride started", "Paused", "Resumed"
LAP_BANNER_MS = 3000
MOVING_MS_PER_S = 0.8333  # 3 km/h in m/s: touch lock threshold
NOTES_MAX = 4             # queued banners
PAUSE_FRAME = 5           # px of the amber frame around ride pages while paused
TICK_STALL_MS = 5000      # a running ride without a recorded second for this long: an alert
STATE_EVENTS = {"start": "Ride started", "pause": "Paused", "resume": "Resumed",
                "autopause": "Auto pause", "autoresume": "Resumed"}



def _hms(s):
    """Seconds as h:mm:ss."""
    s = int(s)
    return "%d:%02d:%02d" % (s // 3600, (s // 60) % 60, s % 60)


def _log_exc(app, what, e):
    log = getattr(app.hal, "log", None)
    if log is not None:
        log("%s: %r" % (what, e))
    try:
        from c706.diag import crashlog
        crashlog.record("exception", what, tb=crashlog.format_exc(e))
    except Exception:
        pass

class App:
    def __init__(self, hal, tel=None, ride=None, profile=None, media=None, sources=None,
                 fonts=None, recorder=True):
        self.hal = hal
        self.clock = hal.clock
        self.root = hal.storage_root
        if profile is None:
            # no storage (no eMMC): defaults, nothing is saved
            profile = P.Profile() if self.root is None else P.Profile.load(P.profile_path(self.root))
        self.profile = profile
        self.tel = tel if tel is not None else Telemetry(hal.clock)
        self.ride = ride if ride is not None else Ride(self.tel, self.profile)
        if sources is None:
            from c706.telemetry.sources import SOURCES as sources
        self.sources = sources
        self.settings = config.Settings.load(self.root, getattr(hal, "board", None))
        if self.settings.migrated:
            # constellation switches of an older file kept as they were
            # (decision 261231-200): written now, so the file says so itself
            self._save_settings()
        palette.select(self.settings.get("palette"))   # colour vision (ui/palette.py)
        self.theme = themes.get(self.settings.get("theme"))
        if fonts is None:
            from c706.ui.text import Fonts
            fonts = Fonts()
        self.fonts = fonts
        self.bars = Bars(self)     # HR / power bars (ui/bars.py); before the pages
        from c706.ui.radar import RadarBar
        self.radar = RadarBar(self)   # ANT+ radar strip over the pages (ui/radar.py)
        from c706.ui.pagehint import PageHint
        self.page_hint = PageHint(self)   # page position after a page change (ui/pagehint.py)
        from c706.sound import Sound
        self.audio = Sound(self)      # sound cues (c706.sound; task started by c706.main)
        self.media = media if media is not None else NoMedia()
        self.sensors = None
        self._init_sensors()       # BLE agent block (sensor manager), see below
        self.devices = None
        self.track = None
        self._track_n = 0
        self.route = None
        self.route_marks = None    # the route's waypoints (c706.maps.marks.Marks), set by nav
        self.detour = None         # a second line on the map: the way back to the route, or
                                   # the straight line to a destination (c706.route.guide)
        self.user_pois = None      # the rider's POIs (c706.maps.userpois), loaded below
        self.load_user_pois()
        self.map_view = None
        self.map_packs = None
        self.nav = None            # routes and climbs (c706.route.nav); sets self.route
        self._init_nav()
        self.recorder = None
        if recorder and self.root is not None:
            self.recorder = self._make_recorder()
        self.history = None        # ride summaries (c706.record.history), shared per root
        if self.root is not None:
            try:
                from c706.record import history
                self.history = history.get(self.root)
            except ImportError:
                pass
        self._ride_route = None    # the route loaded when the ride started
        self.keys = I.Keys()
        self.touch = I.TouchTracker(drags=True)
        self.events = I.EventQueue()
        self._drag_d = None        # the stroke being dragged (input.Drag), None if swallowed
        self._drag_to = None       # the screen that claimed it
        self.dirty = Dirty()
        self.status = StatusBar(self)
        self.pages_doc = config.load_pages(self.root, self.sources)
        self.pages = []
        self.page_index = 0
        self.stack = []
        self.popup = None
        self.banner = None
        self.poll_now = True
        self.last_summary = None
        self.last_save = None     # recorder.SaveResult of the last ride ended here
        self.merge_job = None     # a merge of rides that is running (ui/ride_merge.py)
        self._closing = False     # power_off() has begun: no prompts
        self._rec_mark = None     # (recorder ticks, ms, ride tick call) for _ticks_stopped
        self.backlight_on = True
        self.powered_off = False
        self.frames = 0
        self.full_renders = 0
        self._full = True
        self._last_poll = None
        self._pending = []        # ride events from the stats task, handled by the UI
        self._pending_t = []      # their clock ms (old ride-state events show no banner)
        self.ride.listeners.append(self._ride_event)
        # UX review fixes (decision 26): alerts, banner queue, touch lock,
        # menu timeout, 2 s power-off hold while riding, remote page keys
        self.recorder_wanted = bool(recorder)
        self._notes = []          # queued banners: (title, text, kind, persistent, key, ms)
        self._input_ms = self.clock.ticks_ms()
        self._a_hold_ms = None    # when an A hold started while riding
        self._t_start = self.clock.ticks_ms()
        self._a_boot_hold = False # swallowing the A hold that powered the unit on
        self._touch_lock = False  # touch_locked() at the last speed reading
        self._remote = False      # handling a remote (AXS) button
        self._paused_drawn = False
        self.free_warn_bytes = FREE_WARN_BYTES
        from c706.ui.alerts import Alerts
        self.alerts = Alerts(self)
        self.build_pages()
        self.power = None          # power policy (c706.power): backlight, auto-off, battery
        self._init_power()
        self.apply_backlight()
        self._init_controls()      # AXS/Quarq agent block below
        if self.nav is not None:
            from c706.ui import nav_ui
            nav_ui.attach(self)    # route previews and their banner (docs/design/routing.md)
        self._first_run()

    def _init_nav(self):
        """Route manager (c706.route.nav.Nav): the active route of
        routes/index.json, progress, climbs; main.py runs its 1 Hz task."""
        try:
            from c706.route.nav import Nav
        except ImportError:
            return
        try:
            self.nav = Nav(self)
        except (OSError, ValueError, MemoryError):
            self.nav = None

    def _first_run(self):
        """First boot with storage: the setup list (c706.ui.setup), once."""
        if self.root is None or self.settings.get("setup_done"):
            return
        from c706.ui.setup import setup_menu
        m = setup_menu(self)
        # done once the list is left (Done, A, B, a swipe), not when it is
        # shown: set-up cut short by a reset or a power cut is offered again
        # (UX review 2 U8, finding 24a)
        m.on_close = self._setup_closed
        self.push(m)

    def _setup_closed(self):
        self.settings.set("setup_done", True)
        self._save_settings()

    # ------------------------------------------------------------ remote controls
    # AXS/Quarq agent (2026-12-28): remote buttons (SRAM AXS "ANT+ Function n"
    # events, see c706.controls and c706.devices.axs). Producers queue
    # (controls.EV_REMOTE, button, press) and (controls.EV_NOTE, title, text)
    # in self.events; handle() passes them to c706.controls, which feeds key
    # actions back through handle() as the equivalent key event.

    def _init_controls(self):
        self.controls = None
        self.capture = None
        self._ant = None
        try:
            from c706 import controls
            from c706.devices import axs
        except ImportError:
            return
        self.controls = controls.RemoteControls(self.root, self.clock, self.events.put)
        axs.define_channels(self.tel)
        axs.load_drivetrain(self.root)

    @property
    def ant(self):
        return self._ant

    @ant.setter
    def ant(self, mgr):
        # main.start_devices sets app.ant: subscribe to its decoder events
        self._ant = mgr
        if mgr is not None and self.controls is not None and hasattr(mgr, "add_event_handler"):
            mgr.add_event_handler(self.controls.ant_event)
        # gear changes (AXS, Di2) become FIT gear-change events while recording
        if mgr is not None and self.recorder is not None and hasattr(mgr, "add_shift_handler"):
            mgr.add_shift_handler(self.recorder.gear_change)

    def start_capture(self):
        """Raw ANT+ page log for completing the AXS / power tables (menu)."""
        from c706.controls import Capture
        if self.capture is not None or self._ant is None or self.root is None:
            return None
        self.capture = Capture(self.root, self.clock)
        try:
            path = self.capture.start()
        except OSError:
            self.capture = None
            return None
        self._ant.page_tap = self.capture.tap
        return path

    def stop_capture(self):
        if self.capture is None:
            return
        if self._ant is not None:
            self._ant.page_tap = None
        self.capture.stop()
        self.capture = None

    # ------------------------------------------------------------ end of the remote controls block

    def _make_recorder(self):
        try:
            from c706.record.recorder import Recorder
        except ImportError:
            return None
        try:
            r = Recorder(self.tel, self.ride, self.root)
        except (OSError, TypeError):
            return None
        r.devices = self._fit_devices
        r.position = self.position_e7     # records take the fix in integers (ride-5)
        return r

    def _fit_devices(self):
        """Sensors for the FIT device_info messages (whatever app.sensors is now)."""
        f = getattr(self.sensors, "fit_devices", None)
        return f() if f is not None else []

    # ------------------------------------------------------------ pages

    def build_pages(self):
        for p in self.pages:
            p.leave()
        self.pages = []
        lst = self.pages_doc["pages"]
        for i in range(len(lst)):
            self.pages.append(pagesmod.build(self, lst[i], i))
        if self.page_index >= len(self.pages):
            self.page_index = len(self.pages) - 1
        if self.page_index < 0:
            self.page_index = 0
        if self.pages:
            self.pages[self.page_index].enter()
        self._full = True

    @property
    def page(self):
        return self.pages[self.page_index] if self.pages else None

    def content_rect(self, cfg=None):
        """(y, h) of a page's content: below the status bar, between the HR and
        power bar strips when they are on (and not hidden on that page)."""
        return self.bars.rect(cfg)

    def pages_changed(self, rebuild=True):
        """The pages document was edited: validate, save, rebuild the screens."""
        v = config.validate(self.pages_doc, self.sources)
        lst = self.pages_doc["pages"]     # same list object: open menus keep it
        while lst:
            lst.pop()
        for p in v["pages"]:
            lst.append(p)
        self.pages_doc["version"] = v["version"]
        try:
            config.save_pages(self.root, self.pages_doc)
        except OSError:
            pass
        if rebuild:
            self.build_pages()

    def set_page(self, i):
        n = len(self.pages)
        if n == 0:
            return
        i %= n
        if i == self.page_index:
            return
        self.pages[self.page_index].leave()
        self.page_index = i
        self.pages[i].enter()
        if not self.stack:
            self._full = True
        self.page_hint.show()      # the page position, for 2 s (decision 139)

    def next_page(self):
        self.set_page(self.page_index + 1)

    def prev_page(self):
        self.set_page(self.page_index - 1)

    # ------------------------------------------------------------ screens

    def top(self):
        if self.stack:
            return self.stack[-1]
        return self.page

    def push(self, scr):
        if scr is None:
            return
        self._input_ms = self.clock.ticks_ms()     # the menu timeout counts from here
        self.page_hint.hide()
        if self.stack:
            self.stack[-1].leave()
        self.stack.append(scr)
        scr.enter()
        self.status.title = getattr(scr, "title", "") or ""
        self._full = True

    def pop(self, n=1):
        for _ in range(n):
            if not self.stack:
                break
            scr = self.stack.pop()
            scr.leave()
            f = getattr(scr, "on_close", None)
            if f is not None:
                f()                     # the screen is gone for good (not covered)
        if self.stack:
            self.stack[-1].enter()
            self.status.title = getattr(self.stack[-1], "title", "") or ""
        else:
            self.status.title = None
            if self.page is not None:
                self.page.enter()
        self._full = True

    def load_user_pois(self):
        """(Re)load the rider's POIs from <root>/c706/pois.json for the map
        (c706.maps.userpois); the map pages draw them again."""
        try:
            from c706.maps import userpois
            self.user_pois = userpois.marks(userpois.load(self.root))
        except (ImportError, MemoryError):
            self.user_pois = None
        for p in getattr(self, "pages", None) or ():
            if getattr(p, "kind", None) == "map":
                p._map_dirty = True

    def close_menus(self):
        if self.stack:
            self.pop(len(self.stack))

    def open_menu(self):
        from c706.ui.settings import main_menu
        self.push(main_menu(self))

    def page_editor(self, i):
        from c706.ui import pageedit
        if i is None:
            return pageedit.pages_menu(self)
        return pageedit.page_menu(self, i)

    def open_field_editor(self, page_i, field_i):
        from c706.ui import pageedit
        self.push(pageedit.field_menu(self, page_i, field_i))

    def summary_screen(self, summary, title="Ride saved", note=None):
        from c706.ui.pages.summary import SummaryScreen
        return SummaryScreen(self, summary, title, note)

    def popup_open(self, p):
        self.popup = p
        p.full = True

    def close_popup(self, p):
        if self.popup is p:
            self.popup = None
        elif self.banner is p:
            self.banner = None
        else:
            return
        t = self.top()
        if t is not None:
            t.invalidate()
        self.bars.invalidate()       # a banner covers the HR bar strip
        if self.banner is None and self._notes:
            self._next_note()

    # ------------------------------------------------------------ banners
    # Compact banners (ui/popups.Banner) placed over the least critical fields;
    # one at a time, the rest queued (at most NOTES_MAX). A persistent banner
    # (storage error) gives way to a new one and comes back after it.

    def banner_y(self, h):
        """Top of a banner h px high: at the top or the bottom of the content,
        whichever covers fewer live power / heart-rate fields (then fewer
        fields); the bottom on a tie and over menus."""
        t = self.top()
        if self.stack or t is None or not getattr(t, "is_page", False):
            return SCREEN_H - h
        y, ch = self.content_rect(t.cfg)
        top = 0
        bot = 0
        for c in getattr(t, "cells", ()):
            w = 1
            src = getattr(c, "src", None)
            sid = getattr(c, "sid", "") or ""
            if src is not None and src.quantity in ("power", "hr") and sid != "np" and \
                    "avg" not in sid and "max" not in sid and "lap" not in sid:
                w = 8
            ov = min(c.y + c.h, y + h) - max(c.y, y)
            if ov > 0:
                top += w * ov * c.w
            ov = min(c.y + c.h, y + ch) - max(c.y, y + ch - h)
            if ov > 0:
                bot += w * ov * c.w
        if top < bot:
            return y if y > CONTENT_Y else CONTENT_Y
        return y + ch - h

    def notify(self, title, text="", timeout_ms=6000):
        """Notification banner over the current screen (ANCS, warnings)."""
        self._queue(title, text, "note", False, None, timeout_ms)

    def alert(self, key, title, text="", kind="alert", persistent=False, sound=None):
        """Alert banner (c706.ui.alerts): queued behind the current one, or in
        its place when it has the same key; the sound hook rings at once."""
        if sound is not None:
            self.sound(sound)
        self._queue(title, text, kind, persistent, key, 5000 if text else 3000)

    def alert_shown(self, key):
        b = self.banner
        if b is not None and b.key == key:
            return True
        for n in self._notes:
            if n[4] == key:
                return True
        return False

    def clear_alert(self, key):
        """The condition behind an alert ended: drop its banner."""
        i = 0
        while i < len(self._notes):
            if self._notes[i][4] == key:
                self._notes.pop(i)
            else:
                i += 1
        b = self.banner
        if b is not None and b.key == key:
            self.close_popup(b)

    def sound(self, cue):
        """Ask for a sound cue (names in c706.sound.cues: "start", "lap",
        "radar", "storage", ...). The settings decide whether it sounds
        (c706.sound.Sound.gate); True when it was queued."""
        a = self.audio
        if a is None:
            return False
        return a.cue(cue)

    def set_sounds(self, on, banner=True):
        """The master sound switch (setting "sounds"), with a short banner;
        turning sounds on plays the confirmation cue, off stops what plays."""
        on = bool(on)
        self.settings.set("sounds", on)
        self._save_settings()
        if not on and self.audio is not None:
            self.audio.silence()
        if banner:
            from c706.ui.popups import Banner
            self.show_banner(Banner(self, "Sounds on" if on else "Sounds off", "",
                                    timeout_ms=STATE_BANNER_MS, kind="note"))
        if on:
            self.sound("sounds_on")

    def toggle_sounds(self):
        self.set_sounds(not self.settings.get("sounds"))

    def _queue(self, title, text, kind, persistent, key, timeout_ms):
        b = self.banner
        note = (title, text, kind, persistent, key, timeout_ms)
        # a low-priority banner (track popup, media key feedback) gives way at once
        if b is None or getattr(b, "low", False) or (key is not None and b.key == key):
            self._show_note(note)
            return
        pw = self.power
        if pw is not None and pw.reason == "battery":
            # the critical-battery shutdown is under way (5 s to power-off): what
            # it says is shown now, not behind a banner that outlasts it (04b)
            self._show_note(note)
            return
        if getattr(b, "persistent", False):
            self._show_note(note)        # the persistent one comes back afterwards
            return
        if len(self._notes) >= NOTES_MAX:
            self._notes.pop(0)
        self._notes.append(note)

    def _show_note(self, note):
        from c706.ui.popups import Banner
        b = self.banner
        if b is not None and getattr(b, "persistent", False) and b.key != note[4]:
            self._notes.insert(0, (b.title, b.line1, b.kind, True, b.key, 0))
        if b is not None:
            self.banner = None
            self._banner_closed()
        self.banner = Banner(self, note[0], note[1], timeout_ms=note[5], kind=note[2],
                             persistent=note[3], key=note[4])

    def _next_note(self):
        self._show_note(self._notes.pop(0))

    def _banner_closed(self):
        t = self.top()
        if t is not None:
            t.invalidate()
        self.bars.invalidate()

    def show_banner(self, b):
        """Show a lap or ride-state banner at once (a persistent banner waits)."""
        cur = self.banner
        if cur is not None:
            if getattr(cur, "key", None) is not None:
                # an alert comes back after the lap / ride-state banner
                self._notes.insert(0, (cur.title, cur.line1, cur.kind, cur.persistent, cur.key,
                                       cur.timeout_ms))
            self.banner = None
            self._banner_closed()
        self.banner = b

    # ------------------------------------------------------------ settings

    def set_theme(self, name):
        self.settings.set("theme", name)
        self.theme = themes.get(name)
        self._save_settings()
        self.restyle()

    def set_backlight(self, pct):
        pct = int(pct)
        if pct < config.BACKLIGHT_MIN:
            pct = config.BACKLIGHT_MIN  # 0 would leave a dark unit no key lights (24d)
        self.settings.set("backlight", pct)
        self._save_settings()
        self.backlight_on = True
        self.apply_backlight()

    def set_setting(self, key, value):
        """Change a settings.json value from the menus and apply it."""
        self.settings.set(key, value)
        self._save_settings()
        if key in config.BAR_KEYS:
            self.bars_changed()
        elif key in config.RADAR_KEYS:
            self.radar.configure()
        elif key == "zone_badge":
            self.restyle()
        elif key == "sound_volume":
            self.sound("sounds_on")          # a sample at the new volume
        elif key == "sensor_log":
            self.apply_sensor_log()
        elif key.startswith("gnss_") and key != "gnss_power":
            self.apply_gnss_systems()
        elif key == "palette":
            # colour vision: new theme colours at once, no restart (ui/palette.py)
            palette.select(value)
            self.theme = themes.get(self.settings.get("theme"))
            self.restyle()

    def set_gnss_systems(self, mask):
        """Menu > GNSS: the four constellation switches at once (a mask of
        1 << SYS_*), saved and sent to the receiver."""
        for k, bit in config.GNSS_SYS_KEYS:
            self.settings.set(k, bool(mask & (1 << bit)))
        self._save_settings()
        self.apply_gnss_systems()

    def apply_gnss_systems(self):
        """Ask the receiver for the constellations of the settings (Menu >
        GNSS; c706.devices.gnss.Gnss.request_systems, decision 261231-197)."""
        g = getattr(self, "gnss", None)
        if g is not None and hasattr(g, "request_systems"):
            g.request_systems(config.gnss_mask(self.settings.get))

    def apply_sensor_log(self):
        """Sensor debug log on or off as the setting says (c706.diag.sensorlog)."""
        from c706.diag import sensorlog
        on = bool(self.settings.get("sensor_log"))
        log = getattr(self.hal, "log", None)
        try:
            if on:
                ok = sensorlog.start(self) is not None
            else:
                ok = sensorlog.stop(self)
        except Exception as e:      # noqa: BLE001 - a debug log must not take the menu down
            ok = False
            if log is not None:
                log("sensorlog: %r" % (e,))
        if log is not None and ok:
            log("sensorlog: %s" % ("on" if on else "off"))
        return ok

    def bars_changed(self):
        """Bar settings or a page's "bars" flag changed: new strips and page rects."""
        self.bars.configure()
        self.build_pages()

    def _save_settings(self):
        try:
            self.settings.save()
        except OSError:
            pass

    def apply_backlight(self):
        if self.power is not None:
            self.power.apply(force=True)       # day / night / dimmed level (c706.power)
            return
        d = getattr(self.hal, "display", None)
        if d is None or not hasattr(d, "backlight"):
            return
        level = self.settings.get("backlight") * 1023 // 100 if self.backlight_on else 0
        d.backlight(level)

    def _init_power(self):
        try:
            from c706.power import PowerPolicy
        except ImportError:
            return
        self.power = PowerPolicy(self)

    def toggle_backlight(self):
        self.backlight_on = not self.backlight_on
        self.apply_backlight()

    def profile_changed(self):
        try:
            self.profile.save(P.profile_path(self.root))
        except OSError:
            pass
        self.restyle()

    def restyle(self):
        for p in self.pages:
            if hasattr(p, "restyle"):
                p.restyle()
        self.bars.rescale()
        self.radar.restyle()
        self._full = True

    # ------------------------------------------------------------ ride control

    def lap(self):
        if self.ride.state != "stopped":
            self.ride.lap()

    def start_pause(self):
        self.ride.toggle()

    def resume_ride(self):
        if self.ride.state in ("paused", "autopaused"):
            self.ride.resume()

    def end_ride_prompt(self):
        if self.ride.state == "stopped":
            return
        if self.ride.state == "running":
            self.ride.pause()
        from c706.ui.popups import EndRide
        self.popup_open(EndRide(self))

    def finish_ride(self, save):
        """End the ride. save=True keeps it: the summary's title and note come
        from the recorder's SaveResult, which is checked against the file on
        storage (decision 261230-121500-120). save=False discards it: the
        recorder removes the file before the ride stops, so nothing is
        announced as saved and nothing is left for the start-up repair."""
        if self.ride.state == "stopped":
            return
        rec = self.recorder
        if rec is not None:
            rec.last_path = None      # set again by the recorder only if this ride's file is finished
            rec.result = None
            if not save and hasattr(rec, "discard"):
                rec.discard()
            # critical battery: the recorder puts a clock correction off to
            # the next start instead of writing the file a second time now
            rec.urgent = getattr(self.power, "reason", None) == "battery"
        self.last_save = None
        route = self._route_name() or self._ride_route
        self.ride.stop()
        res = getattr(rec, "result", None) if rec is not None else None
        self.last_save = res
        if self.popup is not None:
            self.close_popup(self.popup)
        b = self.banner
        if b is not None and b.key is None and (b.kind == "ok" or b.kind == "warn"):
            self.close_popup(b)          # a "Paused" banner is stale once the ride ends
        if not save:
            if rec is not None and rec.last_path:
                compat.remove(rec.last_path)     # a recorder without discard()
                rec.last_path = None
            if res is not None and res.part:
                self.notify("Ride not removed", "The ride file could not be deleted")
            return
        path = rec.last_path if rec is not None else None
        s = self.ride_summary(path, route)
        self.last_summary = s
        self.close_menus()
        self.sound("stop")
        title, note = self.save_texts()
        if path:
            self._keep_summary(s)
        # "Ride saved" only for a file that was read back whole (reviews H1,
        # external 01a, 08c)
        self.push(self.summary_screen(s, title, note))
        if path and not self._closing and s.get("id") and \
                getattr(self.power, "reason", None) != "battery":
            # the ride before this one was cut off and recovered at this
            # start: the two may be one outing (decision 261230-135000-142)
            try:
                from c706.ui import ride_merge
                ride_merge.after_ride(self, s["id"])
            except Exception as e:      # noqa: BLE001 - a prompt is not worth a failed save
                _log_exc(self, "merge prompt", e)

    def save_texts(self):
        """(title, note or None) for the ride that just ended, from the
        recorder's SaveResult: what is on storage, not what was meant."""
        rec = self.recorder
        res = self.last_save
        if res is None:
            # no recorder (no storage), or one that gives no result
            if rec is not None and getattr(rec, "last_path", None):
                return "Ride saved", None
            return "Ride not saved", self.not_saved_reason()
        st = res.state
        if st == "complete":
            if res.path is None and res.shift:
                return "Ride saved", "Its times are corrected at the next start."
            return "Ride saved", res.reason
        if st == "partial":
            kept = None
            if res.records is not None:
                kept = "%s of %s" % (_hms(res.records), _hms(res.seconds))
            if res.path:
                if kept is None or res.records >= res.seconds:
                    return "Ride saved with gaps", res.reason     # a lap or event is missing
                return "Ride saved with gaps", kept + " recorded"
            if kept:
                return "Ride not finished", kept + " kept. The file is finished at the next start."
            return "Ride not finished", "The file is repaired at the next start."
        if st == "discarded":
            return "Ride discarded", None
        return "Ride not saved", res.reason or self.not_saved_reason()

    def save_line(self):
        """One short sentence on the last save, for a banner (the
        critical-battery shutdown): never "Ride saved" over a file that is
        not there (external review 04a)."""
        t = self.save_texts()[0]
        if t == "Ride not finished":
            t = "Ride kept, not finished"
        return t + "."

    def _route_name(self):
        nav = self.nav
        ar = getattr(nav, "active", None) if nav is not None else None
        return getattr(ar, "name", None) if ar is not None else None

    def ride_summary(self, path=None, route=None):
        """Summary (c706.record.history) of the ride that just ended: read back
        from its finished FIT file when there is one, so it is the same as the
        history's (a moved start time included), else from the ride's totals."""
        from c706.record import history
        s = None
        rid = ""
        if path:
            rid = path.rsplit("/", 1)[-1]
            if rid.endswith(".fit"):
                rid = rid[:-4]
            try:
                s = history.tail_summary(path, rid)
            except (OSError, ValueError, IndexError, KeyError):
                s = None
        if s is None:
            r = self.ride
            s = history.from_acc(r.total, r.laps_done, self.profile, None, rid,
                                 getattr(self.profile, "tz_min", 0),
                                 getattr(getattr(r, "types", None), "type", None))
            if path:
                s["size"] = compat.file_size(path)
        s["route"] = route
        return s

    def _keep_summary(self, s):
        h = self.history
        if h is None:
            return
        try:
            h.add(s)
        except (OSError, ValueError) as e:
            # the history works it out from the FIT file later
            _log_exc(self, "ride summary", e)

    def not_saved_reason(self):
        if self.root is None:
            return "No storage (eMMC not mounted)"
        rec = self.recorder
        if rec is None:
            return "The ride file could not be opened"
        e = getattr(rec, "error", None)
        if e is not None:
            return "Storage error: %s" % (e,)
        return "The ride file could not be finished"

    def recording_ok(self):
        """False while a ride is on and nothing is being written to its file
        (no storage, the recorder failed to open, gave up after errors, or
        cannot build its records)."""
        if self.ride.state == "stopped" or not self.recorder_wanted:
            return True
        rec = self.recorder
        if rec is None:
            return False
        if getattr(rec, "lost", False) or getattr(rec, "stalled", False):
            return False
        if rec.w is None:
            return False
        return not self._ticks_stopped(rec)

    def _ticks_stopped(self, rec):
        """True when the ride runs and its 1 Hz tick is being called, but no
        tick has reached the recorder for TICK_STALL_MS: a failure inside the
        tick, every second, before the record (external review 08c: such a
        ride showed nothing and wrote nothing). A ride whose tick is not
        called at all (tests, a stopped stats task) is not judged here."""
        ride = self.ride
        if ride.state != "running" or not hasattr(rec, "ticks"):
            self._rec_mark = None
            return False
        now = self.clock.ticks_ms()
        called = getattr(ride, "_last_tick", None)
        m = self._rec_mark
        if m is None or m[0] != rec.ticks:
            self._rec_mark = (rec.ticks, now, called)
            return False
        return called != m[2] and compat.ticks_diff(now, m[1]) >= TICK_STALL_MS

    def storage_problem(self):
        """Text of the storage alert (c706.ui.alerts), None when all is well."""
        if self.root is None and self.recorder_wanted:
            return "No storage: rides are not recorded"
        if not self.recording_ok():
            rec = self.recorder
            if rec is not None and not getattr(rec, "lost", False) and rec.w is not None:
                if getattr(rec, "stalled", False):
                    # the file is there, its records cannot be built (reliability R5)
                    return "Not recording: ride file error"
                return "Not recording: ride timer error"
            return "Not recording: storage error"
        return None

    def free_bytes(self):
        """Free bytes on the storage root, None when unknown."""
        if self.root is None:
            return None
        try:
            import os
            st = os.statvfs(self.root)
        except (AttributeError, OSError, ImportError):
            return None
        bs = st[1] or st[0]
        return st[4] * bs

    def _check_free_space(self):
        free = self.free_bytes()
        if free is not None and free < self.free_warn_bytes:
            self.alert("space", "Storage almost full",
                       "%d MB free: copy rides off the device" % (free // 1048576),
                       kind="warn", sound="storage")

    def power_off_prompt(self):
        from c706.ui.popups import PowerOff
        self.popup_open(PowerOff(self))

    def power_off(self):
        self._closing = True
        j = self.merge_job
        if j is not None:
            # a merge of rides stops; its parts are as they were (one that
            # has begun its swap is finished at the next start)
            self.merge_job = None
            try:
                j.cancel()
            except Exception as e:      # noqa: BLE001 - the unit must still switch off
                _log_exc(self, "merge at power-off", e)
        ins = getattr(self, "map_install", None)
        if ins is not None:
            # a map download stops: its partial file is synced and closed
            # before the storage is unmounted, and resumes from there
            try:
                ins.power_off()
            except Exception as e:      # noqa: BLE001 - the unit must still switch off
                _log_exc(self, "map download at power-off", e)
        if self.ride.state != "stopped":
            try:
                self.finish_ride(True)
            except Exception as e:
                # the unit must still switch off (review 261228-reliability-review-2
                # R3); the recorder's .part file is recovered at the next start
                _log_exc(self, "finish_ride at power-off", e)
        try:
            self._save_settings()
        except Exception as e:
            _log_exc(self, "settings at power-off", e)
        self.powered_off = True
        # GNSS park, ANT+ close, display off, BLE off, storage, nRF (c706.power)
        from c706 import power
        sleep = compat.sleep_ms if getattr(self.hal, "board", None) == "c706" else None
        power.shutdown(self, sleep)

    def _ride_event(self, ev, ride):
        # called from ride.tick() (stats task) or from a key handler: no
        # drawing here, the UI task acts on what is queued
        if ev == "tick":
            self._track_tick()
            return
        if ev == "start":
            self._track_start()
            self._ride_route = self._route_name()
        if ev == "type":
            self._pending.append(ev)
            self._pending_t.append(self.clock.ticks_ms())
            return
        if ev in STATE_EVENTS or ev == "lap":
            self._ride_sync_interval(ev == "start")
            self._pending.append(ev)
            self._pending_t.append(self.clock.ticks_ms())

    def charge_started(self):
        """True when the nRF started the unit because a charger was plugged
        in (power-on reason 4, nRF state 3) and it has not been started with
        key A since. In that state the nRF is expected to cut the supply as
        soon as the cable is pulled, with no shutdown (docs/design/power.md,
        "Charger start"; from the stock nRF's behaviour, untested on this
        firmware)."""
        return getattr(self.devices, "reason", None) == 4      # nrf.REASON_CHARGE

    def _ride_sync_interval(self, log=False):
        """The recorder syncs every 2 s instead of 10 while the unit runs
        from a charger start: a pulled cable then costs at most 2 s of the
        ride (external review 30a; checked again at every state change and
        lap, since a hold of A can end that state)."""
        rec = self.recorder
        if rec is None or not hasattr(rec, "sync_s"):
            return
        try:
            from c706.record import recorder as R
        except ImportError:
            return
        charge = self.charge_started()
        rec.sync_s = R.CHARGE_SYNC_S if charge else R.SYNC_S
        if charge and log:
            try:
                from c706.diag import evlog
                evlog.log("ride: started on a charger start (nRF reason 4): file synced every "
                          "%d s" % R.CHARGE_SYNC_S)
            except ImportError:
                pass

    def _track_start(self):
        try:
            from c706.maps.overlay import Path
        except ImportError:
            self.track = None
            return
        if self.track is None:
            self.track = Path()
        else:
            self.track.clear()
        self._track_n = 0

    def _track_tick(self):
        """Ridden track for the map: a point every TRACK_S running seconds."""
        if self.track is None:
            return
        self._track_n += 1
        if self._track_n < TRACK_S:
            return
        lat = self.tel.get("lat")
        lon = self.tel.get("lon")
        if lat is not None and lon is not None:
            la, lo = self.position_e7()
            if la is not None:
                lat = la                 # exact projection from the integers
                lon = lo
            self.track.append(lat, lon)
            self._track_n = 0

    def position_e7(self):
        """(lat_e7, lon_e7) integers of the GNSS fix (1e-7 degrees), or (None,
        None). maps.proj.world() projects ints exactly; float32 degrees are off
        by up to ~4 Z21 units on the device.

        The driver keeps its last fix for good, so the integers are given out
        only while the `lat` channel is fresh (3 s after the last valid fix):
        a position past its timeout feeds neither the map, the track nor the
        route (external review 261230 finding 07, decision 261230-115800-123)."""
        if self.tel.get("lat") is None:
            return None, None
        g = getattr(self, "gnss", None)
        la = getattr(g, "lat_e7", None)
        lo = getattr(g, "lon_e7", None)
        if isinstance(la, int) and isinstance(lo, int):
            return la, lo
        return None, None

    def _handle_ride_events(self):
        while self._pending:
            ev = self._pending.pop(0)
            t = self._pending_t.pop(0) if self._pending_t else self.clock.ticks_ms()
            if ev == "lap":
                if self.ride.last_lap_trigger != "session_end":
                    self.lap_banner()
                continue
            if ev == "start":
                self._check_free_space()
            if ev == "type":
                # a paired sensor set the ride's type (the rider's own choice
                # is confirmed by the menu that made it): said once, quietly
                ty = self.ride.types
                if ty.source == "sensor" and self.ride.state != "stopped":
                    from c706.telemetry import ridetype
                    self.notify("Ride type", ridetype.label(ty.type), timeout_ms=4000)
                continue
            if compat.ticks_diff(self.clock.ticks_ms(), t) > STATE_BANNER_MS:
                continue             # handled late (a long frame): no stale banner
            if self.ride.state == "stopped" or self.popup is not None:
                continue             # (the End ride popup shows what happens)
            text = STATE_EVENTS[ev]
            from c706.ui.popups import Banner
            kind = "ok" if ev in ("start", "resume", "autoresume") else "warn"
            self.show_banner(Banner(self, text, "", timeout_ms=STATE_BANNER_MS, kind=kind))
            self.sound(ev)           # start, pause, resume, autopause, autoresume

    def lap_banner(self):
        from c706.telemetry import units as U
        from c706.ui.popups import Banner
        r = self.ride
        n = r.laps_done
        t, _ = U.format("duration", r.get("prev_lap_time"), None, self.profile)
        d, ds = U.format("distance", r.get("prev_lap_distance"), None, self.profile)
        self.show_banner(Banner(self, "Lap %d" % n, "%s  %s %s" % (t, d, ds),
                                timeout_ms=LAP_BANNER_MS))
        self.sound("lap")

    # ------------------------------------------------------------ input

    def on_key(self, idx, evt):
        """Raw key callback from the nRF link: (idx 0..4, evt 1/4/5)."""
        self.events.put(self.keys.feed(idx, evt))

    def poll_touch(self, now):
        t = getattr(self.hal, "touch", None)
        if t is None:
            return
        try:
            pt = t.read()
        except OSError:
            pt = None
        self.events.put(self.touch.poll(pt, now))

    def handle(self, ev):
        if self.powered_off:
            return
        if self.power is not None:
            self.power.note_input(ev)      # restarts the dim and auto-off timers
        if ev[0] >= 20:          # AXS/Quarq agent: remote button / note events
            from c706.controls import handle_event
            self._remote = True  # key actions it feeds back come from a remote
            try:
                handle_event(self, ev)
            finally:
                self._remote = False
            return
        self._input_ms = self.clock.ticks_ms()
        if ev[0] == I.EV_DRAG and ev[1] != I.DRAG_START:
            self._drag_rest(ev)
            return
        if not self.backlight_on:
            if ev[0] != I.EV_KEY:
                # a touch while dark only wakes the backlight
                self.backlight_on = True
                self.apply_backlight()
                return
            if not (ev[1] == I.KEY_B and ev[2] in (I.HOLD, I.REPEAT, I.HOLD_END)):
                self.backlight_on = True
                self.apply_backlight()
        if ev[0] == I.EV_KEY:
            if ev[2] == I.CLICK and not self._remote:
                self.sound("key")            # key clicks (setting sound_keys, off by default)
            if ev[1] == I.KEY_A and self._boot_hold(ev[2]):
                return
            if ev[1] == I.KEY_A and self.popup is None and self._power_hold(ev[2]):
                return
            if self._remote and self._remote_page(ev):
                return
            if self.banner is not None and ev[1] == I.KEY_B and ev[2] == I.CLICK and \
                    self.popup is None:
                self.close_popup(self.banner)      # B closes a banner (review M9)
                return
        elif self.touch_locked() and not self.stack:
            # touch lock while riding (decision 26): pages and popups take keys
            # only; the map's zoom buttons stay live with touch_ride "map", and
            # so does panning the map (decision 261228-235951-45)
            if self.popup is not None or not self._touch_allowed(ev):
                if ev[0] == I.EV_DRAG:
                    # unclaimed: its release turns into the swipe, which the
                    # lock drops as before
                    self._drag_d = ev[2]
                    self._drag_to = None
                return
        if ev[0] == I.EV_DRAG:
            self._drag_start(ev)
            return
        if self.popup is not None:
            self.popup.event(ev)
            return
        if self.banner is not None and self.banner.event(ev):
            return
        t = self.top()
        if t is not None:
            t.event(ev)

    def _drag_start(self, ev):
        """A stroke left the tap slop: offer it to the popup or the top
        screen; one with a drag(ev) method that returns True gets the rest of
        the stroke."""
        self._drag_d = ev[2]
        self._drag_to = None
        tgt = self.popup if self.popup is not None else self.top()
        f = getattr(tgt, "drag", None)
        if f is not None and f(ev):
            self._drag_to = tgt
            self.page_hint.hide()      # no page hint over a map being panned

    def _drag_rest(self, ev):
        """DRAG_MOVE / DRAG_END of the current stroke. An END nobody claimed,
        or that the claimer hands back (drag() False), becomes the stroke's
        swipe, if it is one, through the normal path."""
        d = ev[2]
        if d is not self._drag_d:
            return               # the stroke woke the backlight, or is stale
        tgt = self._drag_to
        if ev[1] == I.DRAG_MOVE:
            if tgt is not None:
                tgt.drag(ev)
            return
        self._drag_d = None
        self._drag_to = None
        if tgt is not None and tgt.drag(ev):
            return
        if d.swipe:
            self.handle((I.EV_SWIPE, d.swipe, 0))

    def _menu_timeout(self, now):
        """While a ride is on, menus close after menu_timeout_s without input
        and the ride page shows again (review M8)."""
        if not self.stack or self.ride.state == "stopped":
            return
        if getattr(self.stack[-1], "keep_open", False):
            return          # the hotspot screen (c706.wifi.screen) stays up
        s = self.settings.get("menu_timeout_s")
        if s and compat.ticks_diff(now, self._input_ms) >= s * 1000:
            self.close_menus()

    def _boot_hold(self, action):
        """The rider holds A to power on and the app starts while A is still
        down: that hold must not open "Power off?" (review
        261228-hwsw-review-2 HS7). A hold whose first event comes within
        BOOT_HOLD_MS of start-up is swallowed up to and including its release.
        True when the event was swallowed."""
        if action == I.HOLD:
            if compat.ticks_diff(self.clock.ticks_ms(), self._t_start) < BOOT_HOLD_MS:
                self._a_boot_hold = True
                return True
            return False
        if self._a_boot_hold:
            if action == I.HOLD_END or action == I.CLICK:
                self._a_boot_hold = False
            return action != I.CLICK
        return False

    def _power_hold(self, action):
        """A hold: the power-off popup at once when no ride is on, after a 2 s
        hold while riding (review H4). True when the event was used."""
        if action == I.HOLD:
            if self.ride.state == "stopped":
                self.power_off_prompt()
            else:
                self._a_hold_ms = self.clock.ticks_ms()
            return True
        if action == I.REPEAT and self._a_hold_ms is not None:
            if compat.ticks_diff(self.clock.ticks_ms(), self._a_hold_ms) >= POWER_HOLD_MS:
                self._a_hold_ms = None
                self.power_off_prompt()
            return True
        if action == I.HOLD_END and self._a_hold_ms is not None:
            self._a_hold_ms = None
            return True
        return False

    def _remote_page(self, ev):
        """A remote's next / previous page (D / E click) changes the page even
        when a menu or the map's zoom mode is open (review M8)."""
        if ev[2] != I.CLICK or (ev[1] != I.KEY_D and ev[1] != I.KEY_E) or self.popup is not None:
            return False
        pg = self.page
        zoom = pg is not None and getattr(pg, "zoom_mode", False)
        if not self.stack and not zoom:
            return False
        self.close_menus()
        if zoom:
            pg.zoom_mode = False
        if ev[1] == I.KEY_D:
            self.next_page()
        else:
            self.prev_page()
        return True

    def touch_locked(self):
        """Touch is ignored on ride pages while the ride runs and the bike
        moves faster than 3 km/h (setting touch_ride: "map" keeps the map's
        zoom buttons, "off" locks them too, "on" never locks)."""
        mode = self.settings.get("touch_ride")
        st = self.ride.state
        # "off" holds for the whole ride: the End ride popup pauses it, and a
        # drop of rain on "Save ride" must not end it while moving (UX review 2
        # U4, finding 23d)
        if mode == "on" or st == "stopped" or (st != "running" and mode != "off"):
            self._touch_lock = False
            return False
        spd = self.tel.get("speed")
        if spd is not None:
            self._touch_lock = spd > MOVING_MS_PER_S
        # no speed reading (the only source lost): the lock stays as it was (23e)
        return self._touch_lock

    def _touch_allowed(self, ev):
        b = self.banner
        if b is not None and getattr(b, "action", None) is not None and \
                ev[0] == I.EV_TAP and b.y <= ev[2] < b.y + b.h:
            return True              # a banner that offers something ("Route ready")
        if self.settings.get("touch_ride") != "map":
            return False
        pg = self.page
        if ev[0] == I.EV_DRAG:
            f = getattr(pg, "drag_ok", None)
            return f is not None and f(ev[2].x0, ev[2].y0)
        if ev[0] != I.EV_TAP:
            return False
        f = getattr(pg, "touch_button", None)
        return f is not None and f(ev[1], ev[2])

    # ------------------------------------------------------------ frame

    def frame(self, now=None):
        if now is None:
            now = self.clock.ticks_ms()
        self.frames += 1
        rc = self.controls       # AXS/Quarq agent: pending remote taps / holds
        if rc is not None and rc.pending:
            self._remote = True      # a resolved remote press acts as a remote key
            try:
                rc.tick(now)
            finally:
                self._remote = False
        while len(self.events):
            self.handle(self.events.get())
        self._handle_ride_events()
        if self.power is not None and not self.powered_off:
            self.power.tick(now)           # backlight timeout, battery, auto-off (1 Hz inside)
        if self._last_poll is None or compat.ticks_diff(now, self._last_poll) >= POLL_MS:
            self.poll_now = True
            self._last_poll = now
            self.alerts.poll(now)          # storage, moving, sensors, GNSS (1 Hz inside)
            self.radar.poll(now)           # radar bar state and its sounds
            self.page_hint.tick(now)       # the page hint's 2 s (ends on a poll frame)
            self._menu_timeout(now)
        else:
            self.poll_now = False
        # (no tuple literals on the per-frame path: they allocate on MicroPython)
        ov = self.popup
        if ov is not None and not ov.tick(now):
            self.close_popup(ov)
        ov = self.banner
        if ov is not None and not ov.tick(now):
            self.close_popup(ov)
        self.render(now)

    def render(self, now):
        hal = self.hal
        surf = hal.display.surface
        d = self.dirty
        base = self.top()
        full = self._full
        if full:
            self._full = False
            self.status.invalidate()
            if base is not None:
                base.invalidate()
            if self.popup is not None:
                self.popup.full = True
            if self.banner is not None:
                self.banner.full = True
        st = self.ride.state
        paused = not self.stack and (st == "paused" or st == "autopaused")
        if paused != self._paused_drawn:
            # the amber frame comes or goes: redraw the page under it once
            self._paused_drawn = paused
            if base is not None and not full:
                base.invalidate()
                self.bars.invalidate()
        self.radar.prepare(surf, d, base, full)   # gives back the area of a hidden strip
        self.page_hint.prepare(surf, d, base, full)   # and of the page hint when its time is over
        if base is not None:
            base.tick(now)
            base.render(surf, d)
            if not self.stack and self.bars.shown(base.cfg):
                if full:
                    self.bars.invalidate()
                self.bars.render(surf, d, self.poll_now)
        self.radar.render(surf, d, base, full)
        self.page_hint.render(surf, d, base, full)
        if self.poll_now or self.status.full:
            self.status.render(surf, d)
        if self.banner is not None:
            self._overlay(self.banner, surf, d, now)
        if self.popup is not None:
            self._overlay(self.popup, surf, d, now)
        if paused and d.n:
            # last, over the radar strip, the page hint, banners and popups:
            # the frame says the ride is paused whatever is shown on it
            self._paused_frame(surf, d)
        if d.n:
            d.flush(hal.display)
        if full:
            self.full_renders += 1

    def invalidate_all(self):
        """Redraw everything on the next frame (display came up, theme change)."""
        self._full = True

    def _paused_frame(self, surf, d):
        """Amber frame around the ride page while paused (review H2), drawn
        only inside rectangles that are flushed this frame anyway."""
        cy0 = CONTENT_Y
        c = self.theme.warn
        t = PAUSE_FRAME
        h = SCREEN_H - cy0
        d.fill_within(surf, 0, cy0, SCREEN_W, t, c)
        d.fill_within(surf, 0, SCREEN_H - t, SCREEN_W, t, c)
        d.fill_within(surf, 0, cy0, t, h, c)
        d.fill_within(surf, SCREEN_W - t, cy0, t, h, c)

    def _overlay(self, ov, surf, d, now):
        """Draw a popup or banner when it changed or the page drew under it."""
        x = ov.x - 3
        y = ov.y - 3
        w = ov.w + 6
        h = ov.h + 6
        if y < CONTENT_Y:
            h -= CONTENT_Y - y
            y = CONTENT_Y
        if x < 0:
            w = SCREEN_W
            x = 0
        if ov.full or d.intersects(x, y, w, h):
            ov.draw(surf)
            d.add(x, y, w, h)
        elif ov.changed(now):
            if hasattr(ov, "draw_bar"):
                ov.draw_bar(surf, now)
                d.add(ov.x, ov.y + ov.h - 10, ov.w, 8)
            else:
                ov.draw(surf)
                d.add(x, y, w, h)

    # ------------------------------------------------------------ tasks

    # ------------------------------------------------------------ sensors
    # BLE agent (2026-12-28): one sensor list over ANT+ and BLE
    # (c706.sensors.manager, docs/design/ble.md). The manager only reads
    # sensors.json here; main.start_sensors() runs its task, which picks up
    # app.ant (set by main.start_devices) and hal.ble.

    def _init_sensors(self):
        try:
            from c706.sensors.manager import SensorManager
        except ImportError:
            return
        self.sensors = SensorManager(self.tel, self.root, self.clock, self.profile)
        # a paired sensor that carries a ride type sets the ride's (decision
        # 261230-182100-161)
        self.ride.votes = self.sensors.ride_votes

    # ------------------------------------------------------------ end of the sensors block

    async def ui_task(self):
        import asyncio
        next_frame = self.clock.ticks_ms()
        while not self.powered_off:
            now = self.clock.ticks_ms()
            self.poll_touch(now)
            t = self.top()
            if len(self.events) or compat.ticks_diff(now, next_frame) >= 0 or \
                    (t is not None and t.animating):
                self.frame(now)
                next_frame = compat.ticks_add(now, FRAME_MS)
            # touch is polled every TOUCH_MS from the start of this pass, so a
            # drag frame of 25 ms still runs at 30 Hz (decision
            # 261228-235951-45); at least TOUCH_MIN_SLEEP_MS for the other tasks
            wait = TOUCH_MS - compat.ticks_diff(self.clock.ticks_ms(), now)
            if wait < TOUCH_MIN_SLEEP_MS:
                wait = TOUCH_MIN_SLEEP_MS
            await asyncio.sleep(wait / 1000)

    async def stats_task(self):
        import asyncio
        nxt = self.clock.ticks_ms()
        while not self.powered_off:
            self.ride.tick()
            nxt = compat.ticks_add(nxt, 1000)
            wait = compat.ticks_diff(nxt, self.clock.ticks_ms())
            if wait < 0:
                # fell behind (long frame, GC): re-base instead of bursting
                nxt = self.clock.ticks_ms()
                wait = 0
            await asyncio.sleep(wait / 1000)
