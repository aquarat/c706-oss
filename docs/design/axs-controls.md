# SRAM AXS, remote buttons and Quarq

What the firmware does with an SRAM AXS groupset (gears, batteries, the extra buttons) and a
Quarq power meter, how it is built and tested, and what still needs the owner's bike. Research
and sources are in `docs/research/sram-axs-quarq.md`. Decisions:

- `261228-003832-18-axs-buttons-over-ant-shifting-events`
- `261228-003833-18-remote-buttons-act-as-keys`
- `261228-003834-18-quarq-over-ant-with-ble-zero-fallback`

## Evidence levels

| feature | level |
|---|---|
| AXS gears (page 1 [3]/[4]) | the Magene vendor firmware decodes it this way (c606-oss RE); not run on our unit |
| AXS batteries per component (page 0x52, component ids) | page layout from the vendor firmware; component ids from spec paraphrases (RadiANT, openant-go, Garmin forum quoting the spec) |
| battery request per component (page 70 `46 FF FF <id> FF 04 52 01`) | spec paraphrase; the vendor firmware sends page 70 the same way for page 0xF5 |
| AXS buttons = page 2 function-set events | **inferred**: vendor setup guides ("ANT+ Function n") + spec paraphrases; no capture of a real groupset exists |
| pages 3 (function-set config), 4 (trim), 5 (API level), 0x4E/0x4F | spec paraphrases, untested |
| remote button → action mapping, learn screen, capture | ours, tested on the host and under the MicroPython unix port |
| ANT+ power calibration (page 0x01: 0xAA / 0xAB, answers 0xAC / 0xAF / 0x12) | public profile via quarqd and GoldenCheetah; untested on a meter |
| BLE zero offset (CPS control point 0x0C) | Bluetooth SIG spec; done by the BLE agent's CPS client; whether Quarq supports it is unknown |
| AXS BLE advert battery (`c706.ble.axs_adv`) | reverse-engineered by others; untested; not wired to anything yet |

## How it works

### AXS on ANT+ (`src/c706/devices/axs.py`)

`AxsShifting` extends the ported `ant_profiles.Shifting` and is what `make_decoder` returns
for device type 34 (a marked edit in `ant_profiles.py`). It decodes the following pages; the
byte tables are in the module header:

- **0x01** gears and failure counts. The gears get teeth from the configured drivetrain.
- **0x02** events. A new event count yields up to five events, oldest first, emitted as
  `("button", (function set, "single" | "double" | "long"))`. Events already in the first
  page heard are ignored. Id 15 + system gives `("config", None)`.
- **0x03 / 0x04 / 0x05** config, trim and API level.
- **0x4E / 0x4F** component info.
- **0x52** batteries per component.

Pages it does not know are counted and the last one is kept, for the learn screen. Once a
second its `tick()` asks the rear derailleur, front derailleur and both shifters for their
battery (page 70, one every 3 s). After that it asks only the components that answered, once
a minute.

Telemetry:

- `gears` = (front, rear, front teeth, rear teeth). Teeth are 0 until a drivetrain is chosen;
  presets are in `CHAINRINGS` / `CASSETTES`, stored in `<root>/c706/config/drivetrain.json`.
- `gear_counts`.
- `bat_shift`: % of the weakest component.
- `bat_axs_<rd|fd|left|right|...>`: % per component. The % comes from the battery status the
  component reports (new 100, good 80, ok 50, low 20, critical 5). The volts are kept too, but
  no SRAM capacity curve is public.
- `shift_batteries`: tuple of (key, name, %, volts, status text).
- `shift_failures`.
- `bat_shift_v`: from the ported code.

The battery channels never go stale (`axs.define_channels`). A component going low or
critical raises `("battery_low", ...)` once per level, shown as a "Low battery" banner.

`AntManager` (marked edits in `ant.py`) adds three things:

- `add_event_handler(cb(sensor, kind, data))`, which forwards decoder events;
- `send_page(dev_type, page)`, used for calibration;
- `page_tap`, a raw page hook for the capture.

Stock nRF fit (ANT agent, 2026-12-28; companion spec §8 "Stock application fit", offline
analysis of N74 1.156, unverified on hardware): channel 10 passes page 0x02 including repeated
events and the page-70 request for 0x52 reaches the radio call; channel 4 accepts the manual zero
and both auto-zero payloads. Regression tests through real nRF frames in
`tests/test_ant_channels.py`: two event counters followed by a repeated page give one
Function 2 press; the first tick sends `46 FF FF 02 FF 04 52 01` on type 34; `01 AA`,
`01 AB 01`, `01 AB 00` go out unchanged; `01 AC FF FF FF FF FE FF` decodes as success, offset −2.
Calibration rules (devices.md "ANT channel handling"): `send_page` refuses a second `01 AA` /
`01 AB` to the meter while one has had no answer for less than 15 s; `ant_bridge.calibrate()`
never repeats a request after a timeout and accepts only an answer received after the request
through the same channel binding (a reopen or a power-on exchange in between gives "No answer").
A `01 AC` / `01 AF` with no request in flight is the meter's own auto zero (a Quarq sends one
every few minutes while coasting, seen on the owner's ride, 2026-12-29): `AntManager` logs it and
passes it on as `"auto_calibration"`, which raises no banner; only the answer to a request shows
"Power meter zeroed" / "Power meter zero failed".
The ANT+ "Zero offset now" in the power menu uses `send_page` directly: a second press while one
is in flight shows "Not connected" (send refused), and the auto-zero toggle still sets
`decoder.auto_zero` before the meter confirms it (open item for the UI owner).

### Remote buttons (`src/c706/controls.py`)

`RemoteControls(root, clock, sink)` is created by the app (`App._init_controls`, a marked
block in `app.py`). Setting `app.ant` subscribes it to the ANT manager's events. Producers
call one of:

- `press(id, press)`: already classified, as AXS sends them;
- `tap(id)`: no press type; single or double is decided by a 400 ms window, which only delays
  a single press when that button has a double-press action;
- `edge(id, down)`: raw edges; long after 700 ms.

Every press is queued as `(EV_REMOTE, id, press)` in `app.events`. Banners from producers are
queued as `(EV_NOTE, title, text)`. In the UI task `App.handle` passes these (event types
≥ 20) to `controls.handle_event`.

That looks up `controls.json`. Actions with a key equivalent go back through `App.handle` as
that key event:

| action | key event |
|---|---|
| next page | D click |
| previous page | E click |
| lap, back | A click |
| start/pause, select | C click |
| page menu | B click |

So a remote button behaves exactly like the key on every screen. The other actions are page N
(closes menus first), map zoom in / out (map page only), backlight toggle, sounds on / off
(`App.toggle_sounds`, with its "Sounds on" / "Sounds off" banner; decision 261229-084205-54),
music play-pause / next / previous (`app.media.command`), and dismiss popup or banner. Remote presses wake a dark
backlight like keys do.

Button ids: `axs:f<n>` for "ANT+ Function n". Defaults:

| button | single | double | long |
|---|---|---|---|
| Function 1 | previous page | page 1 | nothing |
| Function 2 | next page | page 1 | nothing |
| any other ("*") | next page | previous page | nothing |

`<root>/c706/config/controls.json`:

```json
{"version": 1,
 "buttons": {"*": {"single": "next_page", "double": "prev_page", "long": "none"},
             "axs:f1": {"single": "prev_page", "long": "lap"}},
 "labels": {"axs:f1": "Function 1"},
 "double_ms": 400, "long_ms": 700}
```

Unknown actions, presses and out-of-range timings are dropped on load. A broken file leaves
the defaults.

### Menus (`src/c706/ui/remote_menu.py`)

`axs_menu(app)` is "AXS & power"; the main menu entry is added by the BLE agent as "Remote
buttons". It contains:

- **Remote buttons**: every known button, then per press type a choice of action, plus reset.
- **Learn a button**: while open, remote events go to this screen instead of their actions.
  It shows the last five (button, press, mapped action), the shifting page numbers seen with
  counts, the API level and the last page we do not decode. C opens the last button's
  settings. A goes back.
- **AXS status**: gears, API level, trim, shifts, failures, every component's battery and
  volts, enabled press types per function set.
- **Chainrings** and **Cassette** presets.
- **Power meter**: Quarq / SRAM name from the manufacturer id, "Zero offset now" (ANT+ page
  0x01 0xAA; the result, offset and a banner come back from the 0xAC / 0xAF answer; 10 s
  timeout), last offset, auto zero toggle (only once the meter reported auto-zero support),
  battery volts. When the meter feeding `power` is a BLE one (`SensorManager.power_source()`,
  the arbiter's owner; with no fresh owner the ANT+ meter first), the same item zeroes that one
  through the sensor manager (`c706.ble.quarq.zero` → `SensorManager.calibrate` → the CPS
  client), also when an ANT+ meter is connected too (decision 261228-011036-19).
- **Record ANT+ pages**: the capture (below).

### Simulator (`sim/ant_pages.py`, `sim/nrf_emu.py`)

`AxsGroupset` (type 34, device 5001) is in the world by default when the tape has speed
(`default_sensors(..., axs=True)`). It emulates a 2x12 groupset (48/35, 10-33):

- it shifts one sprocket per 1.2 s towards the gear that gives the tape's cadence at the tape's
  speed, and changes chainring with hysteresis, so climbs end up in big sprockets;
- it sends pages 1, 2, 3, 5 and 0x52 on the profile's schedule and answers page-70 battery
  requests;
- it has four batteries (the left shifter "ok", the rest "good").

`NrfEmu.remote_press(fs, kind)` presses a button; the browser page has Function 1-3 x
single / double / long buttons and the keys `[` `]` `\` (Shift long, Alt double), and
headless scripts take `axs:<fs>[:kind]` (sim.md). `--no-axs` leaves the groupset out.

`Quarq` (opt-in: `--quarq`, `Simulator(quarq=True)`, `default_sensors(..., quarq=True)`) sends:

- crank torque 0x12 three slots in four and 0x10 with balance 48 % in the fourth;
- manufacturer 7 and a battery page;
- answers to manual zero (offset 312 ± a few, drifting) and auto-zero set.

## Testing

`.venv/bin/python -m pytest tests/test_axs_*.py tests/test_controls_*.py -q` (30 tests, about
0.2 s on the arm64 host):

- `test_axs_decoder.py`:
  - every page;
  - event dedup, ordering, rollover and the 5-event clamp;
  - batteries and the one-time low warning;
  - the request rotation;
  - the manager's event, send_page and page tap paths through real nRF frames;
  - power calibration pages;
  - the drivetrain file;
  - the AXS advert parser;
  - the BLE zero through a fake sensor manager.
- `test_controls_remote.py`:
  - defaults, persistence and bad files;
  - tap / double / long classification;
  - the app path: pages, menus, page N, ride start / lap, backlight, music, dismiss, banners,
    map zoom;
  - the learn screen assigning a button;
  - the power menu over ANT+ (fake manager) and BLE;
  - the capture file.
- `test_axs_sim.py`:
  - the emulated groupset on the flat and on a climb;
  - buttons, batteries and requests;
  - the Quarq pages and calibration;
  - the whole app headless on the simulator: gears and four component batteries through the
    nRF emulator, two AXS buttons paging forward and back, a zero offset round trip from the
    menu to the emulated meter and back as a banner.
- `test_axs_mpy.py`: the decoder, the controls, the request path and the BLE helpers under the
  MicroPython unix port (32-bit floats, ticks wrapping), with results identical to CPython.

The module import gate (`tests/test_build_mpunix.py`) covers all new modules.

## Not done

- Nothing has run against a real AXS groupset or Quarq. Page 2 in particular is unconfirmed;
  so is whether the vendor nRF forwards page 2 and acknowledged replies.
- Tooth counts from the groupset (Garmin shows them; the page is unknown, possibly SRAM
  private page 0xF5).
- ANT+ Controls (type 16) remotes: they need the head unit to be the channel master, which the
  vendor nRF firmware is not known to support.
- AXS over BLE (encrypted proprietary bond); the passive advert battery parser is not wired to
  a scan.
- Quarq temperature or live offset: no public page.

Done in the integration (2026-12-28): FIT gear-change events and a FIT `device_info` per
component battery (telemetry.md, "Recording"); data fields `gear_front`, `gear_rear`,
`bat_axs` (lowest component), `bat_axs_rd` / `_fd` / `_left` / `_right`, `shift_batteries`
(text), `shift_failures` (telemetry.md, "Sources"); a cog icon in the status bar for a paired
shifting system (ui.md); browser and script controls for the buttons (sim.md).

## Bring-up checklist (owner's bike)

1. **AXS app**:
   - update the groupset firmware;
   - Bike → Configure Controls: assign the extra buttons to ANT+ Function 1 (left) and 2
     (right), short press, and long press if wanted.
2. **Pair**: Sensors → Search, wake the derailleur, pick "Shifting <n>" (the ANT+ id on the
   derailleur cage). AXS & power → AXS status shows the gears.
3. **Gears**: shift through the cassette. The rear index should go 1 (largest sprocket) to 12
   and the front 1 (small ring) to 2. Choose the chainrings and cassette; the gear-teeth field
   should match the bike.
4. **Batteries**: within a minute AXS status lists the derailleur(s) and both shifters with
   volts. Compare with the AXS app.
5. **Buttons**:
   - open Learn a button and press each button short and long;
   - every press should show "Function n single / long";
   - if nothing shows, turn Record ANT+ pages on and repeat;
   - check the "Pages seen" line for 02 (no 02 means the system is API level 0 or the nRF
     drops the page) and "Other page" for any SRAM private page (0xF3?).
6. **Ride**: Function 2 pages forward, Function 1 back, from ride pages; inside menus they
   move the selection (like D / E).
7. **Quarq**:
   - pair as ANT+ power;
   - AXS & power → Power meter shows "ANT+ Quarq <n>";
   - zero with no weight on the pedals: expect an offset within ±500 and a banner;
   - zero again: within about 50;
   - check whether an Auto zero toggle appears and whether 0x13 / 0x12 pages show up in the
     capture.
8. **Captures**:
   - copy `<root>/c706/logs/ant-capture-*.txt` off the eMMC;
   - also take an nRF Connect (iPhone) export of the derailleur's advert and GATT table, without
     bonding;
   - fix `axs.py` tables from them and record the result here with the date.
