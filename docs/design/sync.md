# Desktop sync tool and Strava upload

`tools/c706sync.py` (wrapper `tools/c706sync.sh`, Strava client `tools/c706sync_strava.py`)
gets rides off a C706 or the simulator and uploads them to Strava. It is the desktop stand-in
for the iOS app, which does the same over BLE with the same protocol
(`docs/design/link-protocol.md`). The owner uses Strava upload from the phone; this tool is for
development, for testing the device side, and for riders without the app.

## Commands

```
tools/c706sync.sh list   [device] [--all]
tools/c706sync.sh pull   [device] --out DIR [--all] [--no-ack]
tools/c706sync.sh logs   [device] [--out FILE]                  TCP only
tools/c706sync.sh route-push [device] FILE... [--name NAME] [--fmt gpx|fit|c7r] [--no-wait]   TCP only
tools/c706sync.sh route-list [device]                          TCP only
tools/c706sync.sh route-del  [device] ID                       TCP only
tools/c706sync.sh strava auth   [--creds FILE]
tools/c706sync.sh strava upload [--creds FILE] (--dir DIR | FILE...)
```

Device, one of:

- `--tcp HOST[:PORT]` (default `127.0.0.1:7060`): the link protocol over TCP. The simulator
  serves it (`tools/sim.sh` in browser mode listens on 7060; `--link-port N`, `--link-host`;
  headless only with `--link-port`). The MicroPython unix port serves a storage root with
  `build/mpunix/micropython tools/c706sync_mpserve.py ROOT [PORT]`. A C706 has no Wi-Fi yet.
  Key: `--key-file FILE` (64 hex digits or `{"key": hex}`) or `C706_LINK_KEY_FILE`; without
  one the public development key, which only the simulator and the unix port accept. A real
  key is minted by the phone app over its bonded BLE link (`auth.mint`).
- `--serial PORT`: the raw REPL on the C706's USB-Serial-JTAG port, as `mpremote cp` works
  (the firmware has no USB mass storage). The tool interrupts the app (Ctrl-C), lists and
  acknowledges through `c706.link.store` on the device (frozen there), reads each file as
  base64 lines with a CRC-32 the device computes, and soft-resets at the end so the app starts
  again (`--no-reset` to stay in the REPL). `--root` is the storage root (`/sd`). Serial access
  uses `tools/bringup_repl.py` (pyserial when installed, else termios).
- `--repl-cmd "CMD"`: the raw REPL of a program on a pty, e.g. the unix port
  (`--repl-cmd build/mpunix/micropython --repl-path src --root DIR`); used by the tests.

`list` shows new rides (all with `--all`): id, start (UTC), elapsed time, distance, size,
new / synced.

`pull` fetches each new ride into `DIR/<id>.fit`:

1. bytes go to `DIR/<id>.fit.part`; a part left by an earlier run or a dropped link is resumed
   from its size (`ride.get` with `offset`);
2. after the last chunk, size and CRC-32 of the whole file are checked against the device's
   values; a mismatch deletes the part and fetches again from 0 (up to 5 attempts, also for
   dropped links: reconnect, authenticate, resume);
3. the part is renamed to `<id>.fit`;
4. `ride.ack` with the CRC-32 marks the ride synced on the device (it compares the CRC with the
   file first). `--no-ack` skips this. A ride already in DIR with the right size is only
   acknowledged.

The tool never deletes rides on the device.

**What the device offers.** Only finished rides whose file was read back whole: a ride that
was not saved or was discarded has no file, and one whose file could not be finished stays a
`.part` (not listed) until the repair at the next start. A ride whose file holds less than
the ride recorded is listed with `gaps: true` in its `ride.list` row and its `ride_saved`
event (decision 261230-121500-120; link-protocol.md); the tool and the web app pass the key
on, the iOS app does not read it yet.

**Merged rides.** When the rider merges rides on the device (Menu > Rides; decision
261230-135000-142), the parts leave the list and one new ride appears, unsynced, under a new
id, with `parts: [ids]` in its row. The rule for parts that were already synced: the device
does nothing about copies elsewhere; the merged ride is fetched like any new ride, and a
client that wants one ride per outing replaces its copies of `parts` by it. `c706sync.py`
fetches the merged ride and keeps the parts it already has (it never deletes local files).

`route-push` sends route files with the protocol's route ops (`link-protocol.md` 3.9, 7.1), the
same path the phone app uses:

1. `route.put` with the file name, size and SHA-256; when the device already has a route made
   from those bytes it says so and nothing is sent;
2. chunks of `frame - 4` bytes within the device's credit window, waiting for its acks (5 s at
   most); an ABORT chunk, a missing ack or a dropped link sends `route.put` again (reconnecting
   if needed), which resumes from the bytes the device kept (up to 5 attempts);
3. `route.commit`, then `route.job` every 0.5 s until the conversion is done (up to 300 s; not
   with `--no-wait`); a failed conversion prints the device's reason and exits 1.

`route-list` prints id, name, distance, ascent, climbs and "(loaded)" for the active route;
`route-del ID` deletes one. Over USB, copy files into `c706/routes` instead.

## Strava

Credentials are a JSON file outside the repository, given with `--creds` or
`C706_STRAVA_CREDS`:

```json
{"client_id": "12345", "client_secret": "...",
 "access_token": "...", "refresh_token": "...", "expires_at": 1798453200}
```

`client_id` and `client_secret` come from the owner's Strava API application (supplied from a
secret store, never committed; decision 261227-231103-01). The tokens are written back by `strava auth` and by
every refresh: atomically, mode 0600, other keys kept. No secret is printed or logged; messages
name ride ids, upload ids, activity ids and HTTP statuses.

- `strava auth` prints the authorise address (`https://www.strava.com/oauth/authorize`,
  `response_type=code`, `scope=activity:write,read`, redirect `http://localhost/exchange_token`,
  `approval_prompt=force`). The owner opens it, allows access, and pastes the address the browser
  is sent to (the page does not load; only its `code=` matters) or the code alone. The tool
  exchanges it with `POST https://www.strava.com/oauth/token`
  (`grant_type=authorization_code`) and saves the tokens.
- Before each API call the access token is refreshed when it expires within 5 minutes
  (`POST /oauth/token`, `grant_type=refresh_token`); a 401 refreshes once and retries.
- `strava upload --dir DIR` uploads every `<id>.fit` in DIR that is not in `DIR/strava.json`
  yet: `POST https://www.strava.com/api/v3/uploads` (multipart: `file`, `data_type=fit`,
  `external_id=<ride id>`), then `GET /api/v3/uploads/{id}` every 2 s until `activity_id` or
  `error` (at most 5 minutes). Strava's "duplicate of activity N" error counts as done (the ride
  was uploaded before, from here or elsewhere). Results go to `DIR/strava.json`
  (`{id: {status, activity_id, upload_id, error}}`); created and duplicate rides are not sent
  again. A 429 (rate limit: 200 requests per 15 minutes, 2,000 per day for a new app) stops the
  run with a message.

Typical use: `pull --out ~/rides` then `strava upload --dir ~/rides`.

## Tests

`.venv/bin/python -m pytest tests/test_sync_*.py -q` (no network: Strava runs against a mock
HTTP object):

- `test_sync_tool.py`: the real app in the simulator (virtual time) records a 40 s ride, the
  simulator's TCP link serves it, `pull_tcp` fetches, checks and acknowledges it, with the
  development key after the normal app start (the GATT hook creates the engine first); the
  CLI (`list`, `pull`, `logs`) against the CPython server; three dropped links in one pull
  (resumed from the part, not restarted); a flipped byte (CRC mismatch, fetched again); a wrong
  key; a bad record closing the connection; a pull from the MicroPython unix port's server.
- `test_sync_routes.py`: `route-push` into the real app in the simulator over its TCP link with
  182-byte frames (the route lands in `routes/index.json` and Menu > Routes, the app offers
  "Navigate now"), `route-list`, a second push (already there), `route-del`; two dropped links
  during one push (resumed from growing offsets); a 100 km GPX pushed into the MicroPython unix
  port's server and converted there.
- `test_sync_repl.py`: `list` and `pull` over the raw REPL of the real unix port on a pty, with
  an open (live) ride that is not offered, and the synced flags written on the "device".
- `test_sync_strava.py`: authorise address, code exchange from a pasted redirect address,
  refresh inside the margin, multipart body, polling to an activity, duplicates, processing
  errors, refused uploads, 401 retry, 429, timeout, missing credentials, the credentials file's
  mode, no secret in the log.

## Not done or not verified

- Nothing has been sent to the real Strava API (by design: no network in development). The
  request shapes follow Strava's documentation; the duplicate message format is matched loosely
  (`duplicate of ... <digits>`).
- The serial path has run against the unix port's REPL only, not a C706's USB port; whether
  Ctrl-C reaches the REPL while the app runs depends on the frozen boot's REPL escape
  (decision 261227-232028-10).
- No upload of activity names, descriptions or gear; Strava names the activity.
