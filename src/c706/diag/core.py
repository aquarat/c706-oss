# SPDX-License-Identifier: GPL-3.0-or-later
"""Self-test plumbing: the rig (drivers on the HAL), step runner, prompts,
screen helper and the report.

Every step is a coroutine run under asyncio.wait_for with its own time
limit, so a step waiting on a device that never answers ends as "timeout"
and the next step runs. A step stuck inside a blocking C call cannot be
cancelled that way; for that case the runner writes a breadcrumb
(<root>/c706/diag/progress.json) before each step, and the next run skips a
step that started and never finished (reported as "hung last run"), so the
rest still gets tested after a reset.
"""

import asyncio
import json

from c706 import compat
from c706.compat import ticks_diff

PASS = "pass"
WARN = "warn"
FAIL = "fail"
SKIP = "skip"
TIMEOUT = "timeout"
ERROR = "error"
UNCONFIRMED = "unconfirmed"     # needed the owner's eyes and nobody answered

REPORT_DIR = "c706/diag"
CAP_DIR = "c706/diag/cap"
PROGRESS = "progress.json"
LAST = "last-selftest.json"
MARK_STEP = "C706DIAG-STEP"
MARK_REPORT = "C706DIAG-REPORT"
MARK_ASK = "C706DIAG-ASK"
MARK_CAP = "C706DIAG-CAP"

KEY_YES = 0     # key A
KEY_NO = 1      # key B
KEY_NAMES = "ABCDE"

# ANT+ device types the nRF scan can report, by profile
ANT_PROFILES = ((120, "heart rate"), (11, "power"), (121, "speed+cadence"), (122, "cadence"),
                (123, "speed"), (34, "shifting"), (40, "radar"), (35, "light"),
                (17, "fitness equipment"), (128, "Di2"))


def hal_ticks(hal):
    """ms ticks of the HAL's clock (virtual in the simulator), else the system's."""
    c = getattr(hal, "clock", None)
    if c is not None and hasattr(c, "ticks_ms"):
        return c.ticks_ms()
    return compat.ticks_ms()


def stamp(clock=None):
    """YYYYMMDD-HHMMSS from the UTC clock, else t<ticks> (no time source yet)."""
    t = None
    if clock is not None:
        try:
            t = clock.utc()
        except (AttributeError, TypeError):
            t = None
    if t is None:
        return "t%08d" % (compat.ticks_ms() % 100000000)
    from c706.devices import timeutil
    y, mo, d, hh, mm, ss = civil(int(t), timeutil)
    return "%04d%02d%02d-%02d%02d%02d" % (y, mo, d, hh, mm, ss)


def civil(t, timeutil=None):
    if timeutil is None:
        from c706.devices import timeutil
    r = timeutil.civil_from_unix(t)
    return r[0], r[1], r[2], r[3], r[4], r[5]


def _jsonable(v):
    if isinstance(v, (bytes, bytearray, memoryview)):
        return " ".join(["%02X" % b for b in bytes(v)])
    if isinstance(v, tuple):
        return [_jsonable(x) for x in v]
    if isinstance(v, list):
        return [_jsonable(x) for x in v]
    if isinstance(v, dict):
        out = {}
        for k in v:
            out[str(k)] = _jsonable(v[k])
        return out
    if isinstance(v, float):
        if v != v:
            return None
        return round(v, 4)
    return v


# ---- the rig: drivers on the HAL, with taps -------------------------------------------


class Rig:
    """NrfLink, Gnss and AntManager over taps of the HAL streams, without the
    app. AntManager gets no storage root, so the owner's sensors.json is never
    read or written."""

    def __init__(self, hal, log=None):
        from c706.diag.tap import NmeaStats, TapStream
        self.hal = hal
        self.log = log
        self.clock = getattr(hal, "clock", None)
        self.t0 = self.ticks()
        self.link = None
        self.gnss = None
        self.ant = None
        self.nrf_tap = None
        self.gnss_tap = None
        self.nmea = NmeaStats()
        self.keys = []              # (t, idx, evt)
        self.frames = {}            # "t<type> c<cmd> <sub>" -> count
        self.frame_ms = {}          # same key -> [first, last, n]
        self.errors = {}
        self.tasks = []
        self.fix_ms = None
        if getattr(hal, "nrf_uart", None) is not None:
            try:
                from c706.devices.nrf import NrfLink
                self.nrf_tap = TapStream(hal.nrf_uart, self.clock)
                self.link = NrfLink(self.nrf_tap, None, clock=self.clock, utc=None, log=log)
                self.link.add_frame_handler(self._count)
                self.link.add_key_handler(self._key)
            except Exception as e:
                self.errors["nrf"] = repr(e)
                self.link = None
        if getattr(hal, "gnss_uart", None) is not None:
            try:
                from c706.devices.gnss import Gnss
                self.gnss_tap = TapStream(hal.gnss_uart, self.clock)
                self.gnss_tap.on_rx.append(self.nmea)
                power = self.link.gps_power if self.link is not None else None
                self.gnss = Gnss(self.gnss_tap, None, self.clock, None, log, power=power)
                # the self-test and captures see every sentence: the receiver's
                # default output ($PAIR062,-1,0: GSV every fix, GLL, VTG, ZDA
                # on) after an app session that slowed or trimmed it; the
                # receiver keeps rates across an ESP reset (decisions
                # 261230-110, 261231-198)
                self.gnss.gsv_slow = 1
                self.gnss.output_defaults = True
            except Exception as e:
                self.errors["gnss"] = repr(e)
                self.gnss = None
        if self.link is not None:
            try:
                from c706.devices.ant import AntManager
                self.ant = AntManager(self.link, None, root=None, clock=self.clock, log=log)
            except Exception as e:
                self.errors["ant"] = repr(e)
                self.ant = None

    def ticks(self):
        if self.clock is not None:
            return self.clock.ticks_ms()
        return compat.ticks_ms()

    def since(self):
        return ticks_diff(self.ticks(), self.t0)

    def _count(self, type_, cmd, p):
        sub = p[0] if len(p) else -1
        if cmd == 0x10 and sub == 0xF1 and len(p) > 1:
            key = "t%d c%02X F1.%02X" % (type_, cmd, p[1])
        else:
            key = "t%d c%02X %02X" % (type_, cmd, sub & 0xFF)
        self.frames[key] = self.frames.get(key, 0) + 1
        now = self.ticks()
        e = self.frame_ms.get(key)
        if e is None:
            self.frame_ms[key] = [now, now, 1]
        else:
            e[1] = now
            e[2] += 1
        return False

    def period_ms(self, key):
        """Average interval of a frame kind, or None with fewer than 3 frames."""
        e = self.frame_ms.get(key)
        if e is None or e[2] < 3:
            return None
        return ticks_diff(e[1], e[0]) // (e[2] - 1)

    def _key(self, idx, evt):
        self.keys.append((self.ticks(), idx, evt))
        if len(self.keys) > 200:
            del self.keys[:100]

    async def _watch(self):
        """Times of first events, polled every 250 ms (steps may run later)."""
        self.fix_ms = None
        while True:
            g = self.gnss
            if g is not None and self.fix_ms is None and g.fix >= 2:
                self.fix_ms = self.since()
            await asyncio.sleep(0.25)

    def start(self):
        self.fix_ms = None
        self.tasks.append(asyncio.create_task(self._watch()))
        if self.link is not None:
            self.tasks.append(asyncio.create_task(self.link.run()))
        if self.gnss is not None:
            self.tasks.append(asyncio.create_task(self.gnss.run()))
        if self.ant is not None:
            self.tasks.append(asyncio.create_task(self.ant.run()))

    def stop(self):
        for t in self.tasks:
            t.cancel()
        self.tasks = []


# ---- screen ---------------------------------------------------------------------------


class Screen:
    """Drawing helpers on hal.display; .ok is False when there is no surface
    or gfx, and every call then does nothing."""

    BLACK = 0x0000
    WHITE = 0xFFFF
    RED = 0xF800
    GREEN = 0x07E0
    BLUE = 0x001F
    YELLOW = 0xFFE0
    GREY = 0x8410

    def __init__(self, hal):
        self.hal = hal
        self.disp = getattr(hal, "display", None)
        self.s = getattr(self.disp, "surface", None) if self.disp is not None else None
        self.ok = False
        self.fonts = None
        if self.s is not None:
            try:
                from c706 import fonts
                fonts.get("ui18")
                self.fonts = fonts
                self.ok = True
            except Exception:
                self.ok = False

    def font(self, name):
        return self.fonts.get(name)

    def flush(self, x=0, y=0, w=320, h=480):
        if self.disp is None:
            return None
        t0 = compat.ticks_ms()
        r = self.disp.flush(x, y, w, h)
        el = ticks_diff(compat.ticks_ms(), t0)
        if isinstance(r, (int, float)) and r > 0:
            return r
        return el

    def text(self, s, x, y, c=0xFFFF, font="ui18"):
        if not self.ok:
            return 0
        f = self.font(font)
        return self.s.text(f, s, x, y, c)

    def lines(self, lines, y=8, c=0xFFFF, font="ui18", bg=0x0000, x=8):
        if not self.ok:
            return y
        f = self.font(font)
        for ln in lines:
            self.s.fill_rect(0, y, 320, f.height, bg)
            self.s.text(f, ln, x, y, c)
            y += f.height
        return y

    def wrap(self, s, font="ui18", width=304):
        if not self.ok:
            return [s]
        f = self.font(font)
        out = []
        cur = ""
        for word in s.split(" "):
            t = word if not cur else cur + " " + word
            if f.measure(t) <= width or not cur:
                cur = t
            else:
                out.append(cur)
                cur = word
        if cur:
            out.append(cur)
        return out

    def band(self, text, y=None, bg=0x0010, c=0xFFFF):
        """A prompt band (wrapped text + the key legend); returns its rect."""
        if not self.ok:
            return None
        f = self.font("ui18")
        lines = self.wrap(text) + ["A = yes     B = no"]
        h = len(lines) * f.height + 12
        if y is None:
            y = 480 - h
        self.s.fill_rect(0, y, 320, h, bg)
        yy = y + 6
        for ln in lines:
            self.s.text(f, ln, 8, yy, c)
            yy += f.height
        self.flush(0, y, 320, h)
        return (0, y, 320, h)

    def clear(self, c=0x0000):
        if self.s is not None:
            self.s.fill(c)


# ---- prompts --------------------------------------------------------------------------


class Prompter:
    """Yes/no questions for the owner: key A = yes, key B = no (clicks), or
    y / n typed on the console (when stdin polling works). With
    interactive=False every question not in `answers` is "not asked"."""

    def __init__(self, rig, screen, interactive=True, answers=None, timeout_s=25,
                 stdin=False, log=print):
        self.rig = rig
        self.screen = screen
        self.interactive = interactive
        self.answers = answers or {}
        self.timeout_s = timeout_s
        self.log = log
        self.asked = []
        self._poll = None
        if stdin:
            try:
                import select
                import sys
                p = select.poll()
                p.register(sys.stdin, select.POLLIN)
                self._poll = p
                self._stdin = sys.stdin
            except (ImportError, OSError, AttributeError, ValueError):
                self._poll = None

    def _stdin_char(self):
        if self._poll is None:
            return None
        try:
            if self._poll.poll(0):
                return self._stdin.read(1)
        except (OSError, ValueError):
            self._poll = None
        return None

    async def wait_keys(self, t_from, timeout_ms, want=None):
        """Next key click after t_from: idx, or None at timeout. want: set of idx."""
        rig = self.rig
        waited = 0
        while waited < timeout_ms:
            if rig is not None:
                for t, idx, evt in rig.keys:
                    if ticks_diff(t, t_from) >= 0 and evt == 1 and (want is None or idx in want):
                        return idx
            c = self._stdin_char()
            if c in ("y", "Y", "a", "A"):
                return KEY_YES
            if c in ("n", "N", "b", "B"):
                return KEY_NO
            await asyncio.sleep(0.05)
            waited += 50
        return None

    async def ask(self, key, question, band_y=None, timeout_s=None):
        """'yes' | 'no' | 'timeout' | 'not_asked'."""
        if key in self.answers:
            a = self.answers[key]
            if callable(a):
                a = a()
            self.asked.append((key, question, a))
            return a
        if not self.interactive:
            self.asked.append((key, question, "not_asked"))
            return "not_asked"
        self.log("%s %s: %s [key A = yes, key B = no; or type y / n]" % (MARK_ASK, key, question))
        if self.screen is not None:
            try:
                self.screen.band(question, band_y)
            except Exception:
                pass
        t_from = self.rig.ticks() if self.rig is not None else compat.ticks_ms()
        to = self.timeout_s if timeout_s is None else timeout_s
        idx = await self.wait_keys(t_from, to * 1000, (KEY_YES, KEY_NO))
        a = "timeout" if idx is None else ("yes" if idx == KEY_YES else "no")
        self.asked.append((key, question, a))
        self.log("%s %s -> %s" % (MARK_ASK, key, a))
        return a

    async def tell(self, key, text, timeout_s=None):
        """Show an instruction and wait for key A (or 'y'); False at timeout."""
        a = await self.ask(key, text + " (A when ready)", timeout_s=timeout_s)
        return a == "yes"


# ---- steps and report ------------------------------------------------------------------


class Result:
    def __init__(self, name, report):
        self.name = name
        self.status = PASS
        self.data = {}
        self.notes = []
        self.ms = 0
        self._report = report

    def fact(self, key, value):
        self._report["facts"][key] = _jsonable(value)

    def note(self, msg):
        self.notes.append(msg)

    def set(self, status, note=None):
        order = (PASS, SKIP, UNCONFIRMED, WARN, TIMEOUT, FAIL, ERROR)
        if order.index(status) > order.index(self.status) or self.status == PASS:
            self.status = status
        if note:
            self.notes.append(note)

    def to_json(self):
        return {"name": self.name, "status": self.status, "ms": self.ms,
                "data": _jsonable(self.data), "notes": self.notes}


class Context:
    def __init__(self, hal, rig, screen, prompter, opts, log, report):
        self.hal = hal
        self.rig = rig
        self.screen = screen
        self.prompter = prompter
        self.opts = opts
        self.log = log
        self.report = report

    def opt(self, k, default=None):
        v = self.opts.get(k)
        return default if v is None else v

    async def ask(self, key, question, band_y=None, timeout_s=None):
        return await self.prompter.ask(key, question, band_y, timeout_s)


def _root(hal):
    return getattr(hal, "storage_root", None)


def progress_path(hal):
    r = _root(hal)
    return compat.join(r, REPORT_DIR + "/" + PROGRESS) if r else None


def read_progress(hal):
    p = progress_path(hal)
    if p is None:
        return None
    t = compat.read_text(p)
    if not t:
        return None
    try:
        d = json.loads(t)
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def write_progress(hal, doc):
    p = progress_path(hal)
    if p is None:
        return False
    try:
        compat.makedirs(compat.join(_root(hal), REPORT_DIR))
        compat.atomic_write(p, json.dumps(doc))
        return True
    except OSError:
        return False


async def run_step(ctx, name, fn, timeout_s):
    r = Result(name, ctx.report)
    ctx.log("%s %s start (limit %d s)" % (MARK_STEP, name, timeout_s))
    write_progress(ctx.hal, {"step": name, "done": False, "steps": ctx.report["_order"]})
    t0 = hal_ticks(ctx.hal)
    try:
        await asyncio.wait_for(fn(ctx, r), timeout_s)
    except asyncio.TimeoutError:
        r.set(TIMEOUT, "no result within %d s" % timeout_s)
    except asyncio.CancelledError:
        raise
    except Exception as e:
        from c706.diag.crashlog import format_exc
        r.set(ERROR, repr(e))
        r.data["traceback"] = format_exc(e)
    r.ms = ticks_diff(hal_ticks(ctx.hal), t0)
    ctx.log("%s %s %s %d ms %s" % (MARK_STEP, name, r.status, r.ms, "; ".join(r.notes)))
    return r


def save_report(hal, report, log=None):
    """Write the report to <root>/c706/diag/selftest-<stamp>.json and
    last-selftest.json; returns the path or None."""
    r = _root(hal)
    if r is None:
        return None
    d = compat.join(r, REPORT_DIR)
    try:
        compat.makedirs(d)
        text = json.dumps(report)
        path = compat.join(d, "selftest-%s.json" % report.get("stamp", "x"))
        compat.atomic_write(path, text)
        compat.atomic_write(compat.join(d, LAST), text)
        return path
    except OSError as e:
        if log is not None:
            log("report write failed: %r" % (e,))
        return None
