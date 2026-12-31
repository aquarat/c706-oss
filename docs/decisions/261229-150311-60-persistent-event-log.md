# Persistent event log on the eMMC

- Status: accepted
- Decided by: agent (field-log session after the owner's 7-hour ride)
- Date: 2026-12-29

## Context

After the owner's 7-hour ride on 2026-12-29 the only records were the crash ring (panic,
reset, heartbeat records; [261228-100016-24](261228-100016-24-crash-log-ring.md)) and
power.csv (one line a minute; [261228-105531-27](261228-105531-27-gnss-alp-option-and-power-log.md)).
The lines that say what the radios and the phone link did ("ant: ...", "phone: ...",
"nrf: ...", "touch: ...") went only to the USB console, which nobody watches on a ride, so the
phone link that never came back could not be explained.

## Decision

`c706.diag.evlog` keeps every line of `main._log` (the device HAL's `hal.log`, so every
driver, the sensor manager, the phone link, hal.ble, the crash log and task supervision),
the hotspot's log, the power-off sequence and ride start / end in
`<root>/c706/logs/events.log`:

- Plain text, one line per message: `<uptime s>.<ms> <UTC ISO 8601 | -> <tag>: <message>`;
  an "evlog: start, firmware <version>" line at each start.
- `log()` only copies the line into one fixed 8 KB buffer. A task writes the buffer with one
  open / append / close when its oldest line is 30 s old, 4 KB are buffered, or an urgent line
  (failure, error, panic, crash, exception, watchdog, power-off) came in; also when a ride
  ends, before power-off (`DeviceHAL.power_off_ready`) and before a download. A full buffer
  drops new lines and says how many.
- 512 KB per file, then `events.log` becomes `events.1.log` (the older one goes): at most
  about 1 MB, enough for 8 hours of a busy log.
- Lines that differ only in their digits share a shape; three per shape pass per 60 s, the
  rest are counted and summed up as "[N more like this in 60 s]".
- A line naming a password, token, passkey, secret, PSK, LTK or IRK is cut after that word
  and marked "<redacted>"; callers do not log secrets in the first place.
- On by default, no setting yet (`EventLog(enabled=False)` exists for one).

## Why

Writing at most every 30 s costs one small append (about 10 ms of eMMC time) instead of one
per line, and nothing on the UI, BLE pump or radio paths ever waits for storage. A plain text
file can be read on the phone from the Wi-Fi web app without a tool. The repeat rule keeps a
noisy driver (the touch controller's "bad polls" every 2 s) from filling the file while still
showing that it happened and how often. 30 s of lines can be lost to a hard reset or a power
cut; the crash ring still records those events.

## Consequences

- Allocation per logged line about 220 bytes under MicroPython (measured on the unix port,
  tests/mpy/test_evlog_flow.py), 140 per suppressed repeat, under 100 per idle tick; 8 KB of
  RAM for the buffer.
- docs/design/diag.md "Event log" is the contract; getting the file off the device is
  [261229-150311-61](261229-150311-61-event-log-downloads.md).
