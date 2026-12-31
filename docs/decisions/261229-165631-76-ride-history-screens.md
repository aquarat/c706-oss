# Menu > Rides: list, ride summary, totals, delete; one summary screen for both uses

- Status: accepted
- Decided by: agent (ride history session)
- Date: 2026-12-29

## Context

With the catalog of decision 261229-165631-75 the rides need screens. Garmin Edge, Wahoo
ELEMNT and Hammerhead Karoo all have a history on the device (docs/research/compare-*.md,
gap-analysis S17): a list of rides, each opening its summary, and totals. The firmware had a
ten-tile end-of-ride summary and a "Last ride" item that forgot the ride at the next start.

## Decision

- **Menu > Rides** (after Routes in the main menu) replaces "Last ride" (kept only without
  storage, where nothing is in Rides). Rows, newest first: "Totals" (second line: this week's
  rides and distance), then one two-line row per ride: date (with the year when it is not this
  year) and distance; moving time, ascent, average power (heart rate without power), a green
  check mark when a phone or tool has acknowledged the ride, the start time. The newest ride
  is selected when the list opens, so C opens it. While rides are
  still without a summary a "Reading older rides  N left" row shows and the list fills in.
- **A ride's summary** (title "Ride"): a heading row (date; start and end time, route), then
  figures two per row, most wanted first (distance, moving time, average speed, ascent, average
  and normalised power, average HR, calories, ride and elapsed time, maximum speed, descent,
  maximum power, work, TSS, IF, maximum HR, average cadence, laps; power, HR, cadence and
  calories only when the ride had them), then start (UTC), route, file name, file size, phone
  sync, and "Delete ride".
- **The end-of-ride summary** after Save is the same rows ("Ride saved" / "Ride not saved"
  with the reason), five rows above the Done button: A, B, C and the button close it as before,
  D / E and a drag scroll the rest.
- **Totals**: this week (from Monday), this month, this year and all rides; rides, distance,
  moving time, ascent; each ride counted in its own local time. Without a clock only "All
  rides" counts and the screen says so.
- All three are list menus (ui/menu.py), so they drag, glide and rest on a row like every menu
  (decision 261228-235951-45). In the summaries D / E scroll a row at a time; only action rows
  are selected, and only when they are in view.
- **Delete** from the device: "Delete ride" opens a confirmation (C Delete, A Cancel; danger
  colour); its text says when the ride is not synced to a phone or computer yet. Deleting
  removes the FIT file, its index entry and its summary through the link's ride store (as the
  web app's delete does), ends a transfer of it to the phone, goes back to the list and shows
  "Ride deleted".

## Why

Reusing the list-menu engine gives the history the same keys, drag scrolling and memory use as
every other menu, and one row builder for both summaries keeps the end-of-ride screen and the
history consistent. Moving time is what the three reference units total; distance is the
figure riders look for in a list. Deleting needs no "synced" gate on the device because the
rider confirms on the device itself, with the warning in the text.

## Consequences

- The end-of-ride summary changed from ten fixed tiles to the scrolling rows (goldens
  `ride_summary`, `summary_not_saved`).
- `ListMenu` takes its window size per instance (`visible`, `rows_end`, `back`); existing menus
  draw the same pixels.
- Not done: filtering or searching the list, per-lap detail, charts, records (best efforts),
  training load from the stored TSS.
