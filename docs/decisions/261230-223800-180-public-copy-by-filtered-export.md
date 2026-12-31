# A public copy made by a filtered export, one commit per export

- Status: accepted
- Decided by: owner (two repositories, fresh history, no private commit messages, patches
  back; the ride figures left out), carried out by the agent (public-export session)
- Date: 2026-12-30

## Context

The 2026-12-29 public release review found the repository publishable after a clean-up, and
the owner chose to keep this repository private and working, with everything in it, and to
publish a filtered copy as a separate public repository. The development history holds
private commit messages, the owner's infrastructure in prose and the owner's ride and health
figures (`docs/design/replay.md`'s results), which others do not need: "others can add their
own files for simulation/replay".

## Decision

- **Two repositories.** This one stays the working repository. A new public repository
  receives an export: its history starts from a cleaned tree, and each export is one commit
  with a plain summary; private commit messages never cross.
- **The tool:** `tools/publish/export.py` writes the public tree of a private commit from
  `tools/publish/manifest.toml` (an allowlist of paths with exclusions, export-time
  transforms, renames, and an overlay of public-only files), runs `tools/publish/check.py`
  on it and stops on any finding, and can commit the result in a public clone. It never
  pushes; publishing is the owner's `git push` after reviewing.
- **Markers over transforms.** Text that must not be published is marked in the source:
  `<!-- private -->` ... `<!-- /private -->` in Markdown, `# private-begin` ...
  `# private-end` in code, with `<!-- public ... public -->` and `# public:` lines for text
  only the public copy has. Authors see what is held back. Transforms in the manifest are
  for decided decision records (never rewritten) and code blocks.
- **New files under included paths are published by default**, but only when every check
  passes: secrets, the owner's e-mail addresses and names (from a patterns file outside the
  repository, `~/.config/c706-publish/private-patterns.txt`, without which the check refuses
  to run, plus a shared rule file for public repositories where installed), private host
  names and domains, private addresses, infrastructure terms, local paths, MAC addresses, ANT+ device
  numbers, positions outside reviewed fixtures, vendor material and unreviewed binaries,
  large files, SPDX headers and CI workflows that would run fork pull requests on
  self-hosted runners.
- **The owner's ride and health figures are left out** of the public copy (replay results by
  ride, the DEM and climb tables measured on the owner's rides, ride names in decision
  records); the method and the tooling stay, so anyone can replay their own rides.
- **Public pull requests come back as patches** applied here at the same paths (only one
  file is renamed on export, a decided record whose name holds a private repository name);
  they reach the public repository with the next export, the contributor credited with a
  `Co-authored-by:` trailer using their GitHub noreply address.
- `tools/publish/` itself, `tests/test_publish.py` and the reviews of the publication are not
  exported.

## Why

A filtered export keeps one place of work, needs no history rewrite, and can be repeated as
often as wanted. Failing hard on any finding means a new file with a private detail cannot
slip out unnoticed, while ordinary new files flow without anyone editing the manifest.

## Consequences

- Each export is reviewed in its output directory and committed in a public clone; the
  public clone's `.git/c706-export.log` maps public commits to private ones.
- Other branches' new files get the same treatment at their first export: a finding names
  the file and the rule, and the fix is a marker or generic wording in the source.
- Runbook and review: `tools/publish/README.md`, `docs/reviews/261230-public-export-review.md`.
