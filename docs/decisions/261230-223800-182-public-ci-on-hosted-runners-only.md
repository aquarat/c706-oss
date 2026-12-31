# Public CI on GitHub-hosted runners only; no workflows on the public forge

- Status: accepted
- Decided by: agent (public-export session), from the owner's rule that forks' pull requests
  never run on self-hosted runners
- Date: 2026-12-30

## Context

The private workflows (`.forgejo/workflows/`) run on the owner's self-hosted runners and
trigger on pull requests (review 261229, step 1). The public repository is planned on the
owner's forge with a push mirror to GitHub. A fork's pull request must never run on the
owner's machines, and Forgejo falls back to `.github/workflows/` when a repository has no
`.forgejo/workflows/` directory.

## Decision

- The public copy has no `.forgejo/` workflows. Its CI is `.github/workflows/ci.yml` (tests
  with the MicroPython gate, and the firmware image in the pinned IDF image, on
  `ubuntu-24.04`) and `.github/workflows/ios.yml` (Swift package tests, the Simulator build
  and the checked unsigned archive, on `macos-26`), for pushes and pull requests, with
  read-only permissions and no secrets. They run on the GitHub mirror.
- The public copy carries `.forgejo/workflows/README.md` and nothing else there, so the
  forge does not pick up `.github/workflows/`; the runbook also turns Actions off for the
  public repository on the forge.
- No release, QEMU or TestFlight workflows in the public copy; firmware releases are made
  from this repository.
- `tools/publish/check.py` fails an export with a workflow that runs pull requests on a
  runner label that is not GitHub-hosted, uses `pull_request_target`, or sits in
  `.forgejo/workflows/`.
- The private workflows are unchanged.

## Why

GitHub-hosted runners isolate fork code from the owner's machines and give fork pull requests
a read-only token. Keeping the forge's Actions off for the public repository removes the
question of whether it gates fork workflows behind approval (an open question of the review).

## Consequences

- `tests/test_build_config.py` and `tests/test_ios_ci.py` check the private workflows here
  and the public ones in the public copy (marker blocks), and here also check the public
  workflows in `tools/publish/public/`.
- The public workflows have not run yet: the first push to the GitHub mirror is their first
  run (`macos-26` and Xcode on GitHub's images may need adjusting).
