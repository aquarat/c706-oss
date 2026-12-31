# The shared release template's scripts stay private; the public copy checks archives itself

- Status: accepted
- Decided by: owner (leave `dev/ios-release/` out of the public copy), agent (the public
  equivalent; public-export session)
- Date: 2026-12-30

## Context

`dev/ios-release/` (`app.sh`, `check.py`, `release`, `signing.py`, `status.py`,
`test_release.py`) is a copy of the owner's shared iOS release template. This repository's
private CI uses it: `ios.yml` runs `release archive` (unsigned device archive and
`check.py`), `testflight-status.yml` runs `release status`, and `ios/scripts/testflight.sh`
calls `check.py` before an upload. The owner decided the template's scripts are not
published.

## Decision

- `dev/` is not exported, nor are the workflows that use it (`.forgejo/` as a whole,
  decision 261230-223800-182).
- The public copy gets its own archive check, written for this project:
  `ios/scripts/check-archive.py` (bundle identifier, build number, the encryption
  declaration as a Boolean, the app icon, the privacy manifest and the required-reason API
  categories the executable imports, the share extension and its identifier). Standard
  library only; tested on Linux with a made-up bundle (`tests/test_ios_check_archive.py`).
- `ios/scripts/ci.sh archive` (new, not in the default steps) makes an unsigned device
  archive and runs that check; the public CI runs it.
- `ios/scripts/testflight.sh` keeps calling the template's `check.py` here; the public copy's
  line calls `check-archive.py` instead (a `# private-begin` block and a `# public:` line).
- Public users sign and upload with their own Apple account: `docs/design/ios-app.md`,
  "Building and signing your own copy" (public copy only), using `testflight.sh` and
  `ci-signing.py`, which are this project's own scripts. TestFlight status polling is left
  out of the public copy.

## Why

The private flow keeps working unchanged (its workflows, `release archive`, `release status`
and the upload path are untouched), while the public copy still builds, checks what App
Store Connect would refuse, and documents signing without the owner's setup.

## Consequences

Two archive checks exist; they check the same things and may drift. When the template's
`check.py` gains a check, add it to `check-archive.py` too.
