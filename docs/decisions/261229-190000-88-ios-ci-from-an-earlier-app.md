# iOS CI and TestFlight signing copied from an earlier iOS app: app and share extension, own profiles

- Status: accepted (personal-data scan superseded by 261229-200000-94)
- Decided by: owner ("copy over everything we can from one of our other app's CIs"), carried out by the agent (integration session)
- Date: 2026-12-29

## Context

Decision 261228-133312-34 used the shared release template, which signs
one target without extra capabilities. The app now has a share extension and an App Group
(decision 261229-082555-53), which the owner set up in the developer portal on 2026-12-29. The
owner's earlier iOS app already ships an app plus an extension sharing an App Group to TestFlight from
the same macOS runner.

## Decision

- `ios/scripts/ci-signing.py`, `testflight.sh` and `ci.sh` are the earlier app's scripts, adapted:
  profiles "C706 AppStore <bundle id>" for `uk.co.aquarat.mp-oss-cycling-computer` and `.share`,
  scheme `C706`, the template's `check.py` kept, both signatures checked for the App Group, the
  personal-data scan taking its pattern from a secret instead of the repository.
- Two workflows as in the earlier app: `ios.yml` (no secrets; push to main / integration, pull requests,
  manual) and `ios-release.yml` (signed; manual on main or an `ios-v*` tag). Secrets accept
  the earlier app's names and the template's names.
- `project.yml` takes the profile names through `C706_PROFILE_APP` / `C706_PROFILE_SHARE`
  (empty: automatic signing on a developer's Mac) and the team from an untracked
  `ios/Config/Local.xcconfig`.

## Why

It is the working setup for exactly this shape of app, so the first signed upload does not
wait for multi-target support in the shared template.

## Consequences

Supersedes the signing and workflow parts of 261228-133312-34 (its one-target decision); the
template's `dev/ios-release/` remains for `check.py`, `status` and the unsigned archive. The
repository needs the Actions secrets and the `TEAM_ID` variable before the first release run.
Nothing has run yet: the first push will show any compile errors in the Apple-only code.
