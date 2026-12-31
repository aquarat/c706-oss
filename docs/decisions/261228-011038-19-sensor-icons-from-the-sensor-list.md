# Status bar sensor icons come from the paired sensor list

- Status: accepted (icon sizes and the page-dots bound superseded by 261230-131900-141-status-icons-in-one-box.md)
- Decided by: agent (BLE / AXS integration session)
- Date: 2026-12-28

## Context

The status bar showed a heart and a bolt while the `hr` / `power` channels had data. With a
sensor list over two radios the rider needs to see whether each paired sensor is connected,
still being searched for, or lost, and whether one has a low battery. The bar is 32 px high and
shares its width with the clock, ride state, page dots, phone, GNSS and battery.

## Decision

- When the sensor manager has paired sensors, the bar shows one icon per sensor kind that is
  paired, right to left: power (bolt), heart rate (heart), speed / cadence (crank), shifting
  (cog). Colour = connected (the existing icon colours), grey = searching or connecting, grey
  with a red diagonal stroke = lost (was connected); a red bar under the icon = a connected
  sensor of that kind reports a low battery (at or under 20 %, or ANT+ status low / critical;
  20 % is what an AXS component reporting "low" maps to).
- Several sensors of one kind share an icon: connected wins over lost, lost over searching.
- Icons that do not fit between the page dots and the phone / GNSS icons are left out, shifting
  first. Radar and other kinds have no icon.
- Without paired sensors the bar keeps the old channel icons (tapes, tests, a fresh device).
- The sensor list is read once a second and kept as one int (3 bits per kind), so frames
  between polls still allocate nothing on MicroPython.

## Consequences

- The goldens of the sensor screens changed (their bar now shows the sensors); a new golden
  `status_sensors` shows every state. Page goldens without paired sensors are unchanged.
