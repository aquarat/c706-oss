# Save rides to a folder the rider picks (iCloud Drive), through a bookmark

- Status: accepted
- Decided by: agent (iOS FIT export, branch ios-fit-export)
- Date: 2026-12-29

## Context

The owner wants rides kept in iCloud Drive. The Files copy (261229-175639-90) is on the phone;
moving it to iCloud Drive is a manual step per ride. iOS lets an app keep access to a folder
the user picked (`fileImporter` with `.folder`) through a bookmark.

## Decision

- Settings, "Save to a folder": "Choose a folder" opens the folder picker. The app stores a
  bookmark of the folder in `UserDefaults` (`c706.files.folderBookmark`), renews it when iOS
  reports it stale, and shows the folder's name. "Stop saving to this folder" forgets it.
- The same `RideMirror` as for Files, with its own state (`C706/rides/mirror-folder.json`),
  run inside the folder's security scope and a coordinated write on the folder. Choosing a
  folder resets the state and **copies the rides already on the phone** too (files with the
  same bytes already there are recognised, so picking the same folder again duplicates
  nothing), then each new ride after it downloads.
- A folder that cannot be reached (gone, phone locked during a background sync, provider
  offline) leaves the rides pending and shows "The folder ... cannot be reached. The rides
  are copied when it can."; the copy runs again when the app comes to the foreground and after
  the next sync. A folder whose bookmark no longer resolves shows "Choose it again in
  Settings."

## Why

It turns "keep my rides in iCloud Drive" into a one-time choice, with the same tested copy
logic as the Files copy. Retrying on foreground covers the cases where a background sync
cannot write (locked phone, file provider not running).

## Consequences

- Not run on an iPhone: bookmark persistence across launches and reboots, writing into iCloud
  Drive and third-party providers in the background and while locked. If background writes
  never work, rides arrive in the folder only when the app is opened (still automatic).
- Copying the existing rides on first choice is a choice; the alternative (only new rides) can
  be a later setting if the owner prefers it.
