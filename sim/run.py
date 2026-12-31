# SPDX-License-Identifier: GPL-3.0-or-later
"""Run the simulator.

Browser:   python -m sim.run [--tape FILE] [--speed N] [--port 8000]
Headless:  python -m sim.run --headless [--tape FILE] --duration 120
               --screenshot-every 30 --out DIR [--script "5:C,600:A"]

--tape takes a ride tape (.jsonl), a .gpx or a .fit file; without one a
synthetic 60-minute ride is generated (sim.synth). Headless mode runs as fast
as the CPU allows unless --speed is given, writes DIR/shot-<sec>.png every
--screenshot-every seconds of virtual time plus DIR/final.png and
DIR/summary.json, and exits 1 when the app crashed.

--script: comma-separated `time:action` items, time in virtual seconds:
  A..E or A..E:hold_s     key click (hold_s >= 1.26 gives a long press, the N74
                          first-hold time from the companion spec §5)
  tap:x:y                 touch tap
  swipe:x0:y0:x1:y1       touch drag over 0.3 s
  pause / play            the tape
  drop:hr|power|speed|radar, restore:...  sensor off/on
  bledrop:hr|power|csc|all, blerestore:...  emulated BLE sensor off/on
  axs:<fs>[:single|double|long]   AXS remote button "ANT+ Function fs" (default single)
  gnssloss / gnssok       GNSS signal
  gnss:clear|urban|tunnel|cold   live GNSS condition (cold: a cold start now)
  phone:next|prev|play|pause|toggle|away|back|pair|forget   the emulated iPhone

--link-port N serves the companion link (docs/design/link-protocol.md) on TCP
with the development key: on 7060 by default in browser mode, off headless
unless given; 0 turns it off. tools/c706sync.py and the iOS Simulator connect.

--wifi-port N: where the Wi-Fi hotspot's web app listens once it is started
from Menu > Phone > Wi-Fi hotspot (docs/design/wifi-admin.md): 8706 in the
browser mode, any free port headless. With --host 0.0.0.0 a phone on the LAN
can open it (development only: the address check then accepts any host).

--gnss-condition START:DUR:KIND (repeatable) scripts the GNSS sky by tape time:
urban (urban canyon), tunnel (no signal) or cold (a cold start at START).

The world has the emulated BLE sensors (hr, power, csc; discoverable, not
paired) and an SRAM AXS groupset (paired through the vendor sensor list) by
default: --ble-sensors '' and --no-axs leave them out; --quarq makes the ANT+
power meter a Quarq. An emulated iPhone (sim/phone_emu.py), already bonded,
serves Apple Media Service with a playlist whose tracks change every
--phone-track-s seconds (the track popup); --no-phone leaves it out.
"""

import argparse
import asyncio
import json
import os
import signal
import sys

import sim
from sim import clock as clockmod
from sim import png, synth

KEYS = {"A": 0, "B": 1, "C": 2, "D": 3, "E": 4}


def parse_script(text):
    items = []
    if not text:
        return items
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        f = part.split(":")
        try:
            t = float(f[0])
        except ValueError:
            raise SystemExit("bad script item (time): %s" % part)
        if len(f) < 2:
            raise SystemExit("bad script item: %s" % part)
        items.append((t, f[1], f[2:]))
    items.sort(key=lambda x: x[0])
    return items


async def run_script(s, items):
    from sim.server import SENSOR_TYPES
    for t, action, args in items:
        await asyncio.sleep(max(0.0, t - s.clock.monotonic()))
        a = action.upper()
        if a in KEYS:
            hold = float(args[0]) if args else 0.1
            asyncio.ensure_future(s.nrf.click(KEYS[a], hold))
        elif action == "tap":
            s.touch.press(int(args[0]), int(args[1]))
            await asyncio.sleep(0.1)
            s.touch.release()
        elif action == "swipe":
            x0, y0, x1, y1 = [int(v) for v in args[:4]]
            for i in range(11):
                s.touch.press(x0 + (x1 - x0) * i / 10, y0 + (y1 - y0) * i / 10)
                await asyncio.sleep(0.03)
            s.touch.release()
        elif action == "pause":
            s.player.pause()
        elif action == "play":
            s.player.play()
        elif action in ("drop", "restore"):
            for sen in s.nrf.sensors:
                if sen.devtype in SENSOR_TYPES.get(args[0] if args else "", ()):
                    sen.dropped = action == "drop"
        elif action in ("bledrop", "blerestore"):
            s.ble_drop(args[0] if args else "all", action == "bledrop")
        elif action == "axs":
            try:
                fs = int(args[0])
            except (IndexError, ValueError):
                fs = 0
            kind = args[1] if len(args) > 1 else "single"
            if not 1 <= fs <= 8 or not s.remote_press(fs, kind):
                s.log("script: axs needs a function 1..8, a press type and a groupset: %s"
                      % ":".join(args))
        elif action == "gnssloss":
            s.gnss.loss = True
        elif action == "gnssok":
            s.gnss.loss = False
        elif action == "gnss":
            if not args or not s.gnss_condition(args[0]):
                s.log("script: gnss needs clear, urban, tunnel or cold: %s" % ":".join(args))
        elif action == "phone":
            from sim import phone_emu
            if not args or not phone_emu.command(s, args[0]):
                s.log("script: phone needs next, prev, play, pause, toggle, away, back, pair "
                      "or forget (and --phone): %s" % ":".join(args))
        else:
            s.log("script: unknown action %s" % action)


def load_tape(path, minutes):
    if not path:
        return synth.generate(minutes=minutes)
    from sim import ingest
    return ingest.read_any(path)


def build_parser():
    ap = argparse.ArgumentParser(prog="python -m sim.run", description="C706 simulator")
    ap.add_argument("--tape", help="ride tape (.jsonl), .gpx or .fit; default: synthetic ride")
    ap.add_argument("--synth-minutes", type=float, default=60.0)
    ap.add_argument("--speed", type=float, default=None, help="time factor (default 1; headless: max)")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--headless", action="store_true")
    ap.add_argument("--duration", type=float, default=120.0, help="headless: virtual seconds to run")
    ap.add_argument("--screenshot-every", type=float, default=0.0)
    ap.add_argument("--out", default=os.path.join(sim.WORKDIR, "headless"))
    ap.add_argument("--script", default="")
    ap.add_argument("--workdir", default=sim.WORKDIR)
    ap.add_argument("--app", choices=("auto", "main", "demo"), default="auto")
    ap.add_argument("--paused", action="store_true", help="start with the tape paused")
    ap.add_argument("--seek", type=float, default=0.0, help="start the tape at this position (s)")
    ap.add_argument("--loop-tape", action="store_true")
    ap.add_argument("--real-utc", action="store_true", help="use the wall clock, not the tape's start time")
    ap.add_argument("--gnss-awake", action="store_true", help="GNSS outputs without the nRF wake command")
    ap.add_argument("--gnss-fix-delay", type=float, default=8.0)
    ap.add_argument("--gnss-wake-delay", type=float, default=1.0)
    ap.add_argument("--gnss-dropout", action="append", default=[], metavar="START:DUR",
                    help="GNSS loss window in tape seconds (repeatable)")
    ap.add_argument("--gnss-condition", action="append", default=[], metavar="START:DUR:KIND",
                    help="GNSS condition window in tape seconds, KIND urban, tunnel or cold "
                         "(cold: a cold start at START; repeatable)")
    ap.add_argument("--radar", action="store_true", help="add a rear radar with passing cars")
    ap.add_argument("--wav", default=None, metavar="DIR",
                    help="write every sound cue played as a WAV file into DIR")
    ap.add_argument("--separate-speed-cadence", action="store_true",
                    help="speed (123) and cadence (122) sensors instead of combined 121")
    ap.add_argument("--no-sensor-stream", action="store_true",
                    help="no IMU/baro stream (as after an ESP-only reset)")
    ap.add_argument("--kill-window", type=float, default=7.0,
                    help="ANT channels opened this soon after power-on are killed (s)")
    ap.add_argument("--battery", type=float, default=92.0)
    ap.add_argument("--drain", type=float, default=4.0, help="battery drain %%/h")
    ap.add_argument("--qnh", type=float, default=101325.0, help="sea-level pressure (Pa)")
    ap.add_argument("--no-paired-sensors", action="store_true",
                    help="do not write the vendor sensor list into an empty workdir")
    ap.add_argument("-v", "--verbose", action="store_true", help="print the simulator log")
    ap.add_argument("--ble-sensors", default="hr,power,csc",
                    help="emulated BLE sensors, comma-separated from hr, power, csc ('' for none)")
    ap.add_argument("--no-axs", action="store_true", help="no SRAM AXS groupset (ANT+ shifting)")
    ap.add_argument("--quarq", action="store_true",
                    help="the ANT+ power meter is a Quarq (crank torque pages, zero offset)")
    ap.add_argument("--link-port", type=int, default=None,
                    help="TCP port of the companion link (docs/design/link-protocol.md); "
                         "default 7060 in the browser mode, off headless; 0 = off")
    ap.add_argument("--link-host", default=None, help="address the link listens on (default --host)")
    ap.add_argument("--wifi-port", type=int, default=None,
                    help="port of the Wi-Fi hotspot's web app on --host once it is started from "
                         "Menu > Phone > Wi-Fi hotspot (docs/design/wifi-admin.md); default 8706 "
                         "in the browser mode, any free port headless")
    ap.add_argument("--phone", dest="phone", action="store_true", default=None,
                    help="emulated bonded iPhone with AMS (sim/phone_emu.py); default on in the "
                         "browser mode, off headless")
    ap.add_argument("--no-phone", dest="phone", action="store_false")
    ap.add_argument("--phone-track-s", type=float, default=60.0,
                    help="the emulated phone moves to the next track after this many seconds")
    return ap


def set_wifi(s, a, default_port):
    """Where the hotspot's web server binds (sim.hal_sim.SimNet)."""
    net = getattr(s.hal, "net", None)
    if net is None:
        return None
    port = getattr(a, "wifi_port", None)
    net.http_port = default_port if port is None else port
    net.http_host = a.host
    if a.host not in ("0.0.0.0", ""):
        net.ip = a.host
    else:
        net.any_host = True
    return net


def add_phone(s, a, default):
    """The emulated iPhone (sim/phone_emu.py), bonded, when asked for."""
    on = getattr(a, "phone", None)
    if on is None:
        on = default
    if not on:
        return None
    from sim import phone_emu
    return phone_emu.attach(s, bonded=True, track_s=getattr(a, "phone_track_s", 60.0))


async def start_link(s, a, default_port):
    """The companion link's TCP server (development key) on the running app."""
    port = a.link_port if a.link_port is not None else default_port
    if not port:
        return None

    def engine():
        app = getattr(s.hal, "app", None)
        if app is None:
            return None
        from c706.link.device import engine_for        # the app's current module
        return engine_for(app, dev_key=True)
    from c706.link import tcp
    host = a.link_host or a.host
    srv = await tcp.start(engine, host, port)
    s.log("sim: link on tcp %s:%d" % (host, port))
    return srv


def parse_gnss_conditions(items):
    """["START:DUR:KIND", ...] -> [(start_s, dur_s, kind)] (GnssEmu conditions)."""
    from sim.world import GNSS_CONDITIONS
    out = []
    for it in items:
        f = it.split(":")
        if len(f) != 3 or f[2] not in GNSS_CONDITIONS:
            raise SystemExit("bad --gnss-condition %r: want START:DUR:%s"
                             % (it, "|".join(GNSS_CONDITIONS)))
        try:
            out.append((float(f[0]), float(f[1]), f[2]))
        except ValueError:
            raise SystemExit("bad --gnss-condition %r: START and DUR are seconds" % it)
    return out


def make_sim(a, clock, tape):
    from sim.world import Simulator
    dropouts = []
    for d in a.gnss_dropout:
        st, du = d.split(":")
        dropouts.append((float(st), float(du)))
    conditions = parse_gnss_conditions(getattr(a, "gnss_condition", ()))
    kinds = tuple(k.strip() for k in a.ble_sensors.split(",") if k.strip())
    s = Simulator(
        tape, clock, workdir=a.workdir, app=a.app, gnss_parked=not a.gnss_awake,
        gnss_fix_delay_s=a.gnss_fix_delay, gnss_wake_delay_s=a.gnss_wake_delay,
        dropouts=dropouts, radar=a.radar, separate_speed_cadence=a.separate_speed_cadence,
        sensor_stream=not a.no_sensor_stream, kill_window_s=a.kill_window,
        battery_pct=a.battery, drain_pct_per_h=a.drain, qnh_pa=a.qnh, paused=a.paused,
        loop_tape=a.loop_tape, seed_sensors=not a.no_paired_sensors, ble_sensors=kinds,
        axs=not a.no_axs, quarq=a.quarq, gnss_conditions=conditions,
        log=(lambda line: print(line, flush=True)) if a.verbose else None)
    if getattr(a, "wav", None):
        s.hal.audio.wav_dir = a.wav
    return s


async def headless(a, clock, tape):
    s = make_sim(a, clock, tape)
    if a.seek:
        s.player.seek(a.seek)
    os.makedirs(a.out, exist_ok=True)
    link = await start_link(s, a, 0)
    add_phone(s, a, False)
    set_wifi(s, a, 0)
    s.start()
    asyncio.ensure_future(run_script(s, parse_script(a.script)))
    shots = []
    nxt = a.screenshot_every if a.screenshot_every > 0 else None
    t0 = clock.monotonic()
    while clock.monotonic() - t0 < a.duration:
        step = 1.0
        if nxt is not None:
            step = min(step, max(0.001, nxt - (clock.monotonic() - t0)))
        await asyncio.sleep(step)
        el = clock.monotonic() - t0
        if nxt is not None and el >= nxt - 1e-6:
            path = os.path.join(a.out, "shot-%04d.png" % int(round(nxt)))
            png.save(path, s.panel.gram, 320, 480)
            shots.append(path)
            nxt += a.screenshot_every
        if s.app_error:
            break
    final = os.path.join(a.out, "final.png")
    png.save(final, s.panel.gram, 320, 480)
    st = s.status()
    st["screenshots"] = shots + [final]
    st["log"] = s.logs[-200:]
    with open(os.path.join(a.out, "summary.json"), "w") as f:
        json.dump(st, f, indent=1)
    if link is not None:
        link.close()
    await s.shutdown()
    if s.app_error:
        sys.stderr.write(s.app_error)
        return 1
    return 0


async def interactive(a, clock, tape):
    from sim.server import Server
    s = make_sim(a, clock, tape)
    if a.seek:
        s.player.seek(a.seek)
    add_phone(s, a, True)
    net = set_wifi(s, a, 8706)
    srv = Server(s, a.host, a.port)
    port = await srv.start()
    link = await start_link(s, a, 7060)
    s.start()
    if a.script:
        asyncio.ensure_future(run_script(s, parse_script(a.script)))
    print("C706 simulator: http://%s:%d/  (app: %s, tape: %s, %.0f s)"
          % (a.host, port, s.app_name or "starting", tape.header.get("name", "?"), tape.duration),
          flush=True)
    if link is not None:
        print("companion link: tcp %s:%d (development key)" % (a.link_host or a.host,
                                                                a.link_port or 7060), flush=True)
    if net is not None:
        print("Wi-Fi hotspot web app: http://%s:%d/ once started from Menu > Phone > Wi-Fi hotspot"
              % (net.http_host, net.http_port), flush=True)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass
    await stop.wait()
    srv.close()
    if link is not None:
        link.close()
    await s.shutdown()
    return 0


def main(argv=None):
    sim.setup_paths()
    a = build_parser().parse_args(argv)
    tape = load_tape(a.tape, a.synth_minutes)
    utc0 = None
    if not a.real_utc and tape.start_utc is not None:
        utc0 = tape.start_utc + a.seek
    if a.headless:
        clock = clockmod.SimClock(speed=a.speed or 1.0, utc0=utc0, max_speed=a.speed is None)
        fn = headless
    else:
        clock = clockmod.SimClock(speed=a.speed or 1.0, utc0=utc0)
        fn = interactive
    with asyncio.Runner(loop_factory=lambda: clockmod.new_loop(clock)) as r:
        return r.run(fn(a, clock, tape))


if __name__ == "__main__":
    sys.exit(main())
