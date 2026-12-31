# Contributing

Thank you for looking. Issues and pull requests are welcome, including AI-assisted ones.

## Build and test

```sh
python3 -m venv .venv && .venv/bin/pip install pytest pillow fitdecode
tools/test.sh            # host C library, pytest, then the MicroPython unix-port gate
tools/test.sh --no-mpy   # without the unix port (no container engine available)
tools/sim.sh             # the simulator: open http://127.0.0.1:8000/
tools/build.sh           # firmware in the pinned ESP-IDF container -> firmware/out/
```

Firmware and C builds run in the pinned container (`tools/build.sh`, podman or docker), not
with tools installed on your machine. The iOS app builds on a Mac with Xcode and xcodegen
(`ios/scripts/ci.sh`); its Swift packages also test on Linux (`tools/ios-test.sh`).

Don't flash a device before reading `docs/hardware/bring-up.md` and `docs/design/build.md`:
the flashing tool refuses to write without a verified backup of the vendor firmware, and the
backups contain the vendor's firmware, which must never be committed.

## How the project works

- `AGENTS.md`: the working rules (for people and coding agents alike).
- `docs/decisions/`: one file per decision. Read the index first; add a record for each
  decision your change makes (the rules are in `docs/decisions/index.md`). Decided records
  are not rewritten; a new record supersedes them.
- `docs/design/architecture.md`: the layers and the shared contracts. Change a contract there
  first, then the code.
- Documentation is part of the change: update the design doc, hardware notes or roadmap your
  change affects in the same pull request.
- `src/c706/` must run on both MicroPython 1.29 and CPython 3.11+.
- Hardware claims carry their evidence ("verified on hardware (date)", or "untested").
- Add tests with every change and keep `tools/test.sh` green; CI runs it on every pull request.

## Licence

The project is GPL-3.0-or-later (`LICENSE`). By sending a contribution you agree that it is
licensed under GPL-3.0-or-later. Source files start with an SPDX line:

```
# SPDX-License-Identifier: GPL-3.0-or-later
```

Code ported from elsewhere names its source and licence in its header.

## How pull requests land

This repository is published from the author's development repository. A pull request is
reviewed here, then applied there as a patch with your authorship kept, and arrives back
here with the next export; the pull request is then closed with a note saying which export
carries it. Please keep pull requests focused, with a commit message that says why.

## Reporting security issues

See `SECURITY.md`.
