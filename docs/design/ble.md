# BLE: hal.ble, sensor profiles and the sensor manager

Code: `src/c706/ble/` (radio layer and profiles), `src/c706/sensors/` (one sensor list over
ANT+ and BLE), `src/c706/ui/sensors_menu.py` (screens), `sim/ble_emu.py` (emulated radio and
peripherals). SRAM AXS and Quarq specifics live in `src/c706/ble/axs*.py` / `quarq*.py`
(separate owner) and plug in through the profile registry below.
Decision: 261228-002415-17 (raw `bluetooth` IRQ API, not aioble; connection budget).

Evidence words as in devices.md: everything here is **public spec** (Bluetooth GATT
specifications) or **ours**, tested on the host and under the MicroPython unix port against
the emulator. Nothing has run against a real radio or a real sensor yet.

## Layers

```
 sensor manager (c706.sensors)  one list of paired sensors (ANT+ and BLE), sensors.json,
        |                       reconnect with backoff, priority between sources, status
 profile clients (c706.ble.hrs / cps / csc / client.Battery / axs* / quarq*)
        |                       parse values, publish telemetry out(ch, value, prio)
 hal.ble = c706.ble.central.Central
        |                       scan owners, connect, GATT client, pairing, bond store
 radio: bluetooth.BLE() (device, NimBLE)  |  sim.ble_emu.Radio (simulator, emulated peers)
```

The simulator does not replace `Central`: it replaces the `bluetooth.BLE` object under it, with
the same methods and IRQ events (tuple layouts of MicroPython 1.29's NimBLE binding). So the
IRQ dispatcher, the queues, the parsers and the manager are the code that runs on the C706, and
the emulated peripherals produce the profile byte formats (advertising data, attribute tables,
measurement values, control point indications).

## hal.ble (`c706.ble.central`)

`hal.ble` is a `Central` or `None`. The HAL creates it: on the device
`c706.hal.device.make_ble(root)` builds `Central(bluetooth.BLE(), bluetooth.UUID,
<root>/c706/config/ble_secrets.json)` in `DeviceHAL.__init__` (the radio stays off until the
sensor manager's `start()`; `None` when the build has no `bluetooth` module). In the simulator
`SimHal.ble` is always a `Central` over the emulated radio (`SimHal.radio()`), rebuilt after
every reboot; `sim.ble_emu.attach()` adds the emulated sensors to that radio.

UUIDs everywhere are canonical (`c706.ble.uuids.canon`): an `int` for 16/32-bit and Bluetooth-base
UUIDs (`0x180D`), a lowercase string for other 128-bit UUIDs. Addresses are 6 `bytes` in
MicroPython order (most significant first); `adv.addr_str()` gives `"aa:bb:cc:dd:ee:ff"`.

```
ble = hal.ble
ble.start()                         radio on + pump task (needs a running loop; idempotent)
ble.active(on=None) -> bool
ble.max_connections                 8 (sdkconfig.board)
ble.connections() -> [Connection]   ble.find(addr) -> Connection or None
ble.configure_security(bond=True, le_secure=True, mitm=False, io=central.IO_NONE)
ble.passkey_handler = fn(conn, action, passkey) -> value | None   (default: accept numeric comparison)

# scanning: several owners at once, the radio runs the fastest duty any owner asks for
ble.scan_start(owner, cb, services=None, names=None, active=True, fast=True)
ble.scan_stop(owner)                cb(advert) runs in the pump task, at most once per
ble.scanning                        advertiser per pump run, for adverts matching any of
ble.adverts {addr: Advert}          `services` or a name starting with any of `names`
  Advert: .addr .addr_type .key ("aa:bb:..") .rssi .name .services [uuid] .appearance
          .manufacturer [(company, bytes)] .service_data [(uuid, bytes)] .tx_power
          .connectable .seen_ms .adv .rsp (raw payloads) .has_service(u) .matches(services, names)

# connecting (serialised with scanning: the scan pauses during a connect and resumes after)
conn = await ble.connect(addr_type, addr, timeout_ms=8000, min_interval_us=None, max_interval_us=None)
        OSError(ETIMEDOUT) not found in time, OSError(ENOMEM) no link free

Connection: .handle .addr .key .addr_type .role ('central' | 'peripheral') .connected .mtu
            .encrypted .authenticated .bonded .key_size .interval_ms .latency .sup_timeout_ms
            .rssi (last advertised RSSI; MicroPython has no RSSI of a live link) .gatt .rx
            .on_disconnect [fn(conn)]
  gatt = await conn.discover(timeout_ms=4000, services=None)   services, characteristics and
                                    the CCCD of every notify/indicate characteristic
    gatt.services [Service]  gatt.service(u)  gatt.char(svc_u, char_u)  gatt.has(svc_u)
    Service: .uuid .start .end .chars [Characteristic] .char(u)
    Characteristic: .uuid .value_handle .end_handle .props .cccd .can(central.PROP_NOTIFY ...)
  await conn.services(uuid=None) / .characteristics(svc, uuid=None) / .descriptors(char)
  await conn.read(char_or_handle) -> bytes
  await conn.write(char_or_handle, data, response=True)    ValueError if > mtu - 3
  await conn.subscribe(char, cb, indicate=False)     writes the CCCD; cb(bytes) in the pump task
  await conn.unsubscribe(char);  conn.on_value(char, cb, indicate=False)  (route only)
  await conn.exchange_mtu() -> mtu  (asks for 247; stays 23 if the peer does not answer in 4 s)
  await conn.pair(timeout_ms=20000) -> encrypted   (no second security request once the
                                    peer encrypted by itself)
  await conn.disconnect(why=None)   `why` goes into the log line when the link is down
  conn.up_ms .closing (our reason) .down (set by recovery) .reason (HCI reason; None on 1.29)
  conn.describe_down() -> "by us: <why>" | "by the peer or link loss" | the recovery's reason
Errors: OSError (ETIMEDOUT, ENOTCONN, ENOMEM ...); central.GattError(OSError) with .status
(the ATT error, e.g. 0x02 read not permitted, 0xFD CCCD improperly configured).

# peripheral role (driven by c706.ble.peripheral; services use that module, not these)
ble.register_services(defs)         gatts_register_services; OSError(EBUSY) once any central
                                    activity has happened (see "Coexistence")
ble.advertise(interval_us, adv_data, resp_data, connectable)   None stops (resp_data and
                                    connectable go as keywords: keyword-only in the binding)
ble.peripheral_irq = fn(event, data)  GATT server events (write, read request, indicate done)
ble.on_incoming = fn(conn)          a central (the phone) connected: conn.role == 'peripheral',
                                    and the GATT client calls above work on it (AMS/ANCS)
ble.on_encrypted = fn(conn)         after every encryption update (pump task)
ble.reserve = n                     links connect() leaves free for incoming connections
                                    (1 once the phone link is set up); ble.links_free()
ble.secrets                         the bond store (c706.ble.bonds.BondStore once the phone
                                    link is set up: internal flash)

# link consistency (decision 261229-150311-62)
ble.probe(conn) -> True | False | None   does the stack still have the link (gattc_exchange_mtu:
                                    ENOTCONN no, EALREADY yes, else unknown)
ble.drop_ghost(conn, why)           forget a link the stack no longer has (listeners hear a
                                    disconnect as usual)
ble.audit() -> n                    probe links older than 10 s at most every 30 s, drop ghosts
ble.irq_errors .ghosts .orphans .secret_misses .conn_failed .dropped   counters
```

How it works: the IRQ handler (on the NimBLE host task on the device, MicroPython's "sync
events") only copies data and appends to one bounded queue (64 events; when full the oldest
notification goes, else the oldest scan result, whose advertiser is reported again by its
next advertisement; link events — connect, disconnect, encryption, passkey, writes, the
scan-ring marker — are never dropped and may pass the bound by the few a burst brings;
drops are counted in `ble.dropped`). The handler never raises: MicroPython disables a BLE IRQ
handler that raises, for good, so an exception is counted (`ble.irq_errors`) and logged by the
pump, and the event is skipped. The pump task drains the queue and runs every
callback in asyncio context, yielding every 8 events. While the sensor debug log is on
(`ble.slog`, [diag.md](diag.md) "Sensor debug log") the pump hands it each sensor
notification (connection handle, value handle, bytes; not the phone's) and `subscribe()` a
line per subscription. GATT procedures wait on a flag per
operation; one procedure at a time per link, and one discovery at a time across all links
(MicroPython's binding keeps one pending characteristic result globally). Radio calls failing
with ENOMEM / EBUSY / EALREADY (NimBLE's procedure pool, a busy GAP) are retried for 2 s.
Bond keys from `_IRQ_SET_SECRET` are saved by the pump, never from the IRQ: to internal flash
(NVS) once `c706.phone.link.setup()` has replaced the store, see "Bonding"; before that, and
without the phone link, to `<root>/c706/config/ble_secrets.json` (hex). A write by the phone
is copied in the IRQ (`gatts_read`) and delivered through the queue as a `("call", fn, args)`
event, so writes are never coalesced or handled in the IRQ.

Every link that ends is logged by the pump: `ble: h3 aa:bb:cc:dd:ee:ff phone down after 4021
s, by the peer or link loss` (or `by us: <why>` when our side asked, or what recovery found).
A connection completing on a handle we still hold ends the stale `Connection` first (the stack
reuses a handle only after its link ended, so its disconnect was lost); an event for a handle
we never saw connect (MTU, connection update, encryption) has that link disconnected
("orphan"); MicroPython's report of a connect that failed to complete (a CENTRAL_DISCONNECT
with address type 0xFF) is counted and logged. A bond-key request from NimBLE that the store
cannot answer is logged ("no bond keys for <addr>": the peer's encryption will fail).

Not available in MicroPython 1.29's binding, so not in the API: long writes (prepare/execute;
nothing in the sensor profiles needs one), a connection parameter update after connecting
(only at `connect()`), the RSSI of a live link, the disconnect reason (the IRQ tuple is
`(handle, addr_type, addr)`; the HCI reason is only in a debug print; a fourth element, should a
later binding add one, goes into `conn.reason`), the end of advertising (NimBLE's
`ADV_COMPLETE` is not passed on), a list of the stack's connections.

## Profile clients (`c706.ble.client`, `hrs`, `cps`, `csc`)

```
c706.ble.client.register(kind, label, service, factory, match=None, rank=50, bat_channel=None)
  factory(conn, gatt, out, wheel_mm, log) -> ProfileClient     (None: identify only)
  match(advert) -> bool              for devices that do not advertise `service`
client.PROFILES, client.profile(kind), client.classify(advert), client.label(kind)
client.make_clients(conn, gatt, out, wheel_mm, log) -> one client per registered service present

ProfileClient: .kind .service .bat_channel .conn .gatt .out .wheel_m .rx .bad .last_rx
  await setup() -> bool              subscribe / read what it needs
  tick(now_ms)                       about 1 Hz (stop detection, polling)
  set_wheel_mm(mm); status() -> [(label, text)] for the sensor detail screen
  out(channel, value, prio)          telemetry, arbitrated by the sensor manager
  .sensor, .manager                  set by the manager after creation (its Sensor and
                                     SensorManager), e.g. for button events
```

Registered by default: `power` (0x1818, rank 10), `csc` (0x1816, rank 20), `hr` (0x180D, rank
30). The manager imports `c706.ble.axs` and `c706.ble.quarq` if they exist, so they can
`register()` their own kinds at import.

Telemetry, the same channels as the ANT+ path (telemetry.md): `hr`, `rr` (ms, one put per
interval), `power`, `balance` (right pedal %), `cadence`, `wheel_speed` (m/s),
`wheel_revs_delta` (the manager keeps one cumulative `wheel_revs`), `bat_hr`, `bat_power`,
`bat_speed`, `bat_cadence`. Priorities as `ant_profiles`: power 3, dedicated speed/cadence 2,
values derived from a power meter 1, other channels 0.

### Parsers (pure functions, also used by the emulator to build values)

| profile | characteristic | parsed | notes |
|---|---|---|---|
| HR `hrs.parse` | 0x2A37 | 8/16-bit HR, contact (None = not supported), energy kJ, RR list in ms (1/1024 s rounded) | half an RR interval at the end is dropped; HR 0 with contact "not detected" is not published |
| CPS `cps.parse_measurement` | 0x2A63 | every flag 0..12 in spec order: balance (+ left reference), accumulated torque (+ source), wheel (uint32, 1/2048 s), crank (uint16, 1/1024 s), extreme force, extreme torque (1/32 Nm), extreme angles (two 12-bit values in 3 bytes), top / bottom dead spot, accumulated energy, offset compensation indicator | reuses one `Measurement`; a truncated packet keeps the fields before the cut and sets `.truncated` |
| CPS | 0x2A65 feature, 0x2A5D location, 0x2A66 control point | `parse_feature`, `feature_names`; `cp_request`, `parse_cp_response` -> (op, result, params) | enhanced offset compensation is feature bit 19 |
| CSC `csc.parse` | 0x2A5B, 0x2A5C | wheel (uint32, 1/1024 s), crank (uint16, 1/1024 s) | a part cut short reads as absent |
| battery `client.parse_battery` | 0x2A19 | percent, None above 100 | read at connect, then notifications |
| device information `client.read_info` | 0x2A24..0x2A29 | manufacturer, model, serial, hw/fw/sw revision | read once per sensor, kept in sensors.json |

`revs.RevCounter` turns (cumulative count, event time) pairs into a rate and new revolutions
modulo the counter widths, holds the rate between events, reports 0 after 3 s without an event
(also from `tick()`, because many CSC sensors stop notifying when the wheel stands; a value
from `tick()` is assumed, not measured, see "Arbitration" below), restarts
after a gap longer than the event-time wrap (64 s at 1/1024 s, 32 s at 1/2048 s, e.g. after a
reconnect) and after a jump of more than 1000 revolutions, and rejects rates above 250 rpm /
40 m/s without losing the revolutions. A new event more than the wrap after the previous one
while readings kept coming (a wheel creeping at walking pace) counts its revolutions with
rate 0 instead of a rate over the wrapped time (found by the replay harness, replay.md).

Scan results (performance review M4): `Central._irq` copies each one into a preallocated
32-slot ring without allocating (checked with `micropython.heap_lock()`,
`tests/mpy/test_replay_advring.py`); the pump parses the slots into `Advert`s. Reconnect
(battery review M1/M2): the manager's reconnect scan is continuous for 30 s, 10 % to 5.5 min,
then 3 s every minute, woken by a lost link, the sensor screens or `wake_reconnect(kind)`;
sensor links ask for 150-250 ms (HR, CSC) or 100-150 ms (power) connection intervals.

Clients: `HeartRateClient` (body location), `CyclingPowerClient` (feature, location; power
0 and cadence 0 when a connected meter is silent for 3 s, put as assumed values; torque per revolution from
accumulated torque; `control(op, params)`, `calibrate()` -> (ok, offset, text) using offset
compensation or, when only that is offered, enhanced offset compensation; `crank_length()`,
`set_crank_length(mm)`), `CscClient` (speed and / or cadence from the feature bits; battery
as `bat_cadence` for a cadence-only sensor). The control point needs indications on; the client
enables them at the first request and matches the response op code (30 s procedure timeout).

## Sensor manager (`c706.sensors`)

`app.sensors` is a `SensorManager` (created in `App.__init__`, which only reads sensors.json;
`main.start_sensors()` runs its task with the other tasks, after `start_devices()` has set
`app.ant` and after `register_phone_services()`; the task takes `hal.ble` from the HAL).
Interface (extends the one in ui.md, "Sensors"):

```
sm.paired() -> [{"id", "kind", "label", "name", "radio" ("ANT+" | "BLE"), "state", "battery",
                 "battery_text", "rssi"}]        state: connected | connecting | searching | lost
sm.scan(on); sm.searching; sm.found() -> [{"id", "kind", "label", "name", "radio", "rssi"}]
sm.pair(id); sm.forget(id); sm.rename(id, name); sm.set_wheel_mm(id, mm) (0 = profile)
sm.can_calibrate(id); await sm.calibrate(id) -> (ok, offset, text)
sm.detail(id) -> [(label, text)]; sm.sensor(id) -> Sensor; sm.all()
sm.summary() -> {"paired", "connected", "missing", "kinds", "sensors": [{"kind", "state", "low"}]}
                                        (the status bar icons; low = battery <= 20 % or low / critical)
sm.power_source() -> Sensor             the connected meter `power` comes from (zero offset)
sm.can_type(id); sm.set_ride_type(id, key or None)     the ride type a ride gets while the
                                        sensor is live (ebike.md); stored as `ride_type`
sm.ride_votes() -> [(id, type, moving)] paired, connected, heard sensors with a ride type
sm.fit_devices() -> [dict]              connected sensors for FIT device_info (telemetry.md)
sm.cps_connection()                     Connection of a connected BLE power meter (quarq.py)
ids: "ant:<type>:<num>:<trans>", "ble:aa:bb:cc:dd:ee:ff"
```

- **One list.** ANT+ sensors stay owned by `AntManager` (one per device type, its channel
  rules); the manager mirrors its paired sensors (state, battery, signal from the last scan)
  and keeps names and wheel sizes for them. BLE sensors are its own: any number per kind (a
  power meter per bike), up to 12 paired; whichever is present connects.
- **Arbitration** (`sensors.arbiter`): one owner per channel across both radios.
  - A better *kind* of source takes over at once: a dedicated speed or cadence sensor (prio
    2) from a power meter's cadence or wheel speed, or an e-bike's or a trainer's own speed
    and a trainer's cadence (prio 1). For `power` and `hr` every prio from 1 up is one kind
    (the power prios only rank one meter's pages; a heart-rate sensor puts `hr` at 1), and an
    FE-C trainer's power and heart rate (prio 0) give way to a power meter and a heart-rate
    sensor of either radio (decision 261230-231300-185).
  - **Between two sources of the same kind, ANT+ is preferred to BLE** (owner, decision
    261230-182300-163: "generally you can prefer ANT+ sensors over BLE ... but some sensors
    will only work over BLE"). An ANT+ source takes the channel from a BLE owner at once; a
    BLE source gets it only when the ANT+ owner has put nothing for 3 s (silent, out of
    range, switched off), and gives it back as soon as the ANT+ one is heard. A Quarq or a
    heart-rate strap heard over both radios is read over ANT+, with BLE as the fallback.
    Before, whichever had the channel first kept it. `arb.radio_wins` counts the take-overs.
  - The kind ranks before the radio: a dedicated BLE cadence sensor still beats an ANT+
    power meter's cadence.
  - Two sources of the same kind and radio do not flip (two BLE meters): the owner keeps the
    channel. A lower prio from the owner itself is ignored while fresh (ANT+ page 0x10 over
    0x12). Anyone may take over after 3 s of silence.
  - **One meter alone is read exactly as before.** With one source for a channel no rule
    between sources applies. `tests/test_sensors_radio_pref.py` puts 4,000 random values of
    one meter (every channel and prio, assumed values, gaps longer than the hold) through
    the arbiter and through its `accept()` as it was on d64a085, for an ANT+ and for a BLE
    source and six seeds each: the same results, the same telemetry puts at the same times,
    the same owners. A second test does it with the real ANT+ power decoder (pages 0x10,
    0x12, 0x13, dropped events, a coast, 15 s out of range).
  - `arb.watch(src)` / `arb.moved(src)`: for a sensor that carries a ride type the arbiter
    notes when it last put a measured sign of riding (power or cadence above 0, new wheel
    revolutions, a wheel or e-bike speed of 0.8 m/s or more), whether or not the value won
    its channel ([ebike.md](ebike.md), "How a ride gets its type").
- **Assumed values** (prio `SILENT`, -1; external review 261230 finding 06, decision
  261230-114800-122). What a BLE client puts from its 1 Hz `tick()` was not received: the rate
  held between two notifications, and the 0 it reports once a connected sensor has sent
  nothing for 3 s. The arbiter publishes such a value only for the channel's owner, or when no
  source has measured the channel for 3 s, and never renews the owner's hold with it. So the
  hold is the age of the sensor's data: 3 s after its last notification a connected but
  silent sensor gives way to any source that measures (a power meter's cadence, an ANT+
  meter's power), and a lone silent sensor still reads 0 instead of going stale. An assumed
  `wheel_speed` of 0 is also dropped while GNSS shows travel (`Arbiter.gnss_travel()`,
  counted in `arb.gnss_moving`): `wheel_speed` goes stale 4 s after the last put and `speed`
  falls back to GNSS, so a speed sensor whose link is up but which sends nothing does not
  auto-pause a moving ride. Travel (decision 261230-161000-155) is a `gnss_speed` of 3 m/s
  or more (`GNSS_FAST`), or one of 2 km/h or more (`GNSS_MOVING`) with ground covered: 25 m
  in a straight line from where the speed last rose above 2 km/h, over at least 5 s, and
  25 m again within every 30 s. The arbiter looks with every `wheel_speed` put, so the
  ground covered while the sensor still measured counts when it goes quiet. A standing
  receiver whose speed drifts to 2 to 3 km/h covers no ground: without travel (a real stop,
  drift included, or indoors with no fix) the assumed 0 stands and the ride stays
  auto-paused (independent review 261230 sens-4: the speed alone resumed a stopped ride
  7 times in 4 min). A sensor that has failed and a ride that sets off from a stop resume
  within about 6 s at 11 km/h or more and about 15 s at 9 km/h. A zero the
  sensor measures (it keeps notifying an unchanged count) is not affected. ANT+ sensors
  broadcast at a standstill too, so their decoders put nothing while silent.
  `wheel_revs_delta` from the owner adds to one `wheel_revs`, and `wheel_mm` follows the owner.
  ANT+ values reach it through `AntManager.set_publisher()` and saves go through
  `AntManager.set_saver()` (`sensors.ant_bridge.hook`; devices.md). While the sensor debug log
  is on (`arb.slog`) it records, for power, cadence and HR, a value accepted 2.5 s or more
  after the one before and a value refused while the owner's was 2 s or older.
- **sensors.json** version 2 (`sensors.store`): ANT+ entries keep the version 1 keys
  (`type`, `num`, `trans`) plus `radio`, `kind`, optional `name`, `wheel_mm`, `ride_type`
  (the ride type a ride gets while the sensor is live, [ebike.md](ebike.md); always set for
  an e-bike's own sensor, kind `ebike`, ANT+ device type 20); BLE entries are
  `{"radio": "ble", "addr", "addr_type", "kind", "adv_name", "name", "wheel_mm", "ride_type", "info"}` with
  no integer `type`, so `AntManager.load()` and older firmware read the ANT+ part and skip the
  rest. Version 1 files load unchanged. `AntManager.save()` would drop the BLE entries, so its
  saver is the manager's `save()`, which writes both radios.
- **BLE reconnect.** While a paired BLE sensor is missing, a slow passive scan runs (300 ms
  interval, 30 ms window). An advertisement from a missing sensor starts one connect at a time
  (6 s); right after each connect attempt, another missing sensor seen in the last 5 s is
  tried. Setup: MTU exchange, discovery, a client per registered profile, battery, device
  information on first contact. Failures back off 1, 2, 5, 10, 30, 60 s; a lost link retries
  after 1 s. `connect()` pauses the search scan and resumes it.
- **Search** scans both radios: BLE active scan at 50 % duty, results classified by the
  profile registry (only connectable sensors of a known kind are listed); ANT+ 30 s scans
  repeated while searching. Paired sensors are left out; strongest first.
- **Calibration.** BLE: the CPS client's offset compensation. ANT+: the decoder's
  `zero_request()` page sent with `AntManager.send_page()`, answer from the decoder's
  `cal_ok` / `cal_offset` / `cal_ms` (both by the AXS/Quarq work). The UI for it is the power
  meter screen in `c706.ui.remote_menu` (with auto zero); the sensor detail screen links to
  it, and `c706.ble.quarq.zero()` uses `sm.calibrate()` for the BLE fallback. With an ANT+ and
  a BLE meter connected, the screen zeroes `sm.power_source()`, the one feeding `power`
  (decision 261228-011036-19).
- **Status bar.** One icon per paired kind from `sm.summary()` (ui.md, "Screen layout";
  decision 261228-011038-19).
- **FIT.** `sm.fit_devices()` gives the recorder the connected sensors for `device_info`
  (telemetry.md, "Recording"; decision 261228-011037-19).

Not done: per-sensor enable / disable, BLE battery polling for sensors that do not notify,
re-pairing by name for devices that change address (resolvable private addresses).

## UI (`c706.ui.sensors_menu`)

| | | | |
|---|---|---|---|
| ![](../../tests/golden/ui/sensors_list.png) | ![](../../tests/golden/ui/sensors_search.png) | ![](../../tests/golden/ui/sensors_detail_power.png) | ![](../../tests/golden/ui/sensors_list_night.png) |
| paired sensors | search results | power meter detail | night theme |

Menu -> Sensors: paired sensors on two-line rows (name; kind, radio, state, battery), then
"Search for sensors", then the "Sensor debug log" switch (off by default; [diag.md](diag.md)
"Sensor debug log"). Search: both radios while the screen is open, kind, radio and signal
under each name; C or a tap pairs and returns to the list with a banner ("Sensor paired";
"… replaces …" when an ANT+ sensor takes the place of the paired one of its type; "Sensor
not paired" when the list is full or the sensor has gone). Detail: state,
battery and signal first, then Zero offset (power meters; opens the power meter screen),
Wheel size (number editor, 1000..3000 mm), Ride type (power, speed, cadence, speed/cadence
and trainer sensors: "Not set" or one of the six ride types, the type a ride gets while the
sensor is live; an e-bike's own sensor: E-bike or E-mountain bike, also asked once when it
is paired, "This e-bike is"; [ebike.md](ebike.md); goldens `sensors_detail_ride_type.png`,
`sensors_ride_type_choice.png`, `sensors_ebike_which.png`, `sensors_detail_ebike.png`), Name (a choice of bike names, since there is no
keyboard), Forget (confirmed), then type, radio, address, maker, model, serial, firmware and
the profile's values. Lists refresh once a second when what they show changed. The main menu
also gets "AXS & power" (`c706.ui.remote_menu`, when present). Keys and touch as in every list
menu.

## Peripheral role (`c706.ble.peripheral`): contract for GATT services

The phone link: the C706 advertises, the iPhone connects as the central, and both sides are
GATT clients and servers on that one link (the device reads AMS from the phone; the
companion app reads our services). `c706.ble.peripheral` puts the peripheral role on the same
`Central` (same radio object, same IRQ handler, same pump task). Services of other modules
(the companion service) go through this module-level API:

```
from c706.ble import peripheral as P

handles = P.register(service_uuid, chars)
        chars: [(uuid, flags)] or [(uuid, flags, max_len)], flags from P.FLAG_* (the values of
        MicroPython's bluetooth FLAG_* constants). Returns a tuple with one value handle per
        characteristic, in order. Must be called before P.start() (main.register_phone_services
        runs it before the sensor task): NimBLE registers every service in one
        gatts_register_services call and refuses (EBUSY) once scanning has started; after
        start() register() raises RuntimeError. Writable characteristics get a value buffer
        of max_len bytes (default 244), so writes are not cut to MicroPython's 20-byte default.
P.on_write(handle, fn)          fn(conn_handle, data: bytes) for every write by the phone,
                                in the BLE pump task (asyncio context, never in the IRQ);
                                each write is copied in the IRQ, so back-to-back writes are
                                all delivered, in order. fn None removes it.
P.notify(conn_handle, handle, data) -> bool
                                one notification; False when the link is gone or the stack
                                is congested (ENOMEM: mbufs; try again later). Never blocks.
                                len(data) > mtu(conn_handle) - 3 raises ValueError.
P.indicate(conn_handle, handle, data) -> bool   the same with an indication (no wait for
                                the confirmation; P.indications_pending(conn_handle) counts
                                unconfirmed ones)
P.write(handle, data)           sets the local value the phone reads (gatts_write, no notify)
P.read(handle) -> bytes         the local value (gatts_read)
P.mtu(conn_handle) -> int       the link's ATT MTU (23 until exchanged; iOS asks for 185+)
P.add_listener(obj) / P.remove_listener(obj)
        obj.on_connect(conn_handle, encrypted, bonded)   a phone connected (bonded: we hold
                                                         keys for its address)
        obj.on_disconnect(conn_handle)
        obj.on_encrypted(conn_handle, bonded)            the link became encrypted (new pairing
                                                         or keys restored)
        Missing methods are skipped. Calls run in the pump task.
P.connections() -> [conn_handle]   phone links that are up
P.connection(conn_handle) -> c706.ble.central.Connection (role 'peripheral') or None
P.started() -> bool
P.bind(ble)                     first line of register_phone_services: a fresh instance if the
                                module served another Central before (tests, simulator runs)
P.reset()                       a fresh instance (tests)
P.install(obj) -> obj           replace the module's instance (tests: P.install(P.FakePeripheral()))
P.FakePeripheral                the same API without a radio, for unit tests, plus:
        fp.connect(encrypted=False, bonded=False, mtu=185) -> conn_handle   (on_connect)
        fp.encrypt(conn_handle, bonded=True)          (on_encrypted)
        fp.phone_write(conn_handle, handle, data)     (the on_write callback, synchronously)
        fp.disconnect(conn_handle)                    (on_disconnect)
        fp.set_mtu(conn_handle, mtu); fp.congested = True (notify / indicate return False)
        fp.sent [(conn_handle, handle, bytes, "n" | "i")]  every notification / indication
        fp.start()                                    ends registration like the real one
```

Rules for service authors:

- MicroPython 1.29 does not report CCCD writes (NimBLE's subscribe event is not passed up)
  and does not persist CCCDs across a reboot, but `notify()` sends with explicit data, which
  NimBLE delivers whatever the CCCD says. So a protocol must not rely on "the phone
  subscribed": have the app write a command (e.g. "hello") after it subscribes, then notify.
- Mark characteristics that carry personal data `FLAG_READ_ENCRYPTED` /
  `FLAG_WRITE_ENCRYPTED`; NimBLE then answers "insufficient encryption" until the link is
  encrypted, and iOS pairs (or restores the bond) on the first such access.
- Keep the table stable: its signature (UUIDs, flags, sizes, order) is stored with the bonds,
  and a change makes the device send Service Changed to every bonded phone on its next
  encrypted connection (see "Service Changed" below), but iOS re-discovers only then.
- One phone link at a time; the phone link counts against the 8 NimBLE links, and the sensor
  manager keeps one free for it (see "Connection budget").

Example: `ctrl, data = P.register(SVC, [(CTRL, P.FLAG_WRITE | P.FLAG_WRITE_ENCRYPTED, 64),
(DATA, P.FLAG_NOTIFY | P.FLAG_READ_ENCRYPTED)])`, then `P.on_write(ctrl, handler)` and
`P.notify(conn, data, frame)`. Call `register()` in `c706.main.register_phone_services()`
before its `link.setup(app, hal)` line (that call runs `P.start()`).

How `P` works: `register()` hands out the handles NimBLE assigns in this build (GAP service
1..5, GATT service 6..13 with Service Changed at 8, ours from 14; a CCCD after every notify /
indicate characteristic), so callers can keep them before the stack has registered anything.
`start(ble)` makes the one `gatts_register_services` call, maps the returned handles to the
announced ones (identity when the layout matches, a translation otherwise, logged), sets every
value buffer (`gatts_set_buffer`, `max_len`, default 244) and takes `ble.peripheral_irq`,
`ble.on_incoming` and `ble.on_encrypted`. `P.bind(ble)` (first line of
`register_phone_services`) gives a fresh instance when the module saw another Central before
(tests, simulator runs). Registering the same definition again returns the same handles (a
soft reboot); a different definition of a registered UUID raises ValueError.

## Phone link (`c706.phone.link`)

`link.setup(app, hal)` (from `register_phone_services`, after the other services registered):

1. Bond store: `ble.secrets` becomes a `c706.ble.bonds.BondStore` in internal flash; the keys
   of the eMMC store are taken over once and that file is blanked (see "Bonding").
2. Security: `configure_security(bond=True, le_secure=True, mitm=True, io=IO_DISPLAY_ONLY)`
   (decision 261228-133017-31), GAP name "C706".
3. `P.start(ble)`; the table signature is compared with the stored one (Service Changed).
4. `ble.reserve = 1`, `app.media = AmsMedia(...)`, `app.phone = PhoneLink(...)`,
   `ble.passkey_handler = app.phone.passkey_action`, the track popup watcher
   (`c706.ui.nowplaying.NowPlaying`); returns `[app.phone.run()]` (advertising, pairing window,
   popup, every 100 ms).

A connection from a phone (`on_connect`): one link at a time (a second central is
disconnected, once a probe shows the first link is still there; see "Phone link recovery"). 0.3 s later the C706 sends a security request (`conn.pair()`): a bonded phone
restores encryption with its keys; otherwise iOS starts pairing. Then the MTU (iOS exchanges
185 itself; the C706 asks after 1 s if not), Service Changed if pending, the phone's GAP name
for a new bond, and `AmsMedia.attach()` (media.md). A link that is not encrypted after 10 s
(60 s while pairing: the rider types the code) is dropped.

### Pairing

"Menu > Phone > Pair phone" opens a 2-minute window and the pairing screen
(`c706.phone.menu.PairScreen`): "On the iPhone open Settings > Bluetooth and tap C706", then,
when the stack asks (`_IRQ_PASSKEY_ACTION`, display), a random six-digit passkey from
`os.urandom`, shown large ("042 195"), which the rider types on the iPhone; then "Phone paired"
for 2.5 s. A or B cancels. Outside the window a pairing request gets no passkey (NimBLE's
pairing then fails), the link is dropped and a banner says "Phone pairing refused / Start it
with Menu > Phone > Pair phone"; a bonded phone that only restores encryption needs no window.
MicroPython's binding deletes our old keys itself when a bonded phone pairs anew (NimBLE's
repeat-pairing event), so the rider can re-pair after forgetting the C706 on the phone.

"Forget phone" (confirmed) drops every bond key except those of paired BLE sensors, the phone
records and pending Service Changed entries, disconnects the phone and stops advertising; the
banner asks the rider to forget "C706" in the iPhone's Bluetooth settings too (a stale bond on
either side makes encrypted reconnects fail).

### Bonding

`c706.ble.bonds`: keys from `_IRQ_SET_SECRET` (types 1 our, 2 peer; key = `ble_addr_t`, the
address type then the address least significant byte first; value = NimBLE's
`ble_store_value_sec`) live in RAM in the `SecretStore` and are saved by the pump as one JSON
document (hex) with the phone records (`{"addr", "name"}`, at most 4; the oldest goes with its
keys), the GATT table signature and the phones still owed a Service Changed:

- on the C706: one blob `bonds` in namespace `c706ble` of the ESP32's `nvs` partition
  (`esp32.NVS`, 16 KB, internal flash; the eMMC may be absent or swapped). NVS writes the new
  entry before erasing the old, so a power cut leaves the old or the new document, never a
  mix. About 400 bytes per phone; read back with a 4 KB buffer.
- simulator and tests: `<hal.flash_root>/ble_bonds.json` (`sim/workdir/flash/` beside the
  emulated eMMC `sim/workdir/sd/`), written with `compat.atomic_write`.
- nothing known (a HAL without `flash_root`, no `esp32` module): RAM only.

`_IRQ_GET_SECRET` with an index enumerates the stored peers (NimBLE restores the IRKs of
bonded peers into the controller's resolving list with it, so a phone using a resolvable
private address is recognised after a reboot). MicroPython 1.29 does not persist CCCDs (its
store pretends to), see the service authors' rules above.

### Service Changed

NimBLE's GATT service carries the Service Changed characteristic, but MicroPython has no call
for `ble_svc_gatt_changed()`. `gatts_indicate(conn, handle, data)` reaches any handle, so the
C706 indicates `01 00 FF FF` (handles 0x0001..0xFFFF) on NimBLE's characteristic itself: its
value handle is the first value handle of our first service minus 8 (GATT service: declaration,
Service Changed declaration / value / CCCD, Server and Client Supported Features; no Database
Hash because `CONFIG_BT_NIMBLE_GATT_CACHING` is off in sdkconfig.h), or 8 with no service of
ours. At start the table signature (FNV-1a over UUIDs, flags, sizes and order) is compared with
the stored one; on a change every bonded phone is put on the pending list and told once, on its
next encrypted connection (decision 261228-133019-31). Untested on hardware: whether iOS
re-discovers on it (bring-up).

### Advertising

| state | interval | advertisement / scan response |
|---|---|---|
| no bond, no pairing window | off | - |
| pairing window | 20 ms | alternating every 2 s: flags, ANCS solicitation, appearance (cycling computer), "C706" / AMS solicitation, "C706"; then the companion service UUID, appearance, "C706" / AMS solicitation |
| bonded phone away | 20 ms for 30 s after start or a lost link, then 417.5 ms | companion service UUID, appearance, "C706" / AMS solicitation |
| phone connected | off (NimBLE stops on connect) | - |

While advertising is wanted it is issued again every 10 s (and 1 s after a failed attempt), so
an end NimBLE did not report (see "Phone link recovery") lasts at most that long.

Two 128-bit UUID structures (18 bytes each) do not fit one 31-byte legacy packet, so the three
UUIDs take turns (decision 261228-133020-31). 20 ms and 417.5 ms are values from Apple's
accessory design guidelines. The companion UUID is the first registered 128-bit service
(`P.get().app_service()`); without one, AMS takes its place.

### Phone link recovery

Field reports (owner, 2026-12-29): on the bench the bonded iPhone connected and dropped every 2
to 4 s with no reason in the log; on a 7-hour ride AMS worked for about 4.5 h, the C706 said
"phone disconnected" at a break and the phone never came back in the remaining 3.5 h
(`ble_links` 0 in power.csv throughout). Findings, from MicroPython 1.29's binding
(`extmod/nimble/modbluetooth_nimble.c`, `extmod/modbluetooth.c`) and ESP-IDF 5.4.2's NimBLE host
(`components/bt/host/nimble`, read in the build image); none of it observed on a C706:

- **Our address is stable**: the binding uses the controller's public address (the ESP32's
  eFuse Bluetooth MAC) whenever there is one, on every boot and after a stack restart; we never
  set `addr_mode`. iOS reconnecting to a bonded accessory by address is not the problem. Our
  IRK is made once and kept in the bond store.
- **Advertising ends silently.** NimBLE stops legacy advertising when a central connects and
  reports the end as `ADV_COMPLETE`, which the binding drops. The link cleared its "advertising"
  state only in `on_connect`, and called `gap_advertise` again only when the wanted interval or
  payload changed. `on_connect` returned early, leaving that state set, when the connection had
  ended before the pump reached its connect event (the phone connecting at the edge of range
  and losing the link at once), and never ran when a full queue dropped the connect event (the
  queue dropped every new non-notification event once it was full of scan results). In slow
  advertising nothing changed after that, so nothing advertised again until a reboot or a
  pairing window: the phone could not reconnect. A NimBLE host reset ends advertising the same
  way. **Most likely cause of the ride's lost link** (medium confidence: it needs one short-lived
  connection, typical when the rider walks back to the bike, and fits `ble_links` 0; the log of
  that ride does not exist).
- **ESP-IDF's connection re-attempt** (`CONFIG_BT_NIMBLE_ENABLE_CONN_REATTEMPT`, default on for
  the ESP32-S3; not set in sdkconfig.board): a peripheral-role link that fails with 0x3E
  (connection failed to be established), or times out before NimBLE posted its connect, is
  deleted with **no disconnect event**, and NimBLE restarts advertising itself with empty
  advertising data (it re-applies fields MicroPython never set). When the connect had been
  posted, our table kept a link that no longer existed: `_want_adv()` returned None for ever,
  and the phone's next connection, on another handle, was refused as a "second central" and
  dropped; iOS retries every few seconds, so it flaps. On the same handle the refusal's
  disconnect happened to clear the stale link, so it healed after one refusal.
- **An exception in the IRQ handler disables it for good** (`invoke_irq_handler_run_protected`
  sets the handler to None): no connect, disconnect, scan result or bond-key request reaches
  Python again; `_IRQ_GET_SECRET` goes unanswered, so every encrypted reconnect of the iPhone
  fails and iOS drops the link after a second or two and retries, with nothing in our log. No
  such exception is known, but nothing prevented one.
- **Bond keys missing or different on our side** (a store reverted to an older NVS blob, keys
  lost, an address the controller cannot resolve): NimBLE answers the phone's encryption
  request negatively, iOS drops the link and retries every few seconds; our log said
  "connected" and "disconnected" and nothing else.
- **Bench flapping, most likely cause** (low to medium confidence, no log): a drop by the phone
  right after connecting, because encryption failed (missing keys, or the IRQ handler disabled);
  the stale-link path would have logged "second central refused". The new log lines tell these
  apart: "no bond keys for ...", "IRQ handler error", "second central ... refused", and the
  disconnect line with who ended the link and after how long.
- **Advertising while sensors scan or connect**: NimBLE's `ble_gap_adv_start` checks neither a
  scan nor a central connect in progress (only advertising already on, which the binding stops
  first, no free connection object: ENOMEM, and a GAP pre-emption). So advertising does restart
  during sensor scans; untested on the controller.
- Also fixed: a dropped scan-result event left its advertiser marked as queued, so it was
  never reported again (a sensor the reconnect scan could not find); a dropped scan-ring
  marker would have stopped scan results altogether. `pair()` kept retrying `gap_pair` on
  EALREADY after the phone had encrypted by itself.

Recovery (decisions 261229-150311-62 and 261229-150311-63):

| what | where |
|---|---|
| IRQ handler never raises; errors counted and logged | `Central._irq` |
| link events never dropped from the queue | `Central._queue` |
| a connection on a handle we hold ends the stale one first | `Central._replace` |
| events for a handle we never saw connect: that link is disconnected | `Central._orphan`, pump |
| every link probed against the stack (`gattc_exchange_mtu`: ENOTCONN means gone) every 30 s; gone ones end as if disconnected | `Central.audit`, run from the phone link's check |
| a second central is refused only after a probe shows the first link is still there; otherwise the old one is dropped and the new one taken | `PhoneLink.on_connect` |
| a connection that ended before it was set up still clears the advertising state | `PhoneLink.on_connect` |
| `gap_advertise` again every 10 s while advertising is wanted (restores it after a silent stop and the payload after NimBLE's re-attempt); after a failure, a retry after 1 s | `PhoneLink.tick` |
| every 2 s: a phone link that ended without its event, is missing from the table, or is not encrypted 5 s past the session's limit is cleared or dropped; incoming links nobody took are dropped after 10 s | `PhoneLink.check` |
| logs: every connect (handle, address, bonded, encrypted), disconnect (handle, how long, who ended it, encrypted), advertising on (fast, slow, for pairing) and off (why), advertising failures (at most every 30 s, with counts) and the first success after them, our own disconnects with their reasons, the "stray" central-role connection, orphans, failed incoming connects | `PhoneLink`, `Peripheral.advertise`, `Central` |
| counters: `app.phone.stats()` (sessions, disconnects, recoveries, refused, advertising starts and failures, ghosts) | `PhoneLink.stats` |

The probe sends nothing on a live phone link: the MTU is exchanged in its first second (iOS
asks at once; the session asks after 1 s otherwise) and NimBLE then answers EALREADY. On a
sensor link that never exchanged it starts the exchange, which does no harm.

## Coexistence

- Register services before the sensor manager's first scan: NimBLE refuses with EBUSY once
  any GAP activity runs, and `Central` refuses first. The place is
  `c706.main.register_phone_services()`, which `main()` runs before `start_sensors()` (tested:
  registration there succeeds; after the sensor task's first scan it raises EBUSY).
- Advertising, scanning and the central links run together (10 controller activities: 8 links,
  a scan, advertising). The phone link uses whatever interval iOS picks (typically 30 ms, then
  longer when idle); MicroPython 1.29 cannot ask for another after connecting.
- An incoming connection appears as `Connection(role="peripheral")` through `ble.on_incoming`,
  with the same GATT client calls for AMS (and ANCS later), and discovery shares the one
  discovery lock with the sensor links.
- `notify()` does not retry: ENOMEM (mbufs) returns False and the caller paces itself; frames
  are at most MTU - 3 bytes (244 at 247; iOS asks for 185).
- Tested in the simulator: three BLE sensors and the phone on one radio, sensor data and AMS
  both flowing (`tests/test_phone_link.py`). Not tested on hardware: scan duty and phone link
  together (bring-up).
- Wi-Fi: while the hotspot runs ([wifi-admin.md](wifi-admin.md)) the access point shares the
  2.4 GHz radio with BLE through IDF software coexistence (`CONFIG_ESP_COEX_SW_COEXIST_ENABLE`,
  decision 261229-083225-47): BLE gets time slices, so sensor links may see more latency or
  drops. The hotspot runs only at a stop (not while a ride is moving). Untested on hardware.
- Wi-Fi station (map downloads, [map-install.md](map-install.md) "Speed on a real network";
  verified on hardware 2026-12-30): Bluetooth stays on during a download and nothing of it
  is paused (decision 261230-204800-168). Measured from the Wi-Fi side: with the IDF's
  default TCP window (four segments, one window per round trip) advertising every 100 ms
  took a download from 253 to 94 KB/s and a passive scan to about 135 KB/s at 10 %, 50 % and
  100 % duty alike; the app's own advertising (417.5 ms) halved the app's speed. With the
  window of 32 segments the firmware has now, the app's download ran at 345 to 405 KB/s
  with advertising, 331 and 382 beside a passive scan at 10 % and 100 %, 444 without
  advertising and 405 with the controller off. The IDF needs the station's modem sleep
  while Bluetooth is on (it aborts when it is switched off), so the power save is left at
  the driver's default. Not measured: the Bluetooth side during a download (advertising
  seen by a phone, a sensor link's latency), a phone connected, sensors connected.

## Simulator (`sim/ble_emu.py`)

`Radio` emulates `bluetooth.BLE` (methods and IRQ tuples of the 1.29 binding, including its
quirks: EALREADY when scanning twice, SCAN_DONE on stop, a scan stopped by connect, a failed
connect reported as PERIPHERAL_DISCONNECT with handle 0xFFFF, EBUSY for a second
characteristic discovery, CCCD-gated notifications, MTU = min of both sides, ATT errors for
bad reads / writes, ATT round trips of 15 ms). Peripherals, driven by the tape: `HrStrap`
(HR with contact and RR, 1 Hz), `PowerMeter` (power, 48/52 balance with left reference, crank
and wheel revolutions, energy, feature, location, control point: offset compensation answers
-25 after 1.5 s, crank length), `CscSensor` (wheel and crank, silent while standing). Each has
battery and device information services, a scan response with its name, an appearance and an
RSSI. `dropped` takes one away (link lost after a 2 s supervision timeout, no advertising);
`accept_connect = False` makes connections fail.

`sim.world.Simulator` adds them by default (`ble_sensors=("hr", "power", "csc")`, through
`sim.ble_emu.attach()`; `python -m sim.run --ble-sensors hr,power` picks, `--ble-sensors ''`
none). They are discoverable, not paired. `SimHal.ble` builds a fresh Central on every boot,
with or without peripherals. Headless scripts: `bledrop:hr`, `blerestore:hr` (or `all`);
`summary.json` and the browser status have a `ble` section; the browser page has a present /
away checkbox per emulated sensor (sim.md).

The emulator is written in the MicroPython subset, so `tests/mpy/test_ble_flow.py` runs the
whole flow under the unix port.

Peripheral role in the emulator: `gatts_register_services` lays handles out as NimBLE does in
this build (ours from 14, Service Changed at 8) and keeps a server table; `gatts_read` /
`gatts_write` / `gatts_set_buffer` / `gatts_notify` / `gatts_indicate` (indications confirmed
with `_IRQ_GATTS_INDICATE_DONE`; `radio.congested = True` makes them fail with ENOMEM);
`radio.accept(peer)` is a central connecting to us (needs connectable advertising, which then
stops; `_IRQ_CENTRAL_CONNECT` / `_IRQ_CENTRAL_DISCONNECT`); `radio.peer_write(link, handle,
data)` is the phone writing our characteristic, cut to the value buffer (20 bytes unless
`gatts_set_buffer`, as MicroPython) and refused before encryption for `FLAG_WRITE_ENCRYPTED`;
characteristics of an emulated peer marked `secure` answer ATT 0x0F (insufficient
encryption) until the link is encrypted; `gap_pair` / `gap_passkey` go to the peer's
`security_request` / `passkey_given` hooks.

`sim/phone_emu.py` `FakePhone` is the iPhone: it connects when the C706 advertises (bonded, or
`want_pair`), restores encryption through `_IRQ_GET_SECRET` or pairs (passkey display action,
the user types the C706's passkey after 2 s, `_IRQ_SET_SECRET` for both key types,
`_IRQ_ENCRYPTION_UPDATE`; `typed` sets a wrong one), exchanges MTU 185, serves the GAP device
name and AMS (media.md), and acts as the app's GATT client (`write()`, `rx`).
Stack faults for the recovery tests: `radio.lose(h, readvertise=False)` deletes a link
without an event (ESP-IDF's re-attempt path; with `readvertise` advertising restarts with
empty data), `radio.stop_advertising_silently()`, `radio.accept(peer, misreport=True)` (the
link is up but the host hears a failed connect), `radio.handles = "lowest"` (handles reused
as many controllers do; default: counting up), `radio.adv_errors = n` (the next n
`gap_advertise` calls fail with `adv_errno`), ENOMEM for connectable advertising with every
link in use, and EALREADY from `gattc_exchange_mtu` once a link exchanged its MTU (NimBLE).
`phone_emu.attach(simulator, bonded=True)` adds it and seeds both sides' keys;
`python -m sim.run` has it in the browser mode (`--no-phone`, `--phone-track-s`), off headless
unless `--phone`; scripts `phone:next|prev|toggle|away|back|pair|forget`; the browser page has
buttons for them and the present / away checkbox under BLE sensors.

## Tests

`.venv/bin/python -m pytest tests/test_ble_*.py tests/test_sensors_*.py -q` (67 tests, under
1 s on CPython, virtual time): `hal.ble` from `device.make_ble()` over a stand-in `bluetooth`
module and from `SimHal`, main.py's order (phone services registered before the sensor task,
EBUSY after its first scan, the UI task alone starting nothing); zero offset of the power
source with an ANT+ and two BLE meters; the status bar's sensor code and golden; parsers against hand-built packets in specification field order,
every CPS flag at once, flag combinations, truncations, counter rollovers (32-bit wheel,
16-bit crank and time), hold and stop, bad steps; clients on a fake link; Central over the
emulator (scan filters and merge, connect, timeout, discovery, read errors, MTU, refusal of
long writes, disconnect, pairing and the key store, scan pause during connects, serialised
discovery on two links, queue bound, registration after central use); the arbiter; sensors.json
v1 -> v2 and both radios sharing it; ANT+ zero offset; search, pair, two meters of one kind and
takeover; backoff (5 attempts in 20 s while connections fail); rename, wheel size, forget;
golden images and key / touch flows of the screens; the full app in the headless simulator
(search screen + key C pairs, data in telemetry, priority, zero offset -25, a dropped sensor
lost and back, reconnection after a reboot from sensors.json, the headless script). The
MicroPython gate imports every module and runs `tests/mpy/test_ble_flow.py` (parsers, then
search -> pair -> data -> loss -> reconnect on real time, about 11 s).
`tests/test_ble_config.py` checks the board budget and, after a build, the generated sdkconfig.h.

Phone link: `.venv/bin/python -m pytest tests/test_ble_peripheral.py tests/test_phone_*.py -q`
(51 tests, about 3 s): the contract (handles, the same definition twice, registration after
start refused, handle mapping when the stack differs, buffers, writes in order and longer than
20 bytes, notify / indicate / congestion / oversize, listeners, `FakePeripheral`), advertising
payload sizes and contents, the table signature, Service Changed handle and bytes, the bond
store (NVS round trip with a stand-in `esp32.NVS`, file backend, damaged file, migration and
blanking of the eMMC store, forget keeping sensor keys, the phone cap), the connection
reservation; AMS (media.md); and in the simulator with `c706.main`: bonded reconnect at boot
and after a reboot with keys in `flash/` only, pairing through the screen with the passkey,
a wrong passkey, pairing refused outside the window, Forget phone, Service Changed once after
a table change, fast then slow advertising, an AXS press skipping a track with the popup
after it, and three BLE sensors with the phone. `tests/test_phone_mpy.py` runs parsers, the
bond store, registration and an AMS link over the emulator under the MicroPython unix port
and CPython and compares.

Recovery: `tests/test_ble_robust.py` (the IRQ handler surviving bad tuples and the pump
logging it, the queue keeping link events and re-queueing dropped adverts, a reused handle
ending the stale link first, an unanswered bond-key request, probe and audit, `pair()` not
repeating its security request, the disconnect line) and `tests/test_phone_recovery.py`
(virtual time, emulated iPhone, no UI): a lost link with advertising back and the reason
logged, our own disconnect reasons, a link deleted by the stack with and without NimBLE
advertising again and on a reused handle, a connection gone before setup, a misreported
connect, a reconnect after 30 minutes out of range with advertising stopped silently on the
way, advertising failures counted, logged once and retried, advertising beside a sensor scan,
and 25 flaps of four kinds ending in one consistent link.

Radio preference and log folding: `tests/test_sensors_radio_pref.py` (ANT+ before BLE for
power, heart rate, cadence and speed; the fallback after 3 s and the return; a dedicated BLE
sensor against an ANT+ meter's derived value; two BLE meters; a silent BLE meter; the real
ANT+ power decoder beside a BLE meter; one meter alone against the arbiter as it was; the
signs of riding for the ride type) and `tests/test_logfold.py` (five ANT+ channels without
sensors for four hours, a state change logged at once with the count, a phone that comes
and goes).

## Connection budget

`firmware/boards/MAGENE_C706/sdkconfig.board` (decision 261228-002415-17):
`CONFIG_BT_NIMBLE_MAX_CONNECTIONS=8`, `CONFIG_BT_CTRL_BLE_MAX_ACT=10`,
`CONFIG_BT_NIMBLE_GATT_MAX_PROCS=8`, `CONFIG_BT_NIMBLE_MSYS_1_BLOCK_COUNT=24`. RAM: about 8 to
10 KB more internal RAM than MicroPython's defaults (estimate; measure on the device).

The phone link is one of the 8: once it is set up, `ble.reserve = 1` makes `connect()` refuse
(ENOMEM) a sensor link that would take the last free one while no phone is connected, so
sensors get at most 7 (HR, power, speed / cadence, two AXS, a second meter or radar, one
spare) and the phone can always connect; a connected phone holds its own link and no
reservation (decision 261228-133021-31). Advertising is the 10th controller activity.

## Not verified

Nothing has run against a real BLE radio or sensor. Unknowns to check on the C706: the IRQ
tuples and timings of real NimBLE, RR and power values from a real strap and meter, whether a
Quarq answers offset compensation over BLE (decision 261228-003834-18), scan duty versus
battery life, the RAM figures, and two links discovering at once on real hardware.

Phone link, all untested on hardware (bring-up items in docs/hardware/bring-up.md): that iOS
lists the C706 in its Bluetooth settings with the ANCS / AMS solicitations and pairs with the
passkey; `esp32.NVS` blob writes and reads of the bond document; reconnection after a reboot
(resolving-list restore through `_IRQ_GET_SECRET` with an index); the handle layout of this
build (the start-up log says when the stack's handles differ from the announced ones) and so
the Service Changed handle, and whether iOS re-discovers on our indication; NimBLE sending
`gatts_notify` data with no CCCD written; the gap_advertise keyword arguments on the real
binding; the phone link's interval beside sensor links and a 50 % search scan.

Phone link recovery, from source reading only (2026-12-29): that NimBLE answers
`gattc_exchange_mtu` with ENOTCONN for a deleted link and EALREADY after an exchange in either
direction (ESP-IDF 5.4.2 `ble_att_clt_tx_mtu`); that the re-attempt path swallows the
disconnect of a posted connection on the C706's controller; that `gap_advertise` succeeds
during a sensor scan or connect; how often iOS retries a bonded accessory that refused it.
The first field log (`events.log`) after a ride should show which of the causes above occur.
