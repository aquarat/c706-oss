# Turn cues are announced for found routes and ways back; an imported route gets none on its own line

- Status: accepted (what an off-route episode is, and the back-off: 261230-161700-157)
- Decided by: agent (routing build), within decisions 261230-114000-117 and 261228-134256-32
- Date: 2026-12-30

## Context

Decision 261228-134256-32 made turn cues and the off-course alert wait for re-routing.
Decision 261230-114000-117 designed cues from the routing pack's junction records. The owner
asked for a banner with the distance to the turn plus a tone, using the sound and alert code
there is. Imported routes (GPX, FIT) carry a line that is not on the pack's graph.

## Decision

- **Each cue is announced twice** through `App.alert("turn", ...)`: early, 15 s ahead at the
  current speed (not less than 100 m, not more than 300 m): "Left in 150 m" with the street's
  name; and at the turn, 4 s ahead (20-50 m): "Left" with the name. Tones: `nav_left`,
  `nav_right`, and the new `nav_cue` for everything else (roundabouts, walk, steps, ferry).
  The banner's key is one ("turn"), so a new cue replaces the old banner and they never
  queue. "Start" and "Arrive" are not announced as turns; arrival has its own banner
  ("Arrived", the name) and tone.
- **Telemetry:** `route_next` (metres to the next cue) and the new `route_turn` (its short
  text: "Left", "Rbt 2", "Keep R") every second.
- **Imported routes: no cues on the route itself.** While the rider is on a way back to an
  imported route (a found detour), its cues are announced and its last cue reads "Rejoin".
  Cues for the imported line itself need the line map-matched onto the pack; not built.
- **Off-course alert:** one "Off route" banner with the `nav_off` tone per off-route episode
  (after 8 s off, 40 m or more away, moving), saying "Finding a way back" with re-routing on
  or the distance with it off; then "Route updated" / "Way back found" with the new `nav_ready`
  tone, or "No way back found: straight line" after three failed searches.

## Why

Two announcements match what the owner asked for (distance, then the turn) with the banner
and tone code unchanged; one key keeps a dense run of turns from stacking banners that are
out of date when shown.

## Consequences

- A rider following an imported route gets no turn banners unless off it. Stated in
  routing.md "What does not work well".
- The early distance is rounded to 10 m and is the distance when the banner was raised; it
  does not count down on the banner (the `dist_next` field does).
