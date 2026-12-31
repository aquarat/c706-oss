# Strava: credentials built into the app from an untracked xcconfig, mobile OAuth, persistent queue

- Status: accepted (by the owner, 261228-181031-04)
- Decided by: agent (iOS app builder)
- Date: 2026-12-28

## Context

The owner wants automatic Strava upload from the phone (2026-12-28). The owner's Strava API app
exists; its credentials come later as CI secrets, never in the repository (261227-231103-01).
The token exchange and refresh need the client secret. The rowing project used an OAuth broker
Worker to keep the secret off clients. The study accepted a
secret in a single-user TestFlight build (companion-app.md, section 9).

## Decision (proposed default)

- **No broker.** `STRAVA_CLIENT_ID` and `STRAVA_CLIENT_SECRET` are build settings. They come
  from `ios/Config/Secrets.xcconfig`, which is ignored by git: locally a copy of
  `Secrets.example.xcconfig`; in CI, `dev/ios-release/app.sh` writes it from the Actions
  variable `STRAVA_CLIENT_ID` and the secret `STRAVA_CLIENT_SECRET`. The values reach the app
  through Info.plist keys (`C706StravaClientID`, `C706StravaClientSecret`). Without them the app
  builds and runs, with uploads off and a plain notice in Settings.
- **Secret store:** the owner keeps `STRAVA_CLIENT_ID` and `STRAVA_CLIENT_SECRET` in a secret
  store and provisions the repository's variable and secret from it.
- **OAuth:** `ASWebAuthenticationSession` on `https://www.strava.com/oauth/mobile/authorize`.
  Scope `read,activity:write`, `approval_prompt=auto`, a random `state` that is checked.
  Redirect `c706://localhost/strava`: the scheme is registered by the app, and Strava accepts
  `localhost` whatever the callback domain is. Override it with `STRAVA_REDIRECT_URI` if the
  owner's API app needs another host. A consent that drops `activity:write` counts as refused.
- **Tokens** live in the Keychain (`kSecAttrAccessibleAfterFirstUnlockThisDeviceOnly`, so
  background uploads work while the phone is locked). They are refreshed a minute before
  expiry. A 401 refreshes once and retries. A refused refresh disconnects.
- **Uploads:** `POST /api/v3/uploads` with `data_type=fit` and
  `external_id=c706-<device>-<ride>`. Then `GET /uploads/{id}` at 2, 3, 4, 5, 5… s for up to 60 s.
  A duplicate counts as done and keeps the existing activity's id when Strava names it. A
  rejected file is marked failed until "Upload again". A ride still processing is polled later,
  never uploaded again.
- **Rate limits:** the client reads `X-RateLimit-*` and `X-ReadRateLimit-*` on every response.
  When a 15-minute window is full, or after a 429, it sends nothing until the next quarter hour;
  when the daily limit is full, until 00:00 UTC.
- **Queue:** each ride's Strava state is in the ride store's index on disk, so it survives app
  restarts. Retries back off at 1, 5, 15 and 60 min, then 3 h and 6 h. The queue runs after each
  sync, when the app comes to the foreground, after Strava is connected, and from a
  `BGAppRefreshTask`.

## Why

One rider, a private TestFlight build, and a Strava app in single-player mode: a broker is a
server to run for no real gain. The secret is still extractable from the IPA, which the study
accepted for this case.

## Consequences

- Rotating the secret means a new build.
- If the app is ever distributed beyond the owner, move the token exchange to a broker as the
  rowing project did; the client's `tokenURL` is already configurable.
- Strava's brand guidelines ask for the official "Connect with Strava" button and "Powered by
  Strava" logo. The app shows text only for now (to do before any wider release).
