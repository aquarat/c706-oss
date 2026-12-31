# Ride types and e-bikes

What kind of ride a file says it is, how that is decided without asking the rider, how it is
changed afterwards, and the ANT+ light electric vehicle (LEV) profile for an e-bike's own
system. Decisions 261230-182000-160 to 261230-182500-165.

Modules: `c706.telemetry.ridetype` (the types, the selector), `c706.telemetry.ride` (the ride's
type, the indoor rules), `c706.record.recorder` and `c706.record.fit` (what is written),
`c706.record.retype` (changing a finished ride), `c706.devices.ant_profiles.LightEV` (the LEV
pages), `c706.sensors` (a ride type per sensor, ANT+ before BLE), `c706.ui` (Menu > Ride, the
ride's detail, the sensor screens, the status icon).

The rule everything here follows (owner, 2026-12-30): the unit is switched on and is ready.
**Nothing is asked at power-on or at the start of a ride.** There is no profile to pick. A ride
gets a type by itself, and someone who cares can change it, during the ride or after it.

## Ride types

| Key | Label (short) | FIT `sport` / `sub_sport` | Garmin Connect calls it | Strava on upload |
|---|---|---|---|---|
| `road` | Road | 2 cycling / 7 road | Road Cycling | Ride (presumed, not confirmed) |
| `gravel` | Gravel | 2 / 46 gravel_cycling | Gravel Cycling | Gravel Ride (reported by users, not confirmed) |
| `mtb` | Mountain bike (MTB) | 2 / 8 mountain | Mountain Biking | Mountain Bike Ride (reported, not confirmed) |
| `ebike` | E-bike | 2 / 28 e_bike_fitness | eBiking | E-Bike Ride (Strava says rides recorded in a device's e-bike mode arrive as e-bike rides; the FIT value is not named) |
| `emtb` | E-mountain bike (E-MTB) | 2 / 47 e_bike_mountain | eMountain Biking | E-Mountain Bike Ride (reported by Garmin users, not confirmed) |
| `indoor` | Indoor | 2 / 6 indoor_cycling | Indoor Cycling | Ride; marked as a trainer ride when the file has no positions (documented) |

- **Verified:** the numbers, against the FIT profile that ships with fitdecode 0.11.0
  (exported from FIT SDK 21.171) and Garmin's fit-python-sdk profile 21.225, by name
  (`tests/test_ride_type.py::test_types_map_to_the_fit_profiles_numbers`). Files written with
  each type are read back by fitdecode with their names.
- **Documented by Strava** (developers.strava.com/docs/uploads): "Activity type is detected
  from `session.sport` & `session.sub_sport`"; activities without positions are marked as
  stationary (trainer). There is no published table of which value gives which type.
- **Not verified:** the Strava column above apart from those two statements. Nothing was
  uploaded from this firmware. One report says an Edge's eMTB file reached Strava as a plain
  e-bike ride when another Edge setting was on, so Strava may look at more than these two
  fields. The first uploads of each type are the test.
- A file written before ride types is cycling / generic (0) with the sport name "Ride": no
  type, shown as "Not set". FIT sport 21 (e_biking), which some devices write, reads as an
  e-bike type.
- The type is written in three places: the `sport` message at the file's head (with the label
  as its name), every `lap` (fields 25, 39) and the `session` (fields 5, 6).

## How a ride gets its type

`ride.types` is a `ridetype.Selector`. In order:

1. **The default.** The rider profile's `ride_type` (Menu > Ride > Default ride type; Road
   until changed). The ride starts with it. Nothing is asked.
2. **A paired sensor that carries a ride type** sets the ride's type once it has been
   *present* (below). An e-bike's own sensor always carries one of the two e-bike types. Any
   sensor that sits on one bike (power meter, speed, cadence, speed/cadence, trainer) can be
   given a type in its own menu (Menu > Sensors > the sensor > Ride type; "Not set" by
   default). This is what makes "the e-bike's sensors are live, so this is an e-bike ride"
   work, and it overrides the default.
3. **What a sensor set stays** for the ride, whatever the sensor does afterwards (the bike's
   system switched off, out of range).
4. **The rider's own choice** during the ride (Menu > Ride > This ride) replaces either and
   is not changed by a sensor after that.

Each ride starts again at 1.

**Present** (`Selector.tick`, once per ride second while the timer runs; paused and
auto-paused seconds count nothing). The sensor is one the rider paired, it is connected and
was heard in the last 3 s (ANT+: a page; BLE: the link is up), and either

- its own data showed the bike being ridden in **30 of those seconds**, not necessarily in a
  row: an e-bike reporting a speed of 0.8 m/s or more, a power meter power or cadence above
  0, a wheel sensor new revolutions (`Arbiter.watch` / `moved`: measured values only, whether
  or not they won their channel); or
- it was heard in 30 seconds and is still heard with the unit **300 m or more**, in a
  straight line, from where the unit was when the sensor was first heard in this ride (for a
  sensor whose data never shows movement, such as an e-bike that does not fill its speed).

Why this is safe:

- **Only a paired sensor is ever asked.** A broadcast the rider did not pair (a neighbour's
  bike, a bike in a shop) is never in the sensor list and has no say
  (`tests/test_ant_lev.py::test_an_e_bike_that_was_not_paired_is_decoded_but_never_votes`).
- **The rider's own second bike** standing beside the one being ridden (parked nearby,
  switched on or on its charger) reports no movement, and ANT+ and BLE do not reach 300 m.
  Tested for a road ride that rolls away from it and for two hours on an indoor trainer
  beside it (`tests/test_ride_type.py`).

When a sensor sets the type the rider sees one banner ("Ride type" / "E-mountain bike", 4 s)
and the event log gets "ride: type emtb, set by a paired ANT+ sensor (device type 20)"; the
sensor's number or address is never logged.

### Which e-bike type

The type belongs to the sensor (`ride_type` in its `sensors.json` entry), not to the default:
a rider with an e-road bike and an e-MTB gets each right, and a Levo rider whose default is
Road is not pushed into changing the default for road rides. It is **asked once, when the
e-bike's sensor is paired** ("This e-bike is": E-bike / E-mountain bike), with the type that
goes with the default ride type selected (Mountain bike or Gravel: E-mountain bike; anything
else: E-bike). Backing out keeps the suggestion. Pairing is a deliberate act in the sensor
menu, never part of a ride, so the question costs the ride nothing; deriving the type from
the default instead would have made the first Levo ride an "E-bike" for a rider with the
default Road. It can be changed in the sensor's menu.

### Where the type can be changed

| When | Where | What happens |
|---|---|---|
| Before any ride | Menu > Ride > Default ride type | saved in the rider profile |
| During a ride | Menu > Ride > This ride | `ride.set_type()`: the open file's head is changed, banner "Ride type" |
| After the ride | Menu > Rides > the ride > Ride type | the FIT file is rewritten (below) |
| Per bike | Menu > Sensors > a sensor > Ride type | stored with the sensor |

## What is written while the ride is on

- At the start the file's head carries the default (the `sport` message).
- **When the type changes** (a sensor, the rider) the `sport` message is changed **in place**
  (`fit.Writer.patch`) and the change is synced with a checkpoint. The file is still open and
  unfinished at that point, as it is when the header is written over its placeholder at the
  end. The CRC needs no reading back: the FIT CRC starts at 0 and has no final XOR, so it is
  linear, and the new CRC is the old one XOR the CRC of the difference carried over the bytes
  that follow (`fit.crc_zeros`). A sensor sets the type about 30 s into the ride, when the
  file is a few kilobytes; a change hours in costs one pass of the C CRC over zeros.
- Laps and the session written from then on carry the new type. A lap that was closed before
  the change keeps the type it was written with (a sensor's 30 s come before any lap in
  practice; the edit after the ride sets every lap).
- **Power cut.** The checkpoint carries the type. The repair takes it from the file's head,
  which is changed before the checkpoint is written: after a cut between the two the tail
  repair's read-back fails on the CRC and the full repair finishes the file from the head
  (`test_a_cut_between_the_patch_and_its_checkpoint`). The full repair also reads the type
  from the laps.
- A change that cannot be written when it comes (a storage error) is tried once more at the
  stop, before the session says the type.
- **E-bike values** are record fields 117 `ebike_travel_range` (km), 118
  `ebike_battery_level` (%), 119 `ebike_assist_mode` (the bike's level number) and 120
  `ebike_assist_level_percent` (motor share, %): the FIT profile's own fields (numbers, types
  and units checked against the same two profiles). They are in a second record layout
  (`RECORD_E`, local message 12) used only for seconds that have such a value, so other rides
  keep the shorter record. Strava ignores them; Garmin Connect is reported not to chart them.

## Changing the type after the ride

`c706.record.retype.Job` (decision 261230-182200-162), driven by the ride's detail screen
25 ms per frame with the progress in the row ("Changing 60 %"):

1. **Copy.** `<id>.fit` is copied to `<id>.fit.new` with the new sport / sub_sport in the
   sport message (and its name), every lap and the session (`fit.Retype`). Everything else is
   byte for byte the same; the size does not change. The source's own CRC is checked on the
   way: a file that does not read back as written is refused ("The ride file is damaged"),
   not given a valid CRC over its damage.
2. **Read back.** The copy is read from storage (`fit.Check`): whole, a session, as many
   records as were copied, the same size, and its session says the new type.
3. **Swap.** The journal `retype.json` is written atomically; `<id>.fit` is removed and the
   copy takes its name; the bookkeeping runs; the journal goes.

It is the method of the clock correction and the merge (decisions 261230-124500-121 and
261230-135100-143): at every instant one whole file of the ride is on storage, and from the
journal on the next start finishes the change (`retype.recover`, in `main.sweep_rides` after
the merge recovery and before the sweep):

| Cut | On storage | The next start |
|---|---|---|
| while copying or reading back | the ride, a partial or whole `.fit.new` | the copy is swept; the ride is as it was |
| before the journal has its name | the ride, the copy, `retype.json.tmp` | the same |
| after the journal, before the swap | the ride (old type), the copy, the journal | `recorder.unshare` takes the copy for a second name of the same file (same size) and removes it; the journal makes the change again from the ride |
| between the removal and the rename | only the copy, the journal | the copy is checked again and given its name |
| inside the rename (two names on the copy's clusters) | both names, the new content | `unshare` separates them; the file says the new type: bookkeeping |
| after the swap | the ride (new type), the journal | bookkeeping, the journal goes |

Each row is a test (`tests/test_ride_retype.py`), and the cut is also taken at every step of
the copy and the read-back. A copy that no longer reads back when it is the only file is
handed to the ride repair as a `.part`, never dropped.

Refused before anything is written: the ride is still being written, a merge or another
change has a journal, not enough free storage for a second copy, another merge runs. While
the change runs the detail screen offers no Merge or Delete, and closing it before the swap
cancels (the ride stays as it was).

**Bookkeeping** (caches of the file; repeating it changes nothing):

- the history record's type (4 bits of its flags; a record from before ride types reads as
  no type, and the record size is unchanged);
- the link's index entry: the cached CRC-32 goes (the bytes changed, the size did not),
  `type`, and `edited` when a phone had acknowledged the ride.

**The phone** ([link-protocol.md](link-protocol.md) 3.5): every `ride.list` row has `type`
when the file has one. A ride changed after it was acknowledged keeps `synced: true` and gets
`changed: true` until the phone acknowledges the file as it now is (`ride.ack` with the new
CRC-32). The synced flag is not taken back: the current app lists unsynced rides, finds one
it already holds and acknowledges it with the CRC of its own copy, which would fail for ever.
A connected phone gets the event `ride_changed`. What the app needs is in
[ios-app.md](ios-app.md), "Ride types".

**A merged ride** has one type in every place: the first e-bike type among its parts when a
part has one (a sensor or the rider said so, and the first part of a ride cut off in its
first 30 s is still the default), else the first part's type that is set. Nothing is asked;
the rider can change it afterwards like any ride's.

## Indoor

Done (decision 261230-182000-160), with the ride type Indoor, whoever set it:

- **Speed** is the wheel's or nothing: `Telemetry.indoor` stops `speed` falling back to
  `gnss_speed` (a receiver indoors drifts at 0 to 3 km/h).
- **Distance** is the wheel's (revolutions, or speed × time for a source without a count):
  no GNSS steps.
- **Auto-pause** follows the wheel speed; without one, power and cadence: pedalling keeps the
  ride on, 3 s without either pause it, and GNSS drift does not resume it. Moving time counts
  the pedalling seconds then.
- **The file** has no positions (records, laps, session) and says indoor_cycling, so Strava
  marks it as a trainer ride by its own rule.
- A switch to Indoor during a ride applies from then on; records written before keep their
  positions.

Left, each a follow-up:

- **A trainer's own speed and distance: built, untested on a trainer** (decision
  261230-231300-185). FE-C pages 16 and 25 give `wheel_speed`, `cadence`, `power` and `hr`;
  the ride counts the speed over time as distance (no revolution count), and auto-pause
  follows the speed. Needs a trainer heard over ANT+ FE-C; the stock nRF may not open the
  type, as for LEV.
- **Virtual speed from power** for the same case: not built.
- The map, the route progress and the GNSS alerts still follow the receiver indoors
  ("GNSS signal lost" can show on an indoor ride).
- A quiet BLE speed sensor's assumed stop still gives way to "GNSS travel" (decision
  261230-161000-155): a receiver that drifts 25 m in 30 s indoors can drop the assumed zero,
  and `speed` is then empty rather than 0 for those seconds.

## ANT+ LEV (device type 20)

### Sources

- The profile document "ANT+ Device Profile - Light Electric Vehicle", D00001390 Rev 1.1
  (2011), tables 4-1, 4-2, 5-2 to 5-16 and 6-1: the layouts below.
- Two open implementations that agree with it on every field read here: the Connect IQ
  decoder `EBikeSensor.mc` of maca88/E-Bike-Edge-MultiField and the encoder in
  OpenSourceEBike/TSDZ2_wireless (`firmware/ant_lev`). Read for the layouts; the code here
  is ours. (Two bugs seen there and not copied: an operator-precedence slip in a speed
  decode, and an encoder that leaves the reserved speed bits 0, which is why they are
  masked.)
- The FIT profile for the record fields (above).

**Every layout below is from that document and untested on hardware.** No e-bike has been
heard by this firmware.

### Channel

Device type 20, transmission type 5 from the bike, RF channel 57, period 8192 (4 Hz), the
ANT+ network. The bike sends pages 1, 2 (or 34) and 3 once a second each and a fourth slot
with page 4, page 5, a maker's page or common pages 80 / 81. On this hardware the nRF sets
these (see "The radio").

### Pages

Little-endian; byte 0 is the page number.

| Page | Bytes | Field | Encoding |
|---|---|---|---|
| 1, 2, 34, 3 | 6, 7 bits 0..3 | speed | 12 bits, 0.1 km/h; byte 7 bits 4..7 reserved, masked |
| 1 | 1 | temperature state | bits 0..2 battery, 4..6 motor (0 unknown, 1 cold .. 5 hot); bit 3 / 7 battery / motor overheat alert |
| 1, 3 | 2 | travel mode | bits 3..5 assist level 0..7 (0 off), bits 0..2 regenerative level |
| 1, 3 | 3 | system state | bit 4 throttle, 3 light, 2 high beam, 1 left, 0 right turn signal |
| 1, 3 | 4 | gear state | bit 7 gears exist, 6 manual, 2..5 rear 1..15, 0..1 front 1..3 |
| 1 | 5 | error | 0 none, 1 battery, 2 drive train, 3 battery end of life, 4 overheating, 16.. the maker's |
| 2, 34 | 1..3 | odometer | 24 bits, 0.01 km |
| 2 | 4, 5 bits 0..3 | remaining range | 12 bits, km, 0 unknown |
| 34 | 4, 5 bits 0..3 | consumption | 12 bits, 0.1 Wh/km, 0 unknown |
| 3 | 1 | battery | bits 0..6 state of charge %, bit 7 battery-empty warning |
| 3 | 5 | assist share | motor power of motor plus rider power, %, 0xFF unknown |
| 4 | 2, 3 bits 0..3 | charge cycles | 12 bits, 0 unknown |
| 4 | 3 bits 4..7, 4 | consumption | 12 bits, 0.1 Wh/km |
| 4 | 5 | battery voltage | 0.25 V, 0 unknown |
| 4 | 6..7 | distance on this charge | 0.1 km, 0 unknown |
| 5 | 2 | modes | bits 3..5 assist modes, 0..2 regenerative modes |
| 5 | 3, 4 bits 0..3 | wheel circumference | mm, 0 unknown |
| 80, 81 | | maker, model, hardware, software, serial | the common pages, as for every sensor |

- **Assist levels are not 1..N** (table 6-1): a bike with three modes uses levels 2, 4 and 7.
  The decoder turns a level into "2/3" with that table when page 5 has given the number of
  modes, shows "Off" for 0, and shows the bare level for a bike that numbers its own way.
- **Page 5** is sent on request by the profile's rules: the decoder asks with common page 70
  up to three times per connection. The request needs the nRF to transmit, which is itself
  unverified ([c706.md](../hardware/c706.md)); without page 5 the level shows as a number.
- **Motor power** is not in the profile. The "Motor power (estimate)" field works it out from
  the rider's power and the assist share (rider × share / (100 − share)): coarse at high
  shares, and only right when `power` is this bike's rider power. It is a field, not a
  record value.

### What it gives

| | |
|---|---|
| Telemetry | `ebike_battery` (%), `ebike_assist` (level), `ebike_mode` ((level, index, modes)), `ebike_assist_pct` (%), `ebike_range` (m), `ebike_speed` (m/s), `ebike_odo` (m) |
| Fields (page editor, category "E-bike") | E-bike battery, Assist mode, E-bike range, Motor share, Motor power (estimate), E-bike speed, E-bike odometer |
| Sensor screen | battery, assist, motor share, range, speed, odometer, battery voltage, charge cycles, consumption, the bike's empty warning and error |
| FIT | the four record fields above; a `device_info` with ANT+ device type 20 and the battery |
| Status bar | a wheel with a bolt in the 16 px box (decision 261230-131900-141), after the heart and before the crank and the cog, so those two are left out first when the bar is full; grey while searching, struck when lost, the red bar under it at 20 % or less |
| Notice | "E-bike battery 20 %" and "… 10 %" once each on the way down, again only after the battery was 5 % above the step (setting `alert_sensors`, sound cue `sensor_battery`) |
| Ride type | the sensor's e-bike type, by the rule above |

### The bike's speed

The bike's speed is its own wheel sensor's. It is put as `wheel_speed` with priority 1:

| Rank | Source | Why |
|---|---|---|
| 1 | a dedicated wheel sensor (ANT+ or BLE speed, speed/cadence), priority 2 | revolution counts: exact distance, no quantisation |
| 2 | the e-bike's speed (LEV), a power meter's wheel speed, priority 1 | a wheel's speed in 0.1 km/h steps without a revolution count: distance is speed × time |
| 3 | GNSS | the fallback when no wheel source has been heard for 4 s |

Under trees and between rocks a wheel beats GNSS, which is why it ranks above it. One guard:
the bike's speed is used as a wheel speed **only once that bike has reported a speed above
zero** in this connection. A measured wheel speed of 0 pauses the ride against GNSS, so a bike
that never fills the field must not read as a standing wheel. (A Levo also broadcasts
ANT+ speed/cadence with revolution counts; paired, that is rank 1.)

## The radio

The nRF52832 runs the vendor's application and is the ANT+ radio; the ESP asks it to open
channels ([devices.md](devices.md), "ANT channel handling"). From the offline analysis of N74
1.156 (`docs/research/c706-companion-spec.md`, "ANT channel plan"; **unverified on
hardware**):

- **The channels are fixed, one per device type**, thirteen in all: light (35), radar (40),
  heart rate (120), power (11), FE-C (17), speed (123), cadence (122), speed/cadence (121),
  Di2 (reported as 128), shifting (34), one more special type (127), and two for discovery.
  There is no pool of free channels: all eleven sensor channels can be open at once (the
  owner's log has had power, light, radar, shifting and heart rate together), and a twelfth
  *type* has no channel. Each type's channel period and RF channel are in the nRF's table;
  the ESP sends only the type, the device number and the transmission type.
- **The open, close and transmit commands find their channel by device type through one
  map.** A type that is not in it resolves to no channel and the command is dropped: no
  status, no data. **Device type 20 is not in the map.** By this analysis the stock nRF
  cannot open an LEV channel.
- **Discovery is not filtered by type** in wildcard mode: a scan reports whatever it hears
  with its device type. An e-bike should therefore show in Menu > Sensors > Search as
  "E-bike <number>" even if it cannot be opened.
- On the ESP side at most 8 ANT+ sensors are paired (`ant.MAX_SENSORS`), and one per device
  type: pairing a second ANT+ sensor of a type takes the place of the first (the search
  screen says "… replaces …"). A full list answers "Sensor not paired".

So the LEV support is built the way every other profile is (type in `ant.LABELS`, a decoder,
pairing, the sensor screens) and **whether the channel opens is unverified until the owner's
bike is next to the unit.** When the nRF does not answer, the sensor stays "Searching", its
detail shows "Radio: No answer to the open request", and the event log says once "ant: E-bike:
the nRF has not answered an open for device type 20". The search goes on at the usual backoff
and costs one frame a minute and, since decision 261230-182600-166, one log line an hour.

What still works when it does not open: **the ride's type**, through the bike's other ANT+
sensors (next section), which are types the nRF has channels for. What does not: the battery,
the assist mode and the range. Those need the LEV channel, and that needs our own nRF
firmware ([nrf-own-firmware.md](../research/nrf-own-firmware.md): a new device type is one of
the reasons listed there) or the bike's own Bluetooth protocol, which is the maker's and not
researched here.

## The Specialized Turbo Levo SL (2020)

Reported by owners and reviewers (not by Specialized's documents, which could not be read):

- The Turbo Connect Unit on the top tube holds the ANT+ and Bluetooth radios. A Garmin Edge
  finds three ANT+ sensors on it: **speed/cadence, power** (the rider's power, no balance)
  **and an e-bike sensor (LEV)**. On an older Levo power and LEV were ANT+ only.
- A developer read LEV pages 3, 5 and 80 from a 2019 Levo: battery from page 3 byte 1,
  assist level from byte 2 bits 3..5, the number of modes from page 5.
- The Edge shows battery, assist mode and range. The range is reported as always 1 km on
  this generation; expect "1 km". A bike with a range extender is reported to show 100 % at
  most.
- "Fake channel" was a Mission Control option that put another value (such as the battery) on
  a standard channel; it is reported removed in 2022 and is not needed for power or cadence.

Assumed, to be seen on the bike: whether it sends page 4 or 34, its assist level numbers
(three modes: 2 / 4 / 7 by the table, or its own), whether it answers a page-70 request,
whether its speed field is filled.

## Bench steps for the owner (the bike next to the unit)

Have the bike switched on within a metre, the ride stopped. Menu > Sensors > Sensor debug log
on keeps every page for later. The event log lines are in `c706/logs/events.log` (the web
app's Device tab, or the phone).

1. **Menu > Sensors > Search for sensors**, up to 30 s. Expected rows, all "ANT+":
   "Power <n>", "Speed/cadence <n>", and "E-bike <n>" if the radio reports device type 20.
   Log: `ant: found E-bike <n> rssi -…`. No "E-bike" row: the bike is not broadcasting LEV,
   or the nRF's discovery does filter; go to step 4.
2. **Select "E-bike <n>".** "Sensor paired", then "This e-bike is": choose E-mountain bike.
   Log: `ant: open E-bike <n>-5`.
3. **Within 30 s, one of:**
   - `ant: E-bike connected`. **It works.** Menu > Sensors > E-bike shows Battery, Assist,
     Range; the status bar shows the wheel with a bolt. Note what Assist shows in each of the
     bike's modes (a number, or "1/3" to "3/3"), whether Range is 1 km, and whether Speed
     follows the wheel. Add the E-bike fields to a page (Menu > Pages > a field > E-bike).
   - `ant: E-bike channel ended (search deadline), opening again in 1 s`, and after the
     second try `ant: E-bike: the nRF has not answered an open for device type 20`. **The
     stock nRF does not open the type**, as the analysis says. The sensor's detail shows
     "Radio: No answer to the open request". Forget the sensor (it would search for ever).
   - `ant: E-bike channel ended (status 4), …`: the nRF opened a channel and heard nothing.
     Report it with the sensor debug log: not expected by either reading.
4. **The ride type without LEV.** Pair the bike's "Speed/cadence <n>". (Its "Power <n>" works
   too and gives the rider's power, but takes the place of another paired ANT+ power meter:
   the search screen says so.) In that sensor's menu set **Ride type: E-mountain bike**.
5. **A two-minute ride** with whichever sensor was paired. About 30 s after the wheel turns
   or the pedals push: the banner "Ride type / E-mountain bike", and in the log
   `ride: started (type road)` then `ride: type emtb, set by a paired ANT+ sensor (device
   type 20)` (or type 121 / 11). Save. Menu > Rides: the ride has the e-bike mark; its
   heading says "E-MTB".
6. **Upload that ride** and see what Strava and Garmin Connect call it. That is the
   verification of the last column of the table at the top.
7. The other bike, the e-bike switched on beside it: a ride of a few minutes must stay
   "Road".

## ANT+ before BLE

Owner: "generally you can prefer ANT+ sensors over BLE". Between two sources of the same kind
for one channel the ANT+ one is used; the BLE one when it is the only one, or when the ANT+
one has put nothing for 3 s. The rule, its limits (the kind of source ranks before the
radio: a dedicated BLE cadence sensor still beats an ANT+ power meter's cadence) and the
proof that one meter alone is read exactly as before are in [ble.md](ble.md),
"Arbitration", and decision 261230-182300-163.

## Tests

| File | What |
|---|---|
| `tests/test_ride_type.py` | the FIT numbers by name, the selector (default, 30 s, drop-out, the parked bike, 300 m, the rider's choice), the ride's `type` event, indoor (speed, distance, auto-pause by wheel and by power, positions), the file for each type, the head changed in place early and hours in, a cut before and after the checkpoint, e-bike record fields and their repair |
| `tests/test_ride_retype.py` | the copy differs only in the type and the CRC, every type, refusals, a damaged source, cancel, a merged file's layouts, a cut at every step and every write, the recovery cases, history, link rows and `changed`, `ride_changed`, merged types |
| `tests/test_ant_lev.py` | every page from constructed bytes, the reserved bits, the level table, the speed guard, the page-5 request, pairing type 20, the unanswered open, the sensor rows, votes, an unpaired broadcast |
| `tests/test_sensors_radio_pref.py` | ANT+ before BLE for power, heart rate, cadence, speed; the fallback and the return; one meter of either radio against the arbiter as it was |
| `tests/test_ui_ride_type.py` | nothing asked at the start, Menu > Ride, the banner, the detail row and the rewrite in frames, the sensor rows, the pairing question, the status icon, the notice, the E-bike fields; goldens |
| `tests/mpy/test_ridetype_flow.py` | the same paths on the MicroPython unix port (single-precision floats) |

## Not done

- **Nothing here has run on a C706**, and no e-bike has been heard.
- Several ANT+ sensors of one type with the channel handed to whichever is there (two bikes
  with ANT+ power meters): today the second replaces the first.
- The LEV display page (16) to change the assist mode from the unit, and the bike's light
  and gear states as fields.
- Session fields for e-bike totals (FIT has `avg_lev_motor_power` and others): no measured
  motor power to fill them.
- The simulator has no emulated e-bike.
- The phone app's side (ios-app.md).
