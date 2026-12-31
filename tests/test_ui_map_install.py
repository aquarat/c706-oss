# SPDX-License-Identifier: GPL-3.0-or-later
"""The map installer's screens through the app (c706.ui.map_install,
c706.ui.wifi_menu): goldens of every screen, the menu entry and its
refusals, the pack list with keys and touch, the storage sums on the confirm
screen, the download screen's stop choices, and whole flows against a local
HTTP server: join by typing the password, install a real pack and see it on
the map without a restart, cancel (partial files gone), "Finish later" and
resume, delete."""

import asyncio
import json
import os
import shutil
import time

import pytest

import install_helpers as IH
import test_ui_helpers as H
from c706 import compat
from c706 import input as I
from c706.maps import catalog, install
from c706.ui import keyboard as K
from c706.ui import map_install as M
from c706.ui.popups import Confirm
from netfault import FaultServer

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built: %s" % H.GFX_ERROR)

MB = 1048576
GB_STORAGE = (7280 * MB, 6555 * MB)


def key(app, k, a=I.CLICK):
    app.handle((I.EV_KEY, k, a))


def make_app(tmp_path, theme=None, saved=True):
    root = os.path.join(str(tmp_path), "sd")
    os.makedirs(root, exist_ok=True)
    app = H.make_app(root, theme=theme)
    net = IH.SimNet()
    net.networks = {IH.WIFI: (-50, "psk", IH.WIFI_PW), "Station cafe": (-66, "open", ""),
                    "Workshop": (-74, "psk", "spanners"), "Campus": (-83, "enterprise", "")}
    net.join_polls = 1
    app.hal.net = net
    app.hal.flash_root = os.path.join(str(tmp_path), "flash")
    ins = install.installer(app)
    ins.plain_http = True       # these tests' servers are plain HTTP; the device has no such switch
    if saved:
        ins.station.saved.put(IH.WIFI, IH.WIFI_PW)
    return app, ins


def fake_catalog():
    """A catalogue with sizes like the real packs' (no files behind it)."""
    def e(rid, name, group, mb, dem_mb=0, routing_mb=0, version="2027-01-01"):
        d = {"id": rid, "name": name, "group": group, "version": version, "format": 1,
             "bounds": [0, 0, 1, 1], "size": int(mb * MB), "sha256": "a" * 64,
             "url": "%s-%s.c7m" % (rid, version)}
        if dem_mb:
            d["dem"] = {"format": 1, "version": version, "res_arcsec": 3,
                        "size": int(dem_mb * MB), "sha256": "b" * 64,
                        "url": "%s-%s.c7d" % (rid, version)}
        if routing_mb:
            d["files"] = [{"kind": "routing", "dir": "c706/maps", "name": rid + ".c7n",
                           "size": int(routing_mb * MB), "sha256": "c" * 64,
                           "url": "%s-%s.c7n" % (rid, version)}]
        return d
    import mkcatalog
    return mkcatalog.make([
        e("gb", "United Kingdom", "United Kingdom and Ireland", 641.5, 27, 96),
        e("ie", "Ireland", "United Kingdom and Ireland", 118, 6.2),
        e("fr", "France", "Europe", 1480, 61, 240),
        e("nl", "Netherlands", "Europe", 212, 3.1, 44),
        e("es-canarias", "Canary Islands", "Europe", 15.5, 1.0),
        e("za", "South Africa", "Africa", 402, 88),
    ], "2027-01-01T03:00:00Z", ["United Kingdom and Ireland", "Europe", "Africa"])


def ready(app, ins, states=True):
    """The installer as after open(): joined, the catalogue parsed. With
    states, entries are given the states a device with packs would show."""
    net = app.hal.net
    net.sta_active = True
    net._sta = "connected"
    net._ssid = IH.WIFI
    ins.station.state = "connected"
    ins.station.ssid = IH.WIFI
    cat = catalog.parse(json.dumps(fake_catalog()), "https://maps.example/catalog.json")
    ins.catalog = cat
    ins.entries = install.entries(cat)
    ins.refresh()
    if states:
        gb = ins.entry("gb")
        gb.state = "installed"
        gb.todo = []
        gb.need = 0
        ie = ins.entry("ie")
        ie.state = "update"
        ie.need = int(6.2 * MB)
        ie.todo = ie.files[1:]
        ie.replaces = int(6.0 * MB)
        nl = ins.entry("nl")
        nl.state = "partial"
        nl.have = int(95 * MB)
        nl.need = nl.size - nl.have
    ins.refresh = lambda: None          # keep the states given above
    ins.state = "ready"
    ins.version += 1


def open_list(app, ins):
    m = M.CatalogMenu(app)
    m.started = True                    # no Wi-Fi task: the state is given
    app.push(m)
    H.settle(app)
    return m


@pytest.fixture
def storage(monkeypatch):
    monkeypatch.setattr(install, "storage", lambda root: GB_STORAGE)


def fake_job(ins, ids):
    for i in ids:
        if i not in ins.selected:
            ins.selected.append(i)
    job = install.Job(ins, ins.plan())
    job.tick = lambda now=None: None    # no sampling: the figures are given
    ins.job = job
    return job


# ---- the menu ----------------------------------------------------------------------------


def test_maps_is_in_the_main_menu_after_routes(tmp_path):
    app, _ins = make_app(tmp_path)
    app.open_menu()
    m = app.top()
    labels = [it.label for it in m.items]
    # after Routes and Navigation, before Rides
    assert labels.index("Routes") < labels.index("Maps") < labels.index("Rides")
    m.sel = labels.index("Maps")
    key(app, I.KEY_C)
    assert app.top().title == "Maps"
    assert [it.label for it in app.top().items][:2] == ["Install or update maps",
                                                         "Installed maps"]


def test_maps_menu_golden(tmp_path, storage):
    app, ins = make_app(tmp_path)
    ins.local.packs = {
        "gb": {"name": "United Kingdom", "version": "2026-07-01", "files": [
            {"kind": "map", "path": "c706/maps/gb.c7m", "size": int(641.5 * MB), "sha256": None,
             "version": "2026-07-01"},
            {"kind": "dem", "path": "c706/maps/gb.c7d", "size": 27 * MB, "sha256": None,
             "version": "2026-07-01"}]}}
    ins.local.load = lambda: None
    ins.local.partial_files = lambda: [("c706/maps/nl.c7m.part", 95 * MB)]
    ins.queued = lambda: ["nl"]
    app.push(M.maps_menu(app))
    H.settle(app)
    assert [it.label for it in app.top().items] == [
        "Resume download", "Install or update maps", "Installed maps",
        "Partial downloads", "Wi-Fi networks", "Storage"]
    assert [it.value_text() for it in app.top().items] == [
        "1 pack", None, "1, 669 MB", "95.0 MB", "1 saved", "6.4 GB free of 7.1 GB"]
    H.check_golden("maps_menu", app.hal.display.surface)


def test_install_is_refused_with_a_plain_reason(tmp_path):
    app, ins = make_app(tmp_path)
    app.push(M.maps_menu(app))
    app.ride.start()
    M.open_install(app)
    assert app.top().title == "Maps"
    b = app.banner
    assert b is not None and b.title == "End the ride first"
    assert b.line1 == "Maps are installed while no ride is recording"
    app.ride.pause()
    assert ins.refusal()[0] == "End the ride first"            # paused is still a ride
    app.ride.stop()
    assert ins.refusal() is None
    # the hotspot and the station never run together
    from c706.wifi.screen import hotspot
    hs = hotspot(app)
    hs.state = "on"
    assert ins.refusal()[0] == "Stop the Wi-Fi hotspot first"
    assert not ins.station.start() and ins.station.error == "Stop the Wi-Fi hotspot first"
    hs.state = "off"
    app.hal.net = None
    ins2 = install.Installer(app)
    assert ins2.refusal() == ("Wi-Fi not available", "This device has no Wi-Fi")


def test_station_and_access_point_exclude_each_other(tmp_path):
    app, ins = make_app(tmp_path)
    net = app.hal.net
    net.ap_start("C706-TEST", "abcd-efgh-jkmn")
    with pytest.raises(OSError):
        net.sta_start()
    net.ap_stop()
    net.sta_start()
    with pytest.raises(OSError):
        net.ap_start("C706-TEST", "abcd-efgh-jkmn")
    net.sta_stop()
    net.ap_start("C706-TEST", "abcd-efgh-jkmn")


# ---- the pack list -------------------------------------------------------------------------


@pytest.mark.parametrize("theme", ["day", "night"])
def test_pack_list_golden(tmp_path, theme, storage):
    app, ins = make_app(tmp_path, theme=theme)
    ready(app, ins)
    m = open_list(app, ins)
    key(app, I.KEY_C)                   # Ireland (the update) ticked
    H.settle(app)
    assert ins.selected == ["ie"]
    assert m._button() == ("Download 1 pack \u00b7 6.2 MB", True)
    H.check_golden("maps_list_%s" % theme, app.hal.display.surface)


def test_pack_list_scrolled_golden(tmp_path, storage):
    app, ins = make_app(tmp_path)
    ready(app, ins)
    m = open_list(app, ins)
    for _ in range(3):
        key(app, I.KEY_D)
    key(app, I.KEY_C)                   # Netherlands (partly downloaded)
    key(app, I.KEY_D)
    key(app, I.KEY_C)                   # South Africa
    key(app, I.KEY_D)                   # the button
    H.settle(app)
    assert m.btn_focus and ins.selected == ["nl", "za"]
    H.check_golden("maps_list_button", app.hal.display.surface)


def test_pack_list_states_golden(tmp_path):
    app, ins = make_app(tmp_path)
    m = M.CatalogMenu(app)
    m.started = True
    app.push(m)
    ins.station.state = "connecting"
    ins.station.ssid = IH.WIFI
    ins._set("wifi")
    H.settle(app)
    assert [it.label for it in m.items] == ["Joining Home network"]
    ins._set("need_wifi", "Wrong password")
    H.settle(app)
    assert [it.label for it in m.items] == ["Wrong password", "Choose a Wi-Fi network"]
    H.check_golden("maps_list_need_wifi", app.hal.display.surface)
    ins._set("catalog")
    H.settle(app)
    assert [it.label for it in m.items] == ["Getting the map list"]
    ins._set("error", "The map server could not be reached")
    H.settle(app)
    assert [it.label for it in m.items] == ["The map server could not be reached", "Try again",
                                            "Wi-Fi network"]
    H.check_golden("maps_list_error", app.hal.display.surface)


def test_pack_list_keys_and_touch(tmp_path, storage):
    app, ins = make_app(tmp_path)
    ready(app, ins)
    m = open_list(app, ins)
    rows = [getattr(it, "entry", None) for it in m.items]
    # headings and installed packs cannot be chosen: the selection starts on Ireland
    assert m.items[0].label == "United Kingdom and Ireland" and not m.items[0].selectable()
    assert rows[2].id == "gb" and not m.items[2].selectable() and rows[m.sel].id == "ie"
    key(app, I.KEY_E)                   # back from the first row: the Download button
    assert m.btn_focus
    key(app, I.KEY_C)                   # nothing chosen: it does nothing
    assert app.top() is m
    key(app, I.KEY_E)                   # on to the last row
    assert not m.btn_focus and rows[m.sel].id == "za"
    key(app, I.KEY_C)
    assert ins.selected == ["za"]
    key(app, I.KEY_C)                   # C again unticks
    assert ins.selected == []
    key(app, I.KEY_C)
    key(app, I.KEY_D)                   # past the last row: the button
    assert m.btn_focus
    key(app, I.KEY_C)
    assert isinstance(app.top(), M.ConfirmScreen)
    assert [e.id for e in app.top().plan.entries] == ["za"]
    key(app, I.KEY_A)
    assert app.top() is m
    # touch: a tap ticks a row, the button opens the confirm screen
    H.settle(app)
    m.scroll = 0
    m.top = 0
    H.settle(app)
    y = M.ROWS_Y + M.ROW_H + 20         # Ireland
    app.handle((I.EV_TAP, 100, y))
    assert "ie" in ins.selected
    app.handle((I.EV_TAP, 100, y + M.ROW_H))        # United Kingdom is installed: nothing
    assert "gb" not in ins.selected
    app.handle((I.EV_TAP, 160, 450))
    assert isinstance(app.top(), M.ConfirmScreen)
    assert [e.id for e in app.top().plan.entries] == ["za", "ie"]


def test_leaving_the_pack_list_turns_wifi_off(tmp_path):
    app, ins = make_app(tmp_path)
    ready(app, ins)
    app.push(M.maps_menu(app))
    m = open_list(app, ins)
    assert app.hal.net.sta_active
    key(app, I.KEY_D)
    key(app, I.KEY_C)
    m._continue()                       # a screen above it: the session goes on
    assert app.hal.net.sta_active and ins.state == "ready"
    key(app, I.KEY_A)
    key(app, I.KEY_A)                   # back out of the list
    assert app.top().title == "Maps"
    assert not app.hal.net.sta_active and ins.state == "idle" and ins.station.state == "off"


def test_packs_are_closed_for_the_session_and_a_failed_reload_offers_a_restart(tmp_path,
                                                                             monkeypatch):
    IH.fast(monkeypatch)
    app, ins = make_app(tmp_path)
    d = os.path.join(app.root, "c706/maps")
    os.makedirs(d)
    shutil.copy(os.path.join(H.ROOT, "tests/data/maps/oakham.c7m"),
                os.path.join(d, "test-oakham.c7m"))
    app.tel.put("lat", 52.67)
    app.tel.put("lon", -0.73)
    app.set_page(2)
    H.settle(app)
    assert app.page.view is not None and len(app.map_packs) == 1
    pack = app.map_packs[0]
    with FaultServer() as srv:
        IH.Packs().publish(srv)
        app.settings.set("map_catalog_url", srv.url("/catalog.json"))

        async def flow():
            app.push(M.maps_menu(app))
            M.open_install(app)
            await pump(app, lambda: ins.state == "ready")
            assert app.map_packs == [] and pack.f is None       # closed, files free
            assert app.page.view is None
            key(app, I.KEY_A)                                   # leave the list
            await pump(app, lambda: app.top().title == "Maps")
        asyncio.run(flow())
    # opened again lazily: nothing is held until the map is drawn
    assert len(app.map_packs) == 1 and not app.map_packs[0].loaded
    app.close_menus()
    H.settle(app)
    assert app.page.view is not None and app.page.view.tiles_drawn > 0
    assert app.map_packs[0].loaded and app.map_packs[0].f is not None
    # a pack that does not open any more (damaged, out of memory): a restart is offered
    with open(os.path.join(d, "broken.c7m"), "wb") as f:
        f.write(b"not a pack")
    m = M.CatalogMenu(app)
    m.started = True
    app.push(m)
    ins._session = True
    ins.release_packs()
    key(app, I.KEY_A)
    assert isinstance(app.popup, Confirm) and app.popup.title == "Restart to load the maps?"
    assert len(app.map_packs) == 1                              # the good one is open
    resets = []
    app.hal.reset = lambda: resets.append(1)
    key(app, I.KEY_C)
    assert resets == [1] and app.hal.off


def test_download_button_focus_shows_the_end_of_the_list(tmp_path, storage):
    app, ins = make_app(tmp_path)
    ready(app, ins)
    m = open_list(app, ins)
    assert m.items[-1].label == "\u00a9 OpenStreetMap contributors"
    assert not m.items[-1].selectable()
    assert m.scroll == 0
    key(app, I.KEY_E)                   # to the button: the notice row is in view
    assert m.btn_focus and m.scroll == m.max_scroll() > 0
    H.settle(app)
    key(app, I.KEY_D)                   # on to the first pack that can be chosen
    assert not m.btn_focus and m.items[m.sel].entry.id == "ie"
    assert m.top <= m.sel < m.top + m.visible


def test_no_menu_timeout_on_the_installer_screens(tmp_path):
    app, ins = make_app(tmp_path)
    ready(app, ins)
    m = open_list(app, ins)
    assert m.keep_open and M.ConfirmScreen.keep_open and M.DownloadScreen.keep_open


# ---- confirm and the storage sums ------------------------------------------------------------


def test_plan_storage_maths():
    cat = catalog.parse(json.dumps(fake_catalog()), "https://maps.example/catalog.json")
    es = {e.id: e for e in install.entries(cat)}
    for e in es.values():
        e.todo = list(e.files)
        e.need = e.size
    gb = es["gb"]
    assert gb.size == int(641.5 * MB) + 27 * MB + 96 * MB
    total, free = 7280 * MB, 1000 * MB
    p = install.Plan([gb], total, free)
    assert p.download == gb.size and p.replaces == 0 and p.adds == gb.size
    assert p.used == 6280 * MB and p.free_after == free - gb.size
    assert p.fits() and p.short_by() == 0
    # the reserve stays free
    p = install.Plan([gb], total, gb.size + install.RESERVE - 1)
    assert not p.fits() and p.short_by() == 1
    assert install.Plan([gb], total, gb.size + install.RESERVE).fits()
    # an update: the new file needs room beside the old one, which goes afterwards
    gb.replaces = 600 * MB
    p = install.Plan([gb], total, 700 * MB)
    assert not p.fits()                                 # 764.5 MB + reserve > 700 MB
    p = install.Plan([gb], total, 900 * MB)
    assert p.fits() and p.adds == gb.size - 600 * MB
    assert p.free_after == 900 * MB - gb.size + 600 * MB
    # a resumed download needs only the rest
    gb.replaces = 0
    gb.need = gb.size - 500 * MB
    gb.have = 500 * MB
    p = install.Plan([gb], total, 300 * MB)
    assert p.download == gb.size - 500 * MB and p.fits()
    # several packs add up; entries with nothing to fetch are left out
    es["ie"].todo = []
    p = install.Plan([gb, es["za"], es["ie"]], total, free)
    assert [e.id for e in p.entries] == ["gb", "za"]
    assert p.download == gb.need + es["za"].size
    # unknown storage does not refuse
    p = install.Plan([gb], None, None)
    assert p.fits() and p.used is None and p.free_after is None


def test_sizes_and_durations_for_people():
    h = install.human
    assert h(0) == "0 KB" and h(152188) == "149 KB" and h(999 * 1024) == "999 KB"
    assert h(16.3 * MB) == "16.3 MB" and h(99.9 * MB) == "99.9 MB" and h(100 * MB) == "100 MB"
    assert h(672674792) == "642 MB" and h(999.4 * MB) == "999 MB" and h(1000 * MB) == "1.0 GB"
    assert h(7280 * MB) == "7.1 GB" and h(None) == "?" and h(-5 * MB) == "-5.0 MB"
    d = install.duration
    assert d(0) == "0 s" and d(59) == "59 s" and d(60) == "1 min" and d(329) == "5 min"
    assert d(3600) == "1 h 00 min" and d(4800) == "1 h 20 min"


def test_confirm_golden(tmp_path, storage):
    app, ins = make_app(tmp_path)
    ready(app, ins)
    m = open_list(app, ins)
    for i in ("ie", "nl", "za"):
        ins.toggle(i)
    m._continue()
    H.settle(app)
    scr = app.top()
    assert scr.refusal is None and scr.plan.download == int(6.2 * MB) + ins.entry("nl").need \
        + ins.entry("za").size
    H.check_golden("maps_confirm", app.hal.display.surface)


def test_confirm_refuses_when_it_does_not_fit(tmp_path, monkeypatch):
    monkeypatch.setattr(install, "storage", lambda root: (7280 * MB, 1200 * MB))
    app, ins = make_app(tmp_path, theme="night")
    ready(app, ins)
    m = open_list(app, ins)
    for i in ("fr", "nl", "es-canarias", "za", "ie"):
        ins.toggle(i)
    m._continue()
    H.settle(app)
    scr = app.top()
    assert scr.refusal.startswith("Not enough storage: ") and scr.refusal.endswith(" short")
    H.check_golden("maps_confirm_no_room", app.hal.display.surface)
    key(app, I.KEY_C)                   # Start is not there
    assert app.top() is scr and ins.job is None
    app.handle((I.EV_TAP, 250, 440))    # nor under a finger
    assert app.top() is m


def test_confirm_asks_for_a_charger(tmp_path, storage):
    app, ins = make_app(tmp_path)
    ready(app, ins)
    m = open_list(app, ins)
    ins.toggle("za")
    app.tel.put("battery", 14)
    m._continue()
    H.settle(app)
    scr = app.top()
    assert scr.refusal == "Battery at 14 %: a download needs a charger below 20 %"
    H.check_golden("maps_confirm_battery", app.hal.display.surface)
    key(app, I.KEY_C)
    assert ins.job is None
    app.tel.put("battery", 80)
    key(app, I.KEY_A)
    m._continue()
    assert app.top().refusal is None


# ---- the download screen ---------------------------------------------------------------------


def test_download_golden(tmp_path, storage):
    app, ins = make_app(tmp_path)
    ready(app, ins)
    job = fake_job(ins, ["ie", "nl", "za"])
    job.items[0].state = "done"
    job.items[0].done = job.items[0].size
    job.items[1].state = "active"
    job.items[1].done = 131 * MB
    job.current = job.items[1]
    job.phase = "downloading"
    job.speed = 612 * 1024
    scr = M.DownloadScreen(app, ins, job)
    app.push(scr)
    H.settle(app)
    H.check_golden("maps_download", app.hal.display.surface)
    # a dropout: the reason and the countdown
    job.phase = "retry"
    job.note = "The connection dropped"
    job.retry_in = 4
    job.speed = 0
    job.version += 1
    app.clock.advance(300)
    H.settle(app)
    assert scr._status() == ("The connection dropped: again in 4 s", True)
    H.check_golden("maps_download_retry", app.hal.display.surface)


def test_download_signal_line(tmp_path, storage):
    """The detail line under the status: the Wi-Fi signal while bytes arrive
    (docs/design/map-install.md, "Speed on a real network")."""
    app, ins = make_app(tmp_path)
    ready(app, ins)
    job = fake_job(ins, ["ie", "nl", "za"])
    job.items[0].state = "done"
    job.items[0].done = job.items[0].size
    job.items[1].state = "active"
    job.items[1].done = 131 * MB
    job.current = job.items[1]
    job.phase = "downloading"
    job.speed = 310 * 1024
    scr = M.DownloadScreen(app, ins, job)
    assert scr._signal() == ""                      # not known yet
    job.signal = (-52, 11)
    assert scr._signal() == "Wi-Fi signal -52 dBm, channel 11"
    app.push(scr)
    H.settle(app)
    H.check_golden("maps_download_signal", app.hal.display.surface)
    # a weak one says so: the first thing to look at when a download is slow
    job.signal = (-74, 6)
    job.version += 1
    app.clock.advance(300)
    H.settle(app)
    assert scr._signal() == "Wi-Fi signal -74 dBm, channel 6: weak"
    H.check_golden("maps_download_signal_weak", app.hal.display.surface)
    job.signal = (-70, None)
    assert scr._signal() == "Wi-Fi signal -70 dBm: weak"
    job.signal = (-69, None)
    assert scr._signal() == "Wi-Fi signal -69 dBm"
    # only while bytes arrive
    job.phase = "retry"
    assert scr._signal() == ""
    job.phase = "downloading"
    job.state = "stopped"
    assert scr._signal() == ""


def test_download_stop_popup_golden(tmp_path, storage):
    app, ins = make_app(tmp_path, theme="night")
    ready(app, ins)
    job = fake_job(ins, ["za"])
    job.items[0].state = "active"
    job.items[0].done = 200 * MB
    job.current = job.items[0]
    job.phase = "downloading"
    job.speed = 480 * 1024
    scr = M.DownloadScreen(app, ins, job)
    app.push(scr)
    H.settle(app)
    for k in (I.KEY_A, I.KEY_B, I.KEY_C):
        app.popup = None
        key(app, k)                     # any of them asks; none leaves
        assert isinstance(app.popup, M.StopPopup) and app.top() is scr
    app.handle((I.EV_SWIPE, I.SWIPE_RIGHT, 0))
    assert app.top() is scr
    key(app, I.KEY_D)
    key(app, I.KEY_D)
    H.settle(app)
    assert app.popup.sel == 2
    H.check_golden("maps_download_stop", app.hal.display.surface)
    key(app, I.KEY_A)                   # A: keep downloading
    assert app.popup is None and not job._cancel and job._later is None
    key(app, I.KEY_A)
    key(app, I.KEY_D)
    key(app, I.KEY_C)                   # Finish later
    assert job._later == "Stopped" and not job._cancel
    job._later = None
    app.handle((I.EV_TAP, 160, 460))    # the Cancel button on the screen asks too
    assert isinstance(app.popup, M.StopPopup)
    app.handle((I.EV_TAP, 160, app.popup.y + 92 + 2 * app.popup.ROW + 20))
    assert job._cancel


def test_download_stopped_golden_and_choices(tmp_path, storage):
    app, ins = make_app(tmp_path)
    ready(app, ins)
    app.push(M.maps_menu(app))
    open_list(app, ins)
    job = fake_job(ins, ["za"])
    job.items[0].state = "active"
    job.items[0].done = 200 * MB
    job.state = "stopped"
    job.reason = "No connection: The map server could not be reached"
    ins.job = None
    scr = M.DownloadScreen(app, ins, job)
    app.push(scr)
    H.settle(app)
    assert app.top() is scr             # it stays, with the reason and three choices
    H.check_golden("maps_download_stopped", app.hal.display.surface)
    key(app, I.KEY_D)
    key(app, I.KEY_D)
    key(app, I.KEY_C)                   # Cancel asks before it deletes
    assert isinstance(app.popup, Confirm) and app.popup.title == "Cancel the download?"
    key(app, I.KEY_A)
    assert app.top() is scr
    key(app, I.KEY_A)                   # A: later
    H.settle(app)
    assert isinstance(app.top(), M.CatalogMenu)
    assert app.banner is not None and app.banner.title == "Download stopped"


def test_dim_hold_during_a_download(tmp_path, storage):
    app, ins = make_app(tmp_path)
    ready(app, ins)
    ins.toggle("za")
    assert app.power.dim_hold is None
    job = ins.start(ins.plan())
    assert app.power.dim_hold == install.DIM_AFTER_S
    job.state = "cancelled"
    ins.job_ended(job)
    assert app.power.dim_hold is None
    # the policy dims after dim_hold seconds even with the timeout off
    app.settings.set("backlight_timeout", 0)
    app.power.enabled = True
    app.power.dim_hold = 30
    app.power.last_wake = app.clock.ticks_ms()
    app.clock.advance(31000)
    app.power._second(app.clock.ticks_ms())
    assert app.power.dimmed
    app.power.dim_hold = None
    app.power._second(app.clock.ticks_ms())
    assert not app.power.dimmed


# ---- installed packs and Wi-Fi screens ---------------------------------------------------------


def test_installed_menu_golden_and_delete(tmp_path, storage):
    app, ins = make_app(tmp_path)
    root = app.root
    d = os.path.join(root, "c706/maps")
    os.makedirs(d)
    shutil.copy(os.path.join(H.ROOT, "tests/data/maps/oakham.c7m"),
                os.path.join(d, "test-oakham.c7m"))
    shutil.copy(os.path.join(H.ROOT, "tests/data/maps/brighton.c7m"),
                os.path.join(d, "brighton.c7m"))
    with open(os.path.join(root, "c706/maps/test-oakham.c7n"), "wb") as f:
        f.write(b"r" * 5000)
    # the routing pack beside the map pack is found as a file of the same pack
    # (no record: as copied over USB), counted and deleted with it
    app.push(M.maps_menu(app))
    key(app, I.KEY_D)
    key(app, I.KEY_C)
    H.settle(app)
    m = app.top()
    assert [it.label for it in m.items] == ["Brighton (test)", "Oakham (test)"]
    assert m.items[1].sub == "154 KB \u00b7 2026-12-27 \u00b7 2 files"
    H.check_golden("maps_installed", app.hal.display.surface)
    key(app, I.KEY_D)
    key(app, I.KEY_C)
    assert isinstance(app.popup, Confirm) and app.popup.title == "Delete Oakham (test)?"
    H.settle(app)
    H.check_golden("maps_delete_confirm", app.hal.display.surface)
    key(app, I.KEY_C)
    H.settle(app)
    files = IH.tree(root)
    assert "c706/maps/test-oakham.c7m" not in files and "c706/maps/test-oakham.c7n" not in files
    assert "c706/maps/brighton.c7m" in files
    assert [it.label for it in app.top().items] == ["Brighton (test)"]
    # the map has the pack that is left, without a restart
    assert len(app.map_packs) == 1 and app.map_packs[0].meta["name"] == "Brighton (test)"
    # not while a ride is recording
    app.ride.start()
    key(app, I.KEY_C)
    assert app.popup is None and "c706/maps/brighton.c7m" in IH.tree(root)


def test_network_list_golden(tmp_path):
    from c706.ui.wifi_menu import NetworkMenu
    app, ins = make_app(tmp_path)
    joined = []
    m = NetworkMenu(app, lambda a, ssid, pw: joined.append((ssid, pw)))
    app.push(m)                         # no running loop: the search is run here
    H.settle(app)
    assert [it.label for it in m.items] == ["Searching for networks"]
    asyncio.run(m._scan())
    H.settle(app)
    assert [it.label for it in m.items] == [IH.WIFI, "Station cafe", "Workshop", "Campus",
                                            "Search again"]
    assert [it.value_text() for it in m.items][:4] == ["Saved", "Open", "", "Not supported"]
    assert not m.items[3].selectable()
    H.check_golden("wifi_networks", app.hal.display.surface)
    key(app, I.KEY_C)                   # the saved one: joined with its password
    assert joined == [(IH.WIFI, None)] and app.top() is not m


def test_saved_networks_menu_and_forget(tmp_path):
    app, ins = make_app(tmp_path)
    ins.station.saved.put("Workshop", "spanners")
    app.push(M.maps_menu(app))
    m = app.top()
    m.sel = [it.label for it in m.items].index("Wi-Fi networks")
    assert m.items[m.sel].value_text() == "2 saved"
    key(app, I.KEY_C)
    assert [it.label for it in app.top().items] == ["Workshop", IH.WIFI]
    key(app, I.KEY_C)
    assert isinstance(app.popup, Confirm)
    key(app, I.KEY_C)
    assert ins.station.saved.names() == [IH.WIFI]
    # kept across a restart, in internal flash and not on the data volume
    from c706.wifi.station import SavedNetworks, open_kv
    again = SavedNetworks(open_kv(app.hal))
    assert again.names() == [IH.WIFI] and again.get(IH.WIFI) == IH.WIFI_PW
    assert not [k for k in IH.tree(app.root) if "wifi" in k.lower()]
    text = open(os.path.join(app.hal.flash_root, "wifi_networks.json")).read()
    assert IH.WIFI in text


# ---- whole flows against a local server ----------------------------------------------------------


async def pump(app, cond, timeout=20, step=0.01):
    t0 = time.time()
    while not cond():
        await asyncio.sleep(step)
        app.clock.advance(100)
        app.frame()
        assert time.time() - t0 < timeout, "timed out"
    app.frame()


def real_upload(tmp_path):
    """An upload folder made by tools/mappack/mkcatalog.py from real packs."""
    import mkcatalog
    packs = os.path.join(str(tmp_path), "packs")
    up = os.path.join(str(tmp_path), "upload")
    os.makedirs(packs)
    shutil.copy(os.path.join(H.ROOT, "tests/data/maps/oakham.c7m"),
                os.path.join(packs, "test-oakham.c7m"))
    shutil.copy(os.path.join(H.ROOT, "tests/data/route/tiny.c7d"),
                os.path.join(packs, "test-oakham.c7d"))
    with open(os.path.join(packs, "test-oakham.c7n"), "wb") as f:
        f.write(IH.blob(70000, 5))
    assert mkcatalog.main(["scan", packs, "--out", up, "--extra", ".c7n=routing:c706/maps",
                           "--generated", "2027-01-01T03:00:00Z"]) == 0
    files = {}
    for n in os.listdir(up):
        with open(os.path.join(up, n), "rb") as f:
            files["/" + n] = f.read()
    return files


def test_whole_flow_type_password_install_and_map_shows_the_pack(tmp_path, monkeypatch):
    IH.fast(monkeypatch)
    app, ins = make_app(tmp_path, saved=False)
    files = real_upload(tmp_path)
    with FaultServer(files) as srv:
        app.settings.set("map_catalog_url", srv.url("/catalog.json"))
        srv.faults.append({"path": "/test-oakham-2026-12-27.c7m", "drop_after": 60000})
        res = {}

        async def flow():
            app.open_menu()
            m = app.top()
            m.sel = [it.label for it in m.items].index("Maps")
            key(app, I.KEY_C)
            key(app, I.KEY_C)                       # Install or update maps
            cat = app.top()
            assert isinstance(cat, M.CatalogMenu)
            await pump(app, lambda: ins.state == "need_wifi")
            assert [it.label for it in cat.items] == ["No saved network in range",
                                                      "Choose a Wi-Fi network"]
            key(app, I.KEY_C)
            nets = app.top()
            await pump(app, lambda: not nets.searching and len(nets.items) > 1)
            assert nets.items[0].label == IH.WIFI and nets.items[0].value_text() == ""
            key(app, I.KEY_C)                       # needs a password: the keyboard
            kb = app.top()
            assert isinstance(kb, K.TextEntry) and kb.masked
            import test_ui_keyboard as TK
            TK.type_text(app, kb, "wrong pass")
            TK.tap(app, kb, K.K_DONE)
            assert app.top() is cat
            await pump(app, lambda: ins.error == "Wrong password")
            assert cat.items[0].label == "Wrong password"
            assert ins.station.saved.names() == []  # a refused password is not kept
            key(app, I.KEY_C)
            nets = app.top()
            await pump(app, lambda: not nets.searching and len(nets.items) > 1)
            key(app, I.KEY_C)
            kb = app.top()
            TK.type_text(app, kb, IH.WIFI_PW)
            TK.tap(app, kb, K.K_DONE)
            await pump(app, lambda: ins.state == "ready")
            assert ins.station.saved.get(IH.WIFI) == IH.WIFI_PW
            assert [getattr(it, "entry", None) and it.entry.id for it in cat.items] == [
                None, "test-oakham", None]
            assert cat.items[0].label == "Other"    # no group for this id
            # the map data notice from the catalogue's fields ends the list
            assert cat.items[2].label == "\u00a9 OpenStreetMap contributors"
            key(app, I.KEY_C)                       # tick it
            key(app, I.KEY_D)
            key(app, I.KEY_C)                       # Download
            conf = app.top()
            assert isinstance(conf, M.ConfirmScreen) and conf.refusal is None
            assert conf.plan.download == sum(len(v) for k, v in files.items()
                                             if k != "/catalog.json")
            key(app, I.KEY_C)                       # Start
            dl = app.top()
            assert isinstance(dl, M.DownloadScreen)
            frames = app.frames
            await pump(app, lambda: dl.job.state != "running")
            res["frames"] = app.frames - frames
            res["retries"] = dl.job.retries
            await pump(app, lambda: app.top() is cat)
        asyncio.run(flow())
        assert res["retries"] == 1 and res["frames"] > 5    # the UI kept drawing meanwhile
        b = app.banner
        assert b is not None and b.title == "Maps installed" and b.line1 == "Oakham (test)"
        root = app.root
        assert IH.read(root, "c706/maps/test-oakham.c7m") == files["/test-oakham-2026-12-27.c7m"]
        assert IH.read(root, "c706/maps/test-oakham.c7d") == files["/test-oakham-1.c7d"] \
            if "/test-oakham-1.c7d" in files else True
        assert IH.read(root, "c706/maps/test-oakham.c7n") == IH.blob(70000, 5)
        assert IH.leftovers(root) == []
        assert ins.entry("test-oakham").state == "installed"
        cat = app.top()
        assert not cat.items[1].selectable()
        assert app.map_packs == []                      # closed while the list is up
        app.close_menus()
        assert not app.hal.net.sta_active               # Wi-Fi off with the list
        # the map page shows the new pack without a restart
        assert not ins.reload_failed and app.popup is None
        assert len(app.map_packs) == 1 and app.map_packs[0].meta["id"] == "test-oakham"
        app.tel.put("lat", 52.67)
        app.tel.put("lon", -0.73)
        app.set_page(2)
        H.settle(app)
        pg = app.page
        assert pg.kind == "map" and pg.view is not None and pg.view.tiles_drawn > 0
        assert app.nav.dem_set() is not None            # and the elevation pack is open


def test_flow_cancel_deletes_partial_files(tmp_path, monkeypatch):
    IH.fast(monkeypatch)
    app, ins = make_app(tmp_path)
    packs = IH.Packs()
    with FaultServer() as srv:
        packs.publish(srv)
        app.settings.set("map_catalog_url", srv.url("/catalog.json"))
        srv.faults.append({"path": "/gb-2027-01-01.c7m", "slow": 0.01})

        async def flow():
            app.push(M.maps_menu(app))
            M.open_install(app)
            cat = app.top()
            await pump(app, lambda: ins.state == "ready")      # the saved network joined itself
            ins.toggle("za")
            ins.toggle("gb")
            cat._continue()
            key(app, I.KEY_C)
            dl = app.top()
            await pump(app, lambda: dl.job.finished == ["za"] and dl.job.done_bytes() > 120000)
            assert "c706/maps/gb.c7m.part" in IH.tree(app.root)
            key(app, I.KEY_A)
            key(app, I.KEY_E)                       # Cancel download
            assert app.popup.sel == 2
            key(app, I.KEY_C)
            await pump(app, lambda: app.top() is cat)
            return dl.job
        job = asyncio.run(flow())
        assert job.state == "cancelled"
        assert app.banner.title == "Download cancelled"
        assert IH.leftovers(app.root) == [] and ins.queued() == []
        assert IH.read(app.root, "c706/maps/za.c7m") == packs.data("za", ".c7m")
        assert "c706/maps/gb.c7m" not in IH.tree(app.root)
        assert ins.entry("za").state == "installed" and ins.entry("gb").state == "none"
        assert ins.selected == [] and ins.station.state == "connected"


def test_flow_finish_later_then_resume_from_the_menu(tmp_path, monkeypatch):
    IH.fast(monkeypatch)
    app, ins = make_app(tmp_path)
    packs = IH.Packs()
    with FaultServer() as srv:
        packs.publish(srv)
        app.settings.set("map_catalog_url", srv.url("/catalog.json"))
        srv.faults.append({"path": "/gb-2027-01-01.c7m", "slow": 0.01})

        async def flow():
            app.push(M.maps_menu(app))
            maps = app.top()
            M.open_install(app)
            cat = app.top()
            await pump(app, lambda: ins.state == "ready")
            ins.toggle("gb")
            cat._continue()
            key(app, I.KEY_C)
            dl = app.top()
            await pump(app, lambda: dl.job.done_bytes() > 60000)
            key(app, I.KEY_C)
            key(app, I.KEY_D)
            key(app, I.KEY_C)                       # Finish later
            await pump(app, lambda: app.top() is cat)
            assert dl.job.state == "stopped" and app.banner.title == "Download stopped"
            part = IH.tree(app.root)["c706/maps/gb.c7m.part"]
            key(app, I.KEY_A)                       # leave: Wi-Fi off
            assert app.top() is maps and not app.hal.net.sta_active
            H.settle(app)
            assert [it.label for it in maps.items][:2] == ["Resume download",
                                                           "Install or update maps"]
            assert maps.items[0].value_text() == "1 pack"
            assert "Partial downloads" in [it.label for it in maps.items]
            maps.sel = 0
            key(app, I.KEY_C)                       # Resume download
            cat2 = app.top()
            await pump(app, lambda: isinstance(app.top(), M.ConfirmScreen))
            conf = app.top()
            assert [e.id for e in conf.plan.entries] == ["gb"]
            assert conf.plan.download == 300000 - part
            key(app, I.KEY_C)
            dl2 = app.top()
            await pump(app, lambda: app.top() is cat2)
            return dl2.job, part
        job, part = asyncio.run(flow())
        assert job.state == "done" and job.rehashed == part
        assert IH.read(app.root, "c706/maps/gb.c7m") == packs.data("gb", ".c7m")
        assert [r for p, r in srv.log if p == "/gb-2027-01-01.c7m"][-1] == "bytes=%d-" % part
        assert ins.queued() == [] and IH.leftovers(app.root) == []


def test_closing_the_menus_during_a_download_keeps_the_partial_file(tmp_path, monkeypatch):
    """A UI restart closes every menu: the download stops as "Later" does."""
    IH.fast(monkeypatch)
    app, ins = make_app(tmp_path)
    packs = IH.Packs()
    with FaultServer() as srv:
        packs.publish(srv)
        app.settings.set("map_catalog_url", srv.url("/catalog.json"))
        srv.faults.append({"path": "/gb-2027-01-01.c7m", "slow": 0.01})

        async def flow():
            M.open_install(app)
            cat = app.top()
            await pump(app, lambda: ins.state == "ready")
            ins.toggle("gb")
            cat._continue()
            key(app, I.KEY_C)
            job = app.top().job
            await pump(app, lambda: job.done_bytes() > 60000)
            app.close_menus()
            await pump(app, lambda: job.state != "running")
            return job
        job = asyncio.run(flow())
        assert job.state == "stopped"
        assert "c706/maps/gb.c7m.part" in IH.tree(app.root) and ins.queued() == ["gb"]
        assert not app.hal.net.sta_active and ins.job is None


def test_power_off_during_a_download_closes_the_partial_file_for_a_resume(tmp_path, monkeypatch):
    """Fable review 261230 net-1: App.power_off() unmounted the storage with
    the partial file open; on FAT that leaves it empty. It now stops the
    download first: the file is synced and closed with every byte received,
    and the next session resumes from there."""
    IH.fast(monkeypatch)
    monkeypatch.setattr(install.catalog, "SYNC_BYTES", 1 << 30)     # no periodic sync helps here
    app, ins = make_app(tmp_path)
    packs = IH.Packs()
    with FaultServer() as srv:
        packs.publish(srv)
        app.settings.set("map_catalog_url", srv.url("/catalog.json"))
        srv.faults.append({"path": "/gb-2027-01-01.c7m", "slow": 0.01})

        async def flow():
            M.open_install(app)
            cat = app.top()
            await pump(app, lambda: ins.state == "ready")
            ins.toggle("gb")
            cat._continue()
            key(app, I.KEY_C)
            job = app.top().job
            await pump(app, lambda: job.done_bytes() > 60000)
            dl = job._dl
            app.power_off()
            # at once, before the loop runs again: the unmount follows in power.shutdown()
            assert dl.f is None and job._dl is None
            size = IH.tree(app.root)["c706/maps/gb.c7m.part"]
            assert size == dl.got > 60000
            for _ in range(20):                     # the simulator's loop goes on: nothing is lost
                await asyncio.sleep(0.01)
            return job, size
        job, size = asyncio.run(flow())
        assert job.state == "stopped" and job.reason == "Switched off"
        assert IH.tree(app.root)["c706/maps/gb.c7m.part"] == size and ins.queued() == ["gb"]
        # the next start
        ins2 = IH.make_installer(tmp_path, srv, app=IH.StubApp(tmp_path))
        n = len(srv.log)

        async def resume():
            assert await ins2.open()
            assert ins2.select_queued() == 1
            return await IH.wait_job(ins2.start(ins2.plan()))
        job2 = asyncio.run(resume())
        assert job2.state == "done"
        assert ("/gb-2027-01-01.c7m", "bytes=%d-" % size) in srv.log[n:]
        assert IH.read(app.root, "c706/maps/gb.c7m") == packs.data("gb", ".c7m")


def test_delete_partial_downloads_from_the_menu(tmp_path, storage):
    app, ins = make_app(tmp_path)
    d = os.path.join(app.root, "c706/maps")
    os.makedirs(d)
    with open(os.path.join(d, "gb.c7m.part"), "wb") as f:
        f.write(b"x" * 300000)
    compat.atomic_write(os.path.join(d, "gb.c7m.state"), "{}")
    compat.atomic_write(os.path.join(d, "queue.json"), json.dumps({"version": 1, "ids": ["gb"]}))
    app.push(M.maps_menu(app))
    m = app.top()
    labels = [it.label for it in m.items]
    assert "Partial downloads" in labels and labels[0] == "Resume download"
    m.sel = labels.index("Partial downloads")
    assert m.items[m.sel].value_text() == "293 KB"
    key(app, I.KEY_C)
    assert isinstance(app.popup, Confirm)
    key(app, I.KEY_C)
    H.settle(app)
    assert IH.leftovers(app.root) == [] and ins.queued() == []
    assert [it.label for it in app.top().items][0] == "Install or update maps"
