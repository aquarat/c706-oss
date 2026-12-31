# Rides in the Files app: a copy in Documents/Rides, documents opened in place

- Status: accepted
- Decided by: agent (iOS FIT export, branch ios-fit-export)
- Date: 2026-12-29

## Context

The rider should find synced rides in the Files app without opening the share sheet each time.
The Files app shows an app's **Documents** folder (On My iPhone > app name) only when the app
sets both `UIFileSharingEnabled` and `LSSupportsOpeningDocumentsInPlace` (or
`UISupportsDocumentBrowser`). The ride store lives in Application Support
(`C706/rides/index.json`, `<device>/<ride>.fit`, `.fit.part`), which Files never shows.
`LSSupportsOpeningDocumentsInPlace` was `false` so that "Open in" for route files always
copied into `Documents/Inbox` (decision 261229-082555-53).

## Options

1. Move the store into Documents: no second copy, but `index.json` and `.part` files become
   visible, and a rider renaming or deleting a file there breaks the index and the Strava queue.
2. Hard links from Documents into the store: no extra space, but the store's atomic writes
   replace files, links are not a documented iOS pattern, and the result is the same as 3 on
   APFS.
3. **Copy each ride into `Documents/Rides` under its friendly name** (chosen).

## Decision

- `UIFileSharingEnabled = true`, `LSSupportsOpeningDocumentsInPlace = true`.
- Setting "Keep a copy in Files", **on by default**: after each sync that downloaded rides, at
  launch and when the setting is turned on, `C706Sync.RideMirror` copies every ride not copied
  before into `Documents/Rides` (`C706 2026-12-29 0715.fit`; a name taken by another file gets
  " (2)"; a file already there with the same bytes counts as the ride). Its state,
  `C706/rides/mirror-files.json`, lists which rides were copied, so a copy the rider deletes
  or moves stays gone; "Copy all rides again" puts missing copies back. Copies go to a hidden
  `.part` file and are renamed. Turning the setting off stops new copies and leaves the
  existing ones.
- The store stays the truth for the app (sync, ack, Strava state); the Files copies are the
  rider's.
- Route import with documents opened in place: a file opened from Files or iCloud Drive now
  arrives as the original, security-scoped URL instead of a copy in `Documents/Inbox`, so the
  app reads it inside its security scope with a coordinated read (which downloads an iCloud
  file first) and does not delete it. Files sent from other apps' sandboxes still arrive in
  `Documents/Inbox` and are deleted after the import, as before.

## Why

The store's layout and the queue stay safe from edits in Files. Space: `FileManager.copyItem`
clones files on APFS (Apple, WWDC 2017 "What's New in Apple File System"), so the copy shares
the original's blocks; not measured on a phone. A FIT file is an estimated 100-300 KB per hour
of riding (1 s records), so even a full copy would be a few tens of MB a year.

## Consequences

- iCloud device backups may count the copies twice (a backup does not keep clones).
- Files shows `Inbox` next to `Rides` when another app has handed over a route file; it is
  normally empty.
- Not run on an iPhone yet: that Files shows the folder, the clone behaviour, opening in place
  from Files and iCloud Drive.
