# Six ride types, their FIT sport and sub_sport, and what Indoor means

- Status: accepted
- Decided by: owner (the request and the list: "indoor, eMTB, ebike (road), gravel, or just 'Bike (road)'. You can relabel these if you like and you can add more or less"); agent (e-bike and ride types session) for the labels, the mapping and the indoor rules
- Date: 2026-12-30

## Context

Every ride was written as FIT cycling / generic with the sport name "Ride". The owner also
rides a Specialized Turbo Levo SL and wants such a ride "classed as an ebike ride for strava
purposes", and a type the rider can set.

## Decision

- **Six types** (`c706.telemetry.ridetype.TYPES`), all FIT `sport` 2 (cycling):

  | Key | Label | Short | `sub_sport` |
  |---|---|---|---|
  | `road` | Road | Road | 7 road |
  | `gravel` | Gravel | Gravel | 46 gravel_cycling |
  | `mtb` | Mountain bike | MTB | 8 mountain |
  | `ebike` | E-bike | E-bike | 28 e_bike_fitness |
  | `emtb` | E-mountain bike | E-MTB | 47 e_bike_mountain |
  | `indoor` | Indoor | Indoor | 6 indoor_cycling |

- **Where it is written:** the `sport` message (fields 0, 1, and the label as its name, 3),
  every `lap` (25, 39) and the `session` (5, 6).
- **The default for a new ride is Road** (cycling / road), no longer cycling / generic.
- **No type:** a file with cycling / generic (every file written before this) has no type and
  shows as "Not set". FIT `sport` 21 (e_biking) reads as an e-bike type.
- **Sport stays cycling for the e-bike types** (sub_sport says e-bike), not `sport` 21.
- **E-bike values** go into the FIT profile's own record fields: 117 `ebike_travel_range`
  (uint16, km), 118 `ebike_battery_level` (uint8, %), 119 `ebike_assist_mode` (uint8, the
  bike's level number), 120 `ebike_assist_level_percent` (uint8, %), in a second record
  layout used only for seconds that have such a value.
- **Indoor** changes how the ride is measured, whoever set the type:
  - `speed` is the wheel's or nothing (no fallback to GNSS);
  - distance is the wheel's (no GNSS steps);
  - auto-pause and moving time follow the wheel speed, or power and cadence without one;
  - the file carries no positions (records, laps, session).

## Why

- These six are the types both Strava and Garmin Connect have a name for, and each is one
  `sub_sport` under cycling. More (commuting, cyclocross, track) would be list length without
  a platform that shows them differently.
- Cycling with sub_sport 28 / 47 is what a Garmin Edge is reported to write for its e-bike
  profiles, and what Garmin Connect names eBiking / eMountain Biking. `sport` 21 is used by
  watches; a reader that knows only cycling still reads the file as a ride.
- Road as the default: the owner's "or just 'Bike (road)'", and Strava shows it as a plain
  Ride like generic.
- The profile's own fields, not developer fields: readers that know the profile name them
  without a field description (fitdecode does).
- Indoor without the measurement rules would record a drifting receiver as speed and metres
  and leave a track of the living room: a type that only relabels the file would be a trap.

## Evidence

- **Verified:** every number above against the FIT profile in fitdecode 0.11.0 (SDK 21.171)
  and Garmin's fit-python-sdk profile 21.225, by name, in a test; files of every type read
  back by fitdecode with these names and a valid CRC.
- **Documented by Strava:** the activity type is detected from the session's sport and
  sub_sport; a file without positions is marked stationary.
- **Not verified:** which Strava type each value gives (no table is published; users report
  E-Bike Ride, E-Mountain Bike Ride, Gravel Ride and Mountain Bike Ride for the matching
  values, and one report has an eMTB file arriving as a plain e-bike ride). Nothing was
  uploaded from this firmware.

## Consequences

- Every new ride differs from yesterday's files in two bytes per place (sub_sport 7 for 0)
  and the sport name ("Road" for "Ride").
- A lap closed before a type change during the ride keeps the type it was written with; the
  edit after the ride sets every lap (261230-182200-162).
- Left for later: a trainer's own speed and distance (FE-C pages), virtual speed from power,
  the map and the GNSS alerts on an indoor ride (docs/design/ebike.md, "Indoor").
- Untested on the C706.
