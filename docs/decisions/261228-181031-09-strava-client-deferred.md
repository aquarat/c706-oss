# Strava client deferred

- Status: accepted
- Decided by: owner (2026-12-28: "we can defer the strava client for now")
- Date: 2026-12-28

## Decision

The Strava API client registration (credentials in the owner's secret store, redirect
`c706://localhost/strava`) and Strava uploads from the app wait. The app builds with Strava
uploads off when the credentials are absent (decision 261228-133311-34); ride sync and Share FIT
work without them. The widgets App ID is deferred too; the app and share-extension App IDs exist.
