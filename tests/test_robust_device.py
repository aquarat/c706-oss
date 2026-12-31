# SPDX-License-Identifier: GPL-3.0-or-later
"""c706.hal.device additions of the robustness round: key E at power-on
requests the self-test, a clean shutdown is written to the crash log, the
power-off frame without the app, the splash, and the UART ring sizes
(review M3)."""

import sys
import types

import pytest

import test_ui_helpers  # noqa: F401  (puts src/ and sim/hostmods on sys.path)
from c706.devices import nrf as N
from c706.diag import crashlog
from c706.hal import device as D


class Link:
    alive = True
    alive_ms = 1000
    now = 1500

    def ticks(self):
        return self.now


def bare_hal():
    hal = object.__new__(D.DeviceHAL)
    hal.log = None
    hal.link = Link()
    hal.storage_root = None
    return hal


@pytest.fixture
def boot(monkeypatch):
    calls = []
    b = types.ModuleType("c706_boot")
    b.request_diag = lambda: calls.append("diag")
    b.request_repl = lambda: calls.append("repl")
    m = types.ModuleType("machine")
    m.reset = lambda: calls.append("reset")
    monkeypatch.setitem(sys.modules, "c706_boot", b)
    monkeypatch.setitem(sys.modules, "machine", m)
    return calls


def test_key_e_held_at_start_requests_the_selftest(boot):
    hal = bare_hal()
    hal._boot_key(D.DIAG_KEY, 4)
    assert boot == ["diag", "reset"]


def test_key_b_still_requests_the_repl(boot):
    hal = bare_hal()
    hal._boot_key(D.SAFE_KEY, 4)
    assert boot == ["repl", "reset"]


def test_keys_after_the_window_or_clicks_do_nothing(boot):
    hal = bare_hal()
    hal._boot_key(D.DIAG_KEY, 1)                 # a click, not a hold
    hal.link.now = hal.link.alive_ms + D.SAFE_WINDOW_MS + 1
    hal._boot_key(D.DIAG_KEY, 4)
    hal._boot_key(2, 4)
    assert boot == []


def test_request_diag_without_the_hook(monkeypatch):
    b = types.ModuleType("c706_boot")
    monkeypatch.setitem(sys.modules, "c706_boot", b)
    assert D.request_diag() is False


def test_power_off_ready_writes_a_clean_shutdown():
    cl = crashlog.open_log(None, flash=False)
    try:
        cl.boot("power_on")
        assert cl.state["clean"] is False
        bare_hal().power_off_ready()
        assert cl.state["clean"] is True
    finally:
        crashlog.close()


def test_power_off_now_sends_the_power_off_frame():
    class U:
        data = b""

        def write(self, b):
            self.data += b

    u = U()
    assert D.power_off_now(u)
    want = N.build_frame(N.TYPE_SET, N.CMD_SYS, bytes((N.SYS_CTRL, 0x02, N.CTRL_POWER, 0, 0, 0, 0, 0)))
    assert u.data == want


def test_uart_rings_ride_out_a_4_s_stall():
    # worst expected rates (bytes / s) from the M3 arithmetic, 4 s, +50 %
    assert D.NRF_RXBUF >= 1600 * 4 * 1.25      # stock N74 sensor rates (companion spec section 7)
    assert D.GNSS_RXBUF >= 2000 * 4 * 1.5
    assert D.NRF_RXBUF + D.GNSS_RXBUF <= 20 * 1024       # internal RAM budget


def test_splash_draws_and_flushes(monkeypatch):
    import test_ui_helpers as H
    if not H.HAVE_GFX:
        pytest.skip("host gfx library not built")
    lcd = types.ModuleType("lcd")
    flushed = []
    lcd.init = lambda: None
    lcd.flush = lambda s, x, y, w, h: flushed.append((x, y, w, h)) or 1.0
    lcd.backlight = lambda lvl: flushed.append(("bl", lvl))
    monkeypatch.setitem(sys.modules, "lcd", lcd)
    d = D.Display()
    d.init()
    d.pending_level = 700
    d.splash()
    assert flushed[0] == (0, 0, 320, 480) and flushed[1] == ("bl", 700)
    lit = 0
    for y in range(220, 260):
        for x in range(100, 220, 2):
            if d.surface.pixel(x, y):
                lit += 1
    assert lit > 20                      # the text is there
    assert d.surface.pixel(5, 5) == 0    # on a dark screen


def test_config_files_with_bad_bytes_do_not_stop_the_app(tmp_path):
    # review 261228-reliability-review-2 R2: a damaged settings file is read as
    # missing (defaults), not a start-up failure
    import os
    import test_ui_helpers as H
    from c706 import compat
    cfg = tmp_path / "c706" / "config"
    os.makedirs(str(cfg))
    for name in ("settings.json", "pages.json", "profile.json", "sensors.json",
                 "controls.json", "drivetrain.json"):
        (cfg / name).write_bytes(b"\xff\xfe{\x80 not utf-8 \xc3")
    assert compat.read_text(str(cfg / "settings.json")) is None
    app = H.make_app(tmp_path)
    H.settle(app)
    assert app.frames > 0 and len(app.pages) >= 1


def test_mount_storage_reuses_a_live_mount(monkeypatch):
    # owner's C706, 2026-12-29: an app stopped with Ctrl-C keeps /sd mounted; a
    # second mount attempt failed and its SDCard.deinit() pulled the host from
    # under the live mount -> panic on the next read. Now the live mount is reused.
    import sys
    import types
    calls = []
    m = types.ModuleType("machine")

    class SDCard:
        def __init__(self, **kw):
            calls.append("sdcard")

        def deinit(self):
            calls.append("deinit")
    m.SDCard = SDCard
    m.Pin = types.SimpleNamespace(PULL_UP=1)
    v = types.ModuleType("vfs")
    v.mount = lambda *a: calls.append("mount")
    v.VfsFat = lambda sd: sd
    monkeypatch.setitem(sys.modules, "machine", m)
    monkeypatch.setitem(sys.modules, "vfs", v)
    import os
    monkeypatch.setattr(os, "listdir", lambda p="/": ["sd", "flash"] if p == "/" else [])
    assert D.mount_storage() == (D.SD_MOUNT, 0)
    assert calls == []                                # no new SDCard, no deinit
