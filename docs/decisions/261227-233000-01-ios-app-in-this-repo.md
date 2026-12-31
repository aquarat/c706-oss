# The iOS companion app lives in this repository

- Status: accepted
- Decided by: owner (2026-12-27)
- Date: 2026-12-27

## Context

The companion study (261227-231744-01) suggested a separate repository for the iOS app, because
Forgejo passes repository secrets (App Store Connect key, distribution certificate) to workflows
on every branch, and agents push to this repository.

## Decision

The owner judged that risk low: the iOS app goes in this repository next to the firmware
(proposed layout: `ios/` with an XcodeGen `project.yml`, its own workflows in `.forgejo/workflows/`).

## Consequences

Keep signing steps confined to the iOS workflows, run uploads only from `main` (manual dispatch,
as in the shared release template), and never echo secrets in logs.
