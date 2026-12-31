# SPDX-License-Identifier: GPL-3.0-or-later
"""Menu > Maps: installing, updating and deleting packs on the device
(docs/design/map-install.md; decision 261230-132800-136). The logic is
c706.maps.install; these are its screens.

  maps_menu(app)     Install or update maps / Resume download / Installed maps /
                     Partial downloads (delete) / Wi-Fi networks / Storage
  CatalogMenu        joins Wi-Fi and gets the map list, then the packs grouped
                     by region: a tick box, the name, size, date and state per
                     pack, the map data notice last; "Download" at the bottom.
                     The map's packs are closed while it is up; leaving it
                     turns Wi-Fi off and opens them again (new ones too).
  ConfirmScreen      what the selection downloads and the storage bar: used
                     now, this download, free after. Refuses when it does not
                     fit or the battery is low without a charger.
  DownloadScreen     overall bar, bytes, speed and time left, a row per pack,
                     and Cancel. It stays up until the batch ends.
  StopPopup          Keep downloading / Finish later / Cancel download
  InstalledMenu      the packs on the device; select one to delete it

Keys follow the menus: D / E move, C selects, A back, B closes all. In the
pack list C ticks a pack and "Download" is the item after the last pack (one
E press from the first). During a download A, B and C all open the stop
choice; nothing closes the screen by accident.

Cancel deletes the partial files (the owner's rule); "Finish later", a
dropout and a power loss keep them, and Menu > Maps then offers "Resume
download".
"""

from c706 import compat
from c706 import input as I
from c706.maps import install
from c706.maps.install import human
from c706.ui import draw, menu
from c706.ui.layouts import CONTENT_H, CONTENT_Y, SCREEN_H, SCREEN_W
from c706.ui.menu import ACTION, INFO, ROW_H, ROWS_Y, SUB, TITLE_H, VISIBLE, Item, ListMenu, \
    draw_title
from c706.ui.popups import Confirm, Popup
from c706.ui.screen import Screen
from c706.ui.wifi_menu import BARS_W, draw_bars

DOT = " \u00b7 "
BTN_H = 50


def maps_menu(app):
    ins = install.installer(app)

    def items():
        ins.local.load()
        out = []
        queued = ins.queued()
        if queued:
            out.append(Item("Resume download", ACTION, action=lambda a: open_install(a, True),
                            value=lambda: _packs(len(queued))))
        out.append(Item("Install or update maps", ACTION, action=open_install))
        n = len(ins.local.packs)
        out.append(Item("Installed maps", SUB, action=lambda a: InstalledMenu(a),
                        value=lambda: ("%d, %s" % (n, human(ins.local.total()))) if n else "None"))
        parts = ins.local.partial_files()
        if parts:
            size = 0
            for p in parts:
                size += p[1]
            out.append(Item("Partial downloads", ACTION, action=_delete_partials,
                            value=lambda: human(size)))
        if ins.station is not None:
            from c706.ui.wifi_menu import saved_menu
            k = len(ins.station.saved.nets)
            out.append(Item("Wi-Fi networks", SUB, action=saved_menu,
                            value=lambda: ("%d saved" % k) if k else "None saved"))
        total, free = install.storage(app.root)
        if total is not None:
            out.append(Item("Storage", INFO,
                            value=lambda: "%s free of %s" % (human(free), human(total))))
        return out

    return ListMenu(app, "Maps", items)


def _packs(n):
    return "1 pack" if n == 1 else "%d packs" % n


def open_install(app, resume=False):
    """The menu action: refuses with a plain reason (a ride is recording, no
    Wi-Fi, no storage, the hotspot is on), else opens the pack list."""
    ins = install.installer(app)
    why = ins.refusal()
    if why is not None:
        app.notify(why[0], why[1], timeout_ms=4000)
        return None
    app.push(CatalogMenu(app, resume))
    return None


def _delete_partials(app):
    ins = install.installer(app)
    if ins.job is not None:
        return
    app.popup_open(Confirm(app, "Delete partial downloads?",
                           "The parts already downloaded are removed.", "Delete",
                           lambda a: _partials_gone(a, ins.remove_partials()), danger=True))


def _partials_gone(app, n):
    app.notify("Partial downloads deleted", "%s freed" % human(n), timeout_ms=3000)
    t = app.top()
    if isinstance(t, ListMenu):
        t.refresh()


def _restart_prompt(app):
    app.popup_open(Confirm(app, "Restart to load the maps?",
                           "The new maps could not be opened while running.",
                           "Restart", _restart))


def _restart(app):
    app._save_settings()
    try:
        app.hal.power_off_ready()
    except AttributeError:
        pass
    app.hal.reset()


# ---- the pack list -------------------------------------------------------------------


class CatalogMenu(ListMenu):
    visible = VISIBLE - 1
    rows_end = ROWS_Y + (VISIBLE - 1) * ROW_H
    keep_open = True            # no menu timeout: it holds the Wi-Fi connection

    def __init__(self, app, resume=False):
        ListMenu.__init__(self, app, "Install maps", self._items)
        self.ins = install.installer(app)
        self.resume = resume
        self.started = False
        self.btn_focus = False
        self._ver = -1
        self._dbtn = None
        self._dbars = None
        self._bars_t = None

    # ---- life cycle ----------------------------------------------------------

    def enter(self):
        if not self.started:
            self.started = True
            self.ins.open_task()
        ListMenu.enter(self)
        self._dbtn = None
        if self.btn_focus and not self._button():
            self.btn_focus = False

    def leave(self):
        if self not in self.app.stack:
            # popped: the session ends. Wi-Fi off, the map's packs open again
            self.ins.close()
            if self.ins.reload_failed:
                self.ins.reload_failed = False
                _restart_prompt(self.app)

    def tick(self, now):
        ins = self.ins
        if ins.version != self._ver:
            self._ver = ins.version
            self.refresh()
            if self.resume and ins.state == "ready":
                # "Resume download": straight to what the unfinished batch needs
                self.resume = False
                if ins.select_queued():
                    self._ver = ins.version
                    self.refresh()
                    self._continue()

    # ---- items -----------------------------------------------------------------

    def _items(self):
        ins = self.ins
        st = ins.station
        state = ins.state
        out = []
        if state == "wifi" or state == "idle":
            if st is not None and st.state == "connecting" and st.ssid:
                out.append(Item("Joining " + st.ssid, INFO))
            else:
                out.append(Item("Looking for saved networks", INFO))
        elif state == "need_wifi":
            out.append(Item(ins.error or "No saved network in range", INFO))
            out.append(Item("Choose a Wi-Fi network", ACTION, action=self._networks))
        elif state == "catalog":
            out.append(Item("Getting the map list", INFO))
        elif state == "error":
            out.append(Item(ins.error or "The map list could not be fetched", INFO))
            out.append(Item("Try again", ACTION, action=lambda a: ins.open_task()))
            out.append(Item("Wi-Fi network", ACTION, action=self._networks))
        else:
            group = None
            first = True
            for e in ins.entries:
                if first or e.group != group:
                    h = Item(e.group or "Other", INFO)
                    h.header = True
                    out.append(h)
                    group = e.group
                    first = False
                it = Item(e.name, ACTION, action=self._toggle(e), enabled=bool(e.todo))
                it.entry = e
                out.append(it)
            if not ins.entries:
                out.append(Item("The map list is empty", INFO))
            # the map data notice, from the catalogue's own fields (ODbL 4.3)
            if ins.catalog is not None:
                for n in ins.catalog.notices():
                    out.append(Item(n[0], INFO))    # as the map page's menu shows it
        return out

    def _toggle(self, e):
        def f(app):
            self.ins.toggle(e.id)
            self._ver = self.ins.version
        return f

    def _networks(self, app):
        from c706.ui.wifi_menu import NetworkMenu
        app.push(NetworkMenu(app, lambda a, ssid, pw: self.ins.join_task(ssid, pw)))

    # ---- the Download button ---------------------------------------------------

    def _button(self):
        """(label, enabled) of the bottom button, None when there is none."""
        ins = self.ins
        if ins.state != "ready" or not ins.entries:
            return None
        n = len(ins.selected)
        if n == 0:
            return ("Select maps to download", False)
        need = 0
        for i in ins.selected:
            e = ins.entry(i)
            if e is not None:
                need += e.need
        return ("Download %s%s%s" % (_packs(n), DOT, human(need)), True)

    def _continue(self):
        ins = self.ins
        plan = ins.plan()
        if plan.entries:
            self.app.push(ConfirmScreen(self.app, ins, plan))

    def _focus(self, on):
        if on != self.btn_focus:
            self.btn_focus = on
            menu._RING.drop(self.sel)
            self._dsel = -1             # the selected row is drawn again
            if on:
                # the button comes after the list's end: show the end (the
                # map data notice is its last row)
                self.scroll = self.max_scroll()
                self.top = self.scroll // ROW_H

    def _edge(self, d):
        """Index of the last (d > 0) or first selectable row, -1 when none."""
        n = len(self.items)
        rng = range(n - 1, -1, -1) if d > 0 else range(n)
        for i in rng:
            if self.items[i].selectable():
                return i
        return -1

    def move(self, d, wrap):
        b = self._button()
        if b is None:
            ListMenu.move(self, d, wrap)
            return
        if self.btn_focus:
            # from the button on to the first row, back to the last
            i = self._edge(-d)
            if i >= 0:
                self._focus(False)
                self.sel = i
                self._scroll_to_sel()
            return
        if self.sel == self._edge(d) or self._edge(d) < 0:
            self._focus(True)
            return
        ListMenu.move(self, d, wrap)

    def event(self, ev):
        if ev[0] == I.EV_KEY and ev[2] == I.CLICK and ev[1] == I.KEY_C and self.btn_focus:
            b = self._button()
            if b is not None and b[1]:
                self._continue()
            return True
        if ev[0] == I.EV_TAP and self.btn_focus:
            self._focus(False)
        return ListMenu.event(self, ev)

    def tap_below(self, x, y):
        b = self._button()
        if b is not None and b[1]:
            self._continue()
        return True

    # ---- drawing -----------------------------------------------------------------

    def render(self, surf, dirty):
        app = self.app
        th = app.theme
        full = self.full
        ListMenu.render(self, surf, dirty)
        now = app.clock.ticks_ms()
        st = self.ins.station
        if full or self._bars_t is None or compat.ticks_diff(now, self._bars_t) >= 1000:
            self._bars_t = now
            n = st.bars() if st is not None and st.state == "connected" else -1
            if full or n != self._dbars:
                self._dbars = n
                x = SCREEN_W - BARS_W - 12
                y = CONTENT_Y + (TITLE_H - 20) // 2
                surf.fill_rect(x, y, BARS_W, 20, th.title_bg)
                if n >= 0:
                    draw_bars(surf, x, y, 20, n, th.fg, th.faint)
                dirty.add(x, y, BARS_W, 20)
        b = self._button()
        key = (b, self.btn_focus)
        if full or key != self._dbtn:
            self._dbtn = key
            y0 = self.rows_end
            surf.fill_rect(0, y0, SCREEN_W, SCREEN_H - y0, th.bg)
            if b is not None:
                surf.hline(0, y0, SCREEN_W, th.divider)
                f = app.fonts
                if not b[1]:
                    bg = th.button_bg
                    fg = th.faint
                elif self.btn_focus:
                    bg = th.fg
                    fg = th.bg
                else:
                    bg = th.accent
                    fg = th.accent_fg
                bf, t, _w = f.fit("body_bold", b[0], SCREEN_W - 40)
                draw.button(surf, bf, t, 8, y0 + 7, SCREEN_W - 16, BTN_H, bg, fg)
            dirty.add(0, y0, SCREEN_W, SCREEN_H - y0)

    def draw_row(self, surf, i, y):
        it = self.items[i]
        e = getattr(it, "entry", None)
        app = self.app
        th = app.theme
        f = app.fonts
        if e is None and not getattr(it, "header", False):
            if i == self.sel and self.btn_focus:
                # the focus is on the button: this row is not highlighted
                keep = self.sel
                self.sel = -1
                ListMenu.draw_row(self, surf, i, y)
                self.sel = keep
            else:
                ListMenu.draw_row(self, surf, i, y)
            return
        if e is None:
            # a region heading
            surf.fill_rect(0, y, SCREEN_W - 5, ROW_H, th.bg)
            hf, t, _w = f.fit("cap", it.label.upper(), SCREEN_W - 40)
            surf.text(hf, t, 16, y + ROW_H - hf.height - 8, th.muted)
            surf.hline(14, y + ROW_H - 1, SCREEN_W - 28, th.divider)
            return
        selected = i == self.sel and it.selectable() and not self.btn_focus
        bg = th.accent if selected else th.bg
        fg = th.accent_fg if selected else th.fg
        mc = th.accent_fg if selected else th.muted
        surf.fill_rect(0, y, SCREEN_W - 5, ROW_H, bg)
        if not selected:
            surf.hline(14, y + ROW_H - 1, SCREEN_W - 28, th.divider)
        cy = y + ROW_H // 2
        ticked = e.id in self.ins.selected
        if e.state == "installed":
            _tick(surf, 14, cy - 11, th.ok if not selected else fg)
        else:
            _box(surf, 14, cy - 11, ticked, fg, bg, th.accent if not selected else fg)
        # state at the right of the first line
        right = SCREEN_W - 16
        if e.state == "installed":
            stt = "Installed"
            sc = mc
        elif e.state == "update":
            stt = "Update"
            sc = th.accent if not selected else fg
        elif e.state == "partial":
            stt = "%d %%" % (e.have * 100 // e.size if e.size else 0)
            sc = th.accent if not selected else fg
        else:
            stt = ""
            sc = mc
        if stt:
            sw = f.small.measure(stt)
            surf.text(f.small, stt, right - sw, y + 5, sc)
            right -= sw + 8
        lf, t, _w = f.fit("body", e.name, right - 46)
        surf.text(lf, t, 46, y - 1 + f.body.ascent - lf.ascent, fg)
        if e.state == "update":
            sub = "%s to download%s%s" % (human(e.need), DOT, e.version)
        elif e.state == "partial":
            sub = "%s%s%s left" % (human(e.size), DOT, human(e.need))
        else:
            sub = "%s%s%s" % (human(e.size), DOT, e.version)
        sf, t, _w = f.fit("small", sub, SCREEN_W - 46 - 16)
        surf.text(sf, t, 46, y + 29 + f.small.ascent - sf.ascent, mc)


def _box(surf, x, y, on, fg, bg, on_c):
    """A 22 px tick box."""
    if on:
        draw.round_rect(surf, x, y, 22, 22, 4, on_c)
        _tick(surf, x, y, bg)
    else:
        draw.round_rect(surf, x, y, 22, 22, 4, fg)
        draw.round_rect(surf, x + 2, y + 2, 18, 18, 3, bg)


def _tick(surf, x, y, c):
    surf.line(x + 5, y + 11, x + 9, y + 16, c, 3)
    surf.line(x + 9, y + 16, x + 17, y + 6, c, 3)


# ---- confirm, with the storage bar -------------------------------------------------------


class ConfirmScreen(Screen):
    title = "Download"
    keep_open = True
    BTN_Y = SCREEN_H - 68
    LIST_Y = CONTENT_Y + TITLE_H + 8
    LIST_MAX = 4
    LIST_ROW = 30
    BAR_Y = CONTENT_Y + TITLE_H + 164
    BAR_H = 22

    def __init__(self, app, ins, plan):
        Screen.__init__(self, app)
        self.ins = ins
        self.plan = plan
        self.refusal = self._refusal()

    def _refusal(self):
        p = self.plan
        if not p.fits():
            return "Not enough storage: %s short" % human(p.short_by())
        b = self.ins.battery_refusal()
        if b is not None:
            return b[1]
        return None

    def enter(self):
        Screen.enter(self)
        self.refusal = self._refusal()

    def render(self, surf, dirty):
        if not self.full:
            return
        self.full = False
        app = self.app
        th = app.theme
        f = app.fonts
        p = self.plan
        surf.fill_rect(0, CONTENT_Y, SCREEN_W, CONTENT_H, th.bg)
        draw_title(app, surf, self.title)
        y = self.LIST_Y
        n = len(p.entries)
        shown = n if n <= self.LIST_MAX else self.LIST_MAX - 1
        for i in range(shown):
            e = p.entries[i]
            size = human(e.need)
            sw = f.small.measure(size)
            surf.text(f.small, size, SCREEN_W - 16 - sw, y + 4, th.muted)
            nf, t, _w = f.fit("body", e.name, SCREEN_W - 32 - sw - 10)
            surf.text(nf, t, 16, y + f.body.ascent - nf.ascent, th.fg)
            y += self.LIST_ROW
        if n > shown:
            surf.text(f.small, "and %d more" % (n - shown), 16, y + 4, th.muted)
        # storage: used now | this download | free after
        by = self.BAR_Y
        surf.hline(0, by - 34, SCREEN_W, th.divider)
        surf.text(f.cap, "STORAGE", 16, by - 26, th.muted)
        bw = SCREEN_W - 32
        total = p.total
        bad = not p.fits()
        add_c = th.bad if bad else th.accent
        if total:
            used = p.used - p.replaces if p.used is not None else 0
            if used < 0:
                used = 0
            uw = bw * used // total
            aw = bw * (p.download if p.download < total - used else total - used) // total
            if p.download and aw < 3:
                aw = 3
            if uw + aw > bw:
                aw = bw - uw
            surf.fill_rect(16, by, bw, self.BAR_H, th.button_bg)
            surf.fill_rect(16, by, uw, self.BAR_H, th.muted)
            surf.fill_rect(16 + uw, by, aw, self.BAR_H, add_c)
            surf.rect(16, by, bw, self.BAR_H, th.divider)
        y = by + self.BAR_H + 10
        if p.free_after is None:
            after = "Not known"
        elif p.free_after < 0:
            after = "Not enough"
        else:
            after = human(p.free_after)
        rows = (("Used now", human(p.used) if p.used is not None else "Not known", th.muted),
                ("This download", human(p.download), add_c),
                ("Free after", after, th.button_bg))
        for label, value, c in rows:
            surf.fill_rect(16, y + 4, 14, 14, c)
            surf.rect(16, y + 4, 14, 14, th.divider)
            surf.text(f.small, label, 38, y, th.fg)
            vw = f.cap.measure(value)
            surf.text(f.cap, value, SCREEN_W - 16 - vw, y, th.fg)
            y += 26
        if self.refusal:
            rf, lines = f.fit_wrap("small", self.refusal, SCREEN_W - 32, 2)
            ry = y + 4
            for ln in lines:
                surf.text(rf, ln, 16, ry, th.bad)
                ry += rf.height + 2
        bw2 = (SCREEN_W - 48) // 2
        if self.refusal:
            draw.button(surf, f.body_bold, "A Back", 16, self.BTN_Y, SCREEN_W - 32, 56,
                        th.button_bg, th.fg)
        else:
            draw.button(surf, f.body_bold, "A Back", 16, self.BTN_Y, bw2, 56, th.button_bg, th.fg)
            draw.button(surf, f.body_bold, "C Start", 32 + bw2, self.BTN_Y, bw2, 56,
                        th.accent, th.accent_fg)
        dirty.add(0, CONTENT_Y, SCREEN_W, CONTENT_H)

    def start(self):
        app = self.app
        ins = self.ins
        self.refusal = self._refusal()
        if self.refusal:
            self.full = True
            return
        why = ins.refusal()
        if why is not None:
            app.notify(why[0], why[1], timeout_ms=4000)
            return
        job = ins.start(self.plan)
        app.pop()                       # this screen; the download takes its place
        app.push(DownloadScreen(app, ins, job))

    def event(self, ev):
        app = self.app
        t = ev[0]
        if t == I.EV_KEY:
            if ev[2] == I.CLICK:
                if ev[1] == I.KEY_A:
                    app.pop()
                elif ev[1] == I.KEY_B:
                    app.close_menus()
                elif ev[1] == I.KEY_C:
                    self.start()
                return True
            return False
        if t == I.EV_TAP:
            x = ev[1]
            y = ev[2]
            if y < CONTENT_Y + TITLE_H:
                if y >= CONTENT_Y and x < 70:
                    app.pop()
            elif y >= self.BTN_Y - 4:
                if self.refusal or x < SCREEN_W // 2:
                    app.pop()
                else:
                    self.start()
            return True
        if t == I.EV_SWIPE:
            if ev[1] == I.SWIPE_RIGHT:
                app.pop()
            return True
        return False


# ---- the download -----------------------------------------------------------------------


PHASES = {
    "start": "Starting",
    "connecting": "Connecting",
    "checking": "Checking the part already downloaded",
    "downloading": "Downloading",
    "verifying": "Checking",
}


WEAK_DBM = -70                  # from here down the download screen calls the signal weak


class DownloadScreen(Screen):
    title = "Downloading maps"
    keep_open = True
    TOP = CONTENT_Y + TITLE_H
    BAR_Y = TOP + 44
    BAR_H = 20
    ROWS_TOP = TOP + 150
    PACK_H = 44
    PACK_ROWS = 4
    BTN_Y = SCREEN_H - 62
    BTN_HH = 52

    def __init__(self, app, ins, job):
        Screen.__init__(self, app)
        self.ins = ins
        self.job = job
        self.sel = 0                # the focused button once the batch has stopped
        self._ver = -1
        self._dstate = None
        self._handled = False
        self._t = None

    # ---- the end of the batch ---------------------------------------------------

    def _finish(self):
        """The job ended: leave for the pack list with a notice (done,
        cancelled), or stay with the reason and the choices (stopped)."""
        if self._handled:
            return
        job = self.job
        app = self.app
        if job.state == "stopped" and not self._leaving:
            return                      # shown with Try again / Later / Cancel
        self._handled = True
        if app.popup is not None and isinstance(app.popup, StopPopup):
            app.close_popup(app.popup)
        if app.top() is self:
            app.pop()
        if job.state == "done":
            n = len(job.finished)
            name = job.items[0].entry.name if n == 1 else _packs(n)
            app.notify("Maps installed", name, timeout_ms=6000)
        elif job.state == "cancelled":
            app.notify("Download cancelled", "The partial files were deleted", timeout_ms=4000)
        else:
            app.notify("Download stopped", "Menu > Maps > Resume download continues it",
                       timeout_ms=5000)

    _leaving = False

    def leave(self):
        if self not in self.app.stack and self.job.state == "running":
            # closed from outside (a UI restart closes the menus): keep the parts
            self.job.later("Closed")

    def later(self):
        self._leaving = True
        if self.job.state == "running":
            self.job.later()
        else:
            self._finish()

    def cancel(self):
        self._leaving = True
        job = self.job
        if job.state == "running":
            job.cancel()
        else:
            # stopped already: the partial files go now
            self.ins.remove_partials()
            job.state = "cancelled"
            self._finish()

    def retry(self):
        """Try again after a stop: a new job over what is still needed."""
        ins = self.ins
        why = ins.refusal() or ins.battery_refusal()
        if why is not None:
            self.app.notify(why[0], why[1], timeout_ms=4000)
            return
        plan = ins.plan()
        if not plan.entries:
            self._leaving = True
            self._finish()
            return
        self.job = ins.start(plan)
        self._handled = False
        self._ver = -1
        self.sel = 0
        self.full = True

    def tick(self, now):
        job = self.job
        job.tick()
        if job.state != "running":
            self._finish()

    # ---- drawing -------------------------------------------------------------------

    def _status(self):
        """(text, bad) of the line under the bar."""
        job = self.job
        if job.state == "stopped":
            return (job.reason or "Stopped", True)
        if job.state != "running":
            return ("", False)
        cur = job.current
        name = cur.entry.name if cur is not None else ""
        if job.phase == "retry":
            return ("%s: again in %d s" % (job.note or "No connection", job.retry_in), True)
        if job.phase == "downloading" and name:
            return ("Downloading " + name, False)
        return (PHASES.get(job.phase, ""), False)

    def _signal(self):
        """The detail line: "Wi-Fi signal -52 dBm, channel 11", with ": weak"
        from WEAK_DBM down; "" when not downloading or not known."""
        job = self.job
        sig = getattr(job, "signal", None)
        if job.state != "running" or job.phase != "downloading" or not sig or sig[0] is None:
            return ""
        t = "Wi-Fi signal %d dBm" % sig[0]
        if sig[1] is not None:
            t += ", channel %d" % sig[1]
        if sig[0] <= WEAK_DBM:
            t += ": weak"
        return t

    def render(self, surf, dirty):
        app = self.app
        job = self.job
        now = app.clock.ticks_ms()
        st = (job.state, self.sel)
        if st != self._dstate:
            self.full = True
        if not self.full:
            if job.version == self._ver:
                return
            if self._t is not None and compat.ticks_diff(now, self._t) < 250:
                return                  # at most four redraws a second
        self._t = now
        self._ver = job.version
        self._dstate = st
        th = app.theme
        f = app.fonts
        full = self.full
        self.full = False
        if full:
            surf.fill_rect(0, CONTENT_Y, SCREEN_W, CONTENT_H, th.bg)
            draw_title(app, surf, "Download stopped" if job.state == "stopped" else self.title,
                       back=False)
        y0 = self.TOP + 1
        surf.fill_rect(0, y0, SCREEN_W, self.BTN_Y - 6 - y0, th.bg)
        done = job.done_bytes()
        total = job.total
        # overall: bytes, bar, speed and time left
        pct = "%d %%" % (done * 100 // total if total else 100)
        pw = f.body_bold.measure(pct)
        surf.text(f.body_bold, pct, SCREEN_W - 16 - pw, self.TOP + 6, th.fg)
        hf, head, _w = f.fit("body_bold", "%s of %s" % (human(done), human(total)),
                             SCREEN_W - 32 - pw - 12)
        surf.text(hf, head, 16, self.TOP + 6 + f.body_bold.ascent - hf.ascent, th.fg)
        bw = SCREEN_W - 32
        surf.fill_rect(16, self.BAR_Y, bw, self.BAR_H, th.button_bg)
        surf.fill_rect(16, self.BAR_Y, bw * done // total if total else bw, self.BAR_H, th.accent)
        y = self.BAR_Y + self.BAR_H + 6
        if job.state == "running" and job.speed > 0:
            surf.text(f.small, human(job.speed) + "/s", 16, y, th.muted)
            eta = job.eta_s()
            if eta is not None:
                t = install.duration(eta) + " left"
                tw = f.small.measure(t)
                surf.text(f.small, t, SCREEN_W - 16 - tw, y, th.muted)
        text, bad = self._status()
        sy = y + 22
        if text:
            sf, lines = f.fit_wrap("small", text, SCREEN_W - 32, 2)
            for ln in lines:
                surf.text(sf, ln, 16, sy, th.bad if bad else th.fg)
                sy += sf.height
        # the detail line: the Wi-Fi signal while bytes arrive (a weak one is
        # the first thing to look at when a download is slow), when the
        # status left room for it
        sig = self._signal()
        if sig and sy + f.small.height <= self.ROWS_TOP - 4:
            gf, gt, _w = f.fit("small", sig, SCREEN_W - 32)
            surf.text(gf, gt, 16, sy, th.muted)
        # a row per pack: the one in progress stays in view
        items = job.items
        n = len(items)
        first = 0
        if n > self.PACK_ROWS:
            cur = 0
            for i in range(n):
                if items[i].state != "done":
                    cur = i
                    break
            first = cur - 1
            if first < 0:
                first = 0
            if first > n - self.PACK_ROWS:
                first = n - self.PACK_ROWS
        y = self.ROWS_TOP
        surf.hline(0, y - 4, SCREEN_W, th.divider)
        for i in range(first, min(n, first + self.PACK_ROWS)):
            it = items[i]
            if it.state == "done":
                right = "Done"
            elif it.state == "active" or it.done:
                right = "%d %%" % (it.done * 100 // it.size if it.size else 0)
            else:
                right = "Waiting"
            rw = f.small.measure(right)
            surf.text(f.small, right, SCREEN_W - 16 - rw, y + 2, th.muted)
            nf, t, _w = f.fit("small", it.entry.name, SCREEN_W - 32 - rw - 10)
            surf.text(nf, t, 16, y + 2, th.fg)
            surf.fill_rect(16, y + 28, bw, 6, th.button_bg)
            surf.fill_rect(16, y + 28, bw * it.done // it.size if it.size else bw, 6,
                           th.ok if it.state == "done" else th.accent)
            y += self.PACK_H
        if full:
            self._buttons(surf)
            dirty.add(0, CONTENT_Y, SCREEN_W, CONTENT_H)
        else:
            dirty.add(0, y0, SCREEN_W, self.BTN_Y - 6 - y0)

    def _btn_rects(self):
        if self.job.state == "stopped":
            # "Try again" is the wide one
            return ((8, self.BTN_Y, 118, self.BTN_HH), (134, self.BTN_Y, 85, self.BTN_HH),
                    (227, self.BTN_Y, 85, self.BTN_HH))
        return ((16, self.BTN_Y, SCREEN_W - 32, self.BTN_HH),)

    def _buttons(self, surf):
        th = self.app.theme
        f = self.app.fonts
        rects = self._btn_rects()
        surf.fill_rect(0, self.BTN_Y - 6, SCREEN_W, SCREEN_H - self.BTN_Y + 6, th.bg)
        if len(rects) == 1:
            r = rects[0]
            draw.button(surf, f.body_bold, "Cancel", r[0], r[1], r[2], r[3], th.button_bg, th.fg)
            return
        labels = ("Try again", "Later", "Cancel")
        for i in range(3):
            r = rects[i]
            sel = i == self.sel
            bg = (th.bad if i == 2 else th.accent) if sel else th.button_bg
            fg = th.accent_fg if sel else th.fg
            bf, t, _w = f.fit("body", labels[i], r[2] - 8)
            draw.button(surf, bf, t, r[0], r[1], r[2], r[3], bg, fg)

    # ---- input ---------------------------------------------------------------------

    def _choose(self, i):
        if i == 0:
            self.retry()
        elif i == 1:
            self.later()
        else:
            self.app.popup_open(Confirm(self.app, "Cancel the download?",
                                        "The part already downloaded is deleted.",
                                        "Delete", lambda a: self.cancel(),
                                        cancel_label="Keep", danger=True))

    def event(self, ev):
        app = self.app
        job = self.job
        t = ev[0]
        running = job.state == "running"
        if t == I.EV_KEY:
            if ev[2] != I.CLICK:
                return ev[2] in (I.HOLD, I.REPEAT)
            k = ev[1]
            if running:
                if k in (I.KEY_A, I.KEY_B, I.KEY_C):
                    app.popup_open(StopPopup(app, self))
                return True
            if job.state == "stopped":
                if k == I.KEY_D:
                    self.sel = (self.sel + 1) % 3
                elif k == I.KEY_E:
                    self.sel = (self.sel + 2) % 3
                elif k == I.KEY_C:
                    self._choose(self.sel)
                elif k == I.KEY_A or k == I.KEY_B:
                    self.later()
            return True
        if t == I.EV_TAP:
            x = ev[1]
            y = ev[2]
            if y < self.BTN_Y - 6:
                return True
            if running:
                app.popup_open(StopPopup(app, self))
            elif job.state == "stopped":
                rects = self._btn_rects()
                for i in range(3):
                    if rects[i][0] <= x < rects[i][0] + rects[i][2]:
                        self.sel = i
                        self._choose(i)
                        break
            return True
        return True                     # swipes do not leave a download


class StopPopup(Popup):
    """During a download: Keep downloading (preselected) / Finish later /
    Cancel download. D / E move, C selects, A keeps downloading."""

    W = 296
    ROW = 60
    OPTIONS = ("Keep downloading", "Finish later", "Cancel download")
    NOTES = ("", "The part downloaded is kept", "The part downloaded is deleted")

    def __init__(self, app, screen):
        h = 100 + 3 * self.ROW + 10
        Popup.__init__(self, app, (SCREEN_W - self.W) // 2, 96, self.W, h)
        self.screen = screen
        self.sel = 0

    def draw(self, surf):
        app = self.app
        th = app.theme
        f = app.fonts
        self.frame(surf)
        t = "Stop the download?"
        tf, t, tw = f.fit("title", t, self.w - 24)
        surf.text(tf, t, self.x + (self.w - tw) // 2, self.y + 14, th.popup_fg)
        note = self.NOTES[self.sel] or "Finished packs stay installed"
        nf, note, nw = f.fit("small", note, self.w - 24)
        surf.text(nf, note, self.x + (self.w - nw) // 2, self.y + 56, th.muted)
        for i in range(3):
            ry = self.y + 92 + i * self.ROW
            sel = i == self.sel
            bg = (th.bad if i == 2 else th.accent) if sel else th.button_bg
            fg = th.accent_fg if sel else th.popup_fg
            draw.button(surf, f.body_bold, self.OPTIONS[i], self.x + 12, ry, self.w - 24,
                        self.ROW - 8, bg, fg)
        self.full = False

    def choose(self, i):
        self.close()
        if i == 1:
            self.screen.later()
        elif i == 2:
            self.screen.cancel()

    def event(self, ev):
        t = ev[0]
        if t == I.EV_KEY:
            if ev[2] == I.CLICK:
                k = ev[1]
                if k == I.KEY_D:
                    self.sel = (self.sel + 1) % 3
                    self.full = True
                elif k == I.KEY_E:
                    self.sel = (self.sel + 2) % 3
                    self.full = True
                elif k == I.KEY_C:
                    self.choose(self.sel)
                elif k == I.KEY_A or k == I.KEY_B:
                    self.choose(0)
            return True
        if t == I.EV_TAP:
            y = ev[2] - (self.y + 92)
            if 0 <= y < 3 * self.ROW and self.x <= ev[1] < self.x + self.w:
                self.choose(y // self.ROW)
            return True
        return True


# ---- installed packs ---------------------------------------------------------------------


class InstalledMenu(ListMenu):
    def __init__(self, app):
        ListMenu.__init__(self, app, "Installed maps", self._items)
        self.ins = install.installer(app)

    def _items(self):
        ins = self.ins
        ins.local.load()
        out = []
        packs = ins.local.packs
        for pid in sorted(packs, key=lambda k: packs[k]["name"].lower()):
            p = packs[pid]
            it = Item(p["name"], ACTION, action=self._delete(pid, p["name"]))
            n = len(p["files"])
            it.sub = "%s%s%s%s%s" % (human(ins.local.size(pid)), DOT, p["version"] or "no date",
                                     DOT, "1 file" if n == 1 else "%d files" % n)
            out.append(it)
        if not out:
            out.append(Item("No maps installed", INFO))
        return out

    def _delete(self, pid, name):
        def f(app):
            if install.searching(app):
                app.notify("A route is being found", "Try again when it is done", timeout_ms=3000)
                return
            if app.ride.state != "stopped":
                app.notify("End the ride first", "Maps are deleted while no ride is recording",
                           timeout_ms=3000)
                return
            if self.ins.job is not None:
                return
            size = self.ins.local.size(pid)
            app.popup_open(Confirm(app, "Delete " + name + "?",
                                   "Frees %s. Its map, elevation and other data are removed."
                                   % human(size), "Delete", lambda a: self._gone(a, pid, name),
                                   danger=True))
        return f

    def _gone(self, app, pid, name):
        n = self.ins.remove(pid)
        app.notify("Deleted " + name, "%s freed" % human(n), timeout_ms=3000)
        if self.ins.reload_failed:
            _restart_prompt(app)
        if app.top() is self:
            self.refresh()

    def draw_row(self, surf, i, y):
        it = self.items[i]
        sub = getattr(it, "sub", None)
        if sub is None:
            ListMenu.draw_row(self, surf, i, y)
            return
        app = self.app
        th = app.theme
        f = app.fonts
        selected = i == self.sel
        bg = th.accent if selected else th.bg
        fg = th.accent_fg if selected else th.fg
        mc = th.accent_fg if selected else th.muted
        surf.fill_rect(0, y, SCREEN_W - 5, ROW_H, bg)
        if not selected:
            surf.hline(14, y + ROW_H - 1, SCREEN_W - 28, th.divider)
        lf, t, _w = f.fit("body", it.label, SCREEN_W - 32)
        surf.text(lf, t, 16, y - 1 + f.body.ascent - lf.ascent, fg)
        sf, t, _w = f.fit("small", sub, SCREEN_W - 32)
        surf.text(sf, t, 16, y + 29 + f.small.ascent - sf.ascent, mc)
