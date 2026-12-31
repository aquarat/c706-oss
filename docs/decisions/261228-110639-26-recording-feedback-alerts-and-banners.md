# Recording feedback, rider alerts and compact banners

- Status: accepted
- Decided by: agent (UX review fix session)
- Date: 2026-12-28

## Context

UX review H1, H2, M2, M6, M9: a failed recording was silent and the summary said "Ride
saved"; ride state was a 12 px icon; no alerts; banners covered the power and HR row for 4 to
6 s and closed only by touch; no first-run setup. Owner questions 5 and 7 are open.

## Decision

- Recording: `App.recording_ok()` is false while a ride is on and nothing is written (no
  storage, recorder not created, `recorder.lost` or no writer). Then a persistent banner ("Not
  recording: storage error", or "No storage: rides are not recorded" without eMMC), a red ring
  struck through in the status bar, and the summary titled "Ride not saved" with the reason.
  Free space is checked when a ride starts (banner below 16 MB). The app runs without storage
  (settings and pages from defaults, nothing saved).
- Ride state: 2 s banners "Ride started", "Paused", "Auto pause", "Resumed"; a 5 px amber frame
  around ride pages while paused, an amber "PAUSED" / "AUTO" pill in the status bar, a grey ring
  before the start. "Moving, not recording: press C" after 20 s above 8 km/h with no ride
  running, every minute (setting `moving_prompt`). A manual pause still does not resume by
  itself (owner question 5).
- Alerts (`c706.ui.alerts`): sensor lost / back, GNSS lost (10 s) / back while riding, storage;
  rate-limited per key (1 min); settings `alert_sensors`, `alert_gnss`; battery banners come
  from `c706.power` under `alert_battery`. Sound hook: `App.sound(kind)` calls `hal.beep(kind)`
  when a board has one.
- Banners: one line (60 px) or title + line (84 px), placed at the top or the bottom of the
  content, whichever covers fewer live power / HR fields; queued (4); a persistent banner
  gives way and returns; B or a tap closes one. Lap banner one line, 3 s.
- First boot with storage shows a skippable setup list (units, time zone in 15-minute steps or
  estimated from the GNSS longitude, max / resting HR, FTP, sensors), once; also under Rider
  profile. The simulator and test boards skip it (`setup_done` board default).
- Settings has "Self-test (restarts)" (docs/design/diag.md hook 4).

## Why

What the rider must notice is shown where they look, without covering the primary metrics,
and nothing claims a saved ride that was not written.

## Consequences

The first B within 2 s of a state banner closes the banner instead of opening the menu.
