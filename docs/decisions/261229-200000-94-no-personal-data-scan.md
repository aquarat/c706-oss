# No personal-data scan of the iOS upload

- Status: accepted
- Decided by: owner ("a cycling computer is nowhere near as sensitive, so we can leave out that
  check here")
- Date: 2026-12-29

## Decision

`ios/scripts/testflight.sh` does not search the exported IPA for a personal pattern, and the
release workflow has no `C706_PERSONAL_PATTERN` secret. This supersedes that part of
261229-190000-88; the earlier app keeps its scan.

## Consequences

The upload relies on the usual review of what goes into the app; `check.py` (bundle id, build
number, encryption key, icons, privacy manifest) still runs.
