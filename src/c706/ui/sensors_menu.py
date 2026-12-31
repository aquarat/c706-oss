# SPDX-License-Identifier: GPL-3.0-or-later
"""Sensors screens over c706.sensors.manager.SensorManager (app.sensors).

    sensors_menu(app)        paired sensors of both radios (name, radio, state,
                             battery), then "Search for sensors"
    SearchMenu(app)          scans ANT+ and BLE while open; results with type,
                             radio and signal, strongest first; C / tap pairs
    DetailMenu(app, id)      state, battery, signal, maker, model, profile
                             values; Zero offset (power meters: opens the
                             power meter screen of c706.ui.remote_menu),
                             Wheel size, Ride type (sensors that sit on one
                             bike: the type a ride gets while the sensor is
                             live; an e-bike's own sensor: which of the two
                             e-bike types), Name, Forget
Pairing an e-bike's sensor opens the choice "This e-bike is" once, with the
type that goes with the default ride type selected; backing out keeps it
(decision 261230-182100-161).

Keys as in every list menu (ui/menu.py): D / E move, C selects, A back,
B closes the menus; touch: tap a row, swipe right or the title arrow back.
Lists refresh once a second when what they show changed.
"""

from c706 import compat
from c706.telemetry import ridetype
from c706.ui import draw
from c706.ui.layouts import SCREEN_W
from c706.ui.menu import ACTION, CHOICE, INFO, NUMBER, ROW_H, SUB, TOGGLE, Item, ListMenu

NAMES = ("Road bike", "TT bike", "Gravel bike", "Mountain bike", "Indoor trainer",
         "Chest strap", "Arm band", "Spare")

FIRST_ROWS = ("State", "Battery", "Signal")

STATE_TEXT = {"connected": "Connected", "connecting": "Connecting", "searching": "Searching",
              "lost": "Lost", "standby": "Not connected"}


SEP = " \u00b7 "


def _state(d):
    t = STATE_TEXT.get(d.get("state"), d.get("state") or "")
    if d.get("state") == "connected" and d.get("battery") is not None:
        t += SEP + "%d%%" % d["battery"]
    return t


def _two(label, kind, action, sub, enabled=True):
    """An item drawn on two lines: label, and `sub` (callable -> text) under it."""
    it = Item(label, kind, action=action, enabled=enabled)
    it.sub = sub
    return it


def _sig(lst, keys):
    return tuple(tuple(d.get(k) for k in keys) for d in lst)


class _Refreshing(ListMenu):
    """A list menu that rebuilds itself when signature() changes (checked at 1 Hz)."""

    def __init__(self, app, title, items):
        ListMenu.__init__(self, app, title, items)
        self._t = None
        self._last = None

    def signature(self):
        return None

    def build(self):
        ListMenu.build(self)
        self._last = self.signature()

    def tick(self, now):
        if self._t is not None and compat.ticks_diff(now, self._t) < 1000:
            return
        self._t = now
        try:
            sig = self.signature()
        except Exception as e:      # noqa: BLE001 - a sensor's details must not close the menu
            _log_ui(self.app, "sensor menu signature", e)
            return
        if sig != self._last:
            self.refresh()

    def draw_row(self, surf, i, y):
        it = self.items[i]
        sub = getattr(it, "sub", None)
        if sub is None and it.kind != INFO:
            ListMenu.draw_row(self, surf, i, y)
            return
        app = self.app
        th = app.theme
        f = app.fonts
        selected = i == self.sel and it.selectable()
        bg = th.accent if selected else th.bg
        fg = th.accent_fg if selected else (th.fg if it.enabled else th.faint)
        mc = th.accent_fg if selected else th.muted
        surf.fill_rect(0, y, SCREEN_W - 5, ROW_H, bg)
        if not selected:
            surf.hline(14, y + ROW_H - 1, SCREEN_W - 28, th.divider)
        right = SCREEN_W - 16
        if it.kind in (SUB, CHOICE, NUMBER):
            draw.chevron_right(surf, right - 8, y + ROW_H // 2, 14, mc, 2)
            right -= 18
        if sub is not None:
            # name on top, details under it in the small font; both step down
            # a size before they are shortened (bottoms aligned as at full size)
            lf, t, _ = f.fit("body", it.label, right - 16)
            surf.text(lf, t, 16, y - 1 + f.body.ascent - lf.ascent, fg)
            sf, t, _ = f.fit("small", sub(), right - 16)
            surf.text(sf, t, 16, y + 29 + f.small.ascent - sf.ascent, mc)
            return
        # information row: the label, the value gets the rest of the width
        vt = it.value_text() or ""
        cy = y + ROW_H // 2
        lf, t, lw = f.fit("body", it.label, (right - 16) // 2 if vt else right - 16)
        surf.text(lf, t, 16, cy - lf.height // 2, fg)
        vf, vt, vw = f.fit("small", vt, right - 16 - lw - 12)
        surf.text(vf, vt, right - vw, cy - vf.height // 2, mc)


class SensorsMenu(_Refreshing):
    def __init__(self, app):
        _Refreshing.__init__(self, app, "Sensors", self._items)

    def signature(self):
        try:
            return _sig(self.app.sensors.paired(), ("id", "name", "state", "battery"))
        except (OSError, AttributeError):
            return None

    def _items(self):
        sm = self.app.sensors
        out = []
        try:
            lst = sm.paired()
        except (OSError, AttributeError):
            lst = []
        for d in lst:
            out.append(_two(d.get("name") or d.get("label", "?"), SUB,
                            (lambda a, sid=d["id"]: DetailMenu(a, sid)),
                            (lambda d=d: d.get("label", "") + SEP + d.get("radio", "") + SEP + _state(d))))
        if not lst:
            out.append(Item("No sensors paired", INFO))
        out.append(Item("Search for sensors", SUB, action=lambda a: SearchMenu(a)))
        out.append(debug_log_item(self.app))
        return out


class SearchMenu(_Refreshing):
    """Search both radios while the screen is open; select a result to pair it."""

    def __init__(self, app):
        _Refreshing.__init__(self, app, "Search", self._items)
        self.paired_name = None

    def signature(self):
        try:
            return _sig(self.app.sensors.found(), ("id", "name"))
        except (OSError, AttributeError):
            return None

    def _items(self):
        try:
            found = self.app.sensors.found()
        except (OSError, AttributeError):
            found = []
        out = []
        for d in found:
            v = d.get("label", "")
            if d.get("radio"):
                v += SEP + d["radio"]
            if d.get("rssi") is not None:
                v += SEP + "%d dBm" % d["rssi"]
            out.append(_two(d.get("name", "?"), ACTION, self._pair(d), (lambda v=v: v)))
        if not out:
            out.append(Item("Searching...", INFO))
        return out

    def _pair(self, d):
        def f(app):
            sm = app.sensors
            # one ANT+ sensor of a kind is paired at a time (the radio has one
            # channel per device type): a new one takes the place of the old
            old = None
            if d.get("radio") == "ANT+":
                try:
                    for x in sm.paired():
                        if x.get("radio") == "ANT+" and x.get("kind") == d.get("kind") and \
                                x.get("id") != d["id"]:
                            old = x.get("name")
                except (OSError, AttributeError):
                    old = None
            ok = sm.pair(d["id"])
            app.pop()
            if not ok:
                app.notify("Sensor not paired", "The sensor list is full, or the sensor has gone",
                           timeout_ms=4000)
                return
            if old:
                app.notify("Sensor paired", "%s replaces %s" % (d.get("name", ""), old),
                           timeout_ms=5000)
            else:
                app.notify("Sensor paired", d.get("name", ""), timeout_ms=3000)
            if d.get("kind") == "ebike" and hasattr(sm, "set_ride_type"):
                # asked once, here: which kind of e-bike ride this bike makes
                from c706.ui.menu import ChoiceMenu
                app.push(ChoiceMenu(app, ebike_item(sm, d["id"], "This e-bike is")))
        return f

    def enter(self):
        try:
            self.app.sensors.scan(True)
        except (OSError, AttributeError):
            pass
        _Refreshing.enter(self)

    def leave(self):
        try:
            self.app.sensors.scan(False)
        except (OSError, AttributeError):
            pass


def _log_ui(app, what, e):
    """A failing sensor row is logged (console and crash log), not raised: an
    exception here used to end the UI task, which closed every menu (owner,
    2026-12-28, the BLE power meter row)."""
    log = getattr(getattr(app, "hal", None), "log", None)
    if log is not None:
        log("%s: %r" % (what, e))
    try:
        from c706.diag import crashlog
        crashlog.record("exception", what, tb=crashlog.format_exc(e))
    except Exception:       # noqa: BLE001
        pass


class DetailMenu(_Refreshing):
    def __init__(self, app, sid):
        self.sid = sid
        s = app.sensors.sensor(sid)
        _Refreshing.__init__(self, app, s.display_name if s is not None else "Sensor", self._items)

    def signature(self):
        try:
            return tuple(self.app.sensors.detail(self.sid))
        except Exception:       # noqa: BLE001 - logged once by _items
            return None

    def _items(self):
        sm = self.app.sensors
        s = sm.sensor(self.sid)
        if s is None:
            return [Item("Sensor forgotten", INFO)]
        try:
            return self._detail_items(sm, s)
        except Exception as e:      # noqa: BLE001
            _log_ui(self.app, "sensor detail %s" % self.sid, e)
            return [Item("Details unavailable", INFO),
                    Item("Forget sensor", ACTION, action=self._forget)]

    def _detail_items(self, sm, s):
        self.title = s.display_name
        rows = [(str(r[0]), "" if r[1] is None else str(r[1])) for r in sm.detail(self.sid)]
        out = []
        # state, battery and signal first, the actions next (the first one
        # selected stays on the first screen), then the rest of the details
        for label, text in rows:
            if label in FIRST_ROWS:
                out.append(Item(label, INFO, value=(lambda t=text: t)))
        zero = zero_entry()
        if zero is not None and s.kind == "power":
            # one zeroing flow: the power meter screen of c706.ui.remote_menu
            # (ANT+ page 0x01 with auto zero, BLE through sm.calibrate())
            out.append(Item("Zero offset", SUB, action=zero))
        if sm.has_wheel(self.sid):
            out.append(Item("Wheel size", NUMBER, get=lambda: sm.wheel_of(sm.sensor(self.sid)),
                            put=lambda v: sm.set_wheel_mm(self.sid, int(v)),
                            lo=1000, hi=3000, step=1, big_step=10, fmt=lambda v: "%d mm" % v))
            if s.wheel_mm:
                out.append(Item("Use profile wheel size", ACTION,
                                action=lambda a: sm.set_wheel_mm(self.sid, 0)))
        if hasattr(sm, "can_type") and sm.can_type(self.sid):
            out.append(type_item(sm, self.sid, s.kind))
        opts = [("", s.default_name or s.label)]
        for n in NAMES:
            opts.append((n, n))
        if s.name and s.name not in NAMES:
            opts.append((s.name, s.name))
        out.append(Item("Name", CHOICE, get=lambda: sm.sensor(self.sid).name or "",
                        put=self._rename, options=opts))
        out.append(Item("Forget sensor", ACTION, action=self._forget))
        for label, text in rows:
            if label not in FIRST_ROWS:
                out.append(Item(label, INFO, value=(lambda t=text: t)))
        return out

    def _rename(self, v):
        self.app.sensors.rename(self.sid, v)
        s = self.app.sensors.sensor(self.sid)
        if s is not None:
            self.title = s.display_name
            self.app.status.title = self.title

    def _forget(self, app):
        from c706.ui.popups import Confirm
        s = app.sensors.sensor(self.sid)
        name = s.display_name if s is not None else ""

        def yes(a):
            a.sensors.forget(self.sid)
            if a.top() is self:
                a.pop()

        app.popup_open(Confirm(app, "Forget sensor?", name, "Forget", yes, danger=True))


def ebike_item(sm, sid, label="Ride type"):
    """The choice between the two e-bike types for an e-bike's own sensor."""
    opts = [(k, ridetype.label(k)) for k in ridetype.EBIKE]
    return Item(label, CHOICE, get=lambda: getattr(sm.sensor(sid), "ride_type", None),
                put=lambda v: sm.set_ride_type(sid, v), options=opts)


def type_item(sm, sid, kind):
    """Sensor detail > Ride type: the type a ride gets while this sensor is
    live (c706.telemetry.ridetype.Selector). "Not set": the sensor says
    nothing about the ride."""
    if kind == "ebike":
        return ebike_item(sm, sid)
    opts = [("", ridetype.NOT_SET)] + ridetype.options()
    return Item("Ride type", CHOICE, get=lambda: getattr(sm.sensor(sid), "ride_type", None) or "",
                put=lambda v: sm.set_ride_type(sid, v), options=opts)


def sensors_menu(app):
    return SensorsMenu(app)


def debug_log_item(app):
    """Menu > Sensors > Sensor debug log (c706.diag.sensorlog; setting
    "sensor_log", off by default)."""
    return Item("Sensor debug log", TOGGLE, get=lambda: bool(app.settings.get("sensor_log")),
                put=lambda v: app.set_setting("sensor_log", bool(v)))


def zero_entry():
    """The power meter zero offset screen of c706.ui.remote_menu, or None."""
    try:
        from c706.ui import remote_menu
    except ImportError:
        return None
    return getattr(remote_menu, "power_menu", None)


def remote_entry():
    """The "AXS & power" menu screen factory from c706.ui.remote_menu, or None."""
    try:
        from c706.ui import remote_menu
    except ImportError:
        return None
    for name in ("axs_menu", "buttons_menu", "remote_menu"):
        f = getattr(remote_menu, name, None)
        if f is not None:
            return f
    return None
