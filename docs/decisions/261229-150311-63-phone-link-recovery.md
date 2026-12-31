# Phone link recovery: advertising refreshed, link checked against the stack, every change logged

- Status: accepted
- Decided by: agent (field-log session, phone link investigation)
- Date: 2026-12-29

## Context

Owner reports, 2026-12-29: the bonded iPhone connected and dropped every 2 to 4 s on the bench
with no reason in the log; on a ride the phone link worked for about 4.5 h, dropped at a break
and never came back in the remaining 3.5 h (`ble_links` 0). The phone link cleared its
"advertising" state only when its connect callback ran to the end and called `gap_advertise`
again only when the wanted interval or payload changed, while NimBLE ends advertising on every
incoming connection and on a host reset without telling MicroPython. A connection that had
ended before the pump reached it, or whose connect event was dropped, therefore left the C706
silent for good (findings in docs/design/ble.md, "Phone link recovery").

## Decision

- `PhoneLink.on_connect` clears the advertising state first, whatever happens next.
- While advertising is wanted, `gap_advertise` is issued again every 10 s, and 1 s after a
  failed attempt; failures are counted and logged at most every 30 s.
- Every 2 s `PhoneLink.check()` clears a phone link that ended without its event or is gone
  from hal.ble's table, drops one not encrypted 5 s past the session's limit and incoming links
  nobody took (after 10 s), and runs `Central.audit()`.
- A second central is refused only after a probe shows the first link is still there;
  otherwise the stale link is dropped and the new one taken.
- Logged: every connect (handle, address, bonded, encrypted), disconnect (handle, duration,
  who ended it, encrypted), advertising on (fast / slow / for pairing) and off (why),
  advertising failures, our own disconnects with their reasons; bond-key requests we cannot
  answer ("no bond keys for <addr>"). Counters in `app.phone.stats()`.

## Why

The refresh bounds any silent end of advertising to 10 s whatever caused it, including causes
not found yet, for the cost of a few HCI commands every 10 s. The check bounds a stale phone
link to 2 s once hal.ble knows, and to 30 s when only the stack knows. The log lines are what
was missing to tell the candidate causes of the bench flapping apart (encryption failing
because keys differ, a disabled IRQ handler, a stale link refusing the phone).

## Consequences

Tests in tests/test_phone_recovery.py (lost link, stack faults, 30 minutes out of range,
advertising failures, advertising beside a sensor scan, flapping) and tests/test_ble_robust.py.
The causes are inferred from source, not observed: the next ride's events.log should confirm
which occur.
