# iOS app: logic in four Swift packages tested on Linux, pure-Swift crypto

- Status: accepted
- Decided by: agent (iOS app builder)
- Date: 2026-12-28

## Context

The companion app (decisions 261227-225652-01, 261227-233000-01) must be built now, mainly for
ride download and Strava upload. The only Mac is the Forgejo macOS runner, which agents cannot
reach. The host is Linux (aarch64). Code that only Xcode can compile cannot be checked here.

## Decision

- `ios/Packages/` holds four SwiftPM packages: `C706Protocol` (CBOR, frames, CRC-32, SHA-256,
  HMAC, the client engine `LinkSession`), `C706Transport` (TCP over Network.framework and
  POSIX sockets, BLE over CoreBluetooth behind `#if canImport(CoreBluetooth)`), `Integrations`
  (`Strava` client, plus `StravaWebAuth` for the iOS sign-in sheet) and `C706Sync` (ride store,
  sync engine, upload queue). `C706Sync` was not in the study's layout. It exists so the sync and
  queue logic is tested on Linux, not buried in the app target.
- The app target (SwiftUI) only wires these together and draws the screens.
- SHA-256, HMAC-SHA256 and CRC-32 are plain Swift. CryptoKit does not exist on Linux, and
  swift-crypto would be the only external dependency. The code is checked against RFC 4231 and
  the shared vectors.
- `tools/ios-test.sh` runs every package's tests in the official `swift:6.2` image (pinned by
  digest). With `C706_SIM_START=1` it also runs the integration test against a live simulator.
- Swift 6 language mode for the packages built on Linux. Swift 5 mode for `C706Transport`, for
  `StravaWebAuth` and for the app, whose Apple-only code cannot be strictly checked here.

## Why

Everything except the UI, CoreBluetooth and the sign-in sheet compiles and runs on every change
without a Mac. The macOS job then mostly confirms what Linux already showed.

## Consequences

- What Linux cannot compile (BLELink.swift, WebAuthenticator.swift, the app target) is first
  compiled by the `iOS` workflow on the macOS runner. Until that runs, those files are only
  syntax-checked (`swiftc -parse`).
- New logic goes into a package with tests, not into the app target.
