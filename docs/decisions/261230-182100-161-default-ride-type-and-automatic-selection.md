# A ride's type: the default, then a paired sensor that has been present, then the rider; nothing is asked

- Status: accepted
- Decided by: owner (a default in the menu; a live e-bike sensor set overrides it; "this cycling profile system should be unobtrusive": "I turn it on and it is ready immediately"); agent (e-bike and ride types session) for the rules
- Date: 2026-12-30

## Context

The owner: "If a live ant+ ebike sensor set is present during a ride, the ride should be
classed as an ebike ride ... add a default ride profile option in the menu system. The ebike
ant+ determining ride profile should override the default profile selected." And what the
owner likes most about the unit is that nothing has to be chosen before riding.

The stock nRF may not be able to open the e-bike's own ANT+ channel (device type 20,
261230-182500-165), while it can open the same bike's speed/cadence and power sensors.

## Decision

- **Nothing is asked at power-on or at the start of a ride.** There is no profile picker.
- **Default** (`ride_type` in the rider profile, Road): Menu > Ride > Default ride type.
- **A paired sensor can carry a ride type** (`ride_type` in its `sensors.json` entry):
  - an e-bike's own sensor (kind `ebike`) always carries E-bike or E-mountain bike;
  - a power, speed, cadence, speed/cadence or trainer sensor can be given any of the six in
    its menu ("Ride type"; "Not set" by default). Not a heart-rate strap, a radar, a light
    or a shifter: those move between bikes or say nothing about the bike.
- **Such a sensor sets the ride's type once it has been present.** Per ride second while the
  timer runs, for a sensor that is paired, connected and heard in the last 3 s:
  - 30 seconds, not necessarily in a row, in which its own data showed the bike being ridden
    (an e-bike's speed of 0.8 m/s or more, power or cadence above 0, new wheel revolutions);
    or
  - 30 seconds heard, and still heard with the unit 300 m or more in a straight line from
    where it was when the sensor was first heard in this ride.
- **Only a paired sensor counts**, never a broadcast that was not paired.
- **What a sensor set stays for the ride**, whatever the sensor does afterwards.
- **The rider's choice during the ride** (Menu > Ride > This ride) replaces the default or a
  sensor's type and is not changed by a sensor after that.
- **Which e-bike type** is the sensor's own property. It is asked **once, when the e-bike's
  sensor is paired** ("This e-bike is"), with the type that goes with the default selected
  (Mountain bike or Gravel: E-mountain bike; else E-bike); backing out keeps the suggestion;
  the sensor's menu changes it.
- **Told once:** a banner "Ride type" / the label for 4 s when a sensor sets it, and an event
  log line that names the sensor by its radio and ANT+ device type only.

## Why

- **A type per sensor, not "e-bike sensor present" alone:** it lets the bike's standard ANT+
  sensors stand for the bike when the LEV channel cannot be opened, and it is the same
  mechanism for an e-road bike and an e-MTB in one household (and, set by the rider, for a
  trainer or a gravel bike).
- **Asked at pairing rather than derived from the default:** deriving it would make the
  first Levo ride "E-bike" for a rider whose default is Road, or push that rider into a
  default of Mountain bike that is wrong for the road rides. Pairing is a deliberate act in a
  menu, outside any ride; one press, once per bike.
- **"Present" by the sensor's own movement:** a bike that stands beside the one being
  ridden (a parked bike nearby, switched on or on its charger) is paired and in
  range for the first half minute, and reports no movement. Beside an indoor trainer it is
  in range for the whole ride. Signs of riding from the sensor itself tell the two apart
  without GNSS.
- **The 300 m rule** covers a sensor whose data never shows movement (an e-bike that does
  not fill its speed): ANT+ and BLE do not reach 300 m, so a sensor still heard there
  travels with the rider.
- **30 s** is long enough to ride out a roll past a parked bike and short enough that the type
  is set before the first lap and while the file is a few kilobytes (261230-182200-162).

## Consequences

- An e-bike ride shorter than 30 s of riding keeps the default.
- A rider who marks the power meter of a bike and moves that meter to another bike gets the
  first bike's type until the sensor's menu is changed.
- ANT+ allows one paired sensor per device type today: the e-bike's ANT+ power sensor takes
  the place of another bike's ANT+ power meter (the search screen says "… replaces …"). The
  e-bike's speed/cadence sensor does not collide with a power-meter-only road bike.
- Tested: the default, the 30 s, the drop-out, a parked bike beside a road ride and beside a
  trainer, an unpaired broadcast, the rider's choice (`tests/test_ride_type.py`,
  `tests/test_ant_lev.py`, `tests/test_ui_ride_type.py`). Untested on the C706 and with a
  real e-bike.
