# SPDX-License-Identifier: GPL-3.0-or-later
"""Sound cues (c706.sound, decision 261229-084205-54): the cue table, the
synthesis, the settings gate (master switch, radar exception, categories,
gaps), the priority queue with pre-emption on a virtual-time loop with the
simulator's SimAudio, the amplifier idle switch-off, the sound settings in
settings.json, the quick switch (menu, remote action, banner), the ES8311
register driver against a fake bus, and the app's call sites."""

import os
import sys

import pytest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, ROOT)

from c706 import compat, config  # noqa: E402
from c706.sound import Sound  # noqa: E402
from c706.sound import cues as C  # noqa: E402
from c706.sound import synth  # noqa: E402
from sim.hal_sim import SimAudio  # noqa: E402
from sim.testing import run_virtual  # noqa: E402

import test_ui_helpers as H  # noqa: E402


# ---------------------------------------------------------------- stand-ins

class _Hal:
    board = "test"
    log = None

    def __init__(self, audio=True):
        self.audio = SimAudio() if audio else None


class _App:
    def __init__(self, clock, audio=True, **settings):
        self.clock = clock
        self.hal = _Hal(audio)
        self.settings = config.Settings(None, None, "test")
        for k in settings:
            self.settings.set(k, settings[k])
        self.powered_off = False
        self.audio = Sound(self)


class _Clock:
    def __init__(self):
        self.t = 1000

    def ticks_ms(self):
        return self.t


def _app(**kw):
    return _App(_Clock(), **kw)


# ---------------------------------------------------------------- the cue table

def test_every_cue_has_a_known_category_and_shape():
    cats = [c[0] for c in C.CATEGORIES]
    for name in C.CUES:
        cat, prio, gap, wave, notes = C.CUES[name]
        assert cat in cats or cat == "system", name
        assert prio in (C.P_KEY, C.P_INFO, C.P_WARN, C.P_RADAR)
        assert wave in (C.SINE, C.BRIGHT)
        assert notes and gap >= 0
        for n in notes:
            assert len(n) == 5 and 0 <= n[3] <= 100 and n[0] < 4000
        assert C.duration_ms(name) <= 600, name     # short, every one


def test_radar_cues_are_short_and_outrank_everything():
    for name in ("radar", "radar_fast", "radar_clear"):
        assert C.duration_ms(name) <= 400
    assert C.CUES["radar"][1] == C.CUES["radar_fast"][1] == C.P_RADAR
    for name in C.CUES:
        if name not in ("radar", "radar_fast"):
            assert C.CUES[name][1] < C.P_RADAR


def test_rising_for_going_falling_for_stopping():
    def pitches(name):
        return [n[0] for n in C.CUES[name][4]]
    for name in ("start", "resume", "autoresume"):
        p = pitches(name)
        assert p == sorted(p) and p[0] < p[-1], name
    for name in ("pause", "autopause", "stop"):
        p = pitches(name)
        assert p == sorted(p, reverse=True) and p[0] > p[-1], name
    lap = pitches("lap")
    assert len(lap) == 2 and lap[0] == lap[1]                  # a double
    assert pitches("radar_fast")[-1] > pitches("radar")[-1]     # faster and higher
    assert C.duration_ms("radar_fast") <= C.duration_ms("radar")
    assert pitches("nav_left")[-1] < pitches("nav_right")[-1]


def test_cue_patterns_are_distinct():
    seen = {}
    for name in C.CUES:
        if name in ("storage", "alert"):          # the generic alert is the storage pattern
            continue
        key = (C.CUES[name][3], C.CUES[name][4])
        assert key not in seen, (name, seen.get(key))
        seen[key] = name


def test_categories_have_settings_with_documented_defaults():
    want = {"sound_nav": True, "sound_ride": True, "sound_lap": True, "sound_climb": False,
            "sound_radar": True, "sound_radar_clear": True, "sound_reminder": True,
            "sound_device": True, "sound_sensor": False, "sound_keys": False}
    for c in C.CATEGORIES:
        assert config.SETTINGS_DEFAULTS[c[1]] == want[c[1]]
        assert c[1] in config.SOUND_KEYS
    assert config.SETTINGS_DEFAULTS["sounds"] is True
    assert config.SETTINGS_DEFAULTS["sound_radar_keep"] is False
    assert config.SETTINGS_DEFAULTS["sound_volume"] == "medium"
    assert set(C.VOLUME_NAMES) == set(C.VOLUMES) == set(config.SETTINGS_CHOICES["sound_volume"])
    assert C.VOLUMES["quiet"] < C.VOLUMES["low"] < C.VOLUMES["medium"] < C.VOLUMES["high"] <= 0


# ---------------------------------------------------------------- settings.json

def test_sound_settings_validate_and_save_only_changes(tmp_path):
    root = str(tmp_path)
    config.atomic_write(config.settings_path(root),
                        '{"sounds": "no", "sound_volume": "loud", "sound_lap": 0, '
                        '"sound_radar_keep": true, "sound_keys": true, "sound_bogus": true}')
    s = config.Settings.load(root, "test")
    assert s.get("sounds") is True               # not a bool: default
    assert s.get("sound_volume") == "medium"     # not a choice: default
    assert s.get("sound_lap") is True            # 0 is not a bool
    assert s.get("sound_radar_keep") is True and s.get("sound_keys") is True
    assert "sound_bogus" not in s.values
    s.set("sound_volume", "quiet")
    s.save()
    t = config.Settings.load(root, "test")
    assert t.get("sound_volume") == "quiet"
    assert t.delta() == {"sound_volume": "quiet", "sound_radar_keep": True, "sound_keys": True}


# ---------------------------------------------------------------- synthesis

def test_render_length_level_and_ramps():
    for name in C.CUES:
        pcm = synth.render(name, 16000)
        assert len(pcm) == 2 * synth.samples(name, 16000)
        assert abs(len(pcm) // 2 - C.duration_ms(name) * 16) <= 16 * len(C.CUES[name][4])
        vals = [int.from_bytes(pcm[i:i + 2], "little", signed=True) for i in range(0, len(pcm), 2)]
        peak = max(abs(v) for v in vals)
        assert 0 < peak <= 32767 * synth.HEADROOM // 256 + 1, name
        assert abs(vals[0]) < 2000 and abs(vals[-1]) < 2000, name     # no click at the edges


def test_render_is_deterministic_and_steps_yield():
    a = synth.render("radar", 16000)
    b = bytearray(len(a))
    n = 0
    for _ in synth.steps("radar", 16000, memoryview(b)):
        n += 1
    assert a == b
    assert n >= len(a) // 2 // synth.CHUNK - 1


def test_cue_tone_has_the_right_pitch():
    pcm = synth.render("test", 16000)       # 1 kHz for 300 ms
    vals = [int.from_bytes(pcm[i:i + 2], "little", signed=True) for i in range(0, len(pcm), 2)]
    mid = vals[1600:3200]                   # 100 ms in the flat part
    ups = sum(1 for i in range(1, len(mid)) if mid[i - 1] < 0 <= mid[i])
    assert 99 <= ups <= 101


# ---------------------------------------------------------------- gate

def test_gate_master_switch_and_radar_exception():
    app = _app()
    assert app.audio.gate("lap") is None
    app.settings.set("sounds", False)
    for name in ("lap", "start", "storage", "radar_clear", "sounds_on", "radar", "radar_fast"):
        assert app.audio.gate(name) == "off", name
    app.settings.set("sound_radar_keep", True)
    assert app.audio.gate("radar") is None and app.audio.gate("radar_fast") is None
    assert app.audio.gate("radar_clear") == "off"           # the chime is not a warning
    assert app.audio.gate("lap") == "off"
    assert app.audio.gate("test") is None                   # Test sound, asked for by hand
    app.settings.set("sound_radar", False)                  # the category still applies
    assert app.audio.gate("radar") == "category"


def test_gate_categories_and_defaults():
    app = _app()
    on = ("start", "pause", "resume", "autopause", "autoresume", "stop", "lap", "radar",
          "radar_fast", "radar_clear", "nav_arrive", "nav_left", "reminder", "storage",
          "battery_low", "battery_critical", "gnss_lost", "sounds_on", "test")
    off = ("climb", "summit", "sensor_lost", "sensor_battery", "key")
    for name in on:
        assert app.audio.gate(name) is None, name
    for name in off:
        assert app.audio.gate(name) == "category", name
    for c in C.CATEGORIES:
        app.settings.set(c[1], False)
    for name in on:
        want = None if C.CUES[name][0] == "system" else "category"
        assert app.audio.gate(name) == want, name
    assert app.audio.gate("nope") == "unknown"


def test_gate_minimum_gap_and_no_device():
    app = _app()
    assert app.audio.cue("storage")
    assert app.audio.gate("storage") == "rate"
    app.clock.t += C.CUES["storage"][2]
    assert app.audio.gate("storage") is None
    assert app.audio.cue("radar") and app.audio.gate("radar") is None   # radar.py limits it
    quiet = _app(audio=False)
    assert quiet.audio.gate("lap") == "none" and not quiet.audio.cue("lap")
    assert quiet.audio.history[-1] == ("lap", "none")


def test_sensor_cue_rate_limited_across_sensors():
    app = _app(sound_sensor=True)
    assert app.audio.cue("sensor_lost")
    app.audio.queue = []
    for _ in range(5):
        app.clock.t += 30000
        assert not app.audio.cue("sensor_lost")
    app.clock.t += C.CUES["sensor_lost"][2]
    assert app.audio.cue("sensor_lost")


# ---------------------------------------------------------------- queue

def test_queue_order_dedup_and_radar_clear_replacement():
    app = _app(sound_keys=True)
    s = app.audio
    s.cue("lap")
    s.cue("storage")
    s.cue("lap")                     # rate: dropped
    s.cue("radar_clear")
    s.cue("radar")                   # replaces the waiting clear
    names = [e[2] for e in s.queue]
    assert names == ["lap", "storage", "radar"]
    assert not s.cue("key")          # a click never waits
    e = s._next(app.clock.t)
    assert e[2] == "radar"
    assert s._next(app.clock.t)[2] == "storage"
    assert s._next(app.clock.t)[2] == "lap"
    assert s._next(app.clock.t) is None


def test_queue_drops_stale_and_keeps_its_size():
    app = _app()
    s = app.audio
    for name in ("start", "lap", "storage", "battery_low", "gnss_lost"):
        s.cue(name)
    assert len(s.queue) == 4
    assert ("start", "dropped") in s.history or ("lap", "dropped") in s.history
    app.clock.t += 4000
    assert s._next(app.clock.t) is None
    assert ("storage", "stale") in s.history


def _play(app, script, until_s=3.0):
    """Run the audio task on a virtual-time loop; script(app) is awaited
    beside it (it may sleep and ask for cues)."""
    import asyncio

    async def body(clock):
        app.clock = clock
        task = asyncio.ensure_future(app.audio.run())
        await script(app)
        await asyncio.sleep(until_s)
        app.powered_off = True
        app.audio.cue("sounds_on")           # wake the task so it ends
        await asyncio.sleep(1.0)
        task.cancel()
    run_virtual(body)


def test_radar_preempts_a_lower_cue_and_amp_goes_off_when_idle():
    import asyncio
    app = _App(None)
    dev = app.hal.audio

    async def script(app):
        app.audio.cue("stop")                # 440 ms
        await asyncio.sleep(0.15)
        assert dev.is_open and app.audio.playing == "stop"
        app.audio.cue("radar")
        await asyncio.sleep(0.5)
        assert dev.names() == ["stop", "radar"]
        assert dev.played[0][3] is False     # cut short
        assert dev.played[1][3] is True
        assert dev.is_open                    # still within IDLE_MS
        await asyncio.sleep((S.IDLE_MS + 200) / 1000.0)
        assert not dev.is_open and dev.closes == 1

    import c706.sound as S
    _play(app, script, 0.1)
    assert dev.opens == 1
    assert dev.db == C.VOLUMES["medium"]


def test_equal_priority_waits_and_plays_in_order():
    import asyncio
    app = _App(None)
    dev = app.hal.audio

    async def script(app):
        app.audio.cue("start")
        await asyncio.sleep(0.05)
        app.audio.cue("lap")
        app.audio.cue("radar_clear")
        await asyncio.sleep(1.5)
        assert dev.names() == ["start", "lap", "radar_clear"]
        assert all(p[3] for p in dev.played)

    _play(app, script)


def test_silence_stops_and_empties():
    import asyncio
    app = _App(None)
    dev = app.hal.audio

    async def script(app):
        app.audio.cue("stop")
        app.audio.cue("lap")
        await asyncio.sleep(0.1)
        app.audio.silence()
        await asyncio.sleep(0.6)
        assert dev.names() == ["stop"] and dev.played[0][3] is False

    _play(app, script)


def test_failed_open_is_retried_after_a_minute():
    import asyncio
    app = _App(None)
    dev = app.hal.audio
    dev.fail_open = True

    async def script(app):
        app.audio.cue("lap")
        await asyncio.sleep(0.2)
        assert ("lap", "fail") in app.audio.history
        dev.fail_open = False
        app.audio.cue("start")
        await asyncio.sleep(0.2)
        assert dev.opens == 0                # within RETRY_MS: not tried again
        await asyncio.sleep(61)
        app.audio.cue("pause")
        await asyncio.sleep(0.5)
        assert dev.names() == ["pause"]

    _play(app, script)


def test_volume_follows_the_setting_and_cache_is_reused():
    import asyncio
    app = _App(None)
    dev = app.hal.audio

    async def script(app):
        app.settings.set("sound_volume", "quiet")
        app.audio.cue("lap")
        await asyncio.sleep(0.4)
        assert dev.db == C.VOLUMES["quiet"]
        app.settings.set("sound_volume", "high")
        await asyncio.sleep(0.4)
        app.audio.last.clear()
        app.audio.cue("lap")
        await asyncio.sleep(0.4)
        assert dev.db == C.VOLUMES["high"]
        assert list(app.audio._cache) == ["lap"]

    _play(app, script)


def test_pool_refills_when_full(monkeypatch):
    import asyncio
    import c706.sound as S
    monkeypatch.setattr(S, "POOL_BYTES", 2 * synth.samples("stop", 16000) + 100)
    app = _App(None)

    async def script(app):
        for name in ("stop", "lap", "start"):
            app.audio.cue(name)
            await asyncio.sleep(0.7)
        assert app.hal.audio.names() == ["stop", "lap", "start"]
        assert "stop" not in app.audio._cache

    _play(app, script)


# ---------------------------------------------------------------- the app

def test_quick_switch_from_the_menu_banner_and_remote(tmp_path):
    from c706 import input as I
    from c706.controls import RemoteControls, action_ids
    app = H.make_app(tmp_path)
    app.hal.audio = SimAudio()
    H.settle(app)
    app.handle((I.EV_KEY, I.KEY_B, I.CLICK))
    m = app.top()
    assert m.items[0].label == "Sounds" and m.items[0].value() == "On"
    app.handle((I.EV_KEY, I.KEY_C, I.CLICK))
    assert app.settings.get("sounds") is False
    assert app.top() is app.page                          # the menu closed
    assert app.banner is not None and app.banner.title == "Sounds off"
    assert config.Settings.load(app.root, "test").get("sounds") is False
    assert app.audio.gate("lap") == "off"
    # the remote's action turns them back on, with the confirmation cue
    assert "sounds" in action_ids()
    rc = RemoteControls(None, app.clock)
    rc.perform(app, "sounds")
    assert app.settings.get("sounds") is True
    assert app.banner.title == "Sounds on"
    assert ("sounds_on", "queued") in app.audio.history


def test_sounds_menu_lists_every_category(tmp_path):
    from c706.ui import settings as S
    app = H.make_app(tmp_path)
    m = S.sounds_menu(app)
    m.build()
    labels = [it.label for it in m.items]
    assert labels[:3] == ["Sounds", "Volume", "Radar when sounds off"]
    for c in C.CATEGORIES:
        assert c[2] in labels
    assert labels[-1] == "Speaker not available"        # the test HAL has none
    it = m.items[labels.index("Sounds")]
    it.put(False)
    assert app.settings.get("sounds") is False and app.banner is None   # no banner in here
    main = S.main_menu(app)
    main.build()
    assert "Sound settings" in [i.label for i in main.items]


def test_ride_events_lap_and_end_ask_for_their_cues(tmp_path):
    from c706 import input as I
    app = H.make_app(tmp_path)
    app.hal.audio = SimAudio()
    H.settle(app)
    app.handle((I.EV_KEY, I.KEY_C, I.CLICK))           # start
    H.settle(app, 1)
    H.ride(app, 3, start=False)
    app.handle((I.EV_KEY, I.KEY_A, I.CLICK))           # lap
    H.settle(app, 1)
    app.clock.advance(1000)
    app.handle((I.EV_KEY, I.KEY_C, I.CLICK))           # pause
    H.settle(app, 1)
    app.clock.advance(1000)
    app.handle((I.EV_KEY, I.KEY_C, I.CLICK))           # resume
    H.settle(app, 1)
    app.finish_ride(True)
    asked = [h[0] for h in app.audio.history if h[1] == "queued"]
    assert asked == ["start", "lap", "pause", "resume", "stop"]


def test_key_clicks_only_when_enabled(tmp_path):
    from c706 import input as I
    app = H.make_app(tmp_path)
    app.hal.audio = SimAudio()
    app.handle((I.EV_KEY, I.KEY_D, I.CLICK))
    assert app.audio.history[-1] == ("key", "category")
    app.settings.set("sound_keys", True)
    app.handle((I.EV_KEY, I.KEY_D, I.CLICK))
    assert app.audio.history[-1] == ("key", "queued")


def _sensor_app(tmp_path, **settings):
    app = H.make_app(tmp_path, settings=settings)
    app.hal.audio = SimAudio()
    summ = {"sensors": [{"id": "hr1", "kind": "hr", "state": "connected"}]}
    app.status.summary = summ
    return app, summ


def _lost_sounds(app):
    return [h for h in app.audio.history if h[0] == "sensor_lost"]


def test_sensor_loss_sound_comes_with_its_banner(tmp_path):
    # decision 261229-091551-58: one decision announces a loss, banner and
    # sound together, after SENSOR_GRACE_S and once per sensor in SENSOR_RATE_MS
    from c706.ui import alerts as A
    app, summ = _sensor_app(tmp_path, sound_sensor=True)
    al = app.alerts
    banners = []
    real_alert = app.alert

    def alert(key, title, text="", **kw):
        banners.append((title, kw.get("sound")))
        real_alert(key, title, text, **kw)
    app.alert = alert
    now = 100000
    al.check_sensors(now)

    def state(st, dt):
        summ["sensors"][0]["state"] = st
        return dt

    # a sensor that drops in and out every few seconds: no banner, no sound
    for _ in range(10):
        now += state("lost", 2000)
        al.check_sensors(now)
        now += state("connected", 3000)
        al.check_sensors(now)
    assert _lost_sounds(app) == [] and banners == []
    # a real loss: quiet during the grace, then banner and sound at once
    now += state("lost", 1000)
    al.check_sensors(now)
    t0 = now
    while compat.ticks_diff(now, t0) < (A.SENSOR_GRACE_S - 1) * 1000:
        now += 1000
        al.check_sensors(now)
    assert _lost_sounds(app) == [] and banners == []
    for _ in range(40):
        now += 1000
        al.check_sensors(now)
    assert _lost_sounds(app) == [("sensor_lost", "queued")]
    assert banners == [("Heart rate sensor lost", "sensor_lost")]
    # back, and lost again within SENSOR_RATE_MS: neither banner nor sound
    now += state("connected", 1000)
    al.check_sensors(now)
    assert banners[-1] == ("Heart rate sensor connected", None)
    now += state("lost", 1000)
    for _ in range(A.SENSOR_GRACE_S + 5):
        now += 1000
        al.check_sensors(now)
    assert len(_lost_sounds(app)) == 1 and len(banners) == 2
    assert A.SENSOR_GRACE_S == 10 and A.SENSOR_RATE_MS == 300000


def test_sensor_loss_sound_without_banners_follows_the_same_decision(tmp_path):
    from c706.ui import alerts as A
    app, summ = _sensor_app(tmp_path, sound_sensor=True, alert_sensors=False)
    now = 100000
    for _ in range(3):
        app.alerts.poll(now)
        now += 1000
    summ["sensors"][0]["state"] = "lost"
    for _ in range(A.SENSOR_GRACE_S - 1):
        app.alerts.poll(now)
        now += 1000
    assert _lost_sounds(app) == []
    for _ in range(4):
        app.alerts.poll(now)
        now += 1000
    assert _lost_sounds(app) == [("sensor_lost", "queued")]
    assert app.banner is None and not app._notes


def test_sensor_loss_sound_is_off_by_default(tmp_path):
    from c706.ui import alerts as A
    app, summ = _sensor_app(tmp_path)
    assert app.audio.gate("sensor_lost") == "category"
    now = 100000
    app.alerts.check_sensors(now)
    summ["sensors"][0]["state"] = "lost"
    for _ in range(A.SENSOR_GRACE_S + 3):
        now += 1000
        app.alerts.check_sensors(now)
    # the banner still shows; the sound is gated by its category
    assert _lost_sounds(app) == [("sensor_lost", "category")]
    seen = [app.banner.title if app.banner else None] + [n[0] for n in app._notes]
    assert "Heart rate sensor lost" in seen


def test_power_off_switches_the_amplifier_off(tmp_path):
    from c706 import power
    app = H.make_app(tmp_path)
    app.hal.audio = SimAudio()
    app.audio.is_open = True
    steps = power.shutdown(app)
    assert steps[0] == "audio" and app.hal.audio.closes == 1


def test_main_starts_the_audio_task():
    import inspect
    from c706 import main
    assert 'spawn("audio", app.audio.run)' in inspect.getsource(main.main)


# ---------------------------------------------------------------- ES8311

class _Bus:
    def __init__(self, chip=(0x83, 0x11)):
        self.regs = {0xFD: chip[0], 0xFE: chip[1]}
        self.log = []

    def writeto_mem(self, addr, reg, buf):
        assert addr == 0x18 and len(buf) == 1
        self.regs[reg] = buf[0]
        self.log.append((reg, buf[0]))

    def readfrom_mem(self, addr, reg, n):
        return bytes([self.regs.get(reg, 0)])


def test_es8311_start_clocks_from_bclk_and_stays_muted():
    from c706.devices.es8311 import ES8311
    bus = _Bus()
    c = ES8311(bus)
    assert c.chip_id() == (0x83, 0x11)
    c.start()
    r = bus.regs
    assert r[0x00] & 0x40 == 0                   # slave
    assert r[0x01] & 0x80                        # MCLK from SCLK
    assert r[0x02] == 0x18                       # pre-multiplier x8
    assert (r[0x07], r[0x08]) == (0x00, 0xFF)    # 256 fs
    assert r[0x09] == 0x0C                       # 16-bit I2S in, unmuted port
    assert r[0x12] == 0x00                       # DAC up
    assert r[0x31] == 0x60 and r[0x32] == 0x00   # soft mute, lowest volume
    regs = [w[0] for w in bus.log]
    assert regs.index(0x00) < regs.index(0x12)   # CSM on before the DAC powers up
    c.volume(-8)
    assert r[0x32] == 0xBF - 16
    c.volume(10)
    assert r[0x32] == 0xBA                       # never above the vendor's maximum
    c.mute(False)
    assert r[0x31] == 0x00
    c.stop()
    assert r[0x31] == 0x60 and r[0x12] == 0x02 and r[0x32] == 0x00


def test_es8311_volume_register_range():
    from c706.devices import es8311 as E
    assert E.volume_reg(0) == E.volume_reg(5) == E.VOL_0DB + 2 * E.MAX_DB
    assert E.volume_reg(-95) == 0xBF - 190
    assert E.volume_reg(-200) == E.volume_reg(-95)
    for name in C.VOLUMES:
        assert 0 < E.volume_reg(C.VOLUMES[name]) <= 0xBA


def test_device_audio_config_and_make_audio():
    from c706.hal import device
    a = device.AUDIO
    assert (a["sck"], a["ws"], a["sd"], a["pa"]) == (46, 44, 43, 8)
    used = {device.NRF_TX, device.NRF_RX, device.GNSS_TX, device.GNSS_RX, device.I2C_SDA,
            device.I2C_SCL, device.SD_CLK, device.SD_CMD} | set(device.SD_DATA)
    assert not used & {46, 44, 43, 8, 45}
    assert 45 not in a.values()                  # the VDD_SPI strap is never touched
    assert device.make_audio(_Bus()) is not None
    assert device.make_audio(_Bus((0x12, 0x34))) is None
    assert device.make_audio(None) is None
    assert device.make_audio(_Bus(), cfg=None) is not None     # None: device.AUDIO


def test_self_test_tone_skips_without_configuration():
    import asyncio
    from c706.diag import steps

    class R:
        def __init__(self):
            self.status = None
            self.data = {}

        def set(self, st, msg):
            self.status = (st, msg)

    r = R()
    asyncio.run(steps.audio_tone(r, {"chip_id": "12 34"}))     # no codec answered
    assert r.status[0] == steps.WARN
    from c706.hal import device
    saved = device.AUDIO
    device.AUDIO = None
    try:
        r = R()
        asyncio.run(steps.audio_tone(r, {"chip_id": "83 11"}))
        assert r.status[0] == steps.SKIP
    finally:
        device.AUDIO = saved


@pytest.mark.parametrize("rate", [16000, 48000])
def test_render_rates(rate):
    assert len(synth.render("lap", rate)) == 2 * synth.samples("lap", rate)


# ---------------------------------------------------------------- routes

class _NavApp:
    def __init__(self):
        from c706 import compat
        from c706.telemetry.store import Telemetry
        self.root = None
        self.clock = compat.ManualClock(utc=1767268800, ticks=1000)
        self.tel = Telemetry(self.clock)
        self.settings = config.Settings(None, None, "test")
        self.stack = []
        self.popup = None
        self.page_index = 0
        self.route = None
        self.sounds = []
        self.alerts = []

        class _Ride:
            state = "running"

            def get(self, k):
                return None
        self.ride = _Ride()

    def sound(self, cue):
        self.sounds.append(cue)

    def alert(self, key, title, text="", kind="alert", persistent=False, sound=None):
        self.alerts.append((key, title))
        if sound is not None:
            self.sound(sound)


class _Matcher:
    state = "on"

    def __init__(self, total):
        self.total = total
        self.along = 0

    def update(self, *a):
        pass

    def left(self):
        return self.total - self.along


class _Route:
    def __init__(self, total, climbs):
        self.matcher = _Matcher(total)
        self.climbs = climbs           # [(start, end)]
        self.path = None

        class _Tr:
            def update(tr, along):
                for i in range(len(climbs)):
                    if climbs[i][0] <= along < climbs[i][1]:
                        return i
                return -1

            def to_top(tr):
                return None
        self.tracker = _Tr()

    def asc_left(self):
        return None


def _fix(app):
    """A new fix for the next Nav.tick() (the same fix is used only once)."""
    app.clock.advance(1000)
    app.tel.put("lat", 51.5)
    app.tel.put("lon", -0.1)


def test_route_end_and_climb_cues():
    from c706.route.nav import Nav
    app = _NavApp()
    nav = Nav(app)
    nav.active = _Route(5000, [(1000, 2000)])
    for along in range(0, 5001, 100):
        nav.active.matcher.along = along
        _fix(app)
        nav.tick()
    assert app.sounds == ["climb", "summit", "nav_arrive"]
    assert app.alerts == [("route_end", "End of route")]
    _fix(app)
    nav.tick()
    assert app.sounds.count("nav_arrive") == 1           # once per loaded route


def test_leaving_the_route_on_a_climb_is_not_a_summit():
    from c706.route.nav import Nav
    app = _NavApp()
    nav = Nav(app)
    nav.active = _Route(5000, [(1000, 2000)])
    _fix(app)
    nav.active.matcher.along = 1500
    nav.tick()
    nav.active.matcher.state = "off"
    _fix(app)
    nav.tick()
    assert nav._climb == -1                              # the climb ended without a cue
    assert app.sounds == ["climb"]
