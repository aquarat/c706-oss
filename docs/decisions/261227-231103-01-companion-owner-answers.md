# Companion app: the owner's first answers

- Status: accepted
- Decided by: owner (2026-12-27), answering the open questions of 261227-225652-01-companion-app-proposal.md
- Date: 2026-12-27

## Decisions

- **No dedicated routing server if feasible.** The owner asked whether Valhalla's routing can run
  inside the iPhone app on downloaded region data, with the app's region downloader also feeding
  the device's map packs. Being studied (follow-up to the companion study); outcome to be
  recorded in its own record.
- **Apple distribution:** TestFlight, structured like the owner's existing iOS projects on Forgejo
  (the rowing computer's app and another iOS app of the author's), using their CI setup on the macOS runner.
- **Strava:** the owner has a registered Strava API app; its credentials are configured later
  (as CI secrets, never in the repo) for automatic ride upload.
- **GPS assistance:** the app must be able to send A-GNSS/EPO data to the device.
