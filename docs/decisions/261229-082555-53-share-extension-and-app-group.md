# Share extension with an App Group; Strava route links kept with export advice only

- Status: accepted (Strava link "export advice only" part superseded by 261229-205643-103)
- Decided by: agent (phone route upload, branch phone-routes)
- Date: 2026-12-29

## Context

Routes reach the phone through other apps' share sheets (Strava's "Export GPX", Files, mail,
route planners) and "Open in". Decision 261228-133312-34 kept the app to one target until the
shared signing template supports more; the owner has since created the share-extension App ID
(`uk.co.aquarat.mp-oss-cycling-computer.share`, 261228-181031-09) and the App Groups capability
exists on the App ID. The Strava client is deferred by the owner (261228-181031-09).

## Decision

- Add the share extension target `C706Share`, bundle id
  `uk.co.aquarat.mp-oss-cycling-computer.share`, to `ios/project.yml`. This supersedes the
  "one target" part of 261228-133312-34.
- App Group **`group.uk.co.aquarat.mp-oss-cycling-computer`** on the app and the extension.
  The extension writes each file (and each link) as its own entry into
  `<group>/RouteInbox/` (`C706Sync.RouteInbox`: `<uuid>.json` plus `<uuid>.<fmt>`), so the two
  processes never write the same file; the app sends waiting entries on each connection
  (`RouteSync`).
- The app declares GPX (`com.topografix.gpx`) and FIT (`com.garmin.fit`) as imported types and
  document types (handler rank Alternate, files copied, not opened in place), and has a Routes
  tab with a document picker.
- A shared Strava route link is stored with the advice "Open the route in Strava and use Export
  GPX, then share the file to C706." No Strava API calls.

## Why

The share sheet is where routes are on iOS; an App Group container is the supported way for an
extension to hand data to its app. One file per entry avoids locking between processes.

## Consequences

- **Owner steps in the Apple developer portal:** create the App Group
  `group.uk.co.aquarat.mp-oss-cycling-computer`; enable App Groups on both App IDs
  (`uk.co.aquarat.mp-oss-cycling-computer` and `.share`) and assign the group to each; make
  sure the `.share` App ID exists (it does, per 261228-181031-09). Profiles made before this
  need regenerating so they carry the group.
- The shared release template's `signing.py` signs one bundle; the TestFlight upload of an app with an
  extension needs a second App Store profile (for `.share`). Until the template does that, the
  signed upload step fails; the unsigned simulator build and the archive check do not need it.
- Without the group (not provisioned), the app falls back to its own folder (picker and "Open
  in" still work) and the extension says the group is not set up.
- Not compiled yet (no macOS runner), not run on an iPhone; see `docs/design/ios-app.md`.
