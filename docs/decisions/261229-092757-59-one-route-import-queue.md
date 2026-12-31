# One route import queue for USB copies, Wi-Fi uploads and link uploads

- Status: accepted
- Decided by: agent (integration of the wifi-admin and phone-routes branches)
- Date: 2026-12-29

## Context

Two branches each grew a way to turn an uploaded file into a route. wifi-admin
([261229-083224-47](261229-083224-47-raw-uploads-session-token-host-check.md)) renamed the
Wi-Fi upload into the routes folder and called `nav.start_import([name])`, the USB path, with a
queue of names behind a running import and a `failed` list for the web page. phone-routes
([261229-082555-51](261229-082555-51-route-upload-flow.md),
[261229-082555-52](261229-082555-52-route-import-helper-and-arrival-notice.md)) added
`store.import_file` / `ImportJob`, `nav.start_import_file` that refused while anything ran, a
"Route loaded" notice with "Navigate now", and an engine fallback that converted on its own
when the app refused. Merged as they were: a Wi-Fi upload said "Routes imported, 1 new" while a
link upload said "Route loaded"; a failed Wi-Fi upload stayed in the folder as a "new" file
while a failed link upload was removed; the two name sanitisers gave the same file different
names; and a link commit racing a USB import could start a second conversion beside it on the
UI task.

## Decision

- `app.nav` keeps one queue of `store.ImportJob`s and converts one file at a time in a task
  (steps in a thread on the C706). `nav.start_import(names)` queues files of the routes folder
  (USB copies); `nav.start_import_file(path, name, ...)` queues a file from outside (Wi-Fi
  upload, link `route.put`), converted with `store.import_file_steps` (a file that does not
  convert is removed). A file already waiting is not queued twice and is not counted as new.
- When the queue runs dry, one notice: "Route loaded" with the name (and the "Navigate now"
  offer when stopped with nothing open) for one new route, "Routes loaded" with the count for
  several; "Route not imported" for each failure.
- The Wi-Fi upload names files with `store.source_name`, the link's rule (ASCII letters,
  digits, space and `-_.()`; 48 characters).
- Busy: the link answers `busy` to `route.put` / `route.commit` while a conversion runs or
  waits (protocol unchanged: `route.job` stays "the latest conversion", which is the link's own
  once it commits on an empty queue). The Wi-Fi upload queues behind. The link engine converts
  by itself only on a device without the app's hook (unix port, tools); with the hook it never
  starts a second conversion.

This supersedes the import call of 261229-083224-47 (`nav.start_import([name])`); the rest of
that record and records 51 and 52 stand.

## Why

One queue makes "one conversion at a time" true whatever the source, and the rider sees the
same notice for every route that arrives. Keeping the link's `busy` contract means the iOS app
needs no change and never mistakes another file's job for its own.

## Consequences

- Wi-Fi file names lose non-ASCII letters ("Café" becomes "Caf_"), as link uploads already did;
  the route's displayed name comes from the file's contents.
- A USB import from the menu now ends with "Route loaded" (one file) or "Routes loaded" (more)
  instead of "Routes imported".
- Tests: `tests/test_link_routes.py` (one queue across the three sources, a failed upload
  removed and listed, no engine conversion beside the app) and the existing Wi-Fi and link
  tests through the shared queue.
