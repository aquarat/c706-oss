# iOS CI: a shared release template unchanged, one app target for now, package tests and a simulator build on push

- Status: accepted (bundle ID superseded by 261228-181031-02; one target superseded by 261229-082555-53; signing and workflows superseded by 261229-190000-88)
- Decided by: agent (iOS app builder)
- Date: 2026-12-28

## Context

Decision 261227-231744-01 planned an app plus a share extension with an App Group. That needs
multi-target signing, which the shared release template ("one target
without extra capabilities") does not have yet. The first build only needs ride sync and Strava.

## Decision

- One target, `C706` (`uk.co.aquarat.c706`), with no entitlements. Background modes
  (`bluetooth-central`, `fetch`), the URL scheme and the Bluetooth usage text are Info.plist
  keys, not capabilities; the Keychain uses the app's default access group. The template's
  `signing.py` therefore works unchanged.
- `dev/ios-release/` is a copy of the template at a fixed revision. Only `app.sh` is
  edited: project `ios/C706.xcodeproj`, scheme `C706`, `prepare()` writes the untracked Strava
  xcconfig when the variables are set, then runs `xcodegen generate` in `ios/`.
  `testflight-status.yml` is copied unchanged.
- `ios.yml` is the template plus two steps that run on every push to `main` that touches the
  app: `swift test` for each package on macOS, and an unsigned simulator build of the app. The
  archive, sign and upload steps are the template's (manual dispatch, upload only from `main`).
  The Strava variable and secret go to the archive step only.
- The share extension (route import) is added with multi-target signing later, after that
  support lands in the shared template as planned.

## Why

It ships the part the owner uses now without first changing shared tooling. The push-time
checks are the first place the Apple-only code gets compiled.

## Consequences

- Owner steps before the first TestFlight upload: register the App ID `uk.co.aquarat.c706`,
  create the app record and an internal TestFlight group, provision the repository
  (signing secrets), and set `STRAVA_CLIENT_ID` and `STRAVA_CLIENT_SECRET` once the
  credentials exist. Then run the workflow on `main` with upload.
- `ITSAppUsesNonExemptEncryption` is false: the app uses only HTTPS and an HMAC handshake. The
  owner should confirm this, as the template README asks.
- Adding the share extension will need a new App ID, an App Group and the multi-target template.
