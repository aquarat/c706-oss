# iOS companion app

Status (2026-12-30): ride download and Strava upload (2026-12-28), routes to the C706 (Routes
tab, document picker, "Open in", share extension, route links with Strava routes through
strava.com's web export), ride FIT files for the rider (share
sheet, a copy in the Files app, a picked folder such as iCloud Drive), and **destinations**
(2026-12-30: a place shared from Google Maps or Apple Maps goes to the C706, which finds the
route and shows its preview; "Saved with gaps" and rides merged on the device in the ride
list), and (2026-12-30, branch `ios-summary`) **the ride summary** worked out on the phone
like the C706's (figures, map, graphs, time in zones, totals by week, month, year), ride
types, and rides whose type was changed on the C706 fetched again. The Swift packages compile and pass their
tests on Linux, including the shared link vectors and live sessions against the simulator. The
app target and the share extension compile only on macOS (CI's `ios.yml`); what
has run on an iPhone is listed under "What is not verified".

Background: `companion-app.md` (study), decisions 261227-225652-01, 261227-231103-01,
261227-231744-01 and 261227-233000-01. The protocol is `link-protocol.md`, with the vectors in
`tests/fixtures/link/vectors.json`. Decisions for this work: `261228-133309-34` (packages tested
on Linux), `261228-133310-34` (ack after the phone stores a ride), `261228-133311-34` (Strava
credentials and queue), `261228-133312-34` (CI from a shared release template), and for routes
`261229-082555-50` to `-53` (source files converted on the device, the upload flow, the
device's notice, the share extension and App Group), and for ride files `261229-175639-89` to
`-91` (share sheet and Strava UI, the Files app, a picked folder), `261229-205643-103`
(route links, Strava routes through the website's GPX export), and for destinations and the
ride list `261230-160000-150` (places shared to the app, and the requests a place causes),
`-151` (the place that waits, what is sent, the recent list) and `-152` (merged rides and
"Saved with gaps" on the phone), and for the ride summary `261230-222000-177` (`profile.get`),
`-178` (the summary on the phone) and `-179` (changed rides on the phone), on the device's `261230-114000-117`, `261230-125600-127` and
`261230-135000-130`.

## What it does

- Finds the C706 over Bluetooth by the link service UUID (`c7060001-…`). Order: the peripheral
  handed back by state restoration, then one already connected to iOS (the C706 shares its link
  with AMS/ANCS), then the remembered peripheral, then a scan. AccessorySetupKit is not used in
  v0.
- On every connection: `info` (protocol version check), `time.set` (UTC in ms, the phone's
  offset and zone name), `ride.list` with `unsynced: true`, then each new ride with `ride.get`.
  A ride interrupted halfway resumes from the bytes kept in a `.part` file. Each ride is checked
  for size and CRC-32, written atomically, then acknowledged with `ride.ack` and its CRC.
  A `ride_saved` event starts another sync on the same connection.
- **"Saved with gaps"** (decision 261230-121500-120 on the device, 261230-160000-152 here):
  the `gaps` key of a `ride.list` row, and of the `ride_saved` event, marks a file that holds
  less than its ride. The ride is kept like any other and shows "Saved with gaps" in the
  list (orange) and a section on its screen: "The C706 could not store part of this ride.
  The totals above are the whole ride's; the file's track and samples have gaps."
- **Rides merged on the device** (decisions 261230-135000-142, 261230-135100-143;
  link-protocol.md "Merged rides"; on the phone 261230-160000-152). The merged ride is a new,
  unsynced id and is fetched like any ride; its row's `parts` names the ids it replaces.
  - **Rides tab:** the parts this phone had downloaded are marked `mergedInto` in the index
    and no longer listed; the merged ride shows "Merged from 2 rides", and its screen lists
    the parts the phone holds, each with its own "Save or share" button. The parts' FIT files
    stay in the app's store: the phone deletes no ride data it downloaded.
  - **Files copy and picked folder:** the merged ride is copied as any ride; a part is not
    copied any more, and once the merged ride's copy is there a part's copy is removed, but
    only a copy this app made that still has the ride's bytes. A file the rider changed,
    renamed or moved is left alone. "Copy all rides again" does not bring parts back.
  - The bytes of an interrupted download of a part are dropped (the device no longer has it).
  - A part that vanished from the device without a merged ride naming it was deleted there:
    as before, the phone keeps its copy.
  - `parts` is read at the sync that first brings the merged ride (the device loses the key
    when it rebuilds its index), and again when a stored ride is only acknowledged.
  - **Strava: not built.** The rule belongs in `UploadQueue.pass()` (a comment marks the
    place): a merged-away part is not uploaded, and before a merged ride goes up the app
    checks whether one of its parts was uploaded already and asks the rider (Strava would
    otherwise hold the part and the whole). Until then a build with Strava credentials
    uploads a merged ride like any other.
- **Ride summaries, ride types, changed rides:** sections "Ride summary" and "Ride types and
  changed rides" below. On every connection after `time.set`: `profile.get` (units, clock,
  zones; link-protocol.md 3.11), kept per device; a C706 without it answers `unknown op` and
  nothing else changes.
- In the background: the `bluetooth-central` mode and
  `CBCentralManagerOptionRestoreIdentifierKey` let iOS relaunch the app when the C706 connects.
  The sync and the uploads then run inside `beginBackgroundTask`. The pending `connect()` never
  times out, so the app waits for the device without scanning. A force-quit app is not
  relaunched by iOS.
- **Rides** (tab "Rides"): the totals row, then the rides on the phone, newest first ("Ride
  summary", "Screens").
- **Ride files for the rider** (decisions 261229-175639-89 to -91; the Strava client is
  deferred, 261228-181031-09):
  - Per ride (context menu and ride screen) "Save or Share FIT File"; on the rides screen the
    ••• menu has "Select Rides" (then Select All / the share button) and "Save or Share All
    Rides". The files are copied into `tmp/Ride export/<uuid>/` under friendly names,
    `C706 2026-12-29 0715.fit` (`RideExport.fileName`, from the ride id), and handed to
    `UIActivityViewController`: Save to Files (iCloud Drive), AirDrop, Mail, other apps. The
    stored files keep their names.
  - **Files app:** "Keep a copy in Files" (Settings, on by default) copies each ride once into
    `Documents/Rides`, which the Files app shows as On My iPhone > C706 > Rides
    (`UIFileSharingEnabled` and `LSSupportsOpeningDocumentsInPlace`). Runs at launch, after a
    sync that downloaded rides, and when turned on. A copy deleted in Files stays deleted;
    "Copy all rides again" restores missing ones.
  - **A picked folder:** "Save to a folder" (Settings) keeps a bookmark of a folder from the
    folder picker (for example in iCloud Drive). The rides on the phone are copied there, then
    each new ride; an unreachable folder (locked phone in a background sync, provider offline)
    is retried when the app comes to the foreground.
  - Without Strava credentials in the build, the advice is to save the file and upload it at
    strava.com/upload/select.
- **Strava** (only when the build has a Strava client id; otherwise no Strava buttons, lines or
  background wake-ups): uploads every new ride automatically. The queue persists on disk and
  retries with backoff (decision 261228-133311-34). Each ride shows its state: waiting,
  uploaded, Strava processing, already on Strava, failed with Strava's reason, or the next
  attempt time. Per ride "Open in Strava" and "Upload again".
- Settings: ride files (Files copy, picked folder), device status and "Forget this device",
  Strava connect and disconnect (shows the athlete name) when configured, and a development TCP
  connection to the simulator (host and port, default `127.0.0.1:7060`, with the development
  key).

- **Destinations** (tab "Destinations"; section "Destinations" below): a place shared from
  Google Maps, Apple Maps or another app, or pasted in the app, goes to the C706 with
  `nav.goto`; the C706 finds the route and shows its preview with Go / Cancel; the tab shows
  what the C706 is doing with it.

- **Routes** (tab "Routes"):
  - The + button is a menu: "Strava route link…" (below) and "GPX or FIT file…".
  - Files come from the + menu (document picker for GPX and FIT), from "Open in" / sharing to
    C706 (document types `com.topografix.gpx` and `com.garmin.fit`, declared as imported types;
    documents open in place since 261229-175639-90: from Files or iCloud Drive the app gets the
    original, security-scoped, and reads it with a coordinated read; from other apps iOS copies
    the file into `Documents/Inbox` and the app deletes the copy after taking it), and from
    the share extension in other apps' share sheets (Strava's "Export GPX", Files, mail).
  - Each file becomes an entry in the `RouteInbox` (in the App Group container, so the
    extension can add entries; without the group the app's own folder). On every connection,
    after the ride sync, and when a file is added while connected, `RouteSync` sends the waiting
    files (`route.put`, chunks within the device's credit window, `route.commit`), polls
    `route.job` until the C706 has converted each, and reads `route.list`. A dropped link leaves
    the file waiting; the next connection resumes where the device kept it. A file the device
    already has (same SHA-256) is not sent again.
  - The list shows the routes on the C706 (distance, ascent, climbs, "Loaded"; swipe to delete,
    `route.del`) and the files from this phone with their state: "Waiting for the C706",
    "Sent; the C706 is converting it", "On the C706", "Already on the C706", or the device's
    reason ("The C706 could not use this file: no route points in the file.").
  - **Route links** (decision 261229-205643-103; no Strava API calls, no key: the Strava client
    stays deferred, 261228-181031-09). "Strava route link…" opens a sheet with a link field and
    a paste button. The first http(s) link in the text is used (Strava's share text works; http
    becomes https). `RouteLinkLoader` (C706Sync) decides:
    - `strava.com/routes/<id>` (`www.`, any strava.com host, `strava://routes/<id>`): loaded
      through strava.com's own export, `https://www.strava.com/routes/<id>/export_gpx`, in a
      `WKWebView` (below).
    - `strava.app.link/<code>` (the Strava app's share link): followed one redirect at a time
      with `URLSession` (ephemeral, no cookies) until a route id shows in a redirect (also
      `strava://routes/<id>`) or in the landing page's text; if none, the web view opens the
      short link and takes the id from its navigations.
    - another strava.com page: "This Strava link is not a route. Copy the link of a route
      (strava.com/routes/…)."
    - any other link: downloaded (16 MiB cap, 8 redirects). GPX (`<gpx` in the first 4 KB) or
      FIT (header) bytes are added like a shared file, named from Content-Disposition, the
      link's last path part or the GPX `<name>`. A redirect to a Strava route goes to the export.
      Anything else is kept as a link with the note "Links cannot be sent to the C706 yet.".
      Errors are plain: "The link could not be loaded (HTTP 404).", "… this phone is offline.".
  - **The Strava web export** (`StravaWebLoader` in `Views/RouteLinkView.swift`, policy
    `C706Sync.StravaExportFlow`): the web view uses the default, persistent
    `WKWebsiteDataStore`, so the rider signs in to strava.com once; the session is Strava's own
    cookie and the app never sees or stores the password (and logs nothing). A main-frame file
    response (attachment, GPX / FIT type, XML from `export_gpx`) becomes a `WKDownload`; the
    bytes must be GPX or FIT, then they are added under the GPX's name. When the export lands on
    a sign-in page (strava.com `/login`, `/session`, … or another host such as Sign in with
    Apple; pop-ups open in the same view) the panel says "Sign in to strava.com below; the
    route's GPX loads after that." and the first strava.com page after the sign-in loads the
    export again (at most 3 exports). An export that lands on a page without a sign-in ends
    with "strava.com did not send a GPX file for this route. The route may be private, deleted
    or not shared with the signed-in Strava account." (404: "strava.com has no route at this
    link, or the route is private."). Links to other apps (`strava://`, the App Store) are never
    opened. Settings, "Strava routes", has "Sign out of strava.com" (removes strava's website
    data from the web view's store).
  - A shared link is kept, not sent. A Strava route link (`strava.com/.../routes/...` or
    `strava.app.link`, from the share extension, "Open in" or kept before) shows "Tap Load from
    Strava to fetch the route's GPX from strava.com, or use Export GPX in Strava and share the
    file to C706." with **Load from Strava** (the sheet above, started at once; the file
    replaces the link entry) and "Open the link". The share extension only keeps links and
    says "Strava route link kept. Open C706 and tap Load from Strava on it…": the web sign-in
    stays in the app.
  - On the C706 a converted route shows in Menu > Routes; when the rider is stopped the device
    offers "Navigate now" (`routes.md`).

UI text is plain: "Looking for the C706", "Waiting to upload to Strava", "Strava rejected the
file: …".

## Destinations

The owner's flow (routing.md "The phone side", decision 261230-114000-117): share a place
from Google Maps to C706, the app sends it, the C706 works out the route at once and shows a
preview with Go / Cancel. The phone never routes: it names a place (link-protocol.md 3.10,
`feat` tag `nav`). Decisions 261230-160000-150 and -151.

### From the share to the C706

1. **The share extension** (`ShareViewController`) also takes `public.plain-text`,
   `public.vcard` and `com.apple.mapkit.map-item` (the activation rule in `project.yml`).
   It reads what was shared without loading anything from the network: the web links, the
   texts (also the share's own text and a vCard's text), and a map item as the two lines
   `name` and `geo:lat,lon`. `PlaceLinks.isPlaceShare` decides: a map link or `geo:` URI
   among the links or in the text, a vCard, a position written out, or text with no link at
   all (an address) is a **place**; everything else (GPX / FIT files, Strava and other links)
   goes to the RouteInbox as before. A place is stored as it came (`DestinationStore.add`,
   state `shared`, at most 8 KB) in `<App Group>/Destinations/<uuid>.json`, and the extension
   says "Place kept: Tower Bridge. Open C706 to send it to the C706." It resolves nothing:
   an extension has no Bluetooth and little memory and time.
2. **The app** looks for `shared` entries at launch and whenever it becomes active
   (`AppModel.takeSharedPlaces`), selects the Destinations tab, and resolves them oldest
   first with `PlaceResolver` (below). A place's own position is queued at once; a position
   that was looked up by name, or is only the centre of the map the link shows, waits for
   the rider's "Send to the C706" (the row shows the position and how it was found); no
   position keeps the entry with the reason and "Try again".
3. **One place waits** (state `queued`): the device holds one request, and a new `nav.goto`
   replaces it, so queuing a place moves an older waiting one to the history (`kept`). The
   row says "Waiting for the C706 to connect" and has Cancel (the place stays under Recent)
   and Remove.
4. **Sending** (`DestinationSync.run`): on every connection, first on a BLE link (one small
   request, so the C706 can search while rides download; over TCP after the sync has
   authenticated), again after the routes, and at once when a place is queued while
   connected: `nav.goto {lat, lon, name}` with integer 1e-7 degrees and the name cut to the
   device's 48 characters (and further if the request would not fit the link's frame). No
   `go`: the preview on the C706 is the confirmation. A place is sent once; only "Send again"
   sends it again. Then `nav.status` and `nav.recent`.
   - `info` without `nav` in `feat`: nothing is sent; the tab says "This C706's firmware does
     not support destinations. Update the firmware." and the place stays queued with that
     note until a firmware that has it connects.
   - `busy` (a route file is converting on the C706): the place stays queued with "The C706
     is converting a route file. The place is sent when that has finished." and goes on the
     next `route_added` / `route_failed` event or connection.
   - `bad request`: the entry is kept with "The C706 refused the place (bad request)."
   - A dropped link or a timeout leaves it queued for the next connection.
5. **In the background:** when iOS relaunches the app for the C706 (state restoration), the
   launch resolves and sends what waits. The extension cannot wake the app or open it (no
   supported API for share extensions), so a place shared while the app is not running goes
   when the rider opens C706 or the C706 next connects.

### What a share resolves to

`PlaceLinks` (pure) and `PlaceResolver`, in this order, stopping at the first that gives the
place's own position. Google documents none of its forms, so each reader is tolerant and the
table of examples in `PlaceLinkTests` is the specification; real shares have not been
captured yet (see "What is not verified").

| step | reads | result |
|---|---|---|
| 1. the links themselves | Google: `!3d<lat>!4d<lon>` in the `data=` block (the place; `@lat,lon` is only the map's centre), `?q=lat,lon`, `?q=loc:lat,lon`, `?query=`, `?destination=`, `?daddr=`, `/maps/place/lat,lon`, `/maps/place/51°30'03.4"N 0°07'28.6"W`, directions: the last stop (`!1d<lon>!2d<lat>`); the link behind `consent.google.com/...?continue=`. Apple: `ll=`, `coordinate=`, `daddr=` / `destination=` as numbers; `maps://` too. `geo:lat,lon`, `geo:0,0?q=lat,lon(label)` | sent without asking |
| 2. the text | "51.5055, -0.0754" (three decimals or more each), "51.5055 N, 0.0754 W", degrees with minutes and seconds; a vCard's `GEO` | sent without asking |
| 3. short links and place pages | `maps.app.goo.gl/…`, `goo.gl/maps/…`, `maps.apple/p/…`, and Google place links without a position (`/maps/place/<name>/data=…`, `?cid=`, `?q=<name>&ftid=`): one GET per redirect (at most 6), each new address read as in step 1; the final page's text searched for `!3d!4d`, the preview image's `markers=` (the place) and `center=` (the map's centre), and its title (the name) | sent without asking when the place's position is found |
| 4. Apple's geocoder | the name and address from the share's text, a vCard (`FN`, `ADR`), or the link (`/place/<name>`, `q=`, `name=`, `address=`); the map's centre, when the link has one, as the search region; a match more than 50 km from that centre is not taken | **the rider confirms** |
| 5. the map's centre | `@lat,lon`, Apple `sll=` / `center=`, the page's `center=` | **the rider confirms** ("the position may be off") |
| nothing | | "No position was found in what was shared. Share the place again from the map, or paste its coordinates.", or the reason: "The link could not be loaded: this phone is offline.", "… (HTTP 404).", "The place's position is not in the link, and Apple's geocoder found nothing for …" / "… could not be reached …". The entry stays, with "Try again" |

The name sent is a vCard's `FN`, else the first line of the shared text (Google Maps puts
the place's name there), else the link's name, the page's title or the geocoder's; none: no
`name`, and the C706 shows "Map point". What does **not** resolve: a place shared only as a name that
Apple's geocoder does not know; a short link whose landing page needs a script or Google's
consent to show the place and which came without a name; Plus Codes; a list of places.
Directions links give their last stop, not a route.

### Network requests a shared place causes

Destinations are personal. They are stored in the App Group folder and on the C706 and
nowhere else: no analytics, no log lines, no crash-report text, no server of ours.

- **None** when the position is in the link or in the text (steps 1 and 2): an Apple Maps
  share, a `geo:` URI, a long Google link, coordinates.
- **Following the shared link** (step 3), only when it is a short link or a Google place
  link without a position: HTTPS GET requests to the host of the link and to the hosts it
  redirects to, as long as they are map sites (`maps.app.goo.gl`, `goo.gl/maps`,
  `maps.google.<tld>`, `<www.>google.<tld>/maps…`, `maps.apple`, `maps.apple.com`); http is
  asked as https; a redirect anywhere else, and Google's consent page, is not loaded.
  `URLSession`, ephemeral, no cookies sent or kept, no cache, the system's default
  `User-Agent` (the app's name and build, CFNetwork, Darwin); at most 3 MiB of a page are
  read; nothing of the answer is stored but the position and the name. Google and Apple see
  the request as they would from a browser opening the link: the phone's IP address and the
  link.
- **Apple's geocoder** (step 4, `CLGeocoder.geocodeAddressString` in `AppleGeocoder`), only
  when steps 1 to 3 gave no position: one request to Apple with the place's name and address
  and, as a region, the centre of the map the link shows if it has one. The phone's own
  position is never used or asked for.
- Nothing else: no map tiles (the confirmation is the position as text, not a map), no
  search, no Google API, no key.

### The tab

- **On the C706:** the device's state from `nav.status` and the `nav` events, in the app's
  words (`NavText`), with **Cancel on the C706** (`nav.cancel`):

  | `nav` | shown |
  |---|---|
  | `idle` | "No destination on the C706" (after a `nav_arrived` event: "Arrived at Tower Bridge") |
  | `waiting` | "Waiting for GPS" / "The C706 has Tower Bridge and starts finding a route with its first position fix." |
  | `searching` | "Finding a route (40 %)" with a progress bar |
  | `preview` | "Route ready: 7.8 km" / "Check the C706: Go or Cancel. To Tower Bridge."; with `line`: "Straight line ready: 7.8 km" and why |
  | `failed` | "No route to Tower Bridge" / the reason, then "The C706 offers a straight line instead, or Cancel." |
  | `following` | "Following the route to Tower Bridge, 7.8 km to go" |
  | `crow` | "Straight line to Tower Bridge, 7.8 km to go" / "The C706 shows distance and direction only, no turns." |
  | another | "The C706 reports "<state>"" |

  The reasons: `too long` "The route is too long for the C706 to work out.", `no way` "There
  is no way there on roads and paths open to bicycles.", `no road` "There is nothing to ride
  on within 750 m of the place, or of the C706.", `hotspot` "The C706's Wi-Fi hotspot is on.
  Turn the hotspot off to find a route.", `memory` "The C706 does not have enough free memory
  to find a route just now.", `busy` "The C706 is converting a route file. Try again when
  that has finished.", `data` "The C706 could not read its routing data.", `failed` "The
  route search failed."; a reason added later is shown as the device sent it. Distances are
  in the device's units (m, km). While the tab shows, `nav.status` is read every 2 s during
  `waiting` and `searching` (the events carry no `pct`) and every 15 s while guiding (`left`).
  Not connected: "Connect the C706 to send places to it and to see what it is navigating to."
- **From this phone:** the entries that still need something (finding the position, the
  rider's Send, the C706), with their buttons; the tab's badge counts them.
- **Add a place:** a field with Paste and Add for a map link, coordinates or an address; the
  same resolver. A map link pasted into the Routes tab's link sheet, or opened with the app,
  goes here too.
- **Recent:** the C706's `nav.recent` (places guidance was started to; kept on the phone as
  last read, so the list shows while the C706 is away) merged with the phone's sent and kept
  places (`RecentDestinations.merge`): an entry within 200 m of a device row is the same
  place (the device's own rule) and is folded into it; the phone's other places follow, the
  newest of each; newest first, at most 20. Each row has **Send again** (the phone's entry is
  queued again, or a new one is made from the device's row). The phone keeps at most 30
  history entries.

## Ride summary

The rider sees on the phone the summary the C706 shows in Menu > Rides (decision
261230-222100-178): worked out on the phone from the ride's FIT file, with the device's own
rules, so the figures are the same for the same file (`C706Rides`, tested against the
device's code on the repo's fixtures, below).

### Screens

- **Rides tab:** a **Totals** row ("This week: 3 rides · 85.20 km"), then the rides, newest
  first: start, the ride type (short label and symbol: Road, Gravel, MTB, E-bike, E-MTB,
  Indoor), then distance, moving time, ascent and average power (or heart rate) as the C706's
  list has them; "Saved with gaps", "Merged from 2 rides", the Strava line as before. Until a
  ride's summary is worked out the row shows the device's row figures. **Pull to refresh**
  syncs again when the C706 is connected, else searches for it (and runs the Strava queue).
  **First launch** (no ride, no C706 ever connected): "Pair the C706" with the three steps
  (turn it on near the phone; enter the six digits the C706 shows when iOS asks; after that it
  connects by itself and rides download). Sync status and problems in words under the link
  row (the sync engine's texts, "Ride type changed on the C706: …").
- **A ride's screen** (`RideDetailView`), in the C706's order:
  1. the heading: "Tue 29 Dec 2026", "10:00 – 11:02 · Road" (12 h clock when the profile
     says so);
  2. the route on a map (below; not for rides without positions, such as Indoor);
  3. the first figures, as the device's first screen: Distance, Moving time, Avg speed,
     Ascent, Avg power, Norm. power, Avg HR, Calories (each only when the ride had it);
  4. **Graphs**: heart rate, power, elevation, temperature and speed (those the ride
     recorded), each a small line with its range; a tap opens the graph: Min / Avg / Max,
     Time or Distance axis, a reading line where the graph is touched (time, value,
     distance), the zones behind heart rate and power when the app has them, and the zone
     table (bounds in bpm / W);
  5. **Time in heart rate zones** / **power zones**: per zone the name, a bar and the time,
     from the file's session (what the C706 counted during the ride, zones 0..5 and 0..7);
  6. **More figures**: Ride time, Elapsed time, Max speed, Descent, Max power, Work, TSS, IF,
     Max HR, Avg cadence, Laps;
  7. **Ride type**, read-only (below), the file facts (Start (UTC), file name, size, device,
     downloaded, removed from the device's sync list; "Totals from the records" for a file
     without a session), "Saved with gaps", the merged parts, **Save or Share FIT File** (also
     the share button in the navigation bar), Strava.
- **Totals** (from the Totals row): this week (from Monday), this month, this year, all rides:
  rides, distance, moving time, ascent, then the same per ride type ("Type not set" for files
  from before ride types). Merged-away parts are not counted.
- **Settings › Ride summaries:** "Show ride maps" (on), and where units and zones come from.
- Every new screen uses text styles (Dynamic Type; the figure tiles go to one column at the
  accessibility sizes), system colours (dark mode), and VoiceOver labels: a tile reads
  "Distance, 25.40 kilometres", a graph its minimum, average and maximum, a zone row its
  name, time and share.

### Units and zones

- **Units** are the C706's profile's (`units`, `clock`) once the app has read it with
  `profile.get` (link-protocol.md 3.11, decision 261230-222000-177; read on every connection
  and kept per device). Before that, or with firmware without the op: the phone's region (US:
  miles, feet, °F; UK: miles, feet, °C; elsewhere metric; the 12 / 24 h clock of the region).
- **Zones:** the bounds from `profile.get` (bpm and W, the device's current profile, as the
  device's own graphs use) colour the heart-rate and power graphs. Without them the graphs
  show no zones, with "No zones: the C706's rider profile is read when it connects." or
  "… this C706's firmware does not send its rider profile. Update the firmware." The time in
  zones does not need them: it is in the file.

### The ride type

Shown (heading, list, totals) and **read-only**: the C706 owns the type (decision
261230-182200-162; after a change there the ride comes again, "Changed rides" below). The
screen says "The ride type is set on the C706: Menu › Rides › the ride › Ride type." Editing
it from the phone needs a new op, `ride.settype {ride, type}` running the device's
`retype.Job` and answering when the journaled copy is in place (then `ride_changed` as for an
edit on the device); not built.

### The FIT reader and the figures (`C706Rides`)

- `FIT.read`: header (12 or 14 bytes), definitions in either byte order, data messages,
  compressed timestamp headers, developer fields (stepped over by their sizes;
  `developer_data_id` and `field_description` read as ordinary messages), arrays, strings,
  floats, invalid values left out as the device's reader does, the file CRC checked, a
  cut-off file read up to the last whole message. The C706's private 0xFF06 save note is
  read as "Saved with gaps" (`SaveNote`: records in the file, seconds recorded).
- `RideFile`: records (`RideSample`), laps, events, sessions, zones_target, the save note, the
  sport message, time in zones from the session (fields 65 and 68).
- `RideSummary`: `history.from_session` with the same rounding (the session and activity
  messages; the UTC offset from the activity, else from the id); a file without a session is
  rebuilt from its records as `history.Derive` / `recorder._Rebuild` do ("partial").
- `SummaryFormat`: `units.format` (one decimal for speed, two below 100 km / mi, m:ss then
  h:mm:ss, rounding half away from zero) and `summary.tiles` / `head_texts`.
- `RideSeries`: `series.Build` (268 columns by time and distance, min / mean / max, the
  other axis) and the graph's value range.
- `RideTotals`: `History.totals` (each ride on the day of its own local start, weeks from
  Monday) plus per ride type. `SummaryCache`: `summaries.json` next to the ride index, an
  entry valid while the file keeps its size and modification time.

### Network requests of the summary

- **None** for the figures, graphs and totals: they are worked out on the phone.
- **The map** (`RideMapView`, MapKit's SwiftUI `Map` with a `MapPolyline`) loads Apple Maps'
  map tiles for the area shown, from Apple's servers, as every MapKit map does (and MapKit's
  own configuration requests to Apple). The tiles requested reveal the ride's area to Apple,
  as the Maps app would. Accepted for the owner's own phone (owner brief, 2026-12-30); off
  with Settings › Ride summaries › Show ride maps. No search, no geocoding, no directions, no
  points of interest, and the phone's own position is neither shown nor asked for (no
  location permission). Nothing else of a ride leaves the phone.

## Ride types and changed rides

The device gives every ride a type and lets the rider change it afterwards
([ebike.md](ebike.md); link-protocol.md 3.5 "Changed rides", decision 261230-182200-162). The
phone's side, built 2026-12-30 (decision 261230-222200-179):

1. **Rows:** `RideRow.type` (`road`, `gravel`, `mtb`, `ebike`, `emtb`, `indoor`; absent before
   ride types; a type this app does not know is kept as text) and `RideRow.changed`, decoded
   like `gaps` and `parts`; `RideRecord.type` keeps the row's type (an optional key, so an
   older index still reads).
2. **Shown:** the Rides tab (short label and symbol), the ride's screen (heading and the
   "Ride type" row), the totals per type. Read-only ("Ride summary", "The ride type").
3. **A changed ride is fetched again.** After the unsynced rides the sync reads the whole
   `ride.list`. A ride the phone holds is looked at when its row says `changed`, or its
   `type` differs from the stored one: first `ride.ack` with the phone's CRC-32. When the
   C706 takes it, the files are the same and nothing is downloaded (that ack clears
   `changed`; it covers rides stored before types were kept, a lost ack, and an event for a
   ride already up to date). On `crc mismatch` the ride is downloaded again from offset 0
   (never from a `.fit.part`; an interrupted refetch is not resumed but started again at the
   next connection), checked for size and CRC, the stored file replaced atomically (the
   old CRC-32 kept in `formerCRC32s`, the Strava state and merge keys kept), and acknowledged
   with the new CRC-32. A merged-away part is not fetched.
   - The event `ride_changed` does the same on a running connection
     (`SyncEngine.rideChanged`; during a sync the ride waits for its end).
   - An ABORT `changed` during any download drops the bytes and starts the ride again from 0
     (at most 3 times); the type is then read from a second full list. ABORT `deleted` skips
     the ride.
   - An unsynced ride the phone already holds whose ack answers `crc mismatch` (changed
     before the ack arrived) is fetched again the same way.
   - The sync result lists the replaced rides; the Rides tab says "Ride type changed on the
     C706: E-bike." and the ride's summary is worked out again.
4. **The copies the app made** (Files, the picked folder): `RideMirror` keeps the CRC-32 of
   the bytes each copy got (an optional `crc` map in its state file, still `v: 1`); a copy is
   replaced, through a hidden `.part` file and a rename, only when its CRC is that one or one
   of the ride's former CRCs. A copy the rider changed, renamed or moved is left alone
   (`MirrorReport.keptAsIs`).
5. **Strava: not built** (the client is deferred). The rule is a comment in
   `UploadQueue.pass()`: a ride already uploaded and then changed is not uploaded again
   (Strava refuses a duplicate); its activity's type would be changed with
   `PUT /activities/{id}` (`sport_type`: `Ride`, `GravelRide`, `MountainBikeRide`,
   `EBikeRide`, `EMountainBikeRide`; `trainer` for Indoor). Not verified against Strava.
6. **Changing the type from the phone** needs a new op on the device (`ride.settype`, "Ride
   summary" above); not built on either side.

## Layout

```
ios/
  project.yml                  XcodeGen; target C706 (uk.co.aquarat.mp-oss-cycling-computer), iOS 18
  Config/Base.xcconfig         shared settings; includes Secrets.xcconfig if present
  Config/Secrets.example.xcconfig   template for the untracked Secrets.xcconfig
  C706App/                     SwiftUI app (thin): C706App.swift, AppModel.swift, Views/
                               (MainView tabs and share sheet, RidesView, RideDetailView
                               (the ride summary), RideGraphView, RideSummaryParts (tiles,
                               map, time in zones), TotalsView, RoutesView, RouteLinkView
                               (route link sheet, Strava web export), DestinationsView,
                               SettingsView), RideLibrary.swift (summaries, units, zones),
                               AppleGeocoder.swift (CLGeocoder behind PlaceGeocoding),
                               Assets.xcassets (placeholder icon), PrivacyInfo.xcprivacy
                               (Info.plist and C706.entitlements are generated from project.yml)
  ShareExtension/              target C706Share (uk.co.aquarat.mp-oss-cycling-computer.share):
                               ShareViewController.swift (Info.plist, entitlements generated)
  Shared/AppGroup.swift        the App Group id, the inbox and destinations folders, the
                               GPX / FIT UTTypes (compiled into both targets)
  Packages/
    C706Protocol/              CBOR subset, frames, CRC-32, SHA-256, HMAC, LinkAuth,
                               ControlRequest/Response, typed results, BulkReceiver,
                               LinkSession (the client engine), Routes (route ops, RouteRow,
                               RouteJob, RouteLimits) and LinkSession.putRoute, Nav (nav.goto,
                               nav.status, nav.cancel, nav.recent, NavStatus, NavPlace)
    C706Transport/             TCPLink (Network.framework; POSIXTCPChannel everywhere),
                               BLELink (CoreBluetooth central + channel, Apple only)
    Integrations/              Strava (client, rate limiter, token stores);
                               StravaWebAuth (ASWebAuthenticationSession, iOS only)
    C706Sync/                  RideStore, SyncEngine, UploadQueue, RouteInbox, RouteSync,
                               RideExport / RideMirror (ride files for the rider),
                               RouteLinks / RouteLinkLoader / StravaExportFlow (route links),
                               PlaceLinks / PlaceResolver (places shared to the app),
                               DestinationStore / DestinationSync / NavText (destinations),
                               SyncText (the sync's words)
    C706Rides/                 FIT reader (FIT, RideFile), RideSummary, SummaryFormat,
                               RideSeries, RideTotals, RideZones, RideType, SummaryCache
                               (no dependencies; C706Sync uses its RideType)
.github/workflows/ios.yml      public CI (no secrets)
tools/ios-test.sh              Linux test run in the Swift container
```

### C706Protocol

- `CBOR` mirrors the firmware's `src/c706/link/cbor.py`. Maps keep key order and have text keys
  only, with no duplicates. Nesting is capped at 8 levels. It refuses tags, indefinite lengths,
  half floats and undefined. A float never counts as an integer.
- `ControlRequest` builds requests with keys in the order the vectors show (`id`, `op`, then
  arguments). `ack` has no `id`.
- `LinkSession`:
  - **Ordering:** one request with an `id` in flight at a time. A single writer task keeps
    requests and acks in order.
  - **Deadlines:** every request has one (default 10 s; rowing D83).
  - **Transfers:** for `ride.get`/`logs.get`, the receiver is installed while the response is
    handled, before the next frame is read, so the first chunks are never dropped as stale.
  - **Credit acks** go every `win/2` chunks. When nothing has arrived for 1 s, the latest ack
    is sent again. After 15 s of silence the transfer is given up and the bytes received so far
    are returned.
  - **Gaps:** a missing `seq` sends `xfer.cancel` and asks again from the contiguous bytes held.
  - **Damage:** a CRC mismatch starts once more from 0.
  - **Abort and disconnect** end with `transferInterrupted(partial:)`, so the caller can resume.
  - **Events** arrive on an `AsyncStream`.
  - **TCP:** `authenticate(key:)` runs the HMAC handshake and checks the device's MAC too.
- **Route upload** (`putRoute`): `route.put` with the SHA-256; chunks of `frame - 4` bytes sent
  as Write Commands on `bulk` while `sent <= acked + win`; device acks (`{"op": "ack"}` maps
  without `id` on `ctrl`) move `acked`; an ABORT chunk or 5 s without an ack is
  `uploadInterrupted`, and a `route.put` again resumes from the device's `offset` (up to 5
  times); after the ack of the LAST chunk, `route.commit`. `waitForRouteJob` polls `route.job`.
  The lock is held for the whole upload, so ride requests wait for it.
- **Destinations** (`Nav.swift`, link-protocol.md 3.10): `ControlRequest.navGoto` (as given),
  `LinkSession.navGoto` (the name cut to 48 characters as the device counts them, and until
  the request fits `info.frame`), `navStatus`, `navCancel`, `navRecent` (all pages);
  `NavStatus` keeps states and reasons it does not know as text (`kind == .other`);
  `LinkEvent.nav` and `.navArrived`. `RideRow.gaps` and `.parts`, `LinkEvent.rideSaved(…, gaps:)`.
- **Ride types and the profile:** `RideRow.type` / `.changed`, `LinkEvent.rideChanged`,
  `ControlRequest.profileGet`, `LinkSession.profile()` (nil on `unknown op`), `DeviceProfile`
  (every key optional, a value of the wrong type read as absent, unknown keys ignored).
- No compression: `codec` is reserved in v0 and never requested. After the TCP handshake the
  bytes are neither encrypted nor MACed (link-protocol.md 1.2), so TCP is for localhost and
  trusted networks only.

### C706Transport

- `POSIXTCPChannel`: blocking socket with a reader thread, a non-blocking connect with a timeout,
  `TCP_NODELAY`, and no SIGPIPE. It builds on Linux and Apple platforms.
- `NWTCPChannel` (Apple): the same over `NWConnection`. `TCPLink.connect` picks it on Apple
  platforms.
- `BLECentral` / `BLELinkChannel` (Apple only):
  - one central on a private queue, with a restore identifier;
  - deadlines on discovery (10 s) and subscription (60 s, which leaves time for the first
    pairing by numeric comparison on the C706);
  - subscribes to `ctrl`, `bulk` and `status` before the link is handed over;
  - requests are Write Requests, acks Write Commands, with flow control on
    `canSendWriteWithoutResponse`;
  - asks to connect again at once after a disconnect;
  - discovers again on Service Changed.

### Integrations/Strava

See decision 261228-133311-34 for the behaviour. The `StravaClient` actor takes an
`HTTPTransport` (URLSession), a token store and an injectable clock and sleep, so the tests
control time. On iOS the tokens are in the Keychain.

### C706Sync

- `RideStore` (actor): `<Application Support>/C706/rides/index.json` plus
  `<device>/<ride>.fit` and `.fit.part`. Every write is atomic. Device ids are sanitised into
  folder names; ride ids must match the protocol's pattern before they become file names.
- `RideExport`: `fileName` (`C706 YYYY-MM-DD HHMM.fit` from the ride id; ids in another shape
  as `C706 <id>.fit`), `uniqueName` (" (2)", " (3)"...), `stage` (copies into a fresh folder
  under a base it empties first; missing files left out).
- `RideMirror` (struct): keeps a destination supplied with one copy per ride. State file
  `{"v": 1, "saved": {ride id: file name}}` (`C706/rides/mirror-files.json`, `mirror-folder.json`);
  `run(records, source:, restoreMissing:)` copies rides not in the state (oldest first, through
  a hidden `.part` file and a rename), recognises a file already there with the same bytes,
  gives taken names " (n)", and reports copied, matched and failed rides (failed ones are tried
  again) or a destination problem. The app runs it off the main thread; for the picked folder
  inside its security scope and an `NSFileCoordinator` write.
- `SyncEngine`: the connection sequence above (with `profile.get` after `time.set`, kept per
  device in `rides/<device>/profile.json`; no failure there stops the sync), the changed-ride
  pass and `rideChanged(_:ride:type:)`; `SyncReport.replaced` (`ChangedRide`, with its
  message), `.profile`, `.profileRead`, `.profileUnsupported`. `SyncText` holds every status
  and error text in plain words ("The C706 is not connected.", "The download of a ride
  stopped: the connection dropped. It resumes at the next connection.").
- `UploadQueue`: the Strava state machine. `StravaClient` conforms to `RideUploader`.
- `RouteInbox` (struct, used by the app and the extension): `<dir>/<uuid>.json` (a `RouteItem`:
  kind file or link, name, format, size, state, route id, error) plus `<uuid>.<fmt>` (the
  bytes), each written atomically. The extension only adds entries, the app updates and removes
  them, so the two processes never write the same file. Format from the extension or the
  first bytes; at most 16 MiB; names cut to the device's 64 characters.
- `RouteLinks` (pure): link parsing, Strava route ids (URLs, `strava://`, page text with escaped
  slashes), export and route URLs, sign-in pages, file responses, strict GPX / FIT sniffing,
  file names. `RouteLinkLoader`: the link policy above over a `LinkFetching` (one request, no
  redirects followed; `URLSessionLinkFetcher` caps the body while it arrives).
  `StravaExportFlow`: the web view's state machine (resolving, loading, signing in,
  downloading, done, failed) fed with navigations, responses, finished pages, download
  results and load errors (cancellations and WebKit's "frame load interrupted" are ignored).
- `PlaceLinks` (pure): the link forms, text and vCards of "What a share resolves to";
  `PlaceResolver`: the order of that table over a `LinkFetching` (the route links' fetcher: one
  request, no redirect followed by itself, no cookies) and a `PlaceGeocoding` (the app's
  `AppleGeocoder`; a fake in the tests).
- `DestinationStore` (struct, used by the app and the extension): `<dir>/<uuid>.json` (a
  `DestinationItem`: what was shared, name, position in 1e-7 degrees, state `shared`,
  `unresolved`, `confirm`, `queued`, `sent` or `kept`, a note, how the position was found)
  and `device-recent.json` (the app only). The extension only adds entries.
- `DestinationSync` (actor): the destination step of a connection (above); one run at a
  time, a call during a run makes it go round once more. `NavText`: the states and reasons
  in words. `RecentDestinations.merge`: the Recent list.
- `RideStore`: `RideRecord.gaps`, `.parts`, `.mergedInto`, `.type` and `.formerCRC32s`
  (optional keys, so an index written before them still reads); `markMerged`, `parts(of:)`,
  `setGaps`, `replace`, `setType`, `profile(device:)`, `latestProfile()`, `saveProfile`.
- `RideMirror`: the state's optional `crc` map (the CRC-32 each copy got); a changed ride's
  untouched copy is replaced (`MirrorReport.replaced`), the rider's own are left
  (`keptAsIs`).

### C706Rides

See "Ride summary" above. Pure Swift, no dependencies, so the app, C706Sync and the tests
on Linux use the same code.
- `RouteSync` (actor): the routes step of a connection (above); refusals (`bad format`,
  `too large`, `no space`) end an entry with plain text, `busy` waits for the device's other
  conversion and leaves the entry waiting, anything else ends the run and keeps it waiting.
  Sent files' bytes are dropped; the entry stays as history until swiped away.

## Secrets

- Strava client id and secret: `ios/Config/Secrets.xcconfig` (in `ios/.gitignore`), copied from
  `Secrets.example.xcconfig`. The release workflow writes it from the Actions variable
  `STRAVA_CLIENT_ID` and the secret `STRAVA_CLIENT_SECRET`. Without them the app builds with
  uploads off.
- The Strava API app's Authorization Callback Domain: the redirect is `c706://localhost/strava`
  (Strava accepts `localhost`; check this with the real app). Change it with
  `STRAVA_REDIRECT_URI`.
- Signing: an App Store Connect API key (`ASC_KEY_ID`, `ASC_ISSUER_ID`, `ASC_KEY_PATH`) and an
  Apple Distribution certificate of your team; see "Building and signing your own copy".
- The secret is extractable from the IPA. That is accepted for a single-user TestFlight build;
  use a broker before any wider distribution.

## Owner steps for routes (Apple developer portal)

Decision 261229-082555-53:

1. Create the App Group **`group.uk.co.aquarat.mp-oss-cycling-computer`** (Identifiers, App
   Groups).
2. On the App ID `uk.co.aquarat.mp-oss-cycling-computer`: App Groups enabled (it is), assign the
   group.
3. On the App ID `uk.co.aquarat.mp-oss-cycling-computer.share` (exists): enable App Groups and
   assign the same group.
4. Regenerate any provisioning profiles made before, so they carry the group.
5. CI signing makes and installs both App Store profiles itself (`ios/scripts/ci-signing.py`,
   decision 261229-190000-88). Steps 1 to 3 done by the owner on 2026-12-29.
- The secret is extractable from the IPA. That is accepted for a single-user TestFlight build;
  use a broker before any wider distribution.

## Build and test

Linux (this host, aarch64), all package tests in `docker.io/library/swift:6.2` (6.2.4, pinned by
digest):

```sh
tools/ios-test.sh                       # all four packages
tools/ios-test.sh C706Protocol          # one package
C706_SIM_START=1 tools/ios-test.sh      # also start a simulator and run the live link test
C706_SIM_LINK=127.0.0.1:7060 tools/ios-test.sh C706Transport   # against a running simulator
```

`C706_SIM_START=1` seeds `build/ios-test/simwork/sd/c706/rides/` with the two FIT files from the
vectors. It starts `python -m sim.run --workdir build/ios-test/simwork --port 0
--link-port 17060` and stops it afterwards; the log is in `build/ios-test/sim.log`.

macOS (CI, or a Mac with Xcode 27 and xcodegen):

```sh
cd ios && xcodegen generate && open C706.xcodeproj
for p in C706Protocol C706Transport Integrations C706Sync; do swift test --package-path ios/Packages/$p; done
```

In the iOS Simulator (no Bluetooth), run `tools/sim.sh` (or `python -m sim.run`, link on 7060)
on the Mac, then in the app use Settings, Simulator, "Connect over TCP".

### Results (2026-12-30, Linux, swift 6.2.4 aarch64)

| package | tests | result |
|---|---|---|
| C706Protocol | 65: CBOR (RFC 8949 subset, rejects), CRC/SHA-256/HMAC (RFC 4231), frames, receiver, session against an in-process fake device (gaps, CRC restart, resume, abort, disconnect, timeouts, ack repeat, TCP auth, events), route upload against the fake (window, commit, job polling, list, duplicates, resume after an abort and after a dropped link, ack timeout, refusals and a failed conversion, events, helpers), **all of `vectors.json`**: constants, CRC, CBOR, invalid CBOR, HMAC, every frame of every session (device acks and events too), and a replay of five sessions through `LinkSession`, the route upload's chunks byte for byte; destinations (10): the `nav.*` requests byte for byte as in the vectors, `NavStatus` with states and reasons added later, the `nav` / `nav_arrived` events, the 48-character name and a name cut to fit a 160-byte frame, `nav.recent` paging, firmware without `nav`, `gaps` and `parts` in ride rows and `ride_saved`, and **the vectors' destination session (the seventh) replayed through `LinkSession`** with its ten events in order; ride types (`type` and `changed` in rows, the `ride_changed` event, a retyped ride listed `changed` until acknowledged with the new CRC, the old CRC refused, ABORT `changed` mid-transfer); `profile.get` (full, wrong types, absent keys, JSON round trip, `unknown op`, timeout); **the vectors' changed-ride session (the eighth) and `profile.get` without the op (the ninth) replayed through `LinkSession`** | pass |
| C706Transport | 3 TCP (POSIX loopback server, connect refused) + 3 live simulator sessions (rides; route upload of `tests/data/route/upload.gpx` with 182-byte frames, conversion by the simulator's app, list, duplicate, delete; a destination: `nav.goto` taken by the simulator's app ("waiting": no fix yet), named by `nav.status`, cancelled, not in `nav.recent`, bad requests refused) | pass (2026-12-30, `C706_SIM_START=1`) |
| Integrations (Strava) | 23 with a mocked `URLProtocol`, no network: authorize URL, code exchange, callback rejections, refresh before expiry, 401 retry, revoked refresh, deauthorize, multipart upload and polling, duplicates (poll and POST), rejected and empty files, still processing, transient errors, rate limits (15 min, daily, read, 429 without headers) | pass |
| C706Sync | 93 (22 of them route links, 17 places, 15 destinations): sync, store, ack, restart persistence, resume after a drop, ack-only for stored rides, skip of a recording ride, queue states, backoff and restart, rate limit, processing poll, Upload again, not connected, sync kicks the queue; route inbox (files, links, sniffing, two instances on one folder), route sync (sent, refused, failed conversion, listing, sent bytes dropped), resume on the next connection and "already there", firmware without routes; ride files: friendly names, unique names, staging (two devices in one minute, store untouched, previous export removed, missing files), mirror (copy once, deletions respected, restore, state kept, name clashes with the rider's files, same bytes recognised after a reset, missing source, unusable destination); route links: parsing (share text, bare host, http, other schemes), route ids (paths, `strava://`, page text with escaped slashes, too long, look-alike hosts), sign-in and site pages, file responses, strict sniffing, GPX names, Content-Disposition, file names; the loader with a fake fetcher (Strava links without a fetch, short link by redirect, by `strava://` redirect, by landing page, fallback to the web view, dead short link, direct GPX through a redirect, FIT by sniffing, a page kept, a redirect to Strava, 404, redirect loop, too large, offline, app scheme); `URLSessionLinkFetcher` against a URLProtocol stub (headers, body cap); the export flow (signed in, sign-in then export again, Sign in with Apple, private and missing routes, three-export limit, short link resolved in the web view, other apps never opened, offline, HTML instead of GPX, broken download, sub-frames); a kept link replaced by its file; places: tables of Google, Apple and `geo:` link forms (the place before the map's centre, country domains, degrees with minutes and seconds, directions, the consent link, look-alike hosts), positions in text and what is not one (house numbers, postcodes), links in text, shares with a name and a link, vCards (escapes, folded lines, `GEO`), page markup, which shares are places; the resolver with a fake fetcher and geocoder (no request when the link has the position, a short link by one redirect, through several to a page, the consent page never loaded, the geocoder with the map's centre as a hint and a far match refused, every "not found" text, only map sites loaded, http as https, redirect loop, oversized page); destinations: the store (shared, queued, one waiting place, confirm, retry, prune, two instances on one folder), the run on a connection (sent once with the documented request, firmware without `nav`, `busy`, `bad request`, a silent device, two runs at once, cancel), every documented state and reason in words, the Recent merge; merged rides and gaps in the store, the sync and the folder mirror, and an index written before the new keys; changed rides (a `changed` row fetched from 0 and acknowledged with its CRC, a stale `.fit.part` dropped, Strava state kept, a type that differs without `changed`, a record without a type checked by an ack, `ride_changed` while connected, ABORT `changed` restarting a new and a changed ride and giving up after 3, a ride changed before its ack arrived, a merged-away part not fetched, an interrupted refetch not resumed); the profile (read, stored, latest, absent, failing, `unknown op` reported as unsupported); the plain texts; the mirror (an own untouched copy replaced in Files and in a picked folder; a copy the rider edited, deleted or renamed left alone; a state from an earlier build) | pass |
| C706Rides | 26: the FIT reader on files built byte by byte (CRC-16 check value, both byte orders, developer fields, compressed timestamps and their roll-over, arrays, signed values, floats, a cut-off file, an undefined local number, a damaged CRC, not FIT, the save note); **the repo's 12 fixture files (`tests/fixtures/ride_summary/`, written with the device's code) against the device's own results**: message counts, records, laps, events and timer events, positions, e-bike records, sport, the save note, developer fields, time in zones; the summary field by field against `history.Derive` and the record Menu > Rides keeps; the tiles (metric and imperial) and the heading (24 h and 12 h) text for text; the graph columns, statistics and axes of `series.Build` value for value; the totals cases of `History.totals` (a week across the change to summer time, a week and month across the new year, late on Sunday local that is Monday in UTC, missing figures) and per type; every ride type; formatting, zones, calendar, the graph's value range; the summary cache | pass |

On the macOS runner (2026-12-30, Xcode 27.2, `ios.yml` run 87 for branch `ios-destinations`
at 8280a85, the first run with the destinations code): the same suites pass (57; 6 with the 3
simulator sessions skipped; 23; 79), the app with its share extension builds for the
Simulator, and the unsigned device archive passes `check.py`. No warnings in the new files.

The live simulator test runs `info`, auth with the development key, `time.set`, `status`,
`ride.list` (all and unsynced), `ride.get` of each ride (whole, then resumed from the middle,
checking `.FIT`, size and CRC), `ride.ack` with a wrong CRC (refused), and a second fetch with
160-byte frames.

## CI

`.github/workflows/ios.yml` runs on GitHub-hosted macOS runners for pushes and pull requests
that touch `ios/`, with no secrets: `ios/scripts/ci.sh tools swift build archive` (xcodegen,
`swift test` for each package, the app with its share extension built for the Simulator,
then an unsigned device archive checked by `ios/scripts/check-archive.py`: bundle identifier,
build number, encryption declaration, app icon, privacy manifest). Signed builds are not made
by the public CI.

## Building and signing your own copy

The bundle identifiers in `ios/project.yml` belong to the author's Apple team. To install the
app on your own iPhone or ship it through your own TestFlight:

1. Change `PRODUCT_BUNDLE_IDENTIFIER` (app and `.share`) and the App Group
   (`group.<your bundle id>`) in `ios/project.yml` (the entitlements are generated from it) and
   `ios/Shared/AppGroup.swift`, and `BUNDLE` in `ios/scripts/testflight.sh`; register the two
   App IDs with the App Groups capability in the Apple developer portal.
2. Put `DEVELOPMENT_TEAM = <your team id>` in `ios/Config/Local.xcconfig` (ignored by git);
   optionally your Strava API application's values in `ios/Config/Secrets.xcconfig` (from
   `Secrets.example.xcconfig`).
3. On a Mac signed in to Xcode with that team: `cd ios && xcodegen generate`, open
   `C706.xcodeproj`, and run on a device (automatic signing).
4. For TestFlight: create the app record in App Store Connect and an API key, then
   `ASC_KEY_ID=... ASC_ISSUER_ID=... ASC_KEY_PATH=... ios/scripts/testflight.sh` archives,
   checks, exports and uploads (`--no-upload` stops after the signed IPA). On a CI machine,
   `ios/scripts/ci-signing.py` imports a distribution certificate from secrets into a keychain
   of its own first (its docstring lists the variables).

## What is not verified

- **Compiled only by CI:** the app target (`ios/C706App/`), the share extension
  (`ios/ShareExtension/`), `ios/Shared/AppGroup.swift`, `BLELink.swift`,
  `StravaWebAuth/WebAuthenticator.swift`, `NWTCPChannel` and `KeychainTokenStore` build on the
  macOS runner (`ios.yml`; first signed build 2026-12-29; with the destinations code run 87,
  2026-12-30) and are only syntax-checked with `swiftc -parse` on Linux.
- Ride summary (261230-222100-178, -179), **not run on an iPhone yet**: the screens with real
  rides (a 5 h ride's reading time and memory), Swift Charts' reading line, the map's tiles
  and what MapKit requests beyond them (the network section above is from Apple's
  documentation, not a capture), Dynamic Type at the largest sizes, VoiceOver, dark mode;
  `profile.get` and a changed ride against a real C706 (both ran against the Python engine
  through the vectors only); the copies in an iCloud Drive folder replaced after a change.
- Destinations (261230-160000-150, -151), **not run on an iPhone yet**:
  - what Google Maps and Apple Maps on iOS really hand to the extension (which item
    providers, whether the place's name comes as plain text, the share's own text or a title;
    a vCard or a map item from Apple Maps), and so whether such a share is taken for a place;
  - real short links: the redirect chain of `maps.app.goo.gl` and `maps.apple/p/`, whether
    the long link carries `!3d!4d`, what Google answers to `URLSession`'s user agent, the
    consent page in the UK and EU, and the markup of the page (the `!3d!4d`, `markers=` and
    `center=` readers were written from the documented shapes, not from captures);
  - `CLGeocoder` (results for names and addresses, the region hint, its error codes, the
    deprecation in the iOS 26 SDK);
  - `nav.goto` over a real BLE link, also when iOS relaunches the app in the background, and
    the `nav` events from a real C706 (the ops ran against the simulator's link only);
  - the tab selection when a place arrives, the badge, the poll while the tab shows.
- Ride list (261230-160000-152), not run on an iPhone: a merged ride from a real C706, the
  removal of a part's copy in a picked iCloud Drive folder (inside the folder's security
  scope and a coordinated write, as the copies are made).
- Route links (261229-205643-103), not run on an iPhone yet: the + menu and sheet, the paste
  button, the strava.com sign-in in the web view (email and password, Sign in with Apple; Google
  may refuse sign-in in an embedded web view), the export download (`WKDownload`) and its
  response headers, the sign-in redirect and the return to the export, the session kept across
  launches, "Sign out of strava.com", `strava.app.link` resolution (Branch's answer to
  `URLSession` and in the web view), a private or another athlete's route, a free account's
  export of another athlete's public route. The flow depends on strava.com's website (the
  `export_gpx` URL and its responses); a change there shows the "did not send a GPX file"
  message.
- Ride files (261229-175639-89 to -91), not run anywhere yet: the share sheet with staged files
  (Save to Files, AirDrop), the rides list in selection mode, the Files app showing On My
  iPhone > C706 > Rides, APFS clones for the copies, "Open in" of a route opened in place from
  Files / iCloud Drive (coordinated read), the folder bookmark across launches, and writes into
  an iCloud Drive folder from a background sync while the phone is locked (expected to fail
  and be retried on foreground). Whether Strava's iPhone app or mobile website takes a FIT file
  from Files is not known.
- Not run on an iPhone: BLE pairing and bonding with the C706, background relaunch, upload in
  the background, Keychain access while locked, the Strava consent flow and redirect, the share
  sheet, the share extension (activation rule, item providers, App Group access), "Open in"
  from Files and Strava, writes without response at speed over a real BLE link. Whether
  Strava's "Export GPX" hands over a file typed `com.topografix.gpx` (or only a generic file or
  URL) is not known; the extension also accepts XML and generic data and checks the bytes.
- `com.garmin.fit` is the identifier chosen for FIT files; another app may declare a different
  one for `.fit`, in which case iOS matches by extension (untested).
- Not tested against the real Strava API (all Strava tests use a mock). Strava's duplicate
  error wording comes from the docs and community reports; the parser accepts both known
  forms.
- The placeholder icon and text-only Strava branding need replacing before any wider release.
- `ITSAppUsesNonExemptEncryption = false` needs the owner's confirmation.

## Not done (later)

Ride types: changing the type from the phone (`ride.settype`), the Strava rule for a changed
ride. Ride summary: per-lap figures, the route name (not in the FIT file; the C706 keeps it in
its history only), training load over weeks. Destinations: a map to drop a pin and a place search in the app (routing.md "The phone side",
step 6), a map to confirm a looked-up position (left out: it would load map tiles; the
position is shown as text), "send and go" (`go: true`), opening the app from the share
extension, Plus Codes, the Strava rule for merged rides (above). Directions links from
Google / Apple Maps as routes (the C706 routes to a destination itself now), a `.c7r`
encoder, `route.start` from the phone, the Strava API client (deferred; route links use the
website's export), A-GNSS upload, settings and page editor, `logs.get` in the UI, `auth.mint` and Wi-Fi TCP to a real C706, AccessorySetupKit,
`ride.del` to free device storage, UI tests.
