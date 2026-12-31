# One import helper for routes from outside, and how the device announces a new route

- Status: accepted
- Decided by: agent (phone route upload, branch phone-routes)
- Date: 2026-12-29

## Context

Routes now arrive from outside the routes folder: the link (`route.put`) and, on branch
`wifi-admin`, a Wi-Fi hotspot web upload. Both need the same "take this file and make it a
route" step, and the rider should notice a route that arrived.

## Decision

- `c706.route.store.import_file(root, path, name, dem=None, ...) -> (True, id) | (False,
  reason)`: the format from the name's extension or the file's first bytes; GPX / FIT moved into
  `c706/routes` under a safe version of `name` and converted with `import_steps` (a failed
  conversion leaves no file behind); `.c7r` through `add_c7r`. `import_file_steps(...)` is the
  same as a generator yielding progress, and `ImportJob` holds a conversion's state.
- On the running app the conversion goes through the route manager:
  `app.nav.start_import_file(path, name, job)` steps the generator in a thread on the C706 (as
  USB imports do), one import at a time, and `nav.job` is the latest conversion (reported by
  `route.job` for any source). Without the app (unix port, tools) the link engine steps it
  itself, yielding between steps.
- When a route arrives: if the rider is not riding and no menu or popup is open, a popup
  "Route loaded" with the route's name offers "Navigate now" (loads it) and "Later" (closes by
  itself after 20 s); otherwise a "Route loaded" banner with the name. The route shows in
  Menu > Routes either way.

## Why

A small, obvious function that both upload paths call keeps them consistent and merges
cleanly. A modal question while riding would be a distraction, so it is only offered when
stopped.

## Consequences

- An uploaded file with the same name as an earlier one replaces it and is converted again
  under the same id, as for USB copies.
- The Wi-Fi upload should call `import_file` (or `nav.start_import_file` on the app) rather
  than its own converter call.
