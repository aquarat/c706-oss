# SPDX-License-Identifier: GPL-3.0-or-later
"""The sound cues: what each one sounds like, its category, priority and
minimum gap (docs/design/audio.md has the table and the reasons; decision
261229-084205-54 the categories and defaults).

    CUES[name] = (category, priority, gap_ms, wave, notes)
      category   key of CATEGORIES; "system" cues are never gated by category
      priority   P_KEY < P_INFO < P_WARN < P_RADAR: a higher one cuts the
                 cue that is playing short; lower or equal ones wait
      gap_ms     the same cue again within this is dropped (0: no limit)
      wave       SINE (soft) or BRIGHT (sine plus a third harmonic: louder on a
                 small speaker, used for warnings and radar)
      notes      ((hz, ms, gap_ms, level, decay), ...): level 0..100 % of the
                 cue's full scale, decay 1 = fades over the whole note (chime),
                 0 = flat with 4 ms / 12 ms ramps; hz 0 = silence

    CATEGORIES = ((category, settings key, menu label), ...) in menu order
    VOLUMES = {"quiet": dB, ...}: DAC attenuation per volume setting

The plain names and headings of the Test sounds list are in sound.names
(loaded only when that list opens).

Runs on MicroPython 1.29 and CPython 3.11+ (tables only).
"""

from c706.compat import const

P_KEY = const(0)
P_INFO = const(1)
P_WARN = const(2)
P_RADAR = const(3)

SINE = const(0)
BRIGHT = const(1)

# category, settings key, menu label (Settings > Sounds)
CATEGORIES = (
    ("nav", "sound_nav", "Navigation"),
    ("ride", "sound_ride", "Start, pause, end"),
    ("lap", "sound_lap", "Laps"),
    ("climb", "sound_climb", "Climbs"),
    ("radar", "sound_radar", "Radar: vehicles"),
    ("radar_clear", "sound_radar_clear", "Radar: clear"),
    ("reminder", "sound_reminder", "Reminders"),
    ("device", "sound_device", "Battery and storage"),
    ("sensor", "sound_sensor", "Sensors"),
    ("key", "sound_keys", "Key clicks"),
)

# DAC volume per setting, dB (ES8311 register 0x32, 0.5 dB steps). The vendor
# firmware never goes above about -2.5 dB (reg 0xBA) with its 16 dB amplifier
# gain, and its middle volume is about -27.5 dB for speech prompts; cues are
# near full scale, so these sit lower. Unverified on the speaker.
VOLUMES = {"quiet": -36, "low": -26, "medium": -16, "high": -6}
VOLUME_NAMES = ("quiet", "low", "medium", "high")

# notes
_A5 = 880
_B5 = 988
_C5 = 523
_E5 = 659
_G5 = 784
_C6 = 1047
_D6 = 1175
_E6 = 1319
_G6 = 1568
_A6 = 1760
_C7 = 2093

CUES = {
    # ride state: rising = going, falling = stopping; automatic ones softer and shorter
    "start": ("ride", P_INFO, 500, SINE,
              ((_C6, 70, 25, 80, 0), (_E6, 70, 25, 80, 0), (_G6, 120, 0, 80, 1))),
    "resume": ("ride", P_INFO, 500, SINE,
               ((_E6, 70, 25, 80, 0), (_G6, 110, 0, 80, 1))),
    "autoresume": ("ride", P_INFO, 500, SINE,
                   ((_E6, 60, 20, 55, 0), (_G6, 90, 0, 55, 1))),
    "pause": ("ride", P_INFO, 500, SINE,
              ((_G6, 70, 25, 80, 0), (_D6, 120, 0, 80, 1))),
    "autopause": ("ride", P_INFO, 500, SINE,
                  ((_G6, 60, 20, 55, 0), (_D6, 90, 0, 55, 1))),
    "stop": ("ride", P_INFO, 500, SINE,
             ((_G6, 80, 30, 80, 0), (_E6, 80, 30, 80, 0), (_C6, 220, 0, 80, 1))),
    # laps: two short high notes
    "lap": ("lap", P_INFO, 300, SINE,
            ((_A6, 70, 60, 85, 0), (_A6, 70, 0, 85, 0))),
    # radar (<= 400 ms): urgent rising; fast vehicle higher and quicker; clear a soft chime
    "radar": ("radar", P_RADAR, 0, BRIGHT,
              ((1400, 60, 25, 90, 0), (1800, 60, 25, 90, 0), (2200, 90, 0, 90, 0))),
    "radar_fast": ("radar", P_RADAR, 0, BRIGHT,
                   ((1800, 45, 15, 100, 0), (2200, 45, 15, 100, 0), (2600, 45, 15, 100, 0),
                    (3000, 80, 0, 100, 0))),
    "radar_clear": ("radar_clear", P_INFO, 0, SINE,
                    ((_G6, 60, 10, 60, 0), (_C7, 180, 0, 60, 1))),
    # navigation: two ticks then a low (left) or high (right) tone
    "nav_left": ("nav", P_WARN, 1000, BRIGHT,
                 ((_D6, 40, 40, 80, 0), (_D6, 40, 40, 80, 0), (_A5, 160, 0, 80, 1))),
    "nav_right": ("nav", P_WARN, 1000, BRIGHT,
                  ((_D6, 40, 40, 80, 0), (_D6, 40, 40, 80, 0), (_A6, 160, 0, 80, 1))),
    # a cue that is neither left nor right (roundabout, straight on, walk):
    # the two ticks and a middle tone; a route found or found again: a soft
    # rising pair
    "nav_cue": ("nav", P_WARN, 1000, BRIGHT,
                ((_D6, 40, 40, 80, 0), (_D6, 40, 40, 80, 0), (_E6, 160, 0, 80, 1))),
    "nav_ready": ("nav", P_INFO, 2000, SINE,
                  ((_E6, 70, 25, 70, 0), (_A6, 140, 0, 70, 1))),
    "nav_arrive": ("nav", P_INFO, 5000, SINE,
                   ((_G6, 90, 30, 75, 0), (_G6, 90, 30, 75, 0), (_C7, 250, 0, 75, 1))),
    "nav_off": ("nav", P_WARN, 10000, BRIGHT,
                ((_E6, 80, 0, 80, 0), (_B5, 80, 0, 80, 0), (_E6, 80, 0, 80, 0),
                 (_B5, 80, 0, 80, 0))),
    # climbs: slow low rising at the foot, high-low-high at the top
    "climb": ("climb", P_INFO, 5000, SINE,
              ((_G5, 100, 30, 70, 0), (_C6, 100, 30, 70, 0), (_E6, 160, 0, 70, 1))),
    "summit": ("climb", P_INFO, 5000, SINE,
               ((_C7, 60, 20, 70, 0), (_G6, 60, 20, 70, 0), (_C7, 200, 0, 70, 1))),
    # reminders (moving while paused / not started): gentle, low, fading
    "reminder": ("reminder", P_INFO, 60000, SINE,
                 ((_A5, 180, 140, 60, 1), (_A5, 180, 0, 60, 1))),
    # device: battery, storage, GNSS
    "alert": ("device", P_WARN, 10000, BRIGHT,
              ((_D6, 100, 60, 85, 0), (_D6, 100, 60, 85, 0), (_D6, 100, 0, 85, 0))),
    "storage": ("device", P_WARN, 60000, BRIGHT,
                ((_D6, 100, 60, 85, 0), (_D6, 100, 60, 85, 0), (_D6, 100, 0, 85, 0))),
    "battery_low": ("device", P_WARN, 60000, BRIGHT,
                    ((_E6, 120, 60, 85, 0), (_C6, 200, 0, 85, 1))),
    "battery_critical": ("device", P_WARN, 10000, BRIGHT,
                         ((_E6, 100, 40, 100, 0), (_C6, 100, 40, 100, 0),
                          (_E6, 100, 40, 100, 0), (_C6, 100, 0, 100, 0))),
    "gnss_lost": ("device", P_WARN, 60000, BRIGHT,
                  ((_B5, 90, 50, 70, 0), (_G5, 160, 0, 70, 1))),
    # sensors (off by default): soft and low, at most once per 5 min for all of them
    "sensor_lost": ("sensor", P_INFO, 300000, SINE,
                    ((_E5, 90, 40, 60, 0), (_C5, 150, 0, 60, 1))),
    "sensor_battery": ("sensor", P_INFO, 600000, SINE,
                       ((_C5, 90, 40, 60, 0), (_C5, 90, 0, 60, 0))),
    "key": ("key", P_KEY, 0, SINE, ((_C7, 12, 0, 40, 0),)),
    # always allowed while sounds are on (not a category)
    "sounds_on": ("system", P_INFO, 0, SINE,
                  ((_C6, 60, 20, 60, 0), (_G6, 100, 0, 60, 1))),
    "test": ("system", P_WARN, 0, SINE, ((1000, 300, 0, 50, 0),)),
}


def category_key(cat):
    """settings key of a category, None for "system" and unknown ones."""
    for c in CATEGORIES:
        if c[0] == cat:
            return c[1]
    return None


def duration_ms(name):
    """Length of a cue in ms (notes and gaps), 0 for an unknown cue."""
    c = CUES.get(name)
    if c is None:
        return 0
    t = 0
    for n in c[4]:
        t += n[1] + n[2]
    return t
