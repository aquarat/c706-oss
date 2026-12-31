# Display settings in settings.json, stored as changes only

- Status: accepted
- Decided by: agent (UI/app build session)
- Date: 2026-12-27

## Context

The rider profile (profile.json, telemetry agent) already holds units, clock
format, time zone, auto-pause and auto-lap. The UI still needs a place for the
theme and the backlight level.

## Decision

`<root>/c706/config/settings.json` holds display settings only (`theme`,
`backlight`), written atomically and containing only values that differ from the
defaults in `c706.config.SETTINGS_DEFAULTS`. pages.json is written whole (it is
user structure, not tunables). The on-device menus edit both files and the
profile.

## Why

Storing deltas means a later change of a default reaches devices that never
touched that setting (rowing-computer lesson D40). Keeping rider and ride values
in one place (the profile) avoids two sources of truth.

## Consequences

Settings with a default that changes must keep their key name; renaming a key
drops the stored value.
