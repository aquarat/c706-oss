# SPDX-License-Identifier: GPL-3.0-or-later
"""Menus for remote buttons, SRAM AXS and the power meter zero offset.

    axs_menu(app)        "AXS & power": the entry point (main menu item)
    buttons_menu(app)    every known button -> button_menu(app, id)
    button_menu(app, id) action per press type (single / double / long), reset
    LearnScreen(app)     "press a button now": shows each remote event as it
                         arrives (button, press, what it is mapped to), the
                         shifting pages seen and the last undecoded page;
                         C assigns the last button, A goes back
    axs_status(app)      gears, batteries per component, function sets
    power_menu(app)      power meter: zero offset (ANT+ page 0x01, or the BLE
                         CPS control point), auto zero, last offsets

While the learn screen is open, remote events go to it instead of to their
actions (RemoteControls.learn).
"""

from c706 import controls as C
from c706 import input as I
from c706.ui.menu import ACTION, CHOICE, INFO, SUB, TOGGLE, Item, ListMenu
from c706.ui.pages.status import InfoList

T_POWER = 11
T_SHIFTING = 34
MANUFACTURERS = {7: "Quarq", 268: "SRAM", 1: "Garmin", 107: "Magene", 255: "Development"}
CAL_TIMEOUT_MS = 10000


def _ant_sensor(app, dev_type):
    mgr = getattr(app, "ant", None)
    if mgr is None:
        return None
    return mgr.find(dev_type)


def _shifting(app):
    s = _ant_sensor(app, T_SHIFTING)
    return s.decoder if s is not None else None


def axs_menu(app):
    from c706.devices import axs

    def chain_put(v):
        axs.save_drivetrain(app.root, chainrings=v)

    def cass_put(v):
        axs.save_drivetrain(app.root, cassette=v)

    def capture_get():
        return app.capture is not None

    def capture_put(on):
        if on:
            app.start_capture()
        else:
            app.stop_capture()

    def capture_value():
        cap = app.capture
        if cap is None:
            return ""
        p = cap.path or ""
        return p[p.rfind("/") + 1:]

    def items():
        out = [Item("Remote buttons", SUB, action=buttons_menu),
               Item("Learn a button", SUB, action=lambda a: LearnScreen(a)),
               Item("AXS status", SUB, action=axs_status),
               Item("Chainrings", CHOICE, get=lambda: axs.drivetrain_keys()["chainrings"], put=chain_put,
                    options=[(e[0], e[1]) for e in axs.CHAINRINGS]),
               Item("Cassette", CHOICE, get=lambda: axs.drivetrain_keys()["cassette"], put=cass_put,
                    options=[(e[0], e[1]) for e in axs.CASSETTES]),
               Item("Power meter", SUB, action=power_menu)]
        if getattr(app, "ant", None) is not None and app.root is not None:
            out.append(Item("Record ANT+ pages", TOGGLE, get=capture_get, put=capture_put,
                            value=capture_value))
        return out
    return ListMenu(app, "AXS & power", items)


# ---------------------------------------------------------------- buttons

def buttons_menu(app):
    rc = app.controls

    def items():
        out = []
        if rc is None:
            return [Item("Remote buttons not available", INFO)]
        for bid in rc.known():
            out.append(Item(rc.label(bid), SUB, action=_open_button(bid),
                            value=_summary(rc, bid)))
        return out
    return ListMenu(app, "Buttons", items)


def _open_button(bid):
    return lambda a: button_menu(a, bid)


def _summary(rc, bid):
    def f():
        a = rc.action_for(bid, C.SINGLE)
        return C.action_label(a)
    return f


def button_menu(app, bid):
    rc = app.controls
    opts = [(a[0], a[1]) for a in C.ACTIONS]

    def setter(press):
        return lambda v: rc.set_action(bid, press, v)

    def getter(press):
        return lambda: rc.action_for(bid, press)

    def items():
        out = []
        for p in C.PRESSES:
            out.append(Item(C.PRESS_LABELS[p], CHOICE, get=getter(p), put=setter(p), options=opts))
        out.append(Item("Presses since start", INFO, value=lambda: "%d" % rc.counts.get(bid, 0)))
        if bid in rc.buttons or bid == C.DEFAULT_KEY:
            out.append(Item("Reset to default", ACTION, action=lambda a: rc.reset(bid)))
        return out
    return ListMenu(app, rc.label(bid), items)


class LearnScreen(InfoList):
    """Shows remote events as they arrive; C assigns the last button."""

    def __init__(self, app):
        InfoList.__init__(self, app, "Press a button", self._rows)
        self.events = []          # [(button id, press)], newest first
        self.last = None

    def enter(self):
        InfoList.enter(self)
        rc = self.app.controls
        if rc is not None:
            rc.learn = self.on_remote

    def leave(self):
        rc = self.app.controls
        if rc is not None and rc.learn == self.on_remote:
            rc.learn = None

    def on_remote(self, bid, press):
        self.last = bid
        self.events.insert(0, (bid, press))
        if len(self.events) > 5:
            self.events.pop()
        cap = getattr(self.app, "capture", None)
        if cap is not None:
            cap.mark("button %s %s" % (bid, press))
        self._t = None            # redraw on the next frame

    def _rows(self):
        app = self.app
        rc = app.controls
        rows = []
        if rc is None:
            return [("Remote buttons not available", "")]
        rows.append(("Last presses", None))
        if not self.events:
            rows.append(("Press a remote button", ""))
        for bid, press in self.events:
            rows.append(("%s %s" % (rc.label(bid), press), C.action_label(rc.action_for(bid, press))))
        if self.last is not None:
            rows.append(("C assigns, A back", ""))
        d = _shifting(app)
        if d is not None:
            rows.append(("Shifting pages", None))
            pcs = getattr(d, "page_counts", {})
            rows.append(("Pages seen", " ".join("%02X:%d" % (k, pcs[k]) for k in sorted(pcs)) or "none"))
            api = getattr(d, "api_level", None)
            rows.append(("API level", "--" if api is None else "%d" % api))
            u = getattr(d, "unknown_last", None)
            if u is not None:
                rows.append(("Other page", " ".join("%02x" % x for x in u)))
        else:
            rows.append(("No shifting system", ""))
        return rows

    def event(self, ev):
        if ev[0] == I.EV_KEY and ev[2] == I.CLICK and ev[1] == I.KEY_C and self.last is not None:
            self.app.push(button_menu(self.app, self.last))
            return True
        return InfoList.event(self, ev)


# ---------------------------------------------------------------- AXS status

def axs_status(app):
    def rows():
        d = _shifting(app)
        if d is None:
            return [("No shifting system connected", ""),
                    ("Pair it as an ANT+ shifting sensor", "")]
        out = [("Shifting system", None)]
        s = _ant_sensor(app, T_SHIFTING)
        out.append(("Device number", "%d" % s.num))
        out.append(("State", s.state))
        if hasattr(d, "status_rows"):
            out.extend(d.status_rows())
        return out
    return InfoList(app, "AXS status", rows)


# ---------------------------------------------------------------- power meter

def _ble_power(app):
    """The connected BLE power meter of the sensor manager, or None."""
    try:
        from c706.ble import quarq
    except ImportError:
        return None
    try:
        return quarq.ble_power_sensor(getattr(app, "sensors", None))
    except (OSError, AttributeError):
        return None


class PowerMenu(ListMenu):
    def __init__(self, app):
        ListMenu.__init__(self, app, "Power meter", self._items)
        self.sent_ms = None
        self.cal_ms0 = None
        self.ble = None           # [result] holder while a BLE zero runs
        self.msg = ""
        self._seen = None

    def _sensor(self):
        return _ant_sensor(self.app, T_POWER)

    def _active(self):
        """Which meter "Zero offset now" acts on: the sensor manager's power
        source (the meter `power` comes from) when it knows one, else the
        ANT+ meter, else a connected BLE meter. -> "ant" | "ble" | None."""
        sm = getattr(self.app, "sensors", None)
        ps = getattr(sm, "power_source", None)
        if ps is not None:
            p = ps()
            if p is not None:
                return "ble" if p.radio == "ble" else "ant"
        s = self._sensor()
        if s is not None and s.decoder is not None:
            return "ant"
        if _ble_power(self.app) is not None:
            return "ble"
        return None

    def _items(self):
        active = self._active()
        s = self._sensor()
        out = []
        if active == "ant" and s is not None and s.decoder is not None:
            d = s.decoder
            m = MANUFACTURERS.get(d.manufacturer, "" if d.manufacturer is None else "%d" % d.manufacturer)
            out.append(Item("ANT+ " + ("%s " % m if m else "") + "%d" % s.num, INFO, value=lambda: s.state))
            out.append(Item("Zero offset now", ACTION, action=lambda a: self.zero_ant(),
                            enabled=s.state == "connected"))
            out.append(Item("Last offset", INFO, value=lambda: _off(d.cal_offset, d.cal_ok)))
            out.append(Item("Result", INFO, value=lambda: self.msg))
            if d.auto_zero_supported:
                out.append(Item("Auto zero", TOGGLE, get=lambda: bool(d.auto_zero),
                                put=lambda on: self.auto_zero(on)))
            if d.batt_v is not None:
                out.append(Item("Battery", INFO, value=lambda: "%.2f V %s" % (d.batt_v, d.batt_text())))
            out.append(Item("No weight on the pedals while zeroing", INFO))
            return out
        bs = _ble_power(self.app) if active == "ble" else None
        if bs is not None:
            out.append(Item("Bluetooth " + bs.display_name, INFO))
            out.append(Item("Zero offset now", ACTION, action=lambda a: self.zero_ble()))
            out.append(Item("Result", INFO, value=lambda: self.msg))
            if s is not None and s.state == "connected":
                out.append(Item("Power comes from this meter", INFO))
            return out
        return [Item("No power meter connected", INFO)]

    def zero_ant(self):
        s = self._sensor()
        if s is None or s.decoder is None:
            return
        if self.app.ant.send_page(T_POWER, s.decoder.zero_request()):
            self.sent_ms = self.app.clock.ticks_ms()
            self.cal_ms0 = s.decoder.cal_ms
            self.msg = "Zeroing"
        elif getattr(s, "cal_ms", None) is not None:
            # one request in flight per meter (c706.devices.ant CAL_HOLD_MS)
            self.msg = "Zeroing already running"
        else:
            self.msg = "Not connected"

    def auto_zero(self, on):
        """Ask the meter; the toggle shows what the meter reports back
        (decoder.auto_zero), not what was asked."""
        s = self._sensor()
        if s is None or s.decoder is None:
            return
        if self.app.ant.send_page(T_POWER, s.decoder.auto_zero_request(on)):
            self.msg = "Auto zero %s requested" % ("on" if on else "off")
        elif getattr(s, "cal_ms", None) is not None:
            self.msg = "Zeroing already running"
        else:
            self.msg = "Not connected"

    def zero_ble(self):
        import asyncio
        from c706.ble import quarq
        holder = []
        self.ble = holder
        self.msg = "Zeroing"

        async def run():
            holder.append(await quarq.zero(self.app.sensors))
        try:
            asyncio.create_task(run())
        except RuntimeError:
            self.msg = "Bluetooth not running"
            self.ble = None

    def tick(self, now):
        from c706.compat import ticks_diff
        s = self._sensor()
        msg = self.msg
        if self.sent_ms is not None and s is not None and s.decoder is not None:
            d = s.decoder
            if d.cal_ms is not None and d.cal_ms != self.cal_ms0:
                self.msg = "Done" if d.cal_ok else "Failed"
                self.sent_ms = None
            elif ticks_diff(now, self.sent_ms) > CAL_TIMEOUT_MS:
                self.msg = "No answer from the meter"
                self.sent_ms = None
        if self.ble:
            ok, off, text = self.ble[0]
            self.msg = ("Done, " if ok else "Failed, ") + text if text else ("Done" if ok else "Failed")
            self.ble = None
        live = (self._active(),) if s is None else \
            (self._active(), s.state, s.decoder.cal_offset if s.decoder is not None else None)
        if msg != self.msg or live != self._seen:
            self._seen = live
            self.refresh()


def _off(v, ok):
    if v is None:
        return "--"
    return "%d" % v + ("" if ok else " (failed)")


def power_menu(app):
    return PowerMenu(app)
