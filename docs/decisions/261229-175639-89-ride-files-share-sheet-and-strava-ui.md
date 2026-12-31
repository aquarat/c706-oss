# Ride files leave the app through the share sheet; Strava UI only with Strava credentials

- Status: accepted
- Decided by: agent (iOS FIT export, branch ios-fit-export), on the owner's direction (2026-12-29):
  "Creating a separate strava account, quite frankly, is a crap developer experience. So let's
  continue to keep it deferred for now and instead offer the user a way of saving the .fit file
  on their phone, with a view to uploading it to strava or keeping it in their icloud files."
- Date: 2026-12-29

## Context

The Strava client stays deferred (261228-181031-09), so a build without credentials never
uploads. The app showed "Connect Strava" on the rides screen and "Waiting to upload to Strava"
on every ride regardless. "Share FIT" shared the stored file, named after the ride id
(`20261229-071500.fit`).

## Decision

- Per ride (context menu and ride screen) "Save or Share FIT File", and on the rides screen
  "Select Rides" and "Save or Share All Rides". The app copies the files into a fresh folder in
  its temporary directory under friendly names, `C706 2026-12-29 0715.fit` (from the ride id,
  the device's local start time; a counter in the id stays, `0715-2`; equal names in one export
  get " (2)"), and opens `UIActivityViewController` with them: Save to Files (iCloud Drive),
  AirDrop, Mail, apps that take the file. The stored files and the index never change; the
  previous export folder is removed at the next export.
- `UIActivityViewController` in a sheet rather than `ShareLink`, because the files are made on
  demand (a `ShareLink` needs its URL when the view is built) and several rides go at once.
- When the build has no Strava client id: no "Connect Strava" on the rides screen, no Strava
  line on rides or Strava section on the ride screen (unless a ride already has a Strava
  activity), no "Upload again", no Strava section in Settings beyond the note "To add a ride to
  Strava, save its file to Files, then upload it at strava.com/upload/select.", and no
  background wake-ups for the upload queue. With credentials, everything is as before.

## Why

The share sheet is the iOS way to hand a file to the rider's choice of place, and it gives
Save to Files and AirDrop for free. Friendly names make a folder of rides readable and sorted
by date; copying instead of renaming keeps the store's layout (and its tests) untouched.
Strava's own app is not known to import FIT files from the share sheet, so the advice points
at the website's upload page (untested on an iPhone browser).

## Consequences

- The Strava code (client, queue, web auth) stays and works as soon as credentials are built in.
- Related: 261229-175639-90 (Files app), 261229-175639-91 (a picked folder).
