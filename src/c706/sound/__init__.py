# SPDX-License-Identifier: GPL-3.0-or-later
"""Sound cues: settings gate, priority queue and the playback task.

    snd = Sound(app)          # app.audio
    snd.cue("lap")            # gate, rate limit, queue; True when queued
    snd.silence()             # stop what plays and drop the queue
    snd.test("radar_fast")    # Sound settings > Test sounds: past the gate
    await snd.run()           # the "audio" task (c706.main): renders, plays,
                              # switches the amplifier off when idle

Gate (decision 261229-084205-54), in order: a known cue; the master switch
`sounds` (off silences everything, except radar vehicle cues when
`sound_radar_keep` is on, and the "test" cue the rider asks for by hand); the cue's category setting (cues.CATEGORIES;
"system" cues have none); the cue's minimum gap (cues.CUES gap_ms); a board
with audio (hal.audio, None when the board has none or its pins are not
configured). Each decision is kept in `history` (name, outcome), newest last.

Queue: at most QUEUE_MAX cues, highest priority first, then oldest first. A
cue with a higher priority than the one playing cuts it short (radar over
everything else); equal or lower ones wait, and a waiting cue older than
STALE_MS is dropped (a late lap beep only confuses). The same cue is never
queued twice; "radar" / "radar_fast" and "radar_clear" replace each other in
the queue. Key clicks are dropped when anything else plays or waits.

Playback: each cue is rendered once (sound.synth, yielding to the loop every
256 samples) into a pool of POOL_BYTES outside the GC heap
(c706.maps.arena.buffer: PSRAM on the device), then handed to
hal.audio.play() in DMA-sized pieces; the pool is emptied and refilled when a
new cue does not fit. hal.audio is opened (I2S, codec, amplifier) for the
first cue and closed IDLE_MS after the last one ended, so the amplifier draws
nothing between cues. A failed open() keeps the device closed for RETRY_MS.

Test plays (decision 261229-180354-92): test(name) plays any cue for the
rider to hear it, past the settings gate (master switch, category, gap) and
without touching the settings or the gaps of real cues. It still goes
through the queue and the device: one cue at a time, a real cue of higher
priority cuts it short, and a new test play replaces a waiting one and cuts
a playing one short.

HAL contract (docs/design/architecture.md): hal.audio.rate, open() -> bool,
close(), volume(db), tail_ms, await play(pcm, name, stop) -> True when the
whole buffer was queued (stop() returning True cuts it short).

Runs on MicroPython 1.29 and CPython 3.11+.
"""

from c706 import compat
from c706.sound import cues as C

QUEUE_MAX = 4
STALE_MS = 3000
IDLE_MS = 1500           # amplifier and codec off this long after the last cue ended
RETRY_MS = 60000         # after a failed open()
HISTORY = 16
POOL_BYTES = 96 * 1024   # rendered cues (3 s at 16 kHz); refilled when full
RADAR = ("radar", "radar_fast")


class Sound:
    def __init__(self, app):
        self.app = app
        self.queue = []          # [priority, seq, name, ticks, test]
        self._seq = 0
        self.playing = None      # name of the cue being played
        self._test = False       # it is a test play (test())
        self._loading = None     # name of a test play being rendered
        self._prio = -1
        self._stop = False
        self.last = {}           # name -> ticks of its last accepted cue
        self.history = []        # (name, outcome): play | queued | off | category | rate | none | ...
        self.played = []         # names handed to hal.audio, newest last (HISTORY kept)
        self.counts = {}         # outcome -> count
        self._cache = {}         # name -> memoryview of the pool
        self._pool = None
        self._mv = None
        self._used = 0
        self._evt = None
        self.is_open = False
        self._vol = None
        self._end = None         # ticks when the last cue stops sounding
        self._fail = None        # ticks of the last failed open()

    # ------------------------------------------------------------ gate

    def _get(self, key, default):
        try:
            return self.app.settings.get(key)
        except (KeyError, AttributeError):
            return default

    def device(self):
        return getattr(self.app.hal, "audio", None)

    def gate(self, name):
        """None when the cue may sound now, else the reason it may not."""
        c = C.CUES.get(name)
        if c is None:
            return "unknown"
        cat = c[0]
        if not self._get("sounds", True) and name != "test":
            if not (name in RADAR and self._get("sound_radar_keep", False)):
                return "off"
        if cat != "system":
            key = C.category_key(cat)
            if key is not None and not self._get(key, False):
                return "category"
        gap = c[2]
        if gap:
            t = self.last.get(name)
            if t is not None and compat.ticks_diff(self._now(), t) < gap:
                return "rate"
        if self.device() is None:
            return "none"
        return None

    def _now(self):
        clock = getattr(self.app, "clock", None)
        if clock is not None:
            return clock.ticks_ms()
        return compat.ticks_ms()

    def _note(self, name, outcome):
        h = self.history
        if len(h) >= HISTORY:
            h.pop(0)
        h.append((name, outcome))
        self.counts[outcome] = self.counts.get(outcome, 0) + 1

    # ------------------------------------------------------------ queue

    def cue(self, name):
        """Ask for a cue; True when it was queued."""
        why = self.gate(name)
        if why is not None:
            self._note(name, why)
            return False
        c = C.CUES[name]
        prio = c[1]
        now = self._now()
        q = self.queue
        if prio == C.P_KEY and (self.playing is not None or q):
            self._note(name, "busy")
            return False
        # one of each; radar and its clear replace each other
        i = 0
        while i < len(q):
            other = q[i][2]
            if other == name or (name in RADAR and other == "radar_clear") or \
                    (name == "radar_clear" and other in RADAR):
                q.pop(i)
            else:
                i += 1
        if len(q) >= QUEUE_MAX:
            # drop the lowest priority, newest waiting cue (maybe this one)
            low = 0
            for j in range(1, len(q)):
                if q[j][0] < q[low][0] or (q[j][0] == q[low][0] and q[j][1] > q[low][1]):
                    low = j
            if q[low][0] > prio:
                self._note(name, "full")
                return False
            self._note(q[low][2], "dropped")
            q.pop(low)
        self._seq += 1
        q.append([prio, self._seq, name, now, False])
        self.last[name] = now
        if self.playing is not None and prio > self._prio:
            self._stop = True        # pre-empt: play() returns at its next piece
        self._note(name, "queued")
        if self._evt is not None:
            self._evt.set()
        return True

    def test(self, name):
        """Play a cue because the rider asked to hear it (Sound settings >
        Test sounds): past the settings gate, with the settings and the gaps
        of real cues left as they are. A waiting test play is replaced and a
        playing one cut short; real cues keep their order (a higher priority
        one plays first and cuts a test play short). True when queued."""
        c = C.CUES.get(name)
        if c is None:
            self._note(name, "unknown")
            return False
        if self.device() is None:
            self._note(name, "none")
            return False
        self._drop_tests()
        self._loading = None
        prio = c[1]
        if self.playing is not None and (self._test or prio > self._prio):
            self._stop = True
        self._seq += 1
        # at most one test play waits, so the queue holds QUEUE_MAX + 1
        self.queue.append([prio, self._seq, name, self._now(), True])
        self._note(name, "test")
        if self._evt is not None:
            self._evt.set()
        return True

    def stop_test(self):
        """Drop a waiting test play and cut a playing one short."""
        self._drop_tests()
        self._loading = None
        if self.playing is not None and self._test:
            self._stop = True

    def testing(self):
        """Name of the test play that plays or waits, else None."""
        if self.playing is not None and self._test:
            return self.playing
        if self._loading is not None:
            return self._loading
        for e in self.queue:
            if e[4]:
                return e[2]
        return None

    def _drop_tests(self):
        q = self.queue
        i = 0
        while i < len(q):
            if q[i][4]:
                q.pop(i)
            else:
                i += 1

    def silence(self):
        """Stop the cue that plays and drop every waiting one (sounds off)."""
        for e in self.queue:
            self._note(e[2], "dropped")
        self.queue = []
        self._loading = None
        if self.playing is not None:
            self._stop = True

    def _next(self, now):
        """Pop the cue to play next (None when nothing is due)."""
        q = self.queue
        best = -1
        i = 0
        while i < len(q):
            if compat.ticks_diff(now, q[i][3]) > STALE_MS:
                self._note(q[i][2], "stale")
                q.pop(i)
                continue
            if best < 0 or q[i][0] > q[best][0] or \
                    (q[i][0] == q[best][0] and q[i][1] < q[best][1]):
                best = i
            i += 1
        if best < 0:
            return None
        return q.pop(best)

    def _stopped(self):
        return self._stop

    # ------------------------------------------------------------ render

    async def pcm(self, name, rate):
        """The rendered cue (a memoryview), from the cache or rendered now
        with a yield to the loop every synth.CHUNK samples."""
        import asyncio
        from c706.sound import synth
        mv = self._cache.get(name)
        if mv is not None:
            return mv
        n = 2 * synth.samples(name, rate)
        if self._pool is None:
            from c706.maps.arena import buffer
            self._pool = buffer(POOL_BYTES)
            self._mv = memoryview(self._pool)
            self._used = 0
        if n > len(self._pool):
            return None
        if self._used + n > len(self._pool):
            self._cache = {}        # full: start again (cues are re-rendered on use)
            self._used = 0
        off = self._used
        for _ in synth.steps(name, rate, self._mv, off):
            await asyncio.sleep(0)
        mv = self._mv[off:off + n]
        self._used = off + n
        self._cache[name] = mv
        return mv

    # ------------------------------------------------------------ device

    def _open(self, dev, now):
        if self.is_open:
            return True
        if self._fail is not None and compat.ticks_diff(now, self._fail) < RETRY_MS:
            return False
        try:
            ok = dev.open()
        except (OSError, ValueError, TypeError) as e:
            self._log("audio: open: %r" % (e,))
            ok = False
        if not ok:
            self._fail = now
            return False
        self._fail = None
        self.is_open = True
        self._vol = None
        return True

    def close(self):
        """Amplifier and codec off now (idle, power-off)."""
        if not self.is_open:
            return
        self.is_open = False
        dev = self.device()
        if dev is None:
            return
        try:
            dev.close()
        except (OSError, ValueError, TypeError) as e:
            self._log("audio: close: %r" % (e,))

    def _volume(self, dev):
        v = C.VOLUMES.get(self._get("sound_volume", "medium"), C.VOLUMES["medium"])
        if v != self._vol:
            try:
                dev.volume(v)
            except (OSError, ValueError, TypeError):
                pass
            self._vol = v

    def _log(self, msg):
        log = getattr(self.app.hal, "log", None)
        if log is not None:
            log(msg)

    async def play_one(self, name, test=False):
        """Open the device if needed and play one cue; True when it played
        to the end. `test`: a test play (test())."""
        dev = self.device()
        if dev is None:
            return False
        now = self._now()
        if not self._open(dev, now):
            self._note(name, "fail")
            return False
        self._volume(dev)
        if test:
            self._loading = name     # testing() reports it while it renders
        pcm = await self.pcm(name, dev.rate)
        if test:
            if self._loading is None:
                self._note(name, "dropped")    # replaced or stopped meanwhile
                return False
            self._loading = None
        if pcm is None:
            return False
        self.playing = name
        self._test = test
        self._prio = C.CUES[name][1]
        self._stop = False
        if len(self.played) >= HISTORY:
            self.played.pop(0)
        self.played.append(name)
        self._note(name, "play")
        try:
            done = await dev.play(pcm, name, self._stopped)
        except (OSError, ValueError, TypeError) as e:
            self._log("audio: play %s: %r" % (name, e))
            done = False
            self.close()
        self.playing = None
        self._test = False
        self._prio = -1
        self._stop = False
        tail = getattr(dev, "tail_ms", 0)
        self._end = compat.ticks_add(self._now(), tail)
        return bool(done)

    async def run(self):
        """The audio task: plays queued cues, closes the device when idle."""
        import asyncio
        self._evt = asyncio.Event()
        app = self.app
        while not getattr(app, "powered_off", False):
            now = self._now()
            e = self._next(now)
            if e is not None:
                await self.play_one(e[2], e[4])
                continue
            if self.is_open:
                if self._end is None or compat.ticks_diff(now, self._end) >= IDLE_MS:
                    self.close()
                    continue
                await asyncio.sleep(0.05)
                continue
            self._evt.clear()
            if self.queue:
                continue
            await self._evt.wait()
        self.close()
