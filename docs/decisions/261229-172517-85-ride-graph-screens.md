# Ride graph screens: rows on a ride's summary, one screen per channel, reading line

- Status: accepted
- Decided by: agent (ride graphs session)
- Date: 2026-12-29

## Context

The graphs of decision 261229-172517-84 need an entry point and a screen that fit the
existing menus, key map and touch rules (decisions 261227-232629-14, 261228-235951-45).

## Decision

- A ride's summary in Menu > Rides gets a "Graphs" section right after its first figures
  (one scroll from the top): "Heart rate", "Power", "Elevation", "Temperature", "Speed", a row
  only for what the ride recorded (from its summary; a record written before the altitude and
  temperature fields existed offers both, and the screen says "Not recorded on this ride" when
  there is nothing). In summaries, D now selects an action row as soon as it scrolls into view.
- A graph screen: the title is the channel; a row of three figures (min / avg / max; power
  avg / NP / max; elevation min / max / ascent; speed avg / max / min); the plot (268 x 256 px)
  drawn with `gfx.Surface.graph` like the graph fields, filled and outlined, heart rate and
  power in the rider's zone colours per column; values at the top, middle and bottom of the
  axis; time or distance labels under it and a hint line.
- Keys: D / E next / previous graph of the ride (wrapping), C time / distance (the choice is
  kept for the next graph until the unit restarts), hold D / E moves a reading line 8 columns,
  A back, B closes the menus.
- Touch: a tap or a drag that starts on the plot puts a reading line there; the figures row
  then shows the time (or distance), the value and the other axis at that point. A tap
  elsewhere clears it, a tap on the axis labels switches the axis, a swipe right goes back,
  left to the next graph. Strokes that start off the plot stay swipes.

## Why

Separate rows and screens are what the owner asked for and keep the summary itself fast. The
reading line follows the drag rule that a screen claims only strokes that start on what they
move (the map does the same), so swipe-right-to-go-back still works everywhere else.

## Consequences

- Goldens `graph_{hr,power,elevation,temperature,speed}_{day,night}`, `graph_progress`,
  `graph_hr_reading`, `graph_elevation_distance`, `graph_not_recorded`, `rides_detail_graphs`.
- The graph screens are unverified on the C706 (frame times of the 268 x 256 plot redraw while
  dragging the reading line are estimated from gfx.md, not measured).
