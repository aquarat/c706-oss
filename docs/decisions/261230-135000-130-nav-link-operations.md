# Link protocol: `nav.goto`, `nav.status`, `nav.cancel`, `nav.recent` and the `nav` events, as built

- Status: accepted (the name limit also in bytes: 261230-163600-158; the state after a restart: 261230-161200-156)
- Decided by: agent (routing build), within decision 261230-114000-117
- Date: 2026-12-30

## Context

Decision 261230-114000-117 sketched the link operations for a destination from the phone. The
phone app is built later against them, so they are fixed here as built
(docs/design/link-protocol.md 3.10, vectors session 6).

## Decision

- Additive to protocol v0 (`proto` stays 0), `feat` tag `nav`.
- `nav.goto {lat, lon, name?, go?}` -> `{nav}`: integers in 1e-7 degrees (anything else is
  `bad request`), the name cut to 48 characters ("Map point" when absent), `go` honoured
  only when the ride is stopped and no menu is open. `busy` while a route file converts.
- `nav.status` -> `{nav, name?, pct?, dist?, line?, left?, err?}` with the states `idle`,
  `waiting`, `searching`, `preview`, `failed`, `following`, `crow`; `err` one of `too long`,
  `no way`, `no road`, `hotspot`, `memory`, `busy`, `data`, `failed`.
- `nav.cancel` -> `{}`: the request if there is one, else the guidance; always `ok`.
- `nav.recent {offset?}` -> `{places: [{lat, lon, name, t}], next?}`, paged to the frame.
- Events: `nav {state, name?, dist?, line?, err?}` on every state change whoever caused it
  (the same state is not sent twice), `nav_arrived {name?}`.
- Differences from the sketch: `line` (a straight-line plan) is new; "no pack" is not an
  error but a `preview` with `line: true`; `hotspot`, `busy` and `data` are new `err` values;
  the vector session is appended as the seventh so the indexes of the first six stay.

## Why

The phone only names the place and shows what the device says; every answer is immediate and
small (one BLE frame each way), so it works in the background without the bulk channel.

## Consequences

- Clients must treat unknown `nav` states and `err` values as text to show.
- The `feat` list of every `info` answer in the vectors changed (regenerated).
