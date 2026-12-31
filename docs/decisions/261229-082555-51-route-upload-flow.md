# Route upload flow: device acks, a partial file keyed by SHA-256, one conversion at a time

- Status: accepted
- Decided by: agent (phone route upload, branch phone-routes)
- Date: 2026-12-29

## Context

The link protocol (v0) only had device-to-client transfers. An upload must not let a fast phone
fill the device's memory (the GATT layer queues writes per connection), must survive a dropped
BLE link mid-file, and must not block the UI while the device converts the file.

## Decision

- `route.put {name, size, sha256, fmt?}` starts or resumes; `route.commit` checks size and
  SHA-256 and starts the conversion; `route.job` reports it; `route.list`, `route.del`
  (`link-protocol.md` 3.9).
- **Credits are mandatory for uploads:** the device sends `{"op": "ack", "xfer", "seq"}` on
  `ctrl` (no `id`) every `win / 2` chunks and after the LAST one; the client keeps at most `win`
  chunks unacknowledged (32 on BLE, 64 on TCP) and gives up after 5 s without an ack. The GATT
  inbox also drops `bulk` frames past 64 queued ones, which the upload sees as a gap.
- Problems end an upload with an ABORT chunk towards the client (`gap`, `size`, `no space`,
  `io`); the bytes taken in order stay.
- The bytes go to `routes/.upload/<sha256 16 hex>-<size>.part` through a 4 KB buffer; at most
  one partial upload is kept. `route.put` of the same file (SHA-256 and size) answers the
  `offset` to resume from; a file whose SHA-256 is already in the index answers `{route}` and
  nothing is sent.
- SHA-256 over the whole file, checked at commit (MicroPython has `hashlib.sha256`; CRC-32 is
  weaker and the file is kept, so a strong hash also identifies duplicates).
- One conversion at a time on the device: `route.put` and `route.commit` answer `busy` while one
  runs (from the link, a USB copy or a Wi-Fi upload). The commit answers at once; the client
  polls `route.job` (about a second apart) instead of waiting on a long request, because the
  conversion takes up to a minute on the C706 and a BLE link may drop meanwhile.

## Why

Device-paced credits keep memory bounded without depending on iOS's write flow control alone.
Keying the partial by content makes a resume safe across connections and app restarts. Polling
keeps every request short (the app's 10 s request deadline) and survives a reconnect.

## Consequences

- Old clients are unaffected (they never see a device ack); clients that parse every `ctrl`
  frame as a response skip maps without `id`.
- Events `route_added` / `route_failed` are hints; `route.job` and `route.list` are the truth.
