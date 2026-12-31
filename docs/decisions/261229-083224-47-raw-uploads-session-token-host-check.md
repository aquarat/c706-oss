# Uploads as raw request bodies; a per-session token and a Host check on the API

- Status: accepted (import call superseded by 261229-092757-59-one-route-import-queue.md)
- Decided by: agent (Wi-Fi admin session)
- Date: 2026-12-29

## Context

The web app uploads GPX and FIT files from the iPhone's Files and downloads FIT rides. The
device has little internal RAM, and multipart/form-data needs a streaming boundary parser.
The network is WPA2 with a per-session password (261229-083222-47), but a page in another
Safari tab could still send requests to `192.168.4.1` (CSRF), and a hostile site could
rebind its own name to that address (DNS rebinding).

## Decision

- **Uploads:** the page sends each file with `XMLHttpRequest` as the raw body of
  `PUT /api/routes?name=<file name>` (Content-Length required, no chunked bodies), which
  also gives an upload progress bar. The device streams it in 4 KB pieces into
  `c706/routes/<name>.part` through `c706.route.upload` (name made safe, `.gpx`/`.fit` only,
  16 MB at most, 1 MB kept free), renames it into place and converts it with the same import
  as a USB-copied file (`app.nav.start_import`, now queued behind a running import). The
  helper is transport-neutral so a link-protocol route upload can use it.
- **Token:** every `/api/` request except `/api/session` needs the session's random token in
  `X-C706-Token` (or `?t=` for links the browser downloads). The page reads it from
  `/api/session`. A new token at every hotspot start.
- **Host check:** requests must name the C706 (`192.168.4.1`; `127.0.0.1` or `localhost` in
  the simulator) in `Host`; probe URLs are the only exception.
- No HTTP Basic auth.

## Why

- Raw bodies need no parser and no buffering: memory stays at one 4 KB piece whatever the
  file size.
- Other origins can neither read `/api/session` (same-origin policy; the server sends no CORS
  headers) nor add a custom header without a preflight that the server refuses, so they
  cannot act on the API; the Host check stops a rebound name from becoming same-origin.
- Basic auth would add a second password prompt over WPA2 with a per-session password and
  protect nothing more.

## Consequences

- A download link carries the token in its query string; it is valid only for that session.
- A page left open across a restart of the hotspot gets 403 and says to reload.
