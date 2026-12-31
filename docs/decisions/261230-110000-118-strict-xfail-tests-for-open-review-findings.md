# Open review findings are kept as strict-xfail tests

- Status: accepted
- Decided by: agent (external review triage session)
- Date: 2026-12-30

## Context

The triage of the external review (`docs/reviews/261230-external-review-triage.md`) confirmed
about a hundred claims and was told not to fix the firmware: the owner decides what to fix
after reading it. Earlier reviews kept their probes in the reviewer's scratch directory, so
each later review had to reproduce the open findings again (the external report repeats about
25 of them). The suite had no expected-failure tests before this.

## Decision

- A confirmed finding that is cheap to test gets a regression test in `tests/test_triage_*.py`
  that states the wanted behaviour and is marked
  `@pytest.mark.xfail(strict=True, reason="external review 261230 finding NNx: ...")`.
- The mark is strict: the test passes the suite while the finding is open and fails it
  ("XPASS(strict)") as soon as a change fixes the finding. Whoever makes that change removes
  the mark in the same commit, and the test stays as the regression test.
- Each such test is checked once with `--runxfail` to fail on its intended assertion, not on a
  fixture error.
- No test is written where the wanted behaviour is the owner's choice, or where it needs the
  unit or Swift.
- A finding the owner decides not to fix: delete its test and say so in the triage document.

## Why

The gate stays green (the rule in CLAUDE.md), the finding stays reproducible without the
reviewer's scratch files, and a fix cannot land without someone noticing which finding it
closed. A plain failing test would break the gate; a skipped one would never report the fix.

## Consequences

- `tools/test.sh` prints an `xfailed` count (77 after the triage). It should only fall.
- A change that fixes a finding by accident fails the suite until its mark is removed. That is
  intended.
- A test whose fix takes a different shape than the test assumed (the triage document lists
  three: 07c, 11a, 18c) is rewritten by that fix, not kept as it is.
