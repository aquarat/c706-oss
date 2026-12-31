# SPDX-License-Identifier: GPL-3.0-or-later
"""USB maintenance commands on the console (c706.main.maint_command) and the
Menu item: C706:REPL / C706:DIAG restart into the REPL / the self-test when no
ride is running."""

import sys
import types

import pytest

import test_ui_helpers as H

pytestmark = pytest.mark.skipif(not H.HAVE_GFX, reason="host gfx library not built")


@pytest.fixture
def boot(monkeypatch):
    calls = []
    cb = types.ModuleType("c706_boot")
    cb.request_repl = lambda: calls.append("repl")
    cb.request_diag = lambda: calls.append("diag")
    m = types.ModuleType("machine")
    m.reset = lambda: calls.append("reset")
    monkeypatch.setitem(sys.modules, "c706_boot", cb)
    monkeypatch.setitem(sys.modules, "machine", m)
    return calls


def test_repl_and_diag_commands(tmp_path, boot):
    from c706 import main as M
    app = H.make_app(tmp_path)
    assert M.maint_command(app, "hello") is None and boot == []
    assert M.maint_command(app, "  C706:REPL\r") == "reset"
    assert boot == ["repl", "reset"]
    del boot[:]
    assert M.maint_command(app, "C706:DIAG") == "reset" and boot == ["diag", "reset"]


def test_refused_while_riding(tmp_path, boot):
    from c706 import main as M
    app = H.make_app(tmp_path)
    app.ride.start()
    assert M.maint_command(app, "C706:REPL") == "refused" and boot == []


def test_menu_item_restarts_into_the_repl(tmp_path, boot):
    from c706.ui import settings as S
    app = H.make_app(tmp_path)
    S.maint_request(app)
    assert boot == ["repl", "reset"]
