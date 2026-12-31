# SRAM AXS and Quarq: how a head unit talks to them

Research for the C706 firmware (2026-12-28), from public sources only. Every claim carries a
label:

- **DOCUMENTED**: SRAM / Quarq, Garmin, Wahoo, Hammerhead, COROS, ANT+ or Bluetooth SIG material.
- **RE**: reverse-engineered or paraphrased by others (open-source code, captures, forum
  reports); cited.
- **OURS**: our inference.
- **UNKNOWN**: nothing public found.

The ANT+ Shifting Rev 2 and Bicycle Power profile PDFs need an ANT+ adopter login, and
thisisant.com refused automated fetches. ANT+ byte layouts below therefore come from open
decoders that paraphrase the profiles. Nobody has published a capture of a real AXS groupset's
Rev 2 pages.

## Verdict

1. **AXS button presses reach a head unit as ANT+ Shifting Rev 2 "function set" events.**
   They arrive as page 0x02 on the same device-type-34 channel that carries the gears. They do
   not use the ANT+ Controls profile or BLE. The C706 should use ANT+ for AXS: the vendor nRF
   already opens type-34 channels and forwards their pages. **Confidence: medium-high.** It
   rests on vendor wording plus spec paraphrases. No on-air capture exists, hence the capture
   plan at the end.
2. **Quarq: use ANT+ by default.** ANT+ allows many listeners, and it carries page 0x01
   calibration with the offset and page 0x52 battery. BLE allows a single connection, which the
   AXS app may hold. BLE CPS zeroing is kept only as a fallback.

## 1. AXS over ANT+ (device type 34)

### Channel

- RF 57, period 8192 (4 Hz), transmission type low nibble 5. The shifting system is the master
  and broadcasts. **RE**: [RadiANT device-profiles §3.20], [openant shift.py], [openant-go shift.go]
- The head unit pairs to the **rear derailleur** as a "Shifting" sensor (Garmin: Sensors → Add
  → Shifting, then match the serial on the derailleur cage; Wahoo: Add Sensor → Other → "Gear
  Selection"). **DOCUMENTED**: [SRAM pairing guide], [Wahoo AXS article]
- Shifter-to-derailleur traffic uses SRAM's proprietary encrypted "AIREA" radio, which is
  neither ANT+ nor BLE. Over ANT+, head units get "gear selection, number of shifts and battery
  status". **DOCUMENTED**: [SRAM support 6054158150299], [6086267696795]

### Pages

| page | layout | evidence |
|---|---|---|
| 0x01 shift system status | [1] shift count, advances only when bytes 3-7 change; [2] bits 0-3 trim sequence; [3] rear gear bits 0-4 (31 = unknown), front gear bits 5-7 (7 = unknown), 0-based from the smallest chainring / largest sprocket; [4] totals, same packing; [5] invalid inboard / outboard rear shifts (nibbles); [6] the same, front; [7] shift failures rear / front | Magene vendor firmware decodes [3]/[4] (c606-oss RE, docs/hardware/c606-oss-HARDWARE.md); the rest **RE** [RadiANT], [openant], [cycling-site PR 640, from an on-air LTWOO capture] |
| 0x02 events (API level ≥ 1) | [1] event count; [2..6] the five newest events, newest first: bits 0-3 function set id (1-8), bits 4-5 type (0 single, 1 double, 2 long, 3 system), bits 6-7 zero; id 15 with type system = configuration changed | **RE** [RadiANT], [openant-go functionSetEvent()]; Tigge/openant masks the type wrongly (`(b & 0x03) >> 4`) |
| 0x03 function set configuration | one nibble per set (set 1 = [1] low nibble ... set 8 = [4] high nibble): bit 1 single, bit 2 double, bit 3 long enabled | **RE** [RadiANT] (openant reads it differently) |
| 0x04 trim index | [1] trim sequence, [2]/[3] outboard-most index rear/front, [4]/[5] current index rear/front | **RE** [RadiANT] |
| 0x05 API level | [1] 0 leader / 1 follower, [2..5] level LE32, [6..7] FF FF; a level-0 device has no pages 2-5 | **RE** [RadiANT] |
| 0x46 (common 70) request | head unit → system: `46 FF FF <descriptor 1 = component id> FF <times> <page> 01`; selects the component for pages 78/79/82 | **RE** [RadiANT]; the Magene firmware sends `46 FF FF FF FF 04 F5 01` (c606-oss RE) |
| 0x4E / 0x4F (common 78/79) | multi-component manufacturer / product info; [2] of 78 or [1] of 79: bits 0-3 component count, bits 4-7 component id; the rest as pages 80 / 81 | **RE** [RadiANT] |
| 0x52 (common 82) battery | [2] bits 0-3 number of batteries, bits 4-7 component id; [3..5] operating time; [6] 1/256 V (255 invalid); [7] bits 0-3 coarse V (15 none), bits 4-6 status (1 new … 5 critical) | Magene firmware (c606-oss RE); component ids **RE** [Garmin forum 430536 quoting spec table 6-3], [openant-go ShiftingSystemID] |

Component ids: 0 system, 1 front derailleur, 2 rear derailleur, 3 left shifter, 4 right shifter,
5 shifter, 6/7 left/right extension shifter, 8 extension shifter 1, 9/10 left/right extension
shifter 2, 11 extension shifter 2, 15 unknown. **RE**: as above.

Battery page 82 is sent about once a minute for the component with the lowest battery; head
units ask for the others with page 70. SRAM was seen reporting four batteries: two levers near
2-3 V and two derailleurs near 7-8 V. **RE**: [RadiANT], [Garmin forum 430536].

Scheduling: page 1 by default; page 2 every 4th slot plus the two slots after each event;
page 5 every 60 slots; pages 3 and 4 four copies on change. **RE**: [RadiANT]

Teeth per gear: Garmin's Connect IQ `DerailleurStatus.gearSize` exposes tooth counts, so some
page carries them. Which page is **UNKNOWN**. The Magene firmware requests a private page 0xF5
for chainring/cassette (c606-oss RE). We do not decode it; the rider picks the drivetrain in a
menu instead. **DOCUMENTED** (the API): [Garmin DerailleurStatus]

SRAM-specific pages 0xF0-0xFF: the Magene firmware names 0xF3 "shifter buttons" and 0xF5
"teeth" (c606-oss RE, not decoded there). No public source describes SRAM private pages.
**UNKNOWN**. The capture will show whether 0xF3 appears.

### How the buttons get there

- SRAM: the Bonus Buttons (2024 Red, Force) "can be used for ANT+ device control". The AXS
  Stealth Controller can be given "ANT+ functionality". Supported head units are Garmin Edge
  540/840/1040 and newer, all Wahoo ELEMNTs and Karoo, using Bonus Buttons, Wireless Blips and
  MultiClics. Buttons are configured in the AXS app under bike → Configure Controls.
  **DOCUMENTED**: [SRAM support 25564357783707], [36350831034523], [47889497330331], [6030759847451], [SRAM pairing guide]
- Wahoo: "map Left Bonus button Short/Long Press to ANT+ Function 1. Right … ANT+ Function 2.
  Simultaneous Short Press to ANT+ Function 3". Blips are short press only. **DOCUMENTED**: [Wahoo 18856512008850], [Wahoo 33770226935698]
- COROS: "set the ANT+ Control function to 'Function Set 1' for the left button, then
  'Function Set 2' for the right". **DOCUMENTED**: [COROS 30883348200724]
- Garmin: Edge firmware 21.16 "Added support for button control and trim adjustments for SRAM
  AXS shifting systems". That release came shortly after Rev 2 (function sets, trim index)
  was published in May 2024. Users assign "ANT+ Function 1/2" in the AXS app, and the Edge
  then offers "Set ANT+ Function 1/2". **RE** (forum, changelog quote): [Garmin forum 373688], [Garmin forum 428528]
- A Garmin staff post guessed that SRAM uses the ANT+ Controls profile. That is a guess, and
  every other source points to the shifting channel. **RE**: [Garmin forum 415327]
- Hammerhead Karoo pairs through its own AXS tab: hold the derailleur's AXS button, then
  AUTHORIZE. Its "Configure Controls" offers short and long press plus combos. Blips are short
  press only. **DOCUMENTED**: [Hammerhead 25672636525979], [25671266567195]. Which radio Karoo 3
  uses for this is **UNKNOWN**.
- Shift paddles cannot be assigned to ANT+ functions; SRAM gave a reason related to shifting
  other brands' derailleurs. **RE**: [Hammerhead community 36198687451035]
- Bryton: nothing found. **UNKNOWN**.
- **OURS**: the "function set" terms the vendors use are the Rev 2 page 2 field names, and a
  Garmin pairs only one sensor (the shifting system). Taken together, buttons arrive as page 2
  events on the type-34 channel. Press types seen in practice are single and long; the profile
  also allows double.

### ANT+ Controls profile (type 16), for completeness

In this profile the controllable device is the channel master (RF 57, period 8192). Page 0x49
generic command is sent by the remote as an acknowledged message: [1..2] serial,
[3..4] manufacturer, [5] sequence, [6..7] command LE16 (0 menu up, 1 menu down, 2 select,
3 back, 4 home, 32 start, 33 stop, 34 reset, 35 length, 36 lap, 32768+ custom). **RE**:
[openant controls_device.py], [openant-go controls_device.go]. Nothing ties AXS to it. A head
unit would have to run a master channel, which the vendor nRF firmware is not known to support
(**UNKNOWN**). Not implemented.

## 2. AXS over BLE

- SRAM documents BLE only for the AXS app. **DOCUMENTED**: [SRAM support 6054158150299]
- GATT, recovered from the Android app and checked on a GX Transmission derailleur and an AXS
  controller. **RE**: [GaborWnuk/sram-axs PROTOCOL.md]
  - Company id 0x0933, name "SRAM <serial>", vendor UUID base
    `d905XXXX-90aa-4c7c-b036-1e01fb8eb7ee`, service 0xFE51, no Device Information service.
  - Readable without a bond: battery 0x2A19, serial, model, firmware.
  - The drivetrain status (gear) is encrypted (AES-128-EAX). It needs a "SRAMBond" handshake
    (DH, g = 5, p = 2^128 − 713) started by holding the derailleur's AXS button.
  - Controller presses go over AIREA, not BLE.
- Adverts carry the battery without connecting. Manufacturer data 0x0933 (12 bytes after the
  company id): [7..8] mV LE, [11] % (0xFF on coin cells). Service data 0xFE51: [2..5] serial
  LE, [8] bit 7 set on battery packs. Adverts come only while the component is awake (minutes
  for packs, seconds for coin cells) and stop while the app is connected. **RE**:
  [tarekrached/esphome-sram-axs protocol.md], [karl-petter/sram-axs-for-ha]
- **OURS**: BLE gives a head unit nothing ANT+ does not already give, except battery adverts
  without pairing. Gears need a fragile reverse-engineered bond; buttons are not on BLE at all.
  We use ANT+ for AXS. We parse adverts passively (c706.ble.axs_adv) in case it is ever useful.

## 3. Quarq power meters

### ANT+ bike power (device type 11)

- Quarq is ANT manufacturer 7; SRAM is 268 (FIT profile). **RE**: [GoldenCheetah ANTChannel.cpp], fitdecode profile
- Quarq is event-synchronous: one message per crank revolution, with the main page 0x12
  (crank torque) plus a 0x10 (standard power) page about one slot in four. Quarq's own
  simulator writes 0x10 byte 2 as `0x80 | 50`. During dropouts, recover power from the
  accumulators; never record zeros for unknown power. **DOCUMENTED** (vendor test code and
  quiz): [SRAM/headunit_test ct_sim.py], [ant_quiz.pdf]
- Balance is "estimated" (from the two half-revolutions) on DZero/DFour, sent in 0x10 byte 2
  (bit 7 = right pedal). The spindle-based Rival AXS meter is left-only and sends no balance.
  **RE**: [DC Rainmaker DZero review], [Rival AXS review]
- Page 0x13 (torque effectiveness / smoothness): no source shows Quarq sending it. Probably not
  sent (**UNKNOWN**). Page 0x20 is SRM-only.
- Calibration, page 0x01 (**RE**: [quarqd ant_sport_messages.py], [GoldenCheetah ANTMessage.cpp], [Nordic SDK enum]):
  - request `01 AA FF FF FF FF FF FF` (manual zero, acknowledged);
  - answers `01 AC <az> .. .. .. <cal LE16>` success and `01 AF …` failure, where `<az>` is
    auto zero 0 off / 1 on / FF unsupported;
  - auto zero set `01 AB <0|1> FF…`;
  - auto-zero support `01 12 <cfg: bit 0 supported, bit 1 on> <raw int16> <offset int16>`;
  - custom calibration 0xBA-0xBD.
- The offset is in 1/32 Nm. Read it as **int16**: quarqd calls it uint16, but negative offsets
  are reported, and an ELEMNT showing "64766" fits −770 read as unsigned (**OURS**). Typical
  values are ±500, normal up to ±1000, and pre- and post-ride values should agree within 50.
  **DOCUMENTED**: [Quarq manual], [Quarq support 4524523205659 (search snippet)]
- MagicZero (DZero firmware 10 and AXS spiders) zeroes while coasting or stationary. Turning
  AutoZero off in the AXS app disables it. Whether a head unit's 0xAB changes MagicZero is
  **UNKNOWN**. **DOCUMENTED**: [SRAM MagicZero], [AXS power meter guide]
- Battery: SRAM says the meter's battery shows "on your … ANT+ bike computer", so page 0x52 is
  sent. **DOCUMENTED**: [AXS power meter guide]. The bit layout Quarq uses is the standard one
  (**UNKNOWN** in detail).
- Temperature and offset streaming: no public page. **UNKNOWN**. Quarq applies factory
  temperature compensation internally. **RE**: [DC Rainmaker DZero review]
- The meter's battery is not relayed through the AXS shifting network to third parties.
  **UNKNOWN**; nothing says it is.

### BLE Cycling Power

- DZero, DFour and AXS spiders advertise CPS. **DOCUMENTED**: [SRAM spider page]. They allow
  one concurrent BLE connection. **RE**: [Rival AXS review], [Slowtwitch thread]
- CPS (Bluetooth SIG 1.1, **DOCUMENTED**):
  - feature bit 9 = offset compensation;
  - control point 0x2A66 op 0x0C starts it;
  - the indication `20 0C <rc> [sint16 raw torque 1/32 Nm or force N]` answers it.
- Whether Quarq sets bit 9 and answers 0x0C is **UNKNOWN**.
- The battery is reported as % over BLE (Quarq staff, review comments). **RE**
- Known issue: early BLE firmware held the last wattage while coasting in Zwift. **RE**: [Zwift forum]

### Radio choice

SRAM: "Add your power meter to your bike computer as an ANT+ sensor for best results."
**DOCUMENTED**: [AXS power meter guide]. ANT+ lets the C706, a phone and the AXS app listen at
once, and it carries calibration with the offset. Default: ANT+. BLE (the CPS client's
offset compensation, via `c706.ble.quarq.zero`) is the fallback if the owner pairs the meter
over BLE.

## 4. User steps (owner's bike)

1. AXS app: open the bike → Configure Controls → for each Bonus Button / Blip / controller
   button, choose an "ANT+ Function" (1 = left, 2 = right is the common convention; 3 for a
   combo). Make sure the groupset firmware is current (Rev 2 needs 2024+ firmware).
2. C706: Sensors → Search → wake the derailleur (shift or press its AXS button) → pick
   "Shifting <number>". Number = the ANT+ id on the derailleur cage.
3. C706: AXS & power → Learn a button → press each button. The screen shows "Function n single
   / long" and what it does. C assigns the last button.
4. Quarq: pair as an ANT+ power sensor. Zero it from AXS & power → Power meter, with no weight
   on the pedals.

## 5. If the button protocol is not as described: capture plan

The decoder is table-driven (`c706/devices/axs.py`: `PRESS_TYPES`, `COMPONENTS`, the page
numbers and `_events()`), so a capture is enough to correct it.

1. C706, bike next to it, derailleur awake: AXS & power → Record ANT+ pages on. This writes
   `<root>/c706/logs/ant-capture-NNN.txt`: every type 34 / 11 page whose bytes changed, with
   milliseconds and the repeat count of the previous one.
2. AXS & power → Learn a button. Press each assigned button once short, once long, then both
   together, then shift up and down once each. The learn screen writes a "mark" line into the
   capture for every event it decodes. Pages it does not decode show live as "Other page".
3. Repeat with the buttons assigned to different ANT+ functions in the AXS app (to see a
   page 3 change and the id 15 "configuration changed" event).
4. iPhone, nRF Connect: scan, open the "SRAM <serial>" derailleur and a shifter, and export the
   advert and the GATT table (Services → share). Confirm the advert battery fields and that
   0x2A19 reads without bonding. Do not bond: a new bond re-keys the AXS app's link.
5. Quarq: with recording on, zero from the Power meter screen. The capture holds the 0x01
   request answer (offset, auto-zero byte). Note which of 0x10 / 0x12 / 0x13 / 0x52 appear.
6. Copy the capture files off the eMMC (USB) and compare them with the tables. A page-2 event
   byte that does not match goes into `PRESS_TYPES` / `_events()`; an unknown page number
   (e.g. 0xF3) gets its own branch in `AxsShifting.data()`.

## Sources

- RadiANT device profiles: https://github.com/winedarksea/RadiANT/blob/master/docs/device-profiles.md
- openant shift.py: https://github.com/Tigge/openant/blob/master/openant/devices/shift.py ; controls: https://github.com/Tigge/openant/blob/master/openant/devices/controls_device.py ; power: https://github.com/Tigge/openant/blob/master/openant/devices/power_meter.py
- openant-go: https://github.com/maxdukov/openant-go/blob/HEAD/devices/shift.go , https://github.com/maxdukov/openant-go/blob/HEAD/devices/controls_device.go
- cycling-site PR 640 (LTWOO capture): https://github.com/dchernykh1984/cycling-site/pull/640
- ANT+ Shifting Rev 2 bulletin: https://thisisant.developer.garmin.com/pages/developer/resources/tech-bulletin/ant-shifting-2-profile-now-available-to-ant-members/index.html
- Garmin Connect IQ: https://developer.garmin.com/connect-iq/api-docs/Toybox/AntPlus/ShiftingStatus.html , https://developer.garmin.com/connect-iq/api-docs/Toybox/AntPlus/DerailleurStatus.html , https://developer.garmin.com/connect-iq/api-docs/Toybox/AntPlus.html
- Garmin forums: https://forums.garmin.com/developer/connect-iq/f/discussion/430536/question-how-to-distinguish-components-for-electric-sram-shift-systems-via-antplus ; https://forums.garmin.com/sports-fitness/cycling/f/edge-1040-series/373688/edge-1040-series-sw-21-16-questions-about-features-from-changelog ; https://forums.garmin.com/sports-fitness/cycling/f/edge-1050/428528/not-seeing-ant-functions-in-the-sram-axs-force-shifting-sensor ; https://forums.garmin.com/sports-fitness/cycling/f/edge-1050/415327/bug-axs-functions-error-after-configuring-axs-blip-combo-press ; https://forums.garmin.com/sports-fitness/cycling/f/edge-mtb/422894/sram-axs-pod-controller
- Garmin Edge 1050 manual: https://www8.garmin.com/manuals-apac/webhelp/edge1050/EN-SG/GUID-D988D2BE-3B6B-4FCE-96D5-B9C5EC86B1A7-3699.html
- SRAM pairing guide: https://www.sram.com/en/sram/road/campaigns/pairing-your-bike-computer-with-SRAM-etap-axs-components
- SRAM support: https://support.sram.com/hc/en-us/articles/25564357783707 , /36350831034523 , /47889497330331 , /6030759847451 , /6054158150299 , /6086267696795 , /6225479178395
- Wahoo: https://support.wahoofitness.com/hc/en-us/articles/18856512008850 , https://support.wahoofitness.com/hc/en-us/articles/33770226935698
- COROS: https://support.coros.com/hc/en-us/articles/30883348200724
- Hammerhead: https://support.hammerhead.io/hc/en-us/articles/25672636525979 , /25671266567195 , /25730502422939 ; community https://support.hammerhead.io/hc/en-us/community/posts/36198687451035 ; karoo-ext DataType.kt https://github.com/hammerheadnav/karoo-ext/blob/HEAD/lib/src/main/kotlin/io/hammerhead/karooext/models/DataType.kt
- AXS BLE: https://github.com/GaborWnuk/sram-axs/blob/HEAD/PROTOCOL.md ; https://github.com/tarekrached/esphome-sram-axs/blob/HEAD/docs/protocol.md ; https://github.com/karl-petter/sram-axs-for-ha ; https://github.com/cagnulein/qdomyos-zwift/pull/4943
- Quarq / SRAM: https://github.com/SRAM/headunit_test (ct_sim.py, ant_quiz.pdf) ; https://github.com/SRAM/quarqd (mirror https://github.com/Cyclenerd/quarqd) ; https://www.sram.com/en/quarq/campaigns/magiczero-auto-calibration ; https://www.sram.com/en/learn/axs-power-meter-welcome-guide ; https://www.sram.com/en/quarq/models/pm-axs-spdr-d1 ; https://support.quarq.com/hc/en-us/articles/4524523205659 ; https://manualslib.es/manual/304078/Sram-Quarq.html?page=13 ; https://github.com/SRAM/qollector_interpret
- GoldenCheetah: https://github.com/GoldenCheetah/GoldenCheetah/blob/master/src/ANT/ANTChannel.cpp , ANTMessage.cpp
- Nordic SDK bike power calibration enum: https://docs.nordicsemi.com/r/PlkqS9Zasw7mZhKb0Mat_w/kRLdvDcfcRUg0z5PxfQZsw
- Bluetooth SIG CPS 1.1: https://www.bluetooth.com/wp-content/uploads/Files/Specification/HTML/CPS_v1.1/out/en/index-en.html ; BTstack CPS server: https://github.com/bluekitchen/btstack/blob/master/src/ble/gatt-service/cycling_power_service_server.c
- Reviews and forums: https://www.dcrainmaker.com/2017/04/quarq-dzero-review.html ; https://dcrainmaker.com/2021/04/rival-power-meter.html ; https://www.trainerroad.com/forum/t/quarq-dzero-axs-zero-offset/36566 ; https://www.trainerroad.com/forum/t/sram-axs-quarq-powermeter-magiczero-vs-autozero/46708 ; https://forum.slowtwitch.com/t/quarq-dzero-and-strava-app/773428 ; https://forums.zwift.com/t/quarq-dzero-calibration/188775 ; https://www.bikeradar.com/reviews/training/energy-meters/quarq-dfour-dub-power-meter-review
