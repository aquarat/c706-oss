# Working on c706-micropython-oss

Instructions for agents and contributors. `CLAUDE.md` points here.

## Read first

1. `docs/decisions/index.md`, then the records that touch your work. Add a record for every
   decision you make (rules in that index). Never rewrite a decided record; supersede it.
2. `docs/design/architecture.md`: the layers and the shared contracts (HAL, `gfx`, telemetry,
   page configuration). Change a contract there first, then the code.
3. `docs/hardware/c706.md` before touching anything that talks to hardware.
4. `docs/roadmap.md` for what is planned; update an item's status when you change it.

## Rules

- `src/c706/` must run on both MicroPython 1.29 and CPython 3.11+ (subset rules in
  architecture.md, "Code rules").
- Firmware and C builds run in the pinned container (`tools/build.sh`), never with tools
  installed on the host.
- Tests: `tools/test.sh` (pytest on CPython with the simulator HAL and the host build of the C
  core). Add tests with every change; keep the suite green.
- Commits: plain imperative subject, a body that says why, and a `Co-Authored-By:` trailer for
  AI-assisted work. No session links. Contributions are GPL-3.0-or-later (`CONTRIBUTING.md`).
- Documentation is part of the change: update the design doc, hardware notes or roadmap the
  change affects, in the same commit.
- User-facing text is plain and factual: say what happened, no apologies, no personified wording.
- Hardware claims carry their evidence: "verified on hardware (date)", "from c606-oss
  HARDWARE.md", or "untested".
- Deleting files: one `rm` per literal path; no globs or variables in deletions.
