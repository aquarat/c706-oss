# SPDX-License-Identifier: GPL-3.0-or-later
"""The menu tree: page menu, settings, rider profile, sensors, about.

Profile values are saved to profile.json as soon as they change; display
settings to settings.json. Changes that affect how fields render (units,
zones, theme) restyle the pages.
"""

from c706 import config
from c706.telemetry import profile as P
from c706.telemetry import ridetype as RT
from c706.ui import menu
from c706.ui.menu import ACTION, CHOICE, INFO, NUMBER, SUB, TOGGLE, Item, ListMenu
from c706.ui.pages.status import InfoList, about_rows, postcode_rows, sensors_rows, status_rows


def main_menu(app):
    page = app.page

    def items():
        # the quick sound switch first: B then C silences the unit from a ride
        # page, closes the menu and confirms with a banner (decision
        # 261229-084205-54)
        out = [Item("Sounds", ACTION, action=_quick_sounds,
                    value=lambda: "On" if app.settings.get("sounds") else "Off")]
        # the page's own items between two group lines: under Sounds and
        # under the last of them; the general items follow (decision
        # 270101-105700-201)
        if page is not None:
            own = page.menu_items()
            if own:
                out[0].sep = True
                own[-1].sep = True
            for it in own:
                out.append(it)
        out.append(Item("Pages", SUB, action=lambda a: a.page_editor(None)))
        # routes and climbs (c706.ui.route_menu)
        from c706.ui.route_menu import routes_menu
        out.append(Item("Routes", SUB, action=routes_menu))
        # destinations, road preferences, re-routing (c706.ui.nav_ui)
        from c706.ui.nav_ui import navigation_menu
        out.append(Item("Navigation", SUB, action=navigation_menu))
        # map packs: install over Wi-Fi, update, delete (c706.ui.map_install)
        from c706.ui.map_install import maps_menu
        out.append(Item("Maps", SUB, action=maps_menu))
        # ride history: list, summaries, totals, delete (c706.ui.rides)
        from c706.ui.rides import rides_menu
        out.append(Item("Rides", SUB, action=rides_menu))
        out.append(Item("Rider profile", SUB, action=profile_menu))
        out.append(Item("Units", CHOICE, get=lambda: app.profile.units,
                        put=lambda v: _set_profile(app, "units", v),
                        options=[("metric", "Metric"), ("imperial", "Imperial")]))
        out.append(Item("Display", SUB, action=display_menu))
        out.append(Item("Sound settings", SUB, action=sounds_menu))
        out.append(Item("Ride", SUB, action=ride_menu))
        out.append(Item("Sensors", SUB, action=sensors_menu))
        # constellations the receiver searches (c706.ui.gnss_menu)
        from c706.ui.gnss_menu import gnss_menu
        out.append(Item("GNSS", SUB, action=gnss_menu))
        # phone link: pairing, forget, track popup (c706.phone.menu)
        from c706.phone.menu import phone_menu
        out.append(Item("Phone", SUB, action=phone_menu))
        # BLE agent: remote buttons, AXS and power meter zero (c706.ui.remote_menu,
        # written by the AXS agent)
        from c706.ui.sensors_menu import remote_entry
        remote = remote_entry()
        if remote is not None:
            out.append(Item("AXS & power", SUB, action=remote))
        # power policy settings (c706.power): auto power-off, GNSS and CPU power, log
        from c706.power import power_menu
        out.append(Item("Power", SUB, action=power_menu))
        out.append(Item("Status", SUB, action=lambda a: InfoList(a, "Status", lambda: status_rows(a))))
        if app.last_summary is not None and app.history is None:
            # without storage the ride is not in Rides: its summary stays here
            out.append(Item("Last ride", SUB, action=lambda a: a.summary_screen(a.last_summary, "Last ride")))
        out.append(Item("About", SUB, action=_about))
        out.append(Item("Self-test (restarts)", ACTION, action=selftest_prompt))
        out.append(Item("USB maintenance (restarts)", ACTION, action=maint_prompt))
        out.append(Item("Power off", ACTION, action=lambda a: a.power_off_prompt()))
        return out

    return ListMenu(app, "Menu", items)


def _about(app):
    pc = postcode_rows(app)         # read from the storage once, not every second
    return InfoList(app, "About", lambda: about_rows(app, pc))


def _quick_sounds(app):
    app.close_menus()
    app.toggle_sounds()


def selftest_prompt(app):
    """docs/design/diag.md hook 4: run the self-test on the next boot."""
    from c706.ui.popups import Confirm
    if app.ride.state != "stopped":
        app.notify("End the ride first", "The self-test restarts the device", timeout_ms=3000)
        return
    app.popup_open(Confirm(app, "Run the self-test?",
                           "The device restarts into the self-test and back.",
                           "Restart", selftest_request))


def maint_prompt(app):
    """Restart into the MicroPython REPL for host tools (file transfer, the
    self-test runner): c706_boot.request_repl(). A reset or power-off brings
    the app back."""
    from c706.ui.popups import Confirm
    if app.ride.state != "stopped":
        app.notify("End the ride first", "USB maintenance restarts the device", timeout_ms=3000)
        return
    app.popup_open(Confirm(app, "USB maintenance?",
                           "The device restarts without the app, for a computer on USB. "
                           "Power off and on to return.",
                           "Restart", maint_request))


def maint_request(app):
    try:
        import c706_boot
        hook = hasattr(c706_boot, "request_repl")
    except ImportError:
        hook = False
    if not hook:
        app.notify("Not available in this build", "", timeout_ms=3000)
        return
    app._save_settings()
    try:
        app.hal.power_off_ready()
    except AttributeError:
        pass
    c706_boot.request_repl()
    import machine
    machine.reset()


def selftest_request(app):
    try:
        import c706_boot
        hook = hasattr(c706_boot, "request_diag")
    except ImportError:
        hook = False
    if not hook:
        app.notify("Not available in this build", "", timeout_ms=3000)
        return
    app._save_settings()
    try:
        app.hal.power_off_ready()      # flush and unmount before the reset
    except AttributeError:
        pass
    import c706.diag
    if not c706.diag.request():
        app.notify("Not available in this build", "", timeout_ms=3000)


def _set_profile(app, key, value):
    # validated like a value from profile.json; a refused one changes nothing
    if app.profile.set(key, value):
        app.profile_changed()


def profile_menu(app):
    pr = app.profile

    def num(label, key, lo, hi, step, fmt, big=None):
        return Item(label, NUMBER, get=lambda: getattr(pr, key),
                    put=lambda v: _set_profile(app, key, v),
                    lo=lo, hi=hi, step=step, fmt=fmt, big_step=big)

    def zone_mode(v):
        pr.hr_zone_mode = v
        pr.hr_zones = P.default_hr_zones(v)
        app.profile_changed()

    def weight_fmt(v):
        if pr.units == "imperial":
            return "%.0f lb" % (v * 2.20462)
        return "%.1f kg" % v

    def items():
        return [
            num("Max heart rate", "max_hr", 100, 230, 1, lambda v: "%d bpm" % v, 5),
            num("Resting heart rate", "resting_hr", 30, 120, 1, lambda v: "%d bpm" % v, 5),
            num("Threshold heart rate", "lthr", 80, 220, 1, lambda v: "%d bpm" % v, 5),
            Item("HR zones from", CHOICE, get=lambda: pr.hr_zone_mode, put=zone_mode,
                 options=[("max", "% of max HR"), ("lthr", "% of threshold")]),
            num("FTP", "ftp", 50, 600, 5, lambda v: "%d W" % v, 25),
            num("Weight", "weight_kg", 30.0, 200.0, 0.5, weight_fmt, 5.0),
            Item("Sex", CHOICE, get=lambda: pr.sex, put=lambda v: _set_profile(app, "sex", v),
                 options=[("m", "Male"), ("f", "Female")]),
            num("Birth year", "birth_year", 1920, 2020, 1, lambda v: "%d" % v if v else "Not set", 10),
            Item("First-run setup", SUB, action=_setup),
        ]

    return ListMenu(app, "Rider profile", items)


def _setup(app):
    from c706.ui.setup import setup_menu
    return setup_menu(app)


def display_menu(app):
    s = app.settings

    def items():
        from c706.power import backlight_items
        out = [
            Item("Theme", CHOICE, get=lambda: s.get("theme"), put=app.set_theme,
                 options=[("day", "Day (white)"), ("night", "Night (black)")]),
            Item("Backlight", NUMBER, get=lambda: s.get("backlight"), put=app.set_backlight,
                 lo=10, hi=100, step=10, fmt=lambda v: "%d %%" % v, big_step=20),
        ]
        out.extend(backlight_items(app))       # timeout, dimmed and night levels (c706.power)
        out.append(Item("HR and power bars", SUB, action=bars_menu))
        out.append(Item("Radar", SUB, action=radar_menu))
        # status bar (decision 140): the battery as a number or as the gauge
        out.append(Item("Battery", CHOICE, get=lambda: s.get("battery_show"),
                        put=lambda v: app.set_setting("battery_show", v),
                        options=[("percent", "Percentage"), ("icon", "Icon")]))
        out.append(Item("Zone badges", TOGGLE, get=lambda: s.get("zone_badge"),
                        put=lambda v: app.set_setting("zone_badge", v)))
        # colour-vision palettes (c706.ui.palette, decision 261228-130854-30)
        from c706.ui.palette import LABELS
        out.append(Item("Colour vision", CHOICE, get=lambda: s.get("palette"),
                        put=lambda v: app.set_setting("palette", v), options=list(LABELS)))
        return out

    return ListMenu(app, "Display", items)


def safety_menu(app):
    """Touch lock, menu timeout, the moving reminder and the alerts (decision 26)."""
    s = app.settings

    def toggle(label, key):
        return Item(label, TOGGLE, get=lambda: s.get(key), put=lambda v: app.set_setting(key, v))

    def items():
        return [
            Item("Touch while riding", CHOICE, get=lambda: s.get("touch_ride"),
                 put=lambda v: app.set_setting("touch_ride", v),
                 options=[("map", "Map buttons only"), ("off", "Off"), ("on", "On")]),
            Item("Close menus after", CHOICE, get=lambda: s.get("menu_timeout_s"),
                 put=lambda v: app.set_setting("menu_timeout_s", v),
                 options=[(15, "15 s"), (30, "30 s"), (60, "1 min"), (0, "Never")]),
            toggle("Moving, ride not started", "moving_prompt"),
            toggle("Moving while paused", "pause_warning"),
            toggle("Sensor alerts", "alert_sensors"),
            toggle("GNSS alerts", "alert_gnss"),
            toggle("Battery alerts", "alert_battery"),
        ]

    return ListMenu(app, "Alerts and safety", items)


def bars_menu(app):
    """Settings of the HR and power bars (c706.ui.bars)."""
    s = app.settings

    def toggle(label, key):
        return Item(label, TOGGLE, get=lambda: s.get(key), put=lambda v: app.set_setting(key, v))

    def choice(label, key, options):
        return Item(label, CHOICE, get=lambda: s.get(key),
                    put=lambda v: app.set_setting(key, v), options=options)

    def items():
        return [
            toggle("Heart rate bar", "hr_bar"),
            choice("Heart rate scale", "hr_bar_scale",
                   [("rest_max", "Resting to max HR"), ("zones", "Zone 1 to max HR")]),
            toggle("Power bar", "power_bar"),
            choice("Power bar end", "power_bar_max",
                   [(v, "%d %% FTP" % v) for v in config.POWER_BAR_MAX]),
            choice("Power smoothing", "power_bar_avg",
                   [("0s", "Instant"), ("3s", "3 s average"), ("10s", "10 s average")]),
            toggle("Value labels", "bar_labels"),
            choice("Thickness", "bar_size", [("thin", "Thin"), ("medium", "Medium")]),
        ]

    return ListMenu(app, "Bars", items)


def radar_menu(app):
    """Settings of the ANT+ radar bar (c706.ui.radar, decision 261229-070000-46)."""
    s = app.settings

    def items():
        return [
            Item("Radar bar", TOGGLE, get=lambda: s.get("radar_bar"),
                 put=lambda v: app.set_setting("radar_bar", v)),
            Item("Bar side", CHOICE, get=lambda: s.get("radar_side"),
                 put=lambda v: app.set_setting("radar_side", v),
                 options=[("right", "Right"), ("left", "Left")],
                 enabled=bool(s.get("radar_bar"))),
        ]

    return ListMenu(app, "Radar", items)


def sounds_menu(app):
    """Settings of the sound cues (c706.sound, decision 261229-084205-54)."""
    from c706.sound import cues
    s = app.settings

    def toggle(label, key):
        return Item(label, TOGGLE, get=lambda: s.get(key), put=lambda v: app.set_setting(key, v))

    def items():
        out = [
            Item("Sounds", TOGGLE, get=lambda: s.get("sounds"),
                 put=lambda v: app.set_sounds(v, banner=False)),
            Item("Volume", CHOICE, get=lambda: s.get("sound_volume"),
                 put=lambda v: app.set_setting("sound_volume", v),
                 options=[("quiet", "Quiet"), ("low", "Low"), ("medium", "Medium"),
                          ("high", "High")]),
            toggle("Radar when sounds off", "sound_radar_keep"),
        ]
        for c in cues.CATEGORIES:
            out.append(toggle(c[2], c[1]))
        # every cue, past the settings gate (decision 261229-180354-92)
        from c706.ui.sound_test import sound_test_menu
        out.append(Item("Test sounds", SUB, action=sound_test_menu))
        if getattr(app.hal, "audio", None) is None:
            out.append(Item("Speaker not available", INFO))
        return out

    return ListMenu(app, "Sounds", items)


def _tz_fmt(v):
    sign = "+" if v >= 0 else "-"
    a = abs(int(v))
    return "UTC%s%02d:%02d" % (sign, a // 60, a % 60)


def ride_menu(app):
    pr = app.profile

    def speed_fmt(v):
        if pr.units == "imperial":
            return "%.1f mph" % (v / 1.609344)
        return "%.1f km/h" % v

    def lap_opts():
        if pr.units == "imperial":
            return [(0, "Off"), (1609, "1 mi"), (8047, "5 mi"), (16093, "10 mi")]
        return [(0, "Off"), (1000, "1 km"), (2000, "2 km"), (5000, "5 km"),
                (10000, "10 km"), (20000, "20 km")]

    def lap_get():
        v = int(pr.auto_lap_m)
        for o in lap_opts():
            if o[0] == v:
                return v
        return v

    def this_ride(v):
        if app.ride.set_type(v):
            app.notify("Ride type", RT.label(v), timeout_ms=3000)

    def items():
        out = []
        if app.ride.state != "stopped":
            # the ride that is on: its type, whoever set it (the default, a
            # paired sensor, the rider); a choice here stays for the ride
            out.append(Item("This ride", CHOICE, get=lambda: app.ride.types.type,
                            put=this_ride, options=RT.options()))
        # what a ride is when nothing else says: no question at the start
        out.append(Item("Default ride type", CHOICE, get=lambda: pr.ride_type,
                        put=lambda v: _set_profile(app, "ride_type", v), options=RT.options()))
        return out + [
            Item("Auto pause", TOGGLE, get=lambda: pr.auto_pause,
                 put=lambda v: _set_profile(app, "auto_pause", v)),
            Item("Pause below", NUMBER, get=lambda: pr.auto_pause_kmh,
                 put=lambda v: _set_profile(app, "auto_pause_kmh", v),
                 lo=0.5, hi=10.0, step=0.5, fmt=speed_fmt, big_step=2.0,
                 enabled=bool(pr.auto_pause)),
            # resume threshold (owner decision 261228-130852-30: 2.0 km/h);
            # the ride never resumes below the pause speed
            Item("Resume above", NUMBER, get=lambda: pr.auto_resume_kmh,
                 put=lambda v: _set_profile(app, "auto_resume_kmh", v),
                 lo=0.5, hi=10.0, step=0.5, fmt=speed_fmt, big_step=2.0,
                 enabled=bool(pr.auto_pause)),
            Item("Auto lap", CHOICE, get=lap_get,
                 put=lambda v: _set_profile(app, "auto_lap_m", v), options=lap_opts()),
            Item("Clock", CHOICE, get=lambda: pr.clock, put=lambda v: _set_profile(app, "clock", v),
                 options=[("24h", "24 hour"), ("12h", "12 hour")]),
            Item("Time zone", NUMBER, get=lambda: pr.tz_min,
                 put=lambda v: _set_profile(app, "tz_min", int(v)),
                 lo=-720, hi=840, step=15, fmt=_tz_fmt, big_step=60),
            Item("Alerts and safety", SUB, action=safety_menu),
        ]

    return ListMenu(app, "Ride", items)


def sensors_menu(app):
    s = app.sensors
    if s is None or not hasattr(s, "scan"):
        return InfoList(app, "Sensors", lambda: sensors_rows(app))
    if hasattr(s, "detail"):
        # BLE agent: the sensor manager's screens (c706.ui.sensors_menu)
        from c706.ui import sensors_menu as sm
        return sm.sensors_menu(app)

    def forget(dev):
        from c706.ui.popups import Confirm
        return lambda a: a.popup_open(Confirm(a, "Forget sensor?", dev.get("name", ""),
                                              "Forget", lambda b: s.forget(dev["id"]), danger=True))

    def items():
        out = []
        try:
            lst = s.paired()
        except (OSError, AttributeError):
            lst = []
        for d in lst:
            st = d.get("state", "")
            if d.get("battery") is not None:
                st = (st + "  %d%%" % d["battery"]).strip()
            out.append(Item(d.get("name", d.get("kind", "?")), ACTION, action=forget(d),
                            value=(lambda t=st: t)))
        if not lst:
            out.append(Item("No sensors paired", INFO))
        out.append(Item("Search for sensors", SUB, action=lambda a: ScanMenu(a)))
        from c706.ui.sensors_menu import debug_log_item
        out.append(debug_log_item(app))
        return out

    return ListMenu(app, "Sensors", items)


class ScanMenu(ListMenu):
    """Sensors found while scanning; select one to pair. Refreshes every second."""

    def __init__(self, app):
        ListMenu.__init__(self, app, "Searching", self._items)
        self._t = None
        self._seen = None

    def _items(self):
        s = self.app.sensors
        try:
            found = s.found()
        except (OSError, AttributeError):
            found = []
        out = []
        for d in found:
            out.append(Item(d.get("name", "?"), ACTION, action=self._pair(d),
                            value=(lambda k=d.get("kind", ""): k)))
        if not out:
            out.append(Item("Searching...", INFO))
        self._seen = len(found)
        return out

    def _pair(self, d):
        def f(app):
            app.sensors.pair(d["id"])
            app.pop()
        return f

    def enter(self):
        try:
            self.app.sensors.scan(True)
        except (OSError, AttributeError):
            pass
        ListMenu.enter(self)

    def leave(self):
        try:
            self.app.sensors.scan(False)
        except (OSError, AttributeError):
            pass

    def tick(self, now):
        from c706 import compat
        if self._t is None or compat.ticks_diff(now, self._t) >= 1000:
            self._t = now
            try:
                n = len(self.app.sensors.found())
            except (OSError, AttributeError):
                n = 0
            if n != self._seen:
                self.refresh()


__all__ = ("main_menu", "menu")
