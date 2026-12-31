# SPDX-License-Identifier: GPL-3.0-or-later
"""Each paired ANT+ sensor has its own wheel size (external review 261230
finding 19c; decision 261230-220000-173): two speed sensors of one device
type (bike A active, bike B on standby) each turn revolutions into speed
and distance with their own size, through the nRF link, the ANT+ manager,
the sensor manager's arbiter and the telemetry store."""

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

import sim  # noqa: E402

sim.setup_paths()

from test_ant_channels import Rig, write_sensors  # noqa: E402

from c706.sensors.manager import SensorManager  # noqa: E402

SPEED = 123


class Feed:
    """Pages of one ANT+ speed sensor at a whole number of revolutions per second."""

    def __init__(self, rig):
        self.rig = rig
        self.t = 0
        self.revs = 0

    def seconds(self, n, rev_s):
        for _ in range(n):
            self.rig.c.advance(1000)
            self.t = (self.t + 1024) & 0xFFFF
            self.revs = (self.revs + rev_s) & 0xFFFF
            self.rig.page(SPEED, bytes((0, 0, 0, 0, self.t & 0xFF, self.t >> 8,
                                        self.revs & 0xFF, self.revs >> 8)))


def two_bikes(root, sizes=None):
    entries = [{"type": SPEED, "num": 1001, "trans": 1},
               {"type": SPEED, "num": 1002, "trans": 1}]
    if sizes:
        for e, mm in zip(entries, sizes):
            e["wheel_mm"] = mm
    write_sensors(root, entries)
    rig = Rig(root=root)
    sm = SensorManager(rig.tel, root, rig.c)
    sm.attach_ant(rig.ant)
    rig.ant.start()
    rig.drain()
    return rig, sm


def test_sizes_kept_in_sensors_json_go_to_their_own_sensors(tmp_path):
    """At start the last size in the file used to serve every sensor."""
    root = str(tmp_path)
    rig, sm = two_bikes(root, (2000, 2400))
    rig.status(SPEED, 1001, 1, 3)
    st = dict((d["id"], d["state"]) for d in sm.paired())
    assert st == {"ant:123:1001:1": "connected", "ant:123:1002:1": "standby"}
    Feed(rig).seconds(5, 5)
    assert abs(rig.tel.get("wheel_speed") - 10.0) < 0.05
    assert rig.tel.get("wheel_mm") == 2000


def test_standby_bike_takes_its_own_size_when_it_gets_the_channel(tmp_path):
    root = str(tmp_path)
    rig, sm = two_bikes(root)
    rig.status(SPEED, 1001, 1, 3)
    assert sm.set_wheel_mm("ant:123:1001:1", 2000)
    assert sm.set_wheel_mm("ant:123:1002:1", 2400)
    a = Feed(rig)
    a.seconds(5, 5)
    assert rig.tel.get("wheel_mm") == 2000
    revs_a = rig.tel.get("wheel_revs")
    # bike B is ridden: the rider gives it the channel
    assert rig.ant.activate(SPEED, 1002, 1)
    rig.drain()
    rig.status(SPEED, 1002, 1, 3)
    b = Feed(rig)
    b.seconds(6, 5)
    assert abs(rig.tel.get("wheel_speed") - 12.0) < 0.05, rig.tel.get("wheel_speed")
    assert rig.tel.get("wheel_mm") == 2400
    assert rig.tel.get("wheel_revs") > revs_a                # one count for the ride goes on


def test_profile_size_for_a_sensor_without_its_own(tmp_path):
    """A sensor whose size is set back to 0 uses the rider profile's size."""
    root = str(tmp_path)
    rig, sm = two_bikes(root)
    rig.status(SPEED, 1001, 1, 3)
    assert sm.set_wheel_mm("ant:123:1001:1", 2400)
    assert sm.set_wheel_mm("ant:123:1001:1", 0)
    Feed(rig).seconds(5, 5)
    mm = sm.profile_wheel_mm()
    assert rig.tel.get("wheel_mm") == mm
    assert abs(rig.tel.get("wheel_speed") - 5 * mm / 1000.0) < 0.05


def test_ant_manager_alone_reports_the_counted_sensors_size(tmp_path):
    """Without the sensor manager (diagnostics, tools) the ANT+ manager puts
    the size of the sensor whose revolutions it counts."""
    root = str(tmp_path)
    write_sensors(root, [{"type": SPEED, "num": 1001, "trans": 1},
                         {"type": SPEED, "num": 1002, "trans": 1}])
    rig = Rig(root=root)
    rig.ant.start()
    rig.drain()
    rig.ant.set_wheel_mm(2000, SPEED, 1001, 1)              # the active one of the type
    assert rig.tel.get("wheel_mm") == 2000
    rig.ant.set_wheel_mm(2400, SPEED, 1002, 1)              # on standby: no change
    assert rig.tel.get("wheel_mm") == 2000
    rig.status(SPEED, 1001, 1, 3)
    Feed(rig).seconds(4, 5)
    assert rig.tel.get("wheel_mm") == 2000
    assert abs(rig.tel.get("wheel_speed") - 10.0) < 0.05
    rig.ant.set_wheel_mm(2300)                              # the default: bike A keeps its own
    assert rig.ant.wheel_of(rig.ant.find_id(SPEED, 1001, 1)) == 2000
    assert rig.ant.wheel_of(rig.ant.find_id(SPEED, 1002, 1)) == 2400
