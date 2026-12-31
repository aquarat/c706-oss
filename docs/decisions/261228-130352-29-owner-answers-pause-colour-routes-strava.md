# Owner answers: pauses, riding defaults, colour vision, music, routes, Strava, climbs

- Status: accepted
- Decided by: owner (2026-12-28), answering the questions at the end of the review round
- Date: 2026-12-28

## Decisions

- **Auto-pause** resumes at 2.0 km/h (was 3.0), and distance is not counted while
  auto-paused, as Garmin does. Pausing below 1.5 km/h stays.
- **Riding defaults** stay as proposed: backlight dims to 15% after 15 s, auto power-off
  after 15 minutes idle, touch locked while moving except the map zoom buttons, and the
  crash-loop fallback powers off after 10 minutes without USB. The owner believes the panel
  is **transflective**, so the backlight level and timeout are settled by testing on the
  bike (bring-up item), not by the simulator.
- **Colour vision:** no colour-vision deficiency was assumed, but a menu
  setting should swap palettes for the common types (red-green first: deuteranopia and
  protanopia are common in men; also blue-yellow).
- **Manual pause does not auto-resume.** The device warns that the ride is paused when the
  rider is moving, as the Karoo does.
- **Music:** skipping tracks on the iPhone with AXS buttons is wanted, with a small popup when
  the track changes (Apple Media Service, decision 261227-224543-05).
- **Route following** does not need off-course guidance or turn cues for this owner; those
  matter only with intelligent or dynamic re-routing. Near-term route work is the line on
  the map, progress, distance and ascent to go, and climbs.
- **Strava upload from the phone app** is used actively and is to be built.
- **Climbs**, during a climb and along a route, are wanted; DEM downloads are to be supported
  for them (routes from Google Maps carry no elevation).

## Consequences

- Turn cues, off-course alerts and re-routing move from "before first ride" to "later" in the
  gap analysis; route line, progress and climbs stay.
- The phone link needs the BLE peripheral role with bonding (shared by AMS and the companion
  service) and the device-side ride sync protocol before the app can upload anything.
