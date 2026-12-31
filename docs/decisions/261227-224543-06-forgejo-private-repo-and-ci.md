# Private Forgejo repository, Forgejo Actions CI, containerised builds

- Status: accepted
- Decided by: owner (Forgejo, private), agent (CI details)
- Date: 2026-12-27

## Decision

- The repository lives on the owner's Forgejo as `aquarat/c706-micropython-oss` (private,
  created by push).
- Firmware builds run only in a container pinned by digest (ESP-IDF image plus a pinned
  MicroPython checkout), both locally (`tools/build.sh`, podman or docker) and in CI. Nothing is
  installed on the host for building.
- CI (`.forgejo/workflows/`) runs on the Linux arm64 runners: Python tests and the simulator's
  render tests on every push; the firmware build on every push, uploading the image as an
  artifact; a release workflow on tags.

## Why

Owner rules: Forgejo is the primary forge, new repos start private, build tools run in
containers.
