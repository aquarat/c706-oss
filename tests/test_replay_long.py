# SPDX-License-Identifier: GPL-3.0-or-later
"""Long replays, opt-in (not in the default suite; docs/design/replay.md):

    C706_REPLAY_LONG=1 .venv/bin/python -m pytest tests/test_replay_long.py -q

runs every synthetic scenario (sim.replay_synth.SCENARIOS, about 4 min) and
the 24 h soak (about 5 min). With C706_REPLAY_DATA=DIR as well (a directory
laid out as `tools/replay.sh ride` expects, kept outside the repository) the
owner's rides run too (about 12 min). CI runs this as the nightly job.
"""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

pytestmark = pytest.mark.skipif(os.environ.get("C706_REPLAY_LONG") != "1",
                                reason="long replays: set C706_REPLAY_LONG=1")

import sim  # noqa: E402

sim.setup_paths()

from sim import replay_synth  # noqa: E402

sys.path.insert(0, os.path.join(ROOT, "tools"))


def _replay(args):
    import replay as tool
    return tool.main(args)


@pytest.mark.parametrize("name", sorted(replay_synth.SCENARIOS))
def test_scenario(name, tmp_path):
    assert _replay(["scenario", name, "--out", str(tmp_path), "--shots", "0"]) == 0


def test_soak_24h(tmp_path):
    assert _replay(["soak", "--hours", "24", "--out", str(tmp_path), "--shots", "21600",
                    "--mem-every", "3600"]) == 0


@pytest.mark.skipif(not os.environ.get("C706_REPLAY_DATA"), reason="C706_REPLAY_DATA not set")
def test_owner_rides(tmp_path):
    assert _replay(["rides", "--data", os.environ["C706_REPLAY_DATA"], "--out", str(tmp_path),
                    "--shots", "0"]) == 0
