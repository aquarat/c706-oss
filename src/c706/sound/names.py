# SPDX-License-Identifier: GPL-3.0-or-later
"""Plain names of the sound cues for Sound settings > Test sounds
(c706.ui.sound_test, decision 261229-180354-92). Apart from sound.cues so
that only the open list holds these strings.

    NAMES = ((cue, plain name, when it plays), ...) in list order; a cue in
            cues.CUES missing here still gets a row, under its key
    GROUPS = ((heading, (category, ...)), ...): the list's headings
    list_rows() -> ((heading, ((cue, name, when), ...)), ...)

Runs on MicroPython 1.29 and CPython 3.11+.
"""

from c706.sound import cues as C

# a plain name and when the cue plays, in list order
NAMES = (
    ("start", "Ride start", "The ride timer starts"),
    ("pause", "Pause", "Paused by hand"),
    ("resume", "Resume", "Resumed by hand"),
    ("autopause", "Auto pause", "Stopped: paused automatically"),
    ("autoresume", "Auto resume", "Moving again after an auto pause"),
    ("stop", "Ride saved", "The ride ends and is saved"),
    ("lap", "Lap", "A manual or distance lap"),
    ("nav_arrive", "End of route", "Route end or destination"),
    ("nav_left", "Turn left", "Before a left turn and at it"),
    ("nav_right", "Turn right", "Before a right turn and at it"),
    ("nav_cue", "Other turn", "Roundabout, straight on, walk"),
    ("nav_off", "Off course", "Off the route for 8 s"),
    ("nav_ready", "Route found", "A route is found or found again"),
    ("climb", "Climb start", "A climb on the route begins"),
    ("summit", "Climb top", "The top of that climb"),
    ("radar", "Vehicle", "One more vehicle behind"),
    ("radar_fast", "Fast vehicle", "Vehicle approaching fast"),
    ("radar_clear", "Radar clear", "The last vehicle has passed"),
    ("reminder", "Reminder", "Moving while not recording"),
    ("battery_low", "Battery low", "Device battery at 20, 10 and 5 %"),
    ("battery_critical", "Battery empty", "Saving the ride and powering off"),
    ("storage", "Storage", "Storage full or not recording"),
    ("alert", "Other warning", "Any other device warning"),
    ("gnss_lost", "GNSS lost", "Position fix lost during a ride"),
    ("sensor_lost", "Sensor lost", "A sensor gone for 10 s"),
    ("sensor_battery", "Sensor battery", "A sensor reports a low battery"),
    ("key", "Key click", "Every key press"),
    ("sounds_on", "Sounds on", "Switched on, or a new volume"),
    ("test", "Test tone", "1 kHz, as in the self-test"),
)

GROUPS = (
    ("Ride", ("ride", "lap")),
    ("Navigation", ("nav", "climb")),
    ("Radar", ("radar", "radar_clear")),
    ("Alerts", ("reminder", "device", "sensor")),
    ("Other", ("key", "system")),
)


def list_rows():
    """((heading, ((cue, name, when), ...)), ...): every cue in cues.CUES once,
    under the heading of its category (a category in no group, and a new
    one, under the last heading); cues missing from NAMES after the named
    ones, sorted, named by their key."""
    named = {}
    order = []
    for n in NAMES:
        if n[0] in C.CUES:
            named[n[0]] = n
            order.append(n[0])
    rest = []
    for name in C.CUES:
        if name not in named:
            rest.append(name)
    rest.sort()
    for name in rest:
        named[name] = (name, name[:1].upper() + name[1:].replace("_", " "), "")
        order.append(name)
    last = len(GROUPS) - 1
    rows = []
    for g in GROUPS:
        rows.append([])
    for name in order:
        cat = C.CUES[name][0]
        k = last
        for j in range(len(GROUPS)):
            if cat in GROUPS[j][1]:
                k = j
                break
        rows[k].append(named[name])
    out = []
    for j in range(len(GROUPS)):
        if rows[j]:
            out.append((GROUPS[j][0], tuple(rows[j])))
    return tuple(out)
