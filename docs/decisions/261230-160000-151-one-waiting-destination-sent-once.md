# Destinations on the phone: one place waits, it is sent once without `go`, the device's state is shown

- Status: accepted
- Decided by: agent (iOS destinations, branch `ios-destinations`), within 261230-114000-117
  and 261230-135000-130
- Date: 2026-12-30

## Context

`nav.goto` hands the device one destination; a new one replaces a request that is waiting,
searching, previewed or failed (link-protocol.md 3.10). The phone is often not connected
when a place is shared. The device lists a recent destination only once guidance to it has
started.

## Decision

- **One place waits for the C706** (`queued`). Queuing another moves the older one to the
  history (`kept`); nothing is dropped. The waiting place has Cancel (it stays in the list)
  and Remove.
- **It is sent on the next connection, and once.** On a BLE link the destination step runs
  before the ride sync (one small request; the C706 searches while rides download), again
  after the routes, and at once when a place is queued while connected. After the device
  took it, only "Send again" sends it again.
- **No `go`.** The preview on the C706 with Go / Cancel is the rider's confirmation, as in
  the owner's flow.
- **The name** is cut on the phone to the 48 characters the device keeps (counted as the
  device counts), and further when the request would not fit `info.frame`.
- **`info` without `nav`:** nothing is sent; the place stays queued and the tab says the
  firmware does not support destinations. **`busy`:** it stays queued and goes on the next
  `route_added` / `route_failed` event or connection. **`bad request`:** kept, with that
  note. A dropped link leaves it queued.
- **The device's state** comes from the `nav` events and `nav.status` (every 2 s while the
  tab shows a search, every 15 s while guiding), in the app's own plain words for the seven
  states and eight reasons; a state or reason added later is shown as the device sent it.
  Distances in the device's units. **Cancel on the C706** sends `nav.cancel`.
- **Recent:** `nav.recent` (kept on the phone as last read) merged with the phone's sent and
  kept places; within 200 m is the same place, the device's own rule; "Send again" on each
  row; at most 30 history entries on the phone.

## Why

The device holds one request, so a queue of several would only decide which the rider sees
last. Sending once keeps a reconnect from restarting a search the rider cancelled on the
device.

## Consequences

- A place the rider cancelled on the device still shows as "Sent" under Recent until it is
  removed there.
- The poll runs only while the Destinations tab shows; in the background the app follows
  the events alone.
